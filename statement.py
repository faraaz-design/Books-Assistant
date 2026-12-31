"""Reads a bank's account statement (CSV or text, a web table named .xls, .xlsx, old .xls, PDF) and proves its rows with the running balance.
Every kind of file becomes the same thing first: rows of text cells. What the columns mean is read from their headings, never from the bank's name."""
import csv
import datetime as dt
import functools
import html
import io
import os
import re
import statistics
import struct
import xml.etree.ElementTree as ET
import zipfile
import zlib
from decimal import Decimal

import scan
from gst import day, dec, paise, show

MOST_BYTES, MOST_ROWS, MOST_COLUMNS, MOST_PAGES, LONGEST = 25_000_000, 20_000, 100, 200, 2000  # LONGEST is for the text of a cell
TOO_BIG = "This file is too big for an account statement. Download a shorter period."
DAMAGED = "This file is damaged and can't be read. Download it again from net banking."
OTHER_KIND = "This isn't a kind of file that can be read. Choose the Excel, CSV or PDF statement from net banking."
EXCEL_LOCKED = "This Excel file has a password. Open it in Excel, save a copy without the password, and choose that copy."
SCANNED = "This is a scan, and it can't be read reliably. Download the statement as an Excel or CSV file from net banking and choose that."
NO_TABLE = "No list of payments was found in this file. Choose the account statement from net banking, as Excel, CSV or PDF."


class Problem(Exception):
    """A plain sentence for the user."""
    def __init__(self, sentence, password_needed=False):
        super().__init__(sentence)
        self.password_needed = password_needed


class Unknown(Problem):
    """The headings can't be told for certain. The page shows .table and asks which column is which."""
    table = []


# ---- text files and web tables
def decode(data):
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", "replace")
    if b"\0" in data[:200]:  # UTF-16 without its mark, or not text at all
        half = data[:200]
        if min(half[::2].count(0), half[1::2].count(0)) or b"\0\0" in half:
            raise Problem(OTHER_KIND)
        return data.decode("utf-16-le" if half[1::2].count(0) else "utf-16-be", "replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", "replace")


def from_text(text):
    """The separator is the one that makes the headings readable. Without one the columns are lined up with spaces."""
    if text.count("\n") > 5 * MOST_ROWS:
        raise Problem(TOO_BIG)
    tried = []
    for mark in "\t,;|":
        if mark not in text:
            continue
        try:
            rows = list(csv.reader(io.StringIO(text), delimiter=mark))
            if any(line.count(mark) > 2 and any(map(date, line.split(mark)[:3])) for r in rows for c in r if "\n" in c for line in c.split("\n")[1:]):
                raise csv.Error  # a lone quote mark has swallowed the rows after it
        except csv.Error:
            rows = [[c.strip('" ') for c in line.split(mark)] if line.count('"') % 2 else next(csv.reader([line], delimiter=mark), []) for line in text.splitlines()]
        rows = tidy(rows)
        if heading(rows):
            return rows
        tried.append((sum(len(r) > 3 for r in rows), rows))
    if max(map(len, text.splitlines()), default=0) > 2000:
        raise Problem(NO_TABLE)
    lines = [[(m[0], m.start() * 10, m.end() * 10, n * 20, 14, m.start(), 10) for m in re.finditer(r"\S+", line)] for n, line in enumerate(text.expandtabs().splitlines()) if line.strip()]
    most, rows = max(tried, default=(0, []), key=lambda t: t[0])
    spaced = tidy(laid_out([lines], False))
    return rows if most > 2 and not heading(spaced) else spaced


def from_html(text):
    """Every table, one after the other. Written so that a broken page takes no longer than a good one."""
    if text.count("<") > 1_000_000:
        raise Problem(TOO_BIG)
    first, *rest = text.split("<!--")
    text = first + "".join(x.partition("-->")[2] for x in rest)
    parts, rows, inside = re.split(r"<(/?)([a-zA-Z][a-zA-Z0-9]*+)([^<>]*)>", text), [], False
    for i in range(1, len(parts), 4):
        close, tag, more, words = parts[i], parts[i + 1].lower(), parts[i + 2], parts[i + 3]
        if tag == "tr" and not close:
            rows.append([])
        if tag in ("td", "th", "tr"):
            inside = not close and tag != "tr" and bool(rows)
            if inside:
                span = re.search(r"colspan\W{0,3}(\d{1,3})", more, re.I)
                rows[-1] += [""] * min(int(span[1]) if span else 1, MOST_COLUMNS)
                cell = len(rows[-1]) - (min(int(span[1]), MOST_COLUMNS) if span and int(span[1]) else 1)
        if inside:
            rows[-1][cell] += (" " if tag in ("br", "p", "div") else "") + html.unescape(words)
    return rows


# ---- Excel
def plain(v):
    """A number from Excel as text. Excel keeps 1249 as 1249.0000000000002 at times."""
    d = round(Decimal(v), 6)
    return format(d.quantize(Decimal(1)) if d == d.to_integral_value() else d.normalize(), "f")


def is_date(number, code):
    code = re.sub(r'"[^"]*"|\\.|\[[^\]]*\]|_.|\*.', "", code or "")
    return 14 <= number <= 17 or number == 22 or 27 <= number <= 36 or 50 <= number <= 58 or bool(re.search("[dy]", code, re.I)) and code.lower() != "general"


def shown(v, date, from_1904):
    """What a cell with this number means: a day, or the number itself."""
    if date and 1 <= Decimal(v) < 80000:
        return str((dt.date(1904, 1, 1) if from_1904 else dt.date(1899, 12, 30)) + dt.timedelta(int(Decimal(v))))
    return plain(v)


def from_xlsx(data):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = set(z.namelist())
        book = next((n for n in names if n.endswith("workbook.xml")), "")
        if not book:
            raise Problem("This isn't an Excel statement. Open it, save it as an Excel workbook (.xlsx) and choose that.")
        if sum(i.file_size for i in z.infolist()) > MOST_BYTES:
            raise Problem(TOO_BIG)

        def part(name):
            if name not in names:
                return
            with z.open(name) as f:
                raw = f.read(MOST_BYTES + 1)
            if len(raw) > MOST_BYTES or raw.count(b"<") > 3_000_000:
                raise Problem(TOO_BIG)
            if b"<!DOCTYPE" in raw.replace(b"\0", b"").upper():  # Excel never writes one. It is where entity tricks live
                raise Problem(DAMAGED)
            for _, x in ET.iterparse(io.BytesIO(raw)):
                x.tag = x.tag.rpartition("}")[2]
                yield x

        def said(x):
            aside = {p for r in x.iter("rPh") for p in r.iter("t")}  # how to pronounce it
            return "".join(t.text or "" for t in x.iter("t") if t not in aside)[:LONGEST]
        folder = book[:-len("workbook.xml")]
        links = {x.get("Id"): x.get("Target", "") for x in part(f"{folder}_rels/workbook.xml.rels") if x.tag == "Relationship"}
        sheets, from_1904, strings, codes, dates, inside = [], False, [], {}, [], False
        for x in part(book):
            if x.tag == "sheet" and x.get("state", "visible") == "visible":
                target = next((links.get(v, "") for k, v in x.items() if k.endswith("}id")), "")
                sheets.append(target.lstrip("/") if target.startswith("/") else folder + target)
            from_1904 |= x.tag == "workbookPr" and x.get("date1904", "0") in ("1", "true")
        for x in part(folder + "sharedStrings.xml"):
            if x.tag == "si":
                strings.append(said(x))
                x.clear()
        for x in part(folder + "styles.xml"):
            if x.tag == "numFmt":
                codes[int(x.get("numFmtId"))] = x.get("formatCode")
            if x.tag == "cellXfs":
                dates = [is_date(n, codes.get(n)) for n in (int(f.get("numFmtId", 0)) for f in x)]
        rows = []
        for sheet in dict.fromkeys(sheets):
            for x in part(sheet):
                if x.tag != "row":
                    continue
                row = {}
                for c in x:
                    letters = re.match("[A-Z]+", c.get("r", ""))
                    at = functools.reduce(lambda n, ch: n * 26 + ord(ch) - 64, letters[0], 0) - 1 if letters else max(row, default=-1) + 1
                    v, kind, style = next((e.text or "" for e in c if e.tag == "v"), ""), c.get("t", "n"), int(c.get("s", 0))
                    if at < MOST_COLUMNS:
                        row[at] = said(c) if kind == "inlineStr" else strings[int(v)] if kind == "s" and v else shown(v, style < len(dates) and dates[style], from_1904) if kind == "n" and v else v
                rows.append(spread(row))
                x.clear()
                if len(rows) > 5 * MOST_ROWS:
                    raise Problem(TOO_BIG)
        return rows


def spread(row):
    return [row.get(i, "") for i in range(max(row, default=-1) + 1)]


def streams(data):
    """The files inside an old Office file. Every chain is followed only as long as the file could be."""
    def number(at): return struct.unpack_from("<I", data, at)[0]
    size, small = 1 << struct.unpack_from("<H", data, 30)[0], 1 << struct.unpack_from("<H", data, 32)[0]
    if size not in (512, 4096) or small != 64:
        raise ValueError
    most = len(data) // size + 1

    def sector(n):
        if n >= most:
            raise ValueError
        return data[(n + 1) * size:(n + 2) * size]

    def ints(raw): return struct.unpack(f"<{len(raw) // 4}I", raw[:len(raw) // 4 * 4])

    def chain(n, table, limit):
        out = []
        while n < 0xFFFFFFFA:
            out.append(n)
            if len(out) > limit:
                raise ValueError
            n = table[n]
        return out
    fat_at, n, seen = list(struct.unpack_from("<109I", data, 76)), number(68), 0
    while n < 0xFFFFFFFA:
        *more, n = ints(sector(n))
        fat_at, seen = fat_at + more, seen + 1
        if seen > most:
            raise ValueError
    fat_at = [i for i in fat_at if i < 0xFFFFFFFA]
    if len(fat_at) > most:
        raise ValueError
    fat = [i for at in fat_at for i in ints(sector(at))]

    def whole(n): return b"".join(sector(i) for i in chain(n, fat, most))
    folder, mini_fat, mini, out = whole(number(48)), ints(whole(number(60))), b"", {}
    for at in range(0, len(folder) - 127, 128):
        e = folder[at:at + 128]
        name, kind = e[:max(struct.unpack_from("<H", e, 64)[0] - 2, 0)].decode("utf-16-le", "replace"), e[66]
        start, length = struct.unpack_from("<II", e, 116)
        if kind == 5:
            mini = whole(start)
        if kind == 2 and name not in out:
            out[name] = (start, length)

    def get(name):
        start, length = out[name]
        if length >= number(56):
            return whole(start)[:length]
        return b"".join(mini[i * 64:i * 64 + 64] for i in chain(start, mini_fat, len(mini_fat)))[:length]
    return {name: functools.partial(get, name) for name in out}


def records(book, at=0):
    """(kind, body) of each record, until the part that begins at this place ends."""
    depth = 0
    while at + 4 <= len(book):
        kind, size = struct.unpack_from("<HH", book, at)
        depth += (kind == 0x809) - (kind == 0x0A)
        yield kind, book[at + 4:at + 4 + size]
        if not depth:
            return
        at += 4 + size


class Pieces:
    """The shared texts of an old Excel file. They run over several records, and a text cut in two starts again with a mark for its kind of letters."""
    def __init__(self, parts):
        self.parts, self.at = parts, 0

    def take(self, n):
        out = b""
        while len(out) < n:
            if self.at >= len(self.parts[0]):
                self.parts, self.at = self.parts[1:], 0
            got = self.parts[0][self.at:self.at + n - len(out)]
            out, self.at = out + got, self.at + len(got)
        return out

    def text(self):
        count, how = struct.unpack("<HB", self.take(3))
        runs, more = struct.unpack("<H", self.take(2))[0] if how & 8 else 0, struct.unpack("<I", self.take(4))[0] if how & 4 else 0
        out, wide = "", how & 1
        while count:
            if self.at >= len(self.parts[0]):
                self.parts, self.at = self.parts[1:], 1
                wide = self.parts[0][0] & 1
            raw = self.parts[0][self.at:self.at + count * (1 + wide)]
            if not raw:
                raise ValueError
            out, count, self.at = out + raw.decode("utf-16-le" if wide else "latin-1", "replace"), count - len(raw) // (1 + wide), self.at + len(raw)
        self.take(runs * 4 + more)
        return out


def rk(raw):
    """A number squeezed into four bytes."""
    n = struct.unpack("<i", raw)[0]
    v = Decimal(n >> 2) if n & 2 else Decimal(repr(struct.unpack("<d", b"\0\0\0\0" + struct.pack("<i", n & ~3))[0]))
    return v / 100 if n & 1 else v


def from_xls(data):
    files = streams(data)
    if "EncryptedPackage" in files:
        raise Problem(EXCEL_LOCKED)
    if "Workbook" not in files and "Book" not in files:
        raise Problem(OTHER_KIND)
    book = files["Workbook" if "Workbook" in files else "Book"]()
    if struct.unpack_from("<HHH", book)[2] != 0x600:
        raise Problem("This Excel file is of a very old kind. Open it in Excel, save it as an Excel workbook (.xlsx) and choose that.")
    sheets, codes, dates, texts, from_1904, shared = [], {}, [], [], False, False
    for kind, b in records(book):
        if kind == 0x2F:
            raise Problem(EXCEL_LOCKED)
        if kind == 0x85 and not b[4] & 3 and not b[5]:  # a sheet that is not hidden and holds cells
            sheets.append(struct.unpack_from("<I", b)[0])
        if kind == 0x22:
            from_1904 = b[0] == 1
        if kind == 0x41E:
            codes[struct.unpack_from("<H", b)[0]] = Pieces([b[2:]]).text()
        if kind == 0xE0:
            dates.append(struct.unpack_from("<H", b, 2)[0])
        shared = kind == 0xFC or shared and kind == 0x3C
        if shared:
            texts.append(b)
    strings = []
    if texts:
        pieces = Pieces(texts)
        for _ in range(struct.unpack("<II", pieces.take(8))[1]):
            if len(pieces.parts) == 1 and pieces.at >= len(pieces.parts[0]):
                break  # some programs count more texts than they write
            strings.append(pieces.text())
    dates, out = [is_date(n, codes.get(n)) for n in dates], []
    for at in list(dict.fromkeys(sheets))[:20]:
        rows, waiting = {}, None

        def put(row, col, style, v):
            if col < MOST_COLUMNS:
                rows.setdefault(row, {})[col] = v if isinstance(v, str) else shown(v, style < len(dates) and dates[style], from_1904)
        for kind, b in records(book, at):
            if kind in (0xFD, 0x203, 0x27E, 0x06, 0x204, 0xD6):
                row, col, style = struct.unpack_from("<HHH", b)
            if kind == 0xFD:
                put(row, col, style, strings[struct.unpack_from("<I", b, 6)[0]])
            elif kind == 0x203:
                put(row, col, style, Decimal(repr(struct.unpack_from("<d", b, 6)[0])))
            elif kind == 0x27E:
                put(row, col, style, rk(b[6:10]))
            elif kind == 0xBD:
                row, first = struct.unpack_from("<HH", b)
                for i in range((len(b) - 6) // 6):
                    put(row, first + i, struct.unpack_from("<H", b, 4 + 6 * i)[0], rk(b[6 + 6 * i:10 + 6 * i]))
            elif kind == 0x06:
                waiting = (row, col, style) if b[12:14] == b"\xff\xff" and b[6] == 0 else None  # the text of a formula comes in a record of its own
                if b[12:14] != b"\xff\xff":
                    put(row, col, style, Decimal(repr(struct.unpack_from("<d", b, 6)[0])))
            elif kind == 0x207 and waiting:
                put(*waiting, Pieces([b]).text())
            elif kind in (0x204, 0xD6):
                put(row, col, style, Pieces([b[6:]]).text())
        out += [spread(rows[r]) for r in sorted(rows)]
    return out


# ---- PDF, and text lined up with spaces. A word is (text, left, right, top, height, place in the file, width of a space on its page)
def pdf_lines(words):
    """The words of a page as lines, top to bottom."""
    def stands(w): return w[4] * 0.8 if re.search(r"[gjpqyQ,;()/|@$_]", w[0]) else w[4]  # without the part that hangs below the line
    lines = []
    for w in sorted(words, key=lambda w: w[3] + w[4] / 2):
        middle = w[3] + w[4] / 2
        if lines and middle - lines[-1][0] < (0.8 if w[0] in ",." else 0.5) * max(lines[-1][1], stands(w)):
            lines[-1][2].append(w)
            lines[-1][1] = max(lines[-1][1], stands(w))
        else:
            lines.append([middle, stands(w), [w]])
    lines = [sorted(line, key=lambda w: w[5]) for _, _, line in lines]

    def level(w): return re.fullmatch(r"[A-Z0-9.:*-]*[A-PR-Z0-9][A-Z0-9.:*-]*", w[0])  # no letter or sign that reaches below the line
    usual = statistics.median([w[4] for w in words if level(w)] or [w[4] for w in words] or [0])
    out, gaps = [], []
    for line in lines:  # all words of a line get the same place, or a comma would make lines look unevenly spaced
        flat = [w for w in line if level(w)]
        high = statistics.median(w[4] for w in flat) if flat else usual
        top = statistics.median(w[3] for w in flat) if flat else min(w[3] for w in line)
        tall = max(map(stands, line))  # a footer may be in smaller letters than the table
        gaps += [(b[1] - a[2]) / tall for a, b in zip(line, line[1:]) if a[0][-1].isalpha() and b[0][0].isalpha() and 0 < b[1] - a[2] < 2 * tall]
        out.append((line, top, high))
    space = statistics.median(gaps or [0.5])
    return [[(w[0], w[1], w[2], top, high, w[5], space * high) for w in line] for line, top, high in out]


def join(words):
    """Words of a line as text. A PDF draws some words in pieces, most often on both sides of a narrow 1."""
    out = ""
    for a, b in zip([None, *words], words):
        if a:
            gap, number = b[1] - a[2], "0123456789,./-"
            out += "" if gap < 0.75 * a[6] or gap < a[6] and "1" in (a[0][-1], b[0][0]) and a[0][-1] in number and b[0][0] in number else " "
        out += b[0]
    return out


def pieces(line, by_kind):
    """[(left, right, text)] of a line, cut at a wide gap, where the next word goes back to the left, or where another heading begins."""
    out = []
    for w in line:
        last = out[-1][-1] if out else None
        new = not out or w[1] - last[2] > 1.8 * w[6] or w[1] < last[1]
        if not new and by_kind and "/" not in (last[0][-1], w[0][0]) and w[0][0] != "(":
            have, more = kind(join(out[-1])), kind(w[0])
            new = bool(have and more not in ("", "amount", have))
        if new:
            out.append([w])
        else:
            out[-1].append(w)
    return [(min(w[1] for w in p), max(w[2] for w in p), join(p)) for p in out]


def stack(heads, more):
    """A heading with its next line put under it, or None when the two don't belong together."""
    heads = list(heads)
    for left, right, text in more:
        under = [i for i, h in enumerate(heads) if min(h[1], right) > max(h[0], left)]
        if len(under) > 1 or re.search(r"\d", text + "".join(heads[i][2] for i in under)):
            return None  # "Statement from 01-04-2026" above the heading is not part of it
        if under:
            a, b, over = heads[under[0]]
            heads[under[0]] = (min(a, left), max(b, right), f"{over} {text}")
        else:
            heads.append((left, right, text))
    return heads


def far(a, b):
    """Whether two lines are too far apart to be of one payment, or of one heading."""
    return b[0][3] - a[0][3] > 3 * max(a[0][4], b[0][4])


HEADS = re.compile(r"(?:(?:no|num|number|id|code|name|date|dt|value|ref|chq|cheque|details?|amount|amt|withdrawals?|deposits?|debits?|credits?|balance|rs|inr|in|cr|dr|of|or|and|init|br|branch)\b|[\W₹])+", re.I)


def find_head(lines, by_kind):
    """(first line, line after the last, [(left, right, heading)]) of the first heading here, or None."""
    for i, line in enumerate(lines):
        heads, end = pieces(line, by_kind), i + 1
        while heads and not certain([h[2] for h in heads]) and end < min(i + 3, len(lines)) and not far(lines[end - 1], lines[end]):
            heads, end = stack(heads, pieces(lines[end], by_kind)), end + 1
        if heads and certain([h[2] for h in heads]):
            while end < len(lines) and not far(lines[end - 1], lines[end]) and HEADS.fullmatch(join(lines[end])) and (more := stack(heads, pieces(lines[end], by_kind))):
                heads, end = more, end + 1
            return i, end, sorted(heads)
    return None


def begins(line):
    """Whether a payment begins on this line: a day near its left end. A narrow column may hold only 1 Aug, with the year below."""
    return any(re.match(r"\d{1,2}(?:[-/.]\d{1,2}[-/.]|[-/. ]{0,2}(?:%s))" % MONTHS, join(line[i:i + 3]), re.I) for i in range(min(3, len(line))))


def edges(heads, lines):
    """Where one column ends and the next begins: the widest empty strip between two headings, but not the strip beside short amounts under one heading."""
    cover = [0] * (max([w[2] for line in lines for w in line] + [h[1] for h in heads]) + 2)
    for line in lines:
        for w in line:
            cover[max(w[1], 0)] += 1
            cover[max(w[2], 0)] -= 1
    for i in range(1, len(cover)):
        cover[i] += cover[i - 1]
    out = []
    for a, b in zip(heads, heads[1:]):
        low, high = max(a[0], 0), max(b[1], a[0] + 1, 1)
        least, best, start = min(cover[low:high]) + len(lines) // 40, (False, 0, 0), None
        for x in range(low, high + 1):
            if x < high and cover[x] <= least:
                start = x if start is None else start
            elif start is not None:
                best, start = max(best, (start <= b[0] and x >= a[1], x - start, start)), None
        out.append(best[2] + best[1] / 2)
    return out


def gutters(lines):
    """Columns without a heading to go by: the strips that stay empty in every line with a day and an amount."""
    dated = [line for line in lines if begins(line) and re.search(r"\d\.\d\d\b", join(line))]
    spans = []
    for left, right in sorted((w[1], w[2]) for line in dated for w in line):
        if spans and left - spans[-1][1] < 1.8 * dated[0][0][6]:
            spans[-1][1] = max(spans[-1][1], right)
        else:
            spans.append([left, right])
    return [(a[1] + b[0]) / 2 for a, b in zip(spans, spans[1:])]


def in_columns(line, cuts):
    cells = [[] for _ in range(len(cuts) + 1)]
    for w in sorted(line, key=lambda w: w[1]):
        cells[sum((w[1] + w[2]) / 2 > c for c in cuts)].append(w)
    return cells


def laid_out(pages, by_kind=True):
    """Pages of lines as rows of cells, one row for each payment. What is not part of the table becomes a row with one cell."""
    tables = [(None, [])]  # [(heading, [(whether the heading stands right above, lines)])]
    for rest in pages:
        head, parts = None, []
        while found := find_head(rest, by_kind):
            parts.append((head, rest[:found[0]]))
            head, rest = found[2], rest[found[1]:]
        for head, lines in [*parts, (head, rest)]:
            if head and [h[2] for h in head] != [h[2] for h in tables[-1][0] or []]:
                tables.append((head, []))
            tables[-1][1].append((bool(head), lines))
    rows = []
    for head, parts in tables:
        cuts = gutters([line for _, lines in parts for line in lines]) if len(tables) == 1 else edges(head, table_lines(head, parts)) if head else []
        if head:
            rows.append([h[2] for h in head])
        rows += payments(parts, cuts, [kind(h[2]) for h in head] if head else None) if len(cuts) > 1 else [loose(line) for _, lines in parts for line in lines]
    return rows


def loose(line):
    return [" | ".join(p[2] for p in pieces(line, False))]


def table_lines(head, parts):
    """Lines with a day, and those close above and below them, up to a sentence that runs across the columns."""
    out = []
    for _, lines in parts:
        keep = [begins(line) or None if any(sum(min(p[1], h[1]) > max(p[0], h[0]) for h in head) > 1 for p in pieces(line, False)) else begins(line) for line in lines]
        for order in (range(1, len(lines)), range(len(lines) - 1, 0, -1)):
            for i in order:
                if {keep[i - 1], keep[i]} == {True, False} and not far(lines[i - 1], lines[i]):
                    keep[i - 1] = keep[i] = True
        out += [line for line, k in zip(lines, keep) if k]
    return out


def payments(parts, cuts, kinds):
    """Puts the lines of each payment together. Its text may run on below the day, or stand above and below it."""
    if kinds:
        day_at = next(i for want in ("date", "value") for i, k in enumerate(kinds) if k == want)
        numbers = [i for i, k in enumerate(kinds) if k in ("out", "in", "amount", "both", "balance")]
        left = kinds.index("balance") if "balance" in kinds else None
    else:
        cells = [[join(c) for c in in_columns(line, cuts)] for _, lines in parts for line in lines if begins(line)]
        day_at = max(range(len(cuts) + 1), key=lambda i: sum(bool(date(c[i])) for c in cells))
        numbers = [i for i in range(len(cuts) + 1) if sum(money(c[i])[0] is not None and "." in c[i] for c in cells) * 2 > len(cells)]
        left = numbers[-1] if len(numbers) > 1 else None

    def proven(cells): return left is not None and "." in cells[left] and money(cells[left])[0] is not None
    dated = [proven([join(c) for c in in_columns(line, cuts)]) for _, lines in parts for line in lines if begins(in_columns(line, cuts)[day_at])]
    alone = any(dated) and all(dated)  # a day and its balance always stand on one line in this file

    def sort(line):
        cells = [join(c) for c in in_columns(line, cuts)]
        if begins(in_columns(line, cuts)[day_at]):
            return "start"
        if alone and proven(cells):
            return "start"  # a balance of its own: B/F, or one more payment of the day printed above
        if (LABEL.match(join(sorted(line, key=lambda w: w[1]))) or any(map(LABEL.match, cells))) and any(money(cells[i])[0] is not None for i in numbers):
            return "label"
        return "note" if cells[day_at] and not re.search(r"\d", cells[day_at]) or any(re.search("[a-z]{3}", cells[i], re.I) for i in numbers) else "more"
    parts = [(headed, lines, [sort(line) for line in lines]) for headed, lines in parts]

    def cut(lines, a, b, pick=max):
        """Between two payments the widest gap divides them. When gaps are alike the text belongs to the one above, or below in a file that writes it so."""
        gaps = [lines[i + 1][0][3] - lines[i][0][3] for i in range(a, b)]
        return a + pick(i for i, g in enumerate(gaps) if g * 1.1 >= max(gaps)), gaps

    def between(lines, sorts):
        """The lines of two payments, one after the other, with nothing but text in between."""
        starts = [i for i, s in enumerate(sorts) if s == "start"]
        return [(a, b) for a, b in zip(starts, starts[1:]) if b > a + 1 and set(sorts[a + 1:b]) == {"more"} and sum(far(lines[i], lines[i + 1]) for i in range(a, b)) < 2]
    inside, above, below = [], 0, 0  # gaps between the lines of one payment, and whether text stands above the day in this file
    for _, lines, sorts in parts:
        for a, b in between(lines, sorts):
            at, gaps = cut(lines, a, b)
            inside += gaps[:at - a] + gaps[at - a + 1:]
            above, below = above + b - at - 1, below + at - a
    pick, above = min if above > 3 * below else max, above * 3 > below
    wide = 1.1 * max(inside, default=float("inf"))
    out, now = [], None  # each one a list of lines, or a finished row
    for headed, lines, sorts in parts:
        starts, owner, last = [i for i, s in enumerate(sorts) if s == "start"], {}, None
        ends = {cut(lines, a, b, pick)[0] + 1 for a, b in between(lines, sorts)} if above else ()
        for i, s in enumerate(sorts):  # downwards: text below the day
            if s != "more" or i in ends or i and far(lines[i - 1], lines[i]) or last is not None and not above and lines[i][0][3] - lines[i - 1][0][3] > wide:
                last = i if s == "start" else None
            elif last is not None:
                owner[i] = last
            elif headed and not starts and (not i or i - 1 in owner):
                owner[i] = -1  # the end of a payment from the page before
        for b in starts if above else starts[:1]:  # upwards
            i = b - 1
            while i >= 0 and i not in owner and sorts[i] == "more" and not far(lines[i], lines[i + 1]):
                i -= 1
            tail = b if i < 0 and headed and now else 0  # text at the top of a page can be the end of the payment before
            while above and tail and lines[tail][0][3] - lines[tail - 1][0][3] < wide:
                tail -= 1
            owner.update({n: -1 if n < tail or not (above or headed) else b for n in range(i + 1, b)})
        held = {i: [] for i in starts}
        for i, line in enumerate(lines):
            at = owner.get(i, i)
            if at in held:
                held[at].append(line)
            if sorts[i] == "start":
                now = held[i]
                out.append(now)
            elif at == -1 and now:
                now.append(line)
            elif at not in held:
                out.append(tuple(join(c) for c in in_columns(line, cuts)) if sorts[i] == "label" or not kinds else tuple(loose(line)))
    broken, known = [[] for _ in range(len(cuts) + 1)], set()  # where text ran on in the next line, and the words that stand whole elsewhere
    for x in out:
        for c, cell in enumerate(zip(*[in_columns(line, cuts) for line in x]) if isinstance(x, list) else ()):
            cell = [words for words in cell if words]
            broken[c] += [words[-1][2] for words in cell[:-1]]
            known |= {t for words in cell for t in re.findall("[A-Za-z]{3,}", " ".join(w[0] for w in words[:-1]))}
    return [wrapped(x, cuts, [max(b, default=0) for b in broken], [min(b, default=0) for b in broken], known, numbers) if isinstance(x, list) else list(x) for x in out]


def wrapped(lines, cuts, brim, shortest, known, numbers):
    """The cells of a payment. A word that ran up to the edge of its column goes on in the next line without a space, unless it is whole.
    Where the lines of a column end unevenly it was broken at spaces, and only a word too long for a line was cut."""
    out = [""] * (len(cuts) + 1)
    full = [False] * len(out)
    for line in lines:
        for c, words in enumerate(in_columns(line, cuts)):
            if words:
                text, end = join(words), re.search("[A-Za-z]*$", out[c])[0]
                tight = c in numbers or full[c] and end not in known and not (re.search(r"(^|\s)\d+$", out[c]) and text[0].isalpha()) or re.search(r"\S[-/@]$", out[c]) or text[0] in "-/@"
                out[c] += text if tight or not out[c] else " " + text
                full[c] = brim[c] - words[-1][2] < words[-1][4] and (brim[c] - shortest[c] < 2.5 * words[-1][4] or len(words) == 1 or text[-1].isdigit())
    return out


def from_pdf(path, password):
    """(rows, whether most of it was read from pictures)"""
    got = scan.run(path, "-", MOST_PAGES, password)
    if "error" in got:
        raise Problem(SCANNED if got["error"].startswith("No words") else got["error"], bool(got.get("password")))
    pages = [pdf_lines([(w[0], w[1], w[1] + w[3], w[2], w[4], n) for n, w in enumerate(p["words"]) if w[0]]) for p in got["pages"]]
    return laid_out(pages), sum(p["how"] == "ocr" for p in got["pages"]) * 2 > len(pages)


# ---- what a cell says
MONTHS = "jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec"
CLOCK = r"(?:[T ,-]*\d{1,2}[:.]\d\d.*)?$"
DAYS = [re.compile(x + CLOCK, re.I) for x in (r"(\d{1,2}) ?[-/.] ?(\d{1,2}) ?[-/.] ?(\d{4}|\d\d)", rf"(\d{{1,2}})[-/., ]*({MONTHS})[a-z]*[-/., ']*(\d{{4}}|\d\d)")]
OPENING = re.compile(r"\W*(b/?f|(balance ?)?(b/f|brought ?(forward|down))|(your )?opening ?bal(ance)?)\b", re.I)
CLOSING = re.compile(r"\W*(c/?f|(balance ?)?(c/f|carried ?(forward|over|down))|(your )?closing ?bal(ance)?)\b", re.I)
LABEL = re.compile(rf"{OPENING.pattern}|{CLOSING.pattern}|\W*((page|grand|sub|transaction|statement|running|day)[- ]?)?totals?\b", re.I)
END = re.compile(r"\W*(statement ?summary|legends?\b|(--+ *)?end of (the )?statement|abbreviations|this is a (computer|system)|unless the constituent)", re.I)
PAPER = re.compile(r"page (no\W*)?\d+( of|$)|generated (on|by|through)|continued", re.I)


def date(text):
    """A day as 2026-11-03, or "". Day first always: 03/11 is never March."""
    t = re.sub(r"^\d{1,5} (?=\d\d[-/. ]\S+[-/. ]\d)", "", " ".join(text.split()))  # a running number in too narrow a column. 1 1-12-26 is the 11th drawn in pieces
    m = re.match(r"(\d{4})[-/](\d\d?)[-/](\d\d?)" + CLOCK, t)
    y, mo, d = m.groups() if m else ("", "", "")
    for n, rule in enumerate(DAYS if not m else ()):
        if m := rule.match(t) or rule.match(t.replace(" ", "")):
            d, mo, y = m.groups()
            mo = MONTHS.split("|").index(mo.lower()) + 1 if n else mo
            break
    try:
        found = dt.date(int(y) + 2000 * (len(y) == 2), int(mo), int(d))
    except ValueError:
        words = t.split()  # the value date in the same cell
        first, second = (date(" ".join(half)) for half in (words[:len(words) // 2], words[len(words) // 2:])) if 1 < len(words) < 9 else ("", "")
        return first if second else ""
    return str(found) if 2000 <= found.year < 2100 else ""


@functools.lru_cache(20000)
def money(text):
    """(paise without a sign, "cr", "dr" or ""), or (None, "") when it isn't an amount. A minus or brackets mean dr."""
    if len(text) > 40:
        return None, ""
    t = re.sub(r"\s|₹|\*|rs\.?(?=\s*[\d(+-])|inr", "", text, flags=re.I).lower()
    mark = re.search(r"\(?([cd])r?\.?\)?$", t) or re.match(r"\(?([cd])r\.?\)?(?=[\d(.+-])", t)
    if mark:
        t = t[:mark.start()] + t[mark.end():]
    m = re.fullmatch(r"(\()?([+-])?((?:\d+|\d{1,3}(?:,\d{2,3})*,\d{3})\.?\d*|\.\d+)([+-])?(\))?", t)
    try:
        amount = paise(dec(m[3])) if m else None
    except ValueError:
        amount = None
    sign = "" if amount is None else mark[1] + "r" if mark else "dr" if m[1] or "-" in (m[2], m[4]) else "cr" if "+" in (m[2], m[4]) else ""
    return amount, sign


def side(text):
    m = re.fullmatch(r"\W*(?:(c|cr|credit|deposit)|(d|dr|debit|withdrawal))\W*", text, re.I)
    return "" if not m else "cr" if m[1] else "dr"


def signed(text):
    """A balance: below zero when the account is overdrawn."""
    amount, mark = money(text)
    return amount if amount is None or mark != "dr" else -amount


# ---- headings
@functools.lru_cache(20000)
def kind(cell):
    """What a heading stands for."""
    t = " ".join(re.findall("[a-z]+", cell.lower()))
    if not t or len(t) > 60:
        return ""
    words = set(t.split())
    out, into = re.search(r"\b(withdr\w*|debits?|dr|paid out|money out)\b", t) or words == {"d", "c"}, re.search(r"\b(deposits?|credits?|cr|paid in|money in)\b", t) or words == {"d", "c"}
    for name, hit in (("balance", words & {"balance", "bal"}), ("both", out and into), ("out", out), ("in", into), ("value", "value" in words and words & {"date", "dt", "dat"}), ("date", words & {"date", "dt"}),
                      ("text", re.search(r"\b(particulars?|narrations?|descriptions?|remarks?)\b", t) or "details" in words and not words & {"chq", "cheque"}), ("ref", re.search(r"\b(chq|cheque|check|ref|reference|instr|instrument|utr)", t)), ("amount", words & {"amount", "amt"}), ("side", t in ("type", "txn type", "transaction type"))):
        if hit:
            return name
    return ""


def certain(cells):
    """Whether these headings leave no doubt: a day, a text, and money with its direction."""
    kinds = [kind(c) for c in cells]
    return bool({"date", "value"} & {*kinds} and ("text" in kinds or kinds.count("ref") > 1) and ({"out", "in"} <= {*kinds} or {"amount", "both"} & {*kinds}))


def heading(rows):
    """(first row of payments, columns), or None. A heading may take two rows."""
    for i, r in enumerate(rows):
        if not any(kind(c) for c in r):
            continue
        for n in (1, 2):
            under = rows[i + 1] if n == 2 and i + 1 < len(rows) else []
            cells = r if n == 1 else [f"{a} {b}".strip() for a, b in zip(r + [""] * len(under), under + [""] * len(r))]
            if not any(re.search(r"\d", c) for c in under) and not certain(under) and certain(cells) and (cols := columns_of(cells, rows[i + n:i + n + 200])):
                return i + n, cols
    return None


def columns_of(cells, below):
    """Which column holds what. A heading such as Dr / Cr stands over amounts in one bank's file and over marks in another's, so the cells below decide."""
    kinds = [kind(c) for c in cells]

    def count(i, test): return sum(bool(test(r[i])) for r in below if i < len(r))
    marks = [i for i, k in enumerate(kinds) if k in ("both", "side") and count(i, side) > count(i, lambda c: money(c)[0] is not None)]
    amounts = [i for want in ("amount", "both") for i, k in enumerate(kinds) if k == want and i not in marks]
    first = {k: i for i, k in reversed(list(enumerate(kinds)))}
    refs = [i for i, k in enumerate(kinds) if k == "ref"]
    if "text" not in first:  # the emailed statement of SBI calls the narration Transaction Reference
        first["text"], *refs = refs
    cols = {"date": first.get("date", first.get("value")), "text": first["text"], "ref": refs[0] if refs else None, "balance": first.get("balance")}
    if "out" in first and "in" in first:
        return {**cols, "out": first["out"], "in": first["in"], "balance side": marks[-1] if marks else None}
    if not amounts:
        return None
    return {**cols, "amount": amounts[0], "side": marks[0] if marks else None, "balance side": marks[1] if len(marks) > 1 else None}


def table_at(rows):
    """The row where the table to show begins, a little above the first row with a day and an amount."""
    for i, r in enumerate(rows):
        if any(date(c) for c in r) and any(money(c)[0] is not None and re.search(r"\.\d", c) for c in r) and len(r) > 2:
            return max(i - 5, 0)
    raise Problem(NO_TABLE)


def unknown(rows, why):
    e = Unknown(why)
    at = table_at(rows)
    e.table = rows[at:at + 30]
    return e


def chosen(rows, columns):
    """The columns the user pointed out, in the same form."""
    try:
        at = {k: None if v is None or v == "" else int(v) for k, v in columns.items()}
        if not (all(at[k] is not None for k in ("start", "date", "text")) and (at.get("amount") is not None or at["out"] is not None and at["in"] is not None) and all(v is None or 0 <= v < MOST_COLUMNS for v in at.values())):
            raise KeyError
    except (KeyError, TypeError, ValueError, AttributeError):
        raise Problem("Choose the columns for the day, the details and the money.")
    return table_at(rows) + at.pop("start"), at


# ---- rows of payments
def at(row, i):
    return row[i] if i is not None and i < len(row) else ""


def value(row, cols):
    """(paise in or out, whether the direction is certain), or (None, True)."""
    if cols.get("amount") is not None:
        amount, mark = money(at(row, cols["amount"]))
        mark = side(at(row, cols.get("side"))) or mark
        return (None if amount is None else -amount if mark == "dr" else amount), bool(mark)
    into, out = money(at(row, cols["in"]))[0], money(at(row, cols["out"]))[0]
    return (into or 0) - (out or 0) or None, True


def balance(row, cols):
    amount, mark = signed(at(row, cols.get("balance"))), side(at(row, cols.get("balance side")))
    return -abs(amount) if amount and mark == "dr" else amount


def widened(row, cols, wide):
    """A comma inside an unquoted narration has pushed the cells to the right: put them back."""
    more, t = len(row) - wide, cols["text"]
    return row[:t] + [", ".join(row[t:t + more + 1])] + row[t + more + 1:] if more > 0 and t is not None else row


def printed(rows, i):
    """[("opening" or "closing", paise)] printed on a row that is not a payment: beside the words, or under them in a summary."""
    out, cells = [], " | ".join(rows[i]).split(" | ")
    under = " | ".join(rows[i + 1]).split(" | ") if i + 1 < len(rows) else []
    for n, c in enumerate(cells):
        name = "opening" if OPENING.match(c) else "closing" if CLOSING.match(c) else ""
        if name:
            here = re.search(r"([\d,]+\.\d\d ?(?:\(?[cd]r\)?)?)\W*$", c, re.I)
            found = signed(here[1]) if here else next((signed(x) for x in cells[n + 1:] if signed(x) is not None), None)
            found = signed(at(under, n)) if found is None and len(under) >= len(cells) - 1 else found
            out += [(name, found)] if found is not None else []
    return out


def account(row):
    m = re.search(r"(?:a/?c|account)\s*(?:no|number|num)\b[\W_]*([\dx*][\dx* ]*\d)(?![\d/.-]*[/.]\d)", " ".join(row)[:500], re.I)
    return re.search(r"\d{1,4}$", m[1])[0] if m and len(m[1]) > 3 else ""


def collect(rows, start, cols):
    """Every payment, and what stands around them."""
    out, problems, seen, number, ended, bare, repeats = [], [], {"opening": [], "closing": []}, "", False, [], False
    head = rows[start - 1] if start and any(kind(c) for c in rows[start - 1]) else []
    for i, r in enumerate(rows):
        inside, day_ = i >= start, date(at(r, cols["date"])) if i >= start else ""
        if inside and not day_ and certain(r) and (again := columns_of(r, rows[i + 1:i + 201])):  # the heading again, on a new page
            cols, head = {**cols, **again}, r
            continue
        if inside and head and len(r) > len(head):
            whole = widened(r, cols, len(head))
            r = whole if value(whole, cols)[0] and (cols.get("balance") is None or balance(whole, cols) is not None) else r
        text, amount, sure, left = (at(r, cols["text"]), *value(r, cols), balance(r, cols)) if inside else ("", None, True, None)
        row = {"date": day_, "text": text, "ref": at(r, cols.get("ref")), "amount": amount, "balance": left, "sure": sure}
        first = next((c for c in r if c and not date(c) and money(c)[0] is None), "")
        label = OPENING.match(text) or CLOSING.match(text)
        if day_ and amount and not (label and (label.end() == len(text) or left is not None and abs(left) == abs(amount))):
            repeats |= bool(out) and out[-1]["date"] == day_
            out.append(row)
            continue
        if out and text and not ended and not LABEL.match(first) and all(not c or n in (cols["text"], cols.get("ref")) for n, c in enumerate(r)) and not PAPER.search(text) and not END.match(text):
            out[-1]["text"] += " " + text  # a long narration goes on in the next row
            continue
        found = account(r)
        if found and number and found != number and out:
            problems.append(f"This file goes on with another account, ending {found}. Only the account ending {number} was read. Download a file for each account.")
            break
        number, ended = number or found, ended or bool(END.match(first))
        if not inside and {"date", "value"} & {kind(c) for c in r}:
            continue  # the heading, where Closing Balance is a column
        if any(LABEL.match(c) for c in " | ".join(r).split(" | ")):
            if LABEL.match(first) and left is not None and not ended:
                if not re.search("total", first, re.I):
                    seen["closing" if CLOSING.match(first) else "opening"].append(left)
            else:
                for name, paid in printed(rows, i):
                    seen[name].append(paid)
        elif not inside or ended or PAPER.search(" ".join(r)):
            continue
        elif out and text and not at(r, cols["date"]) and amount and left is not None:
            out.append({**row, "date": out[-1]["date"]})  # the day is printed once for all its rows
            bare.append(f"This row has no day, so it was given the day of the row above it: {short(r)}")
        elif amount and (left is not None or text):
            problems.append(f"This row has no day that can be read, so it was left out: {short(r)}")
        elif len(r) == 1 and len(re.findall(r"\d\.\d\d(?!\d)", r[0])) > 1:
            problems.append(f"This line looks like a payment without a day, so it was left out: {short(r)}")
        elif day_ and sum(map(bool, r)) > 2 and not (left is not None and out and out[-1]["balance"] == left):
            problems.append(f"This row has no amount that can be read, so it was left out: {short(r)}")
    return out, problems + bare * repeats, seen, number  # this file prints the day on every row


def short(r):
    t = ", ".join(c for c in r if c)
    return t[:117] + "..." if len(t) > 120 else t


def named(r):
    text = r["text"] if len(r["text"]) < 45 else r["text"][:42] + "..."
    return f"{day(r['date'])}, {text or 'no details'}, Rs {show(abs(r['amount']))} {'in' if r['amount'] > 0 else 'out'}"


# ---- proof by the running balance
def breaks(rows, start):
    """[(row, the balance it should have)] where the running balance does not add up."""
    out, last = [], start
    for r in rows:
        want = None if last is None else last + r["amount"]
        if r["balance"] is not None and want is not None and want != r["balance"]:
            out.append((r, want))
        last = want if r["balance"] is None else r["balance"]
    return out


def follow(rows, start):
    """The order of one day's rows in which each balance leads to the next one, if there is one."""
    after = {}
    for r in reversed(rows):
        after.setdefault(r["balance"] - r["amount"], []).append(r)
    if start is None:
        ends = [r["balance"] for r in rows]
        start = next((b for b in after if len(after[b]) > ends.count(b)), rows[0]["balance"] - rows[0]["amount"]) if len(rows) < 500 else rows[0]["balance"] - rows[0]["amount"]
    out, path = [], [(start, None)]
    while path:
        now = path[-1][0]
        if after.get(now):
            r = after[now].pop()
            path.append((r["balance"], r))
        else:
            out.append(path.pop()[1])
    out = out[-2::-1]
    return out if len(out) == len(rows) and not breaks(out, start) else rows


def ordered(rows, start):
    """Oldest first. Files run either way, and within a day the bank's order isn't always kept."""
    ways = [rows, rows[::-1]]
    best = min(ways[::-1] if rows and rows[0]["date"] > rows[-1]["date"] else ways, key=lambda w: len(breaks(w, start)))
    if not breaks(best, start) or any(r["balance"] is None for r in rows):
        return best
    out, last, days = [], start, {}
    for r in best:
        days.setdefault(r["date"], []).append(r)
    for d in sorted(days):
        out += follow(days[d], last)
        last = out[-1]["balance"]
    return min(best, out, key=lambda w: len(breaks(w, start)))


def lean(text):
    """1 when the text says money came in, -1 when it says money went out."""
    into, out = re.search(r"\bcr\b|^by |deposit|credit|salary|refund|int\.?pd", text, re.I), re.search(r"\bdr\b|^to |\bwdl\b|withdr|charge|chrg|\batm\b|\batw\b|paid to|\bpos\b|debit", text, re.I)
    return bool(into) - bool(out)


def turned(rows, start, by_user, overdrawn):
    """When the balance goes the other way in every row, either the money columns are the wrong way round, or the account is overdrawn and its balance is what is owed.
    Banks don't mix up their own headings, so without a word against it the account is overdrawn. Users do pick the wrong column."""
    def fits(rows):
        rows = ordered(rows, start)
        return not breaks(rows, start) and rows[0]["date"] <= rows[-1]["date"]
    other = [{**r, "amount": -r["amount"]} for r in rows]
    if len(rows) < 2 and start is None or any(r["balance"] is None for r in rows) or fits(rows) or not fits(other):
        return rows, start, ""
    texts = sum(lean(r["text"]) * (1 if r["amount"] > 0 else -1) for r in rows)
    if any(r["balance"] < 0 for r in rows) or texts < 0 or by_user and not texts and not overdrawn:
        return other, start, "The running balance shows that money in and money out are the other way round in this file, so they were turned. Check one row."
    return [{**r, "balance": -r["balance"]} for r in rows], None if start is None else -start, "" if overdrawn else "In this file the balance grows when money goes out, so it was taken as money owed to the bank. Check that this account is an overdraft or cash credit."


def directed(rows, openings):
    """Rows whose amounts say in or out. Where a file marks only one of the two, the rest are the other. Where it marks none, the balance tells."""
    marked = {r["amount"] > 0 for r in rows if r["sure"]}
    if marked:
        return [r if r["sure"] else {**r, "amount": abs(r["amount"]) * (-1 if marked == {True} else 1), "sure": True} for r in rows]
    for way in (rows, rows[::-1]):
        out = []
        for r in way:
            last = out[-1]["balance"] if out else next((s for s in openings if r["balance"] is not None and abs(r["balance"] - s) == abs(r["amount"])), None)
            moved = None if last is None or r["balance"] is None else r["balance"] - last
            sure = moved is not None and abs(moved) == abs(r["amount"])
            if out and not sure:
                break
            out.append({**r, "amount": moved if sure else abs(r["amount"]) * (lean(r["text"]) or -1), "sure": sure or bool(lean(r["text"]))})
        else:
            if len(out) != 1 or out[0]["sure"]:
                return out if way is rows else out[::-1]
    return None


def period(rows):
    """The first and the last day that the lines above the table say it covers, or None."""
    one = rf"(\d{{1,2}}[-/. ](?:\d{{1,2}}|(?:{MONTHS})[a-z]*)[-/., ]+\d{{4}}|\d{{4}}-\d\d-\d\d)(?!\d)"
    m = re.search(rf"\b(?:from|period|between|start date)\b\D{{0,20}}{one}\D{{0,20}}{one}", " ".join(" ".join(r) for r in rows)[:20000], re.I)
    return (date(m[1]), date(m[2])) if m and "" < date(m[1]) <= date(m[2]) else None


def finish(rows, problems, seen, by_user, overdrawn, covers):
    """Puts the rows in order, proves them, and says what is wrong."""
    openings = [s for paid in seen["opening"] for s in (paid, -paid)]
    start = next((s for s in openings for end in (rows[0], rows[-1]) if end["balance"] == s + end["amount"]), openings[0] if openings else None)
    rows, start, note = turned(rows, start, by_user, overdrawn)
    rows = ordered(rows, start)
    wrong, first = breaks(rows, start), rows[0]
    problems = [note] * bool(note) + problems
    problems += [f"{named(r)}: the file doesn't say if this was money in or out. Compare it with the bank." for r in rows if not r["sure"]]
    problems += [f"{named(r)}: the balance should be Rs {show(want)} here, but the statement says Rs {show(r['balance'])}. A row may be missing before it, or its amount may be wrong." for r, want in wrong]
    back = next((b for a, b in zip(rows, rows[1:]) if b["date"] < a["date"]), None)
    if back and not wrong:
        problems.append(f"{named(back)}: its day is before the day of the row above it, though the balance runs on. Check the days. Excel may have mixed up day and month.")
    outside = next((r for r in rows if covers and not covers[0] <= r["date"] <= covers[1]), None)
    if outside:
        problems.append(f"{named(outside)}: its day is not between {day(covers[0])} and {day(covers[1])}, the days this statement is for. Check the days.")
    start = first["balance"] - first["amount"] if start is None and first["balance"] is not None else start
    last = start
    for r in rows:
        last = r["balance"] if r["balance"] is not None else None if last is None else last + r["amount"]
    whole = first["balance"] is not None and rows[-1]["balance"] is not None
    if all(r["balance"] is None for r in rows):
        problems.append("This file has no running balance, so its rows can't be proved. Compare the total with the bank.")
    elif not whole:
        problems.append("Some rows have no balance beside them, so they can't be proved. Compare the last balance with the bank.")
    elif len(rows) == 1 and not openings:
        problems.append("There is only one row, so its balance can't be proved. Compare it with the bank.")
    proved = whole and not wrong and all(r["sure"] for r in rows) and (len(rows) > 1 or bool(openings))
    ends = seen["closing"]
    if ends and last is not None and last not in ends and not (last < 0 and -last in ends):
        problems.append(f"The statement says it closes at Rs {show(ends[-1])}, but its rows end at Rs {show(last)}. A row may be missing.")
    return {"rows": rows, "opening": start, "closing": last if last is not None else ends[-1] if ends else None, "checked": proved, "problems": problems}


def tidy(rows):
    """Clean cells, without empty rows."""
    out = []
    for r in rows:
        r = [" ".join((c[2:-1] if c[:2] == '="' and c[-1:] == '"' else c).replace("\0", "").split()) for c in (c[:LONGEST] for c in r[:MOST_COLUMNS])]
        while r and not r[-1]:
            r.pop()
        if r:
            out.append(r)
    if len(out) > MOST_ROWS + 500:  # headings, notes and totals take rows too
        raise Problem(TOO_BIG)
    return out


def grid(path, password):
    """(rows of cells, whether they were read from a picture)"""
    if os.path.getsize(path) > MOST_BYTES:
        raise Problem(TOO_BIG)
    with open(path, "rb") as f:
        data = f.read()
    try:
        if b"%PDF-" in data[:1024]:
            rows, scanned = from_pdf(path, password)
            return tidy(rows), scanned
        if data[:4] == b"PK\3\4":
            return tidy(from_xlsx(data)), False
        if data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
            return tidy(from_xls(data)), False
        text = decode(data)
        if re.search(r"<(html|table|!doctype html)\b", text[:5000], re.I):
            return tidy(from_html(text)), False
        if sum(not (c.isprintable() or c.isspace()) for c in text[:2000]) > 20:
            raise Problem(OTHER_KIND)
        return from_text(text), False
    except (struct.error, ValueError, LookupError, ArithmeticError, ET.ParseError, zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, NotImplementedError, MemoryError, TypeError, AttributeError):
        raise Problem(DAMAGED)


def read(path, password="", columns=None):
    """The statement as {rows, account, opening, closing, checked, problems}. See the tests for the layouts it knows."""
    rows, scanned = grid(path, password)
    found = chosen(rows, columns) if columns else heading(rows)
    if not found:
        if scanned:
            raise Problem(SCANNED)
        raise unknown(rows, "The headings of this file aren't clear. Show which column is which.")
    start, cols = found
    paid, problems, seen, number = collect(rows, start, cols)
    paid = directed(paid, seen["opening"])
    if paid is None:
        why = "This file doesn't say which rows are money in and which are money out."
        raise Problem(why + " Download the statement as Excel or CSV from net banking.") if columns else unknown(rows, why + " Show which column tells it.")
    if columns and "balance" not in columns:
        cols = {**cols, "balance": lone_balance(rows, start, cols)}
        paid, problems, seen, number = collect(rows, start, cols)
        paid = directed(paid, seen["opening"])
    if not paid:
        raise Problem(f"No payment could be read from this file. {problems[0]} Try the Excel or CSV file from net banking." if problems else "There are no payments in this statement.")
    overdrawn = any(re.search(r"\b(over ?draft|cash credit|cc account|od account)\b", " ".join(r), re.I) for r in rows[:start])
    got = finish(paid, problems, seen, bool(columns), overdrawn, period(rows[:start]))
    if scanned and (not got["checked"] or got["problems"]):
        raise Problem(SCANNED)
    for r in got["rows"]:
        r.pop("sure")
        r["ref"] = reference(r["ref"], r["text"])
    if len(got["problems"]) > 30:
        got["problems"][30:] = [f"There are {len(got['problems']) - 30} more like these."]
    return {**got, "account": number}


def lone_balance(rows, start, cols):
    """The user wasn't asked for the balance: the column in which every row adds up is the one."""
    for i in range(max(len(r) for r in rows)):
        if i not in cols.values():
            paid, _, seen, _ = collect(rows, start, {**cols, "balance": i})
            if len(paid) > 1 and all(r["balance"] is not None for r in paid) and not all(breaks(ordered([{**r, "amount": way * r["amount"]} for r in paid], None), None) for way in (1, -1)):
                return i
    return None


# ---- reading a narration
def reference(cell, text):
    """The bank's reference if there is a real one, or else the UPI, UTR or cheque number in the text."""
    t = cell.replace(" ", "")
    if re.search(r"\d", t) and not re.fullmatch(r"[0.*x-]+|[\d.]+e\+?\d+|transfer.*|0*null", t, re.I):
        if re.fullmatch(r"0{4,}\d+", t) and len(t) > 12:  # filled up with zeros
            t = t.lstrip("0")
            return t.zfill(6 if len(t) < 7 else 12)
        return t if t.isalnum() else cell
    utr = re.search(r"(?<![A-Za-z0-9])(?![A-Z]{4}0[A-Z0-9]{6}(?![A-Za-z0-9]))([A-Z]{1,6}\d{9,20}|[A-Z]{4}[A-Z0-9]?\d{9,18})(?![A-Za-z0-9])", text) if re.search("neft|rtgs|utr|cms", text, re.I) else None
    if utr:
        return utr[1]
    for t in (text, re.sub(r"(?<=\d) (?=\d)", "", text)):  # a number broken where the line was full
        if m := re.search(r"(?<![\dA-Za-z])(\d{12})(?!\d)", t):
            return m[1]
    m = re.search(r"\b(?:chq|cheque|ch|clg|clearing|cts|inst)\b\D{0,40}?(\d{6})(?!\d)", text, re.I)
    return m[1] if m else ""


JUNK = re.compile(r"""(upi\w{0,3}|imps\w{0,2}|neft\w{0,3}|rtgs\w{0,3}|mmt|inb|ift|inft|mt?fr|imps?p2\w*|p2[amp]\w*|tfr|trf|trtr|tpt|transfer|to|by|from|for|of|via|dr|cr|debit|credit|in|out|inward|outward|ach\w{0,2}|nach\w{0,2}|ecs|
    tp|chq|cheque|chque|clg|clearing|cts|micr|inst|instrument|paid|dep|deposit|brn|brnch|pos|pcd|pca|ecom|bil|onl|bill|billpay|bpay|bbps|rev|reversal|refund|ret|return|utr|ref|rrn|no|num|sent|recd|received|using|payment|pay|txn|transaction|tparty|third|party|
    net|netbanking|netbank|mobile|mob|mobft|mbk|ebank|wib|ib|si|bulk|posting|salary|sal|rent|note|collect|purchase|order|self|cash|atm|wdl|sms|chrgs?|charges?|null|na|vin|vsi|nfs|a/?c|acct|account|loan|recovery|emi|interest|int|gst|othr?s?|others?|and|the|
    jan|feb|mar|apr|may|june?|july?|aug|sept?|oct|nov|dec)""".replace("\n", "").replace(" ", ""), re.I)
BANKS = {"jaka", "yesb", "sbin", "hdfc", "icic", "utib", "punb", "barb", "cnrb", "ubin", "kkbk", "idfb", "fdrl", "axis", "axl", "aubl", "ibkl", "idib", "indb", "ioba", "mahb", "psib", "ucba", "bkid", "cbin", "rbis", "rato", "sibl", "kvbl", "karb", "jiop", "airp", "pytm", "nspb", "dbss", "scbl", "citi", "hsbc",
         "mumbai", "delhi", "hyderabad", "bangalore", "bengaluru", "chennai", "kolkata", "pune", "srinagar", "jammu", "upi", "hdfcbank", "bank"}
MODE = re.compile(r"\b(upi\w{0,3}|imps\w{0,2}|neft\w*|rtgs\w{0,3}|mmt|inb|ift|inft|mt?fr|tfr|trf|tpt|transfer|mobft|mbk|ach\w{0,2}|nach\w{0,2}|clg|clearing|ch(e?)q(ue)?|cts|micr|pos|pcd|bil|ebank)(?![a-z])|\b(neft|imps)_", re.I)


def as_name(part):
    """The part of a narration without bank words, codes and numbers, if a name is left."""
    words = part.replace("_", " ").split()
    while words and (JUNK.fullmatch(words[0].strip(".,:()")) or re.search(r"\d{3}|^\W*$|xx", words[0], re.I)):
        words.pop(0)
    while words and (re.search(r"\d{3}|^\W*\d*\W*$|xx", words[-1], re.I) or words[-1].lower() in ("pos", "debit", "ref", "no", "txn") and len(words) > 1):
        words.pop()
    name = " ".join(words).strip(" .,:;-*()")
    bank = name.lower() in BANKS or re.search(r"\bbank$", name, re.I) and len(words) < 3 or re.fullmatch(r"[A-Z]{4}0\w{4,6}", name)
    return "" if bank or len(re.findall(r"[^\W\d_]", name)) < 3 or JUNK.fullmatch(name) else name[:60].title() if name.isupper() else name[:60]


def handle(text):
    """The front part of a UPI address when it has letters of a name in it."""
    m = re.search(r"([\w.\-]+)@", text)
    front = m[1].split("-")[-1] if m else ""
    return front if len(re.findall("[A-Za-z]", front)) > 2 and not re.match(r"(paytm\W?qr|paytm[.-]|q\d|bharatpe|gpay|vyapar|getepay|eazypay)", front, re.I) else ""


def party(text):
    """The likely name of the other side in a narration, or "". Banks cut names short, so it is a hint."""
    t = " ".join(text.split())
    if not MODE.search(t) or sort_of(t, -1):
        return ""
    if m := re.match(r"UPI/[\d ]{12,14}/([^/]*)/([^/]*@[^/]*)", t, re.I):  # ICICI's older form has the note before the address
        note = as_name(m[1])
        return note if note and note.lower().split()[0] in m[2].lower() else handle(m[2])
    if m := re.match(r"MMT/IMPS/\d+/[^/]*/([^/]+)", t, re.I) or re.search(r"-TPT-.*-([^-]+)$", t):  # here too
        return as_name(m[1])
    if re.match(r"(\W*(chq|cheque) dep|by inst)\b", t, re.I):
        return ""
    if m := re.match(r"BIL/INFT/(.+)", t, re.I):
        return next((n for n in map(as_name, reversed(m[1].split("/"))) if n), "")
    parts = re.split(r"[/*|:]+|(?<!\s)-|-(?!\s)|--+| - ", t)
    for part, after in zip(parts, parts[1:] + [""]):
        if "@" in part:
            front, name = handle(part), as_name(after)  # Federal Bank writes the address first and the name after it
            return name if name and name[:3].lower() == front[:3].lower() else front
        if name := as_name(part):
            return name
    return handle(t)


def sort_of(text, amount):
    """What a row is when it is no deal with a person: "charges", "interest" or "cash". "" otherwise."""
    t = " ".join(text.split())
    if re.match(r"\W*(?:(to|by) )?(?:transfer\W+)?(upi\w{0,2}|imps\w{0,2}|neft\w{0,3}|rtgs\w{0,3}|mmt|inb|mt?fr|pos|bil|ach|nach|tpt|chq|clg)\s?[-/*:](?!\W*(chrg|charge|chg))", t, re.I):
        return ""
    back = re.search(r"\b(rev|reversal|refund|return)", t, re.I)
    if (amount < 0 or back) and re.search(r"\b(chrgs?|charges?|chgs?|sms|min(imum)? (avg )?bal\w*|amc|fees?|penalty|commission|folio|[csi]gst|gst on|gst ?@|excess txn)(?![a-z])", t, re.I) and not re.search(r"challan|gst payment|\bcin\b", t, re.I):
        return "charges"
    if re.search(r"\binterest\b|\bintt?\b ?\.? ?:?(pd|paid|cr|coll|\d|:)|\bintt\b", t, re.I):
        return "interest"
    if re.search(r"\b(atm|atw|nwd|eaw|cwdrd?|cdm|csh|cash|to self|self)\b", t, re.I) and not re.search(r"cash ?(back|credit|memo)", t, re.I):
        return "cash"
    return ""
