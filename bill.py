"""Reads a purchase bill: takes the words scan.py found, with their places, and returns the seller, number, date, items, tax and total.

Nothing is made up. A value that can't be read, or that disagrees with the others, stays empty and a sentence in "problems" says so.
Text on a bill is only data: a number counts because of its heading, its place and the arithmetic, never because a sentence on the bill says so."""
import collections
import datetime as dt
import difflib
import itertools
import math
import re
import statistics
from decimal import Decimal

import gst

MOST = 4000  # words on a page; a full page of small print has about 1500
W = collections.namedtuple("W", "x x2 y h text at")  # places are in letter heights on the straightened page; at = (page, x, y, w, h) in the picture
RATES = {Decimal(r) for r in "0 0.1 0.25 1 1.5 3 5 6 7.5 12 18 28 40".split()}
PAISA, RUPEE = Decimal("0.02"), Decimal(1)


# ---- words to lines
def tilt(boxes, wide, high, size):
    """The slope of the lines, as (at the middle, extra from top to bottom): the pair that piles the words into the sharpest rows."""
    def sharp(a, b):
        rows = collections.Counter()
        for x, y, w, _ in boxes:
            at = (y - (a + b * (y / high - .5)) * (x - wide / 2)) / size * 2
            low = math.floor(at)
            rows[low] += w * (low + 1 - at)
            rows[low + 1] += w * (at - low)
        return sum(v * v for v in rows.values())
    best = max((sharp(i / 200, 0), i / 200, 0) for i in range(-30, 31))
    for step in (.02, .01, .005, .0025):
        best = max([best] + [(sharp(best[1] + i * step / 4, best[2] + j * step), best[1] + i * step / 4, best[2] + j * step) for i in range(-2, 3) for j in range(-2, 3)])
    return best[1:]


def lay(page, n):
    """The page's words as level lines, top to bottom. Page 2 lies below page 1."""
    wide, high = max(page["width"], 1), max(page["height"], 1)
    words = [(str(t).strip()[:60], x, y, w, h) for t, x, y, w, h in page["words"][:MOST] if str(t).strip()]
    real = [w for w in words if re.search(r"\w\w", w[0])] or words
    if not real:
        return []
    boxes = [(x + w / 2, y + h / 2, w, h) for _, x, y, w, h in real[::len(real) // 800 + 1]]
    size = max(statistics.median(b[3] for b in boxes), 1)
    a, b = tilt(boxes, wide, high, size) if len(boxes) > 5 else (0, 0)
    across = max(size, 1.5 * statistics.median(w[3] / len(w[0]) for w in real))  # typewriter letters stand further apart
    flat = []
    for t, x, y, w, h in words:
        cx, cy = x + w / 2, y + h / 2
        level, left = cy - (a + b * (cy / high - .5)) * (cx - wide / 2), x + a * (cy - high / 2)
        flat.append(W(left / across, (left + w) / across, level / size + n * 10000, h / size, t, (n, x, y, w, h)))
    lines = []
    for w in sorted(flat):  # left to right, each word joins the line whose end is at its height, so a bent page is followed
        line = min(lines, key=lambda line: abs(line[0] - w.y), default=None)
        if line and abs(line[0] - w.y) < .5 * min(max(w.h, .8), 1.6):
            line[1].append(w)
            line[0] = (line[0] + w.y) / 2 if re.search(r"\w\w", w.text) else line[0]
        else:
            lines.append([w.y, [w]])
    out = []
    for _, line in sorted(lines, key=lambda p: statistics.median(w.y for w in p[1])):
        flecks = [w for w in line if w.h < .35 and re.search(r"\w", w.text)]  # a dashed rule is often read as tiny letters
        if len(flecks) < .3 * len(line):
            out.append(whole([w for w in line if w not in flecks]))
    return out


def join(p, w, mark=""):
    return W(p.x, w.x2, p.y, p.h, p.text + mark + w.text, (*p.at[:3], w.at[1] + w.at[3] - p.at[1], p.at[4]))


def whole(line):
    """The line with the pieces of a word put back together: a reader often cuts '1,685.00' into '1' and ',685.00' that touch."""
    out = []
    for w in line:
        p = out[-1] if out else None
        if p and -.5 < (w.x - p.x2) / max(min(w.h, p.h), .5) < .15 and "|" not in (p.text, w.text) and not (exact(p.text) and num(w.text)):
            out[-1] = join(p, w)
        else:
            out.append(w)
    return out


def txt(words):
    return " ".join(w.text for w in words)


def words(pages):
    """The bill as plain text, for showing."""
    return "\n".join(txt(line) for n, page in enumerate(pages) for line in lay(page, n))


# ---- numbers
def num(text):
    """'₹ 1,685.00' -> '1685.00', '(-)0.30' -> '-0.30'. "" when the text isn't one number."""
    t = re.sub(r"\s+", "", text)
    if sum(ch.isdigit() for ch in t) >= sum(ch in "OolIB" for ch in t) and re.fullmatch(r"[\W\dOolIB]+", t):
        t = t.translate(str.maketrans("OolIB", "00118"))
    m = re.fullmatch(r"(?:rs\.?|inr|[^\w.-])*(-?)(?:rs\.?|inr|[^\w.-])*(\d[\d.,-]*|\.\d+)\W*", t, re.I)
    if not m or not m[2].isascii():
        return ""
    body = m[2].rstrip(".,-")
    parts = re.split(r"[.,-]", body)
    mark = body[-len(parts[-1]) - 1] if len(parts) > 1 else ""
    if len(body) > 16 or any(not 2 <= len(p) <= 3 for p in parts[1:-1]) or mark == "-" and "," not in body or mark == "," and len(parts[-1]) not in (2, 3) or len(parts[-1]) > 4 and mark:
        return ""
    whole = mark == "" or mark == "," and len(parts[-1]) == 3
    return m[1] + ("".join(parts) if whole else ("".join(parts[:-1]) or "0") + "." + parts[-1])


def exact(text):
    """Printed with paise."""
    return bool(num(text)) and re.search(r"[.,-]\d\d\D*$", text) is not None


def cells(line, heads=()):
    """The line cut where there is a wide space, and between two numbers that stand close. In a table row also after the serial number and the HSN code."""
    out = []
    for w in line:
        if not re.search(r"[\w₹%#&@+()-]", w.text):
            continue
        p = out[-1][-1] if out else None
        if p and w.x - p.x2 < (1.6 if "," in p.text else 1.25) and re.fullmatch(r"\D*\d{1,3}(,\d{2,3})*", p.text) and re.fullmatch(r"\d\d\W*", w.text):
            out[-1][-1] = join(p, w, ".")  # the point between them wasn't read
        elif p and w.x - p.x2 < 2 and re.fullmatch(r"\W*\d{1,2}(,\d\d)*,", p.text) and re.fullmatch(r"\d\d(\d|,\d{3})(\.\d\d)?\W*", w.text):
            out[-1][-1] = join(p, w)
        elif heads and p and len(out[-1]) == 1 and w.x - p.x2 > .3 and (re.fullmatch(r"\d{4}|\d{6}|\d{8}", p.text) and num(w.text) or len(out) == 1 and re.fullmatch(r"\d{1,3}\W?", p.text) and any(h[0] == "sn" and p.x < h[2] + 1 and p.x2 > h[1] - 1 for h in heads)):
            out.append([w])
        elif p and w.x - p.x2 < 1.25 * max(1, min(p.h, w.h)) and not (num(p.text) and num(w.text) and (exact(p.text) or exact(w.text)) or exact(w.text) and gst.unit(p.text)):
            out[-1].append(w)
        else:
            out.append([w])
    return out


def near(read, right):
    """Whether one digit misread, dropped or added, or a lost point, turns the right number into the one that was read."""
    a = re.sub(r"\D", "", read)
    for b in {re.sub(r"\D", "", f"{right:.2f}"), re.sub(r"\D", "", f"{right.normalize():f}")}:
        short, long = sorted((a, b), key=len)
        if a == b or len(a) == len(b) and sum(p != q for p, q in zip(a, b)) == 1 or len(long) - len(short) == 1 and any(long[:i] + long[i + 1:] == short for i in range(len(long))):
            return True
    return False


ONES = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split())}
ONES.update({w: 10 * i for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}, fourty=40, ninty=90)
SIZES = {"hundred": 100, "thousand": 1000, "lakh": 100000, "lac": 100000, "crore": 10000000}
SAID = "|".join(sorted([*ONES, *SIZES, "and", "paise", "paisa"], key=len, reverse=True))
ONLY = r"\b[o0]nly\W*$"


def said(text):
    """'Rupees One Lakh Five Hundred Only' -> 100500. None unless every word is a number word."""
    t = re.sub(r"[^a-z]", "", re.sub(r"\b(lakh|lac|crore)s\b", r"\1", text.lower().replace("0", "o")))
    m = re.search(r"(?:rupees?|inr)((?:%s)+)(?:rupees)?(?:only)?$" % SAID, t) or re.search(r"^((?:%s)+)(?:rupees)?only$" % SAID, t)
    if not m:
        return None
    parts, paise = re.findall(SAID, m[1]), 0

    def count(ws):
        total = part = 0
        for w in ws:
            if w in ONES:
                part += ONES[w]
            elif w == "hundred":
                part = (part or 1) * 100
            elif w in SIZES:
                total, part = total + (part or 1) * SIZES[w], 0
        return total + part
    if parts[-1] in ("paise", "paisa"):
        if "and" not in parts:
            return None
        cut = len(parts) - 1 - parts[::-1].index("and")
        parts, paise = parts[:cut], count(parts[cut:])
    return Decimal(count(parts)) + Decimal(paise) / 100 if paise < 100 else None


# ---- GSTIN
DIGIT, LETTER = dict(zip("OQDILSBZ", "00011582")), dict(zip("01582", "OISBZ"))


def mend(text):
    """The valid GSTIN these 15 characters stand for, or "". Look-alikes are swapped only where the pattern asks for the other kind, and only if one answer passes the check digit."""
    if len(text) != 15 or not gst.gstin_error(text):
        return text if len(text) == 15 else ""
    choice = [[DIGIT.get(ch, ch)] if i in (0, 1, 7, 8, 9, 10) else ["Z"] if i == 13 and ch in "Z27" else {ch, DIGIT.get(ch, ch), LETTER.get(ch, ch)} if i in (12, 14) else [LETTER.get(ch, ch)] for i, ch in enumerate(text)]
    good = {g for g in map("".join, itertools.product(*choice)) if not gst.gstin_error(g)}
    return good.pop() if len(good) == 1 else ""


def as_digits(text):
    """The text with letters that look like digits as those digits, so that two readings of one number compare equal."""
    return "".join(DIGIT.get(ch, ch) for ch in re.sub(r"\W", "", text.upper()))


def gstins(lines, own):
    """[(GSTIN or "" when unclear, as read, its words, line)]. One that is unclear but looks like the user's own counts as their own."""
    out = []
    for n, line in enumerate(lines):
        skip = 0
        for i in range(len(line)):
            if i < skip:
                continue
            for j in range(i + 1, min(i + 4, len(line)) + 1):
                read = re.sub(r"^(GSTIN|GSTN|GST|UIN|NO)+", "", re.sub(r"[^A-Z0-9]", "", "".join(w.text for w in line[i:j]).upper().replace("@", "0")))
                if any(b.x - a.x2 > 1.5 for a, b in zip(line[i:j], line[i + 1:j])) or len(read) > 17:
                    break
                lettered = sum(ch.isalpha() for ch in read[2:7]) > 2  # numbers in a row, or a 15-digit reference number, aren't a GSTIN
                known = lettered and mend(read)
                alike = own and 13 <= len(read) and difflib.SequenceMatcher(None, as_digits(own), as_digits(read)).ratio() > .85
                if known or alike or lettered and len(read) == 15 and re.match(r"[\dOILSBZ]{2}\w{5}[\dOILSBZ]{3}", read):
                    out.append((known or (own if alike else ""), read, line[i:j], n))
                    skip = j
                    break
    return out


# ---- who is who
BUYER = re.compile(r"\W*(bill(ed)? ?to|ship(ped)? ?to|buyer|consignee|party|customer|cust\b|recipient|receiver|m/?s\b|mi?ss?[.,]|sold to|deliver(ed|y)? (to|at)|to\b|transporter|broker\b|details of (receiver|consignee|buyer|recipient)|name of (buyer|customer))", re.I)
SELLER = re.compile(r"\W*(supplier|seller|sold by|vendor|details of (the )?(supplier|seller)|from\b)", re.I)
NOT_NAME = re.compile(r"invoice|original|duplicate|triplicate|recipient|\bcopy\b|memo\b|\bbill\b|challan|estimate|quotation|gst|state\b|place ?of|\binv\b|reverse|\b(phone|ph|tel|mob(ile)?|cell)\b(?=\W*(no\b|\d|$)|\W*[:+])|contact|address|e-?mail|@|www\.|\.com|deal(er|s) in|^(wholesale|manufactur|stockist|authori)|commission agent|"
                      r"\bdate|\bno\b\.|details|\bIRN\b|\back\b|\bpan\b|^\W*(credit|cash)\W*$|d\.l|fssai|\bdue\b|₹|^rupees\b|subject to|prop\b", re.I)
FIRM = re.compile(r"\b(shop(?!\W*(?:no|\d))|traders?|trading|enterprises?|agenc(y|ies)|stores?|co|company|ltd|limited|llp|pvt|sons|bros|brothers|house|mart|bazaar|bazar|industries|distributors?|suppl(y|ies|iers)|corporation|solutions|works|centre|center|emporium|electricals?|hardware|"
                  r"pharma|medical|associates|marketing|point|systems|products|mills?|foods?|international|textiles|sanitary|furniture|accessories)\b", re.I)
PLACE = re.compile(r"\b(road|street|lane|marg|nagar|market|mandi|bazaar|bazar|chowk|floor|shop|plot|phase|sector|colony|industrial|area|near|opp|opposite|building|complex|khasra|bypass|pass|estate|district|dist|tehsil|village|p\.?o|main|india|house no|yard|town|city|gali|block)\b|\b\d{6}\b", re.I)
PHONE = re.compile(r"(?:\+?91[\s-]?)?(?<!\d)(?:\d[\s-]?){9,11}\d(?!\d)")


def side(lines, n, cell):
    """'buyer' or 'seller', from the nearest label above the cell, in its own column."""
    x = max((c[0].x for c in cells(lines[n]) if c[0].x < cell[0].x - 1 and re.match(r"\W*(gst|uin|state|name|address|ph|mob|contact|tel)", txt(c), re.I)), default=cell[0].x)
    x = x if cell[0].x - x < 14 else cell[0].x
    for line in lines[n::-1]:
        if line[0].y < cell[0].y - 14:
            break
        for c in cells(line):
            if c[0].y < cell[0].y + .6 and -6 < x - c[0].x < (12 if c[0].at != cell[0].at and abs(c[0].y - cell[0].y) < .6 else 6):
                t = txt(c)
                if SELLER.match(t) or BUYER.match(t):
                    return "seller" if SELLER.match(t) else "buyer"
    return ""


def alike(a, b):
    return difflib.SequenceMatcher(None, *(re.sub(r"\W", "", t.lower()) for t in (a, b))).ratio()


def firm(text):
    """The text as a firm's name, or "" when it can't be one: a label, a place, a slogan or garbled letters."""
    t = clean(text[m.end():] if (m := SELLER.match(text)) else text)
    letters = len(re.findall(r"[A-Za-z]", t))
    bad = letters < 4 or letters < .6 * len(t.replace(" ", "")) or not re.match(r"[A-Z0-9]", t) or ":" in t or sum(ch.isdigit() for ch in t) > 3 or NOT_NAME.search(t) or BUYER.match(t) or HEAD.fullmatch(t) or kind(t)
    return "" if bad or not FIRM.sub("", t).strip(" .&") or re.sub(r"\W*\(\d\d\)", "", t) in gst.STATES.values() else t


def seller(lines, top, own_at):
    """(name, its words, line) for the seller's name: big letters near the top or in the seller's box, best when signed 'For ...' below."""
    signed = [(name, c, n) for n, line in enumerate(lines[top:], top) for c in cells(line) if len(c) < 9 and re.match(r"\W*for\W+(?!the\b)", txt(c), re.I) and (name := firm(re.sub(r"^\W*for\W+", "", txt(c), flags=re.I)))]
    boxed = any(SELLER.match(txt(c)) for line in lines[:top] for c in cells(line))
    best = (0, "", [], 0)
    for n, line in enumerate(lines[:top]):
        if re.search(r"\d,\d{3}(\.\d\d|/-)?\W*$", txt(line)):  # a line that ends in money is an item, though no heading was read
            continue
        for c in cells(line):
            t = firm(txt(c))
            where = side(lines, n, c) if t else ""
            if not t or where == "buyer" or boxed and where != "seller" or own_at == n:
                continue
            size = statistics.median([w.h for w in c if len(w.text) > 1] or [1])
            under = n and lines[n][0].y - lines[n - 1][0].y < 3 and PLACE.search(txt(lines[n - 1])) and not FIRM.search(txt(lines[n - 1]))  # a name isn't printed below its address
            score = size + 2 * bool(FIRM.search(t)) - bool(PLACE.search(t)) - 2 * bool(under) - t.count(",") + 3 * any(alike(t, s[0]) > .75 for s in signed) - n / 50
            best = max(best, (score, t, c, n), key=lambda b: b[0])
    full = next((name for name, _, _ in signed if name.lower().startswith(best[1].lower() + " ")), best[1])  # 'Pvt Ltd' that stood apart at the top
    return signed[-1] if best[0] < 2 and signed else (full, *best[2:]) if best[0] > .5 else ("", [], 0)


def address(lines, top, name, at):
    """The lines under the seller's name that belong to it."""
    out, last = [], lines[at][0].y
    def middle(ws): return (ws[0].x + ws[-1].x2) / 2
    for line in lines[at + 1:top]:
        if line[0].y - last > 7 - 3.5 * bool(out):
            break
        for c in cells(line):
            t = clean(PHONE.sub("", re.sub(r"\s*\|.*", "", txt(c))))
            if not (abs(c[0].x - name[0].x) < 2.5 or abs(middle(c) - middle(name)) < 4 or abs(middle(line) - middle(name)) < 4) or not re.search(r"[A-Za-z]{3}", t) or t.lower() in ", ".join(out).lower():
                continue
            if BUYER.match(t) or re.search(r"invoice|bill no", t, re.I) and out:
                return ", ".join(out)
            if (PLACE.search(t) or gst.place_state(t) or (out or " " in t) and not NOT_NAME.search(t)) and not re.search(r"tin\b|phone|\bph\b|\btel\b|\bmob|contact|mail|@|d\.l|state ?(name|:)|invoice|deal(er|s)|wholesale|agents", t, re.I) and not ("&" in t and not gst.place_state(t)):
                out.append(t)
                last = line[0].y
    return ", ".join(out)


def phone(lines, top, at):
    """The seller's phone: labelled, or a bare number in the seller's own block."""
    bare = ("", [])
    for n, line in enumerate(lines[:top]):
        for c in cells(line):
            m = PHONE.search(txt(c))
            if not m or side(lines, n, c) == "buyer" or re.search(r"gstin|a/?c|account|ack|irn|aadhaar", txt(c), re.I):
                continue
            around = txt([w for w in line if w.x2 > c[0].x - 8 and w.x <= c[-1].x])
            if re.search(r"\b(ph|phone|tel|telephone|mob|mobile|cell|contact|call|whatsapp)\b", around, re.I):
                return m[0].strip(), c
            if not bare[0] and at < n < at + 12 and re.fullmatch(r"\W*[\d\s+-]+\W*[A-Za-z ]*", txt(c)):
                bare = (m[0].strip(), c)
    return bare


# ---- number and date of the bill
MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
NOT_OURS = re.compile(r"order|challan|deliver|dispatch|despatch|e-?way|\bway\b|irn|\back|ref|\bp\.?o\b|\b[glr]r\b|vehicle|a/?c\b|account|phone|\bph\b|mob|party|d\.?l\.?|fssai|\bpan\b|transport|due|print|exp|suppl(?!iers\b)|valid|generat|licen", re.I)
NUMBER = re.compile(r"(?:invoice|bill|\binv|document|\bdoc|memo|voucher)\W{0,3}(?:no\b|number|num\b|#|n\b)\W*(?:(?:&|and)?\W*dated?\b)?|^\W*bill\W*:", re.I)
DATED = re.compile(r"\bd\W?ate ?d?(?=\b|\d)|\bdt(?=\b|\d)", re.I)


def date(text):
    """The first date in the text, as 2026-12-05. Day comes before month, as in India."""
    for m in re.finditer(r"(?<![\d/-])(?:(\d{1,2})(?:st|nd|rd|th)?(?:[\s./,-]{1,3}(\d{1,2})[\s./,-]{1,3}|[\s./,-]{0,3}([A-Za-z]{3,9})[\s./,-]{0,3})(20\d\d|\d\d)|(20\d\d)-(\d\d)-(\d\d)|([A-Za-z]{3,9})\.? (\d{1,2}),? (20\d\d))(?![\d/])", text):
        d, mon, y = (m[1], m[2] or m[3], m[4]) if m[1] else (m[7], m[6], m[5]) if m[5] else (m[9], m[8], m[10])
        try:
            found = dt.date(int(y) + 2000 * (len(y) == 2), int(mon) if mon.isdigit() else MONTHS.index(mon[:3].lower()) + 1, int(d))
        except ValueError:
            continue
        if 2017 <= found.year <= dt.date.today().year + 1:  # GST began in 2017
            return found.isoformat()
    return ""


def bill_no(text):
    """The first thing in the text that can be a bill number: up to 16 letters and digits with / or -, by the GST rules."""
    t = re.sub(r"(?<=[/-]) (?=\w)| (?=[/-]\w)", "", text)
    m = re.match(r"[\W_]*([A-Za-z0-9][\w/.\\-]*)", t)
    v = m[1].rstrip("./-\\_") if m else ""
    return v if re.search(r"\d", v) and len(v) <= 20 and not date(v) and not (len(v) == 15 and mend(v.upper())) else ""


def labelled(lines, label, parse, loose=False):
    """[(value, words)] for a label's value: after it, beside it, or below it. Labels deep inside a sentence come last."""
    out, late = [], []
    for n, line in enumerate(lines):
        row = cells(line)
        for i, c in enumerate(row):
            t = txt(c)
            m = label.search(t)
            gap = c[0].x - row[i - 1][-1].x2 if i else 99
            before = txt(row[i - 1]) if gap < (3 if re.search(r"\d", txt(row[i - 1])) else 22) else ""  # 'Order No. 4410 dt. 27 Sep' is one thing
            if not m or NOT_OURS.search(t[:m.end()]) or loose and NOT_OURS.search(before):
                continue
            tries = [(t[m.end():], c)]
            if i + 1 < len(row) and row[i + 1][0].x - c[-1].x2 < 22:
                tries.append((txt(row[i + 1]), row[i + 1]))
            tries += [(txt(b), b) for under in lines[n + 1:n + 4] if 0 < under[0].y - line[0].y < 3.2 for b in cells(under) if abs(b[0].x - c[0].x) < 2 or b[0].x < c[-1].x2 and b[-1].x2 > c[0].x]
            for text, place in tries:
                if parse(text) and not (place is not c and NUMBER.search(text)):
                    (late if len(t[:m.start()].split()) > 3 else out).append((parse(text), place))
                    break
    return out + late


# ---- headings
HEAD = re.compile("|".join(f"(?P<{k}>{v})" for k, v in {
    "sn": r"\bs[lri]?\.? ?no?\b\.?|\bs\.n\.|\bs[lr]\b|\bslno\b|#",
    "other": r"\bm\.?r\.?p\b|\bbatch|\bexp\b|expiry|\bmf[gd]\b|\bpack\b|packing|pkgs?\b|packages|\bbags?\b|\bbox(?:es)?\b|cartons?|\bcases?\b|\bfree\b|\bgrade\b|\bsize\b|\bbrand\b|colou?r|other ?charges|\bcess\b|\bround(?:ed)? ?off(?: am(?:oun)?t)?",
    "disc": r"\b[dbo][i1l]s[ck]?(?:ount)?\b\W*(?:%|am(?:oun)?t)?",
    "rate": r"\b(?:gst|tax) ?(?:%|rate)|\brate of (?:gst|tax)|\brate ?\(gst|\bgst[5s]\b|^class\b",
    "taxable": r"\btax\W?a?ble|\bassessable",
    "cgst": r"c[ga][s5]t|\bcentral tax", "sgst": r"s[ge][s5]t|[su]tgst|\bstate tax", "igst": r"\b[i1l]gst|\bintegrated tax",
    "gst": r"\bgst\b|\btax\b",
    "hsn": r"\bhsn\b|\bsac\b",
    "total": r"\btot(?:al)?\b",
    "price": r"(?:\bunit |\bnet |\bbasic |\blist )?\b(?:price|rate)(?:\W*/\W*unit| per unit)?",
    "qty": r"\b[qoag0]ty\b|\bquantity\b|\bqnty\b|\bpcs\b|\bpieces\b|\bnet w(?:eigh)?t|\bweight|\bwt\b",
    "unit": r"\bunits?\b|\buom\b|\bper\b",
    "name": r"\bdescription|\bparticulars?|\bproducts?\b|\bitems?\b|\bgoods\b|\bservices?\b|\bcommodity|\bmaterials?\b",
    "amount": r"\bamou?n?t?\b|\bvalue\b"}.items()), re.I)
FILL = re.compile(r"[^a-z]*(?:\b(?:code|value|rs|inr|incl|excl|of|gst|amt|amount|rate|price|no|sac|hsn|cess|state|charges|tax|unit|non|advol|and|name|per|in|total|goods|services|details|s[lr]|disc|net|taxable|[cs]gst|weight)\b[^a-z]*)+", re.I)


def headings(line):
    """[[kind, left, right, text]] for the heading words on a line."""
    out = []
    for c in cells(line):
        t, spans = "", []
        for w in c:
            spans.append((len(t), w))
            t += w.text + " "
        found = [m for m in HEAD.finditer(t)]
        for m, after in zip(found, found[1:] + [None]):
            ws = [w for (at, w), end in zip(spans, [s[0] for s in spans[1:]] + [len(t)]) if end > m.start() and at < (after.start() if after else len(t))]
            if out and ws[0].x < out[-1][2] and (len(ws) == 1 or out[-1][0] in (m.lastgroup, "name")):  # two kinds in one word, or 'Item Description'
                out[-1][2] = max(out[-1][2], ws[-1].x2)
            elif out and (out[-1][0] == m.lastgroup or m.lastgroup == "amount" and out[-1][0] in ("taxable", "cgst", "sgst", "igst", "total")) and ws[0].x - out[-1][2] < 1:
                out[-1][2:] = [ws[-1].x2, out[-1][3] + " " + txt(ws)]
            else:
                out.append([m.lastgroup, ws[0].x, ws[-1].x2, txt(ws)])
    return out


def is_items(kinds):
    """Whether a heading with these kinds stands over goods, not over a tax table."""
    return "name" in kinds or {"qty", "price"} <= set(kinds)


def heading(lines, n):
    """(columns, first line below) when line n is the heading of a table, else None. Headings on two or more lines are put together."""
    line, row = lines[n], cells(lines[n])
    def plain(line): return re.sub(r"\d+(\.\d+)? ?%", "%", txt(line))  # 'CGST 2.5%' is a heading too
    def close(a, b): return 0 < b[0].y - a[0].y < 1.7
    if len(row) > 5 and exact(txt(row[-1])):  # a tax table with the bill's totals beside it: the last label and amount belong to those
        line = [w for w in line if w.x < row[-2][0].x]
    heads = headings(line)
    kinds = {h[0] for h in heads}
    count = sum(1 for w in line if re.search(r"\w", w.text))
    if len(kinds) < 2 or len(line) > 40 or any(exact(w.text) for w in line) or not kinds & {"amount", "taxable", "total", "price", "cgst", "igst"} or sum(len(h[3].split()) for h in heads) < .5 * count:
        return None
    if not is_items(kinds) and n + 1 < len(lines) and close(line, lines[n + 1]) and is_items(low := {h[0] for h in headings(lines[n + 1])}) and len(low) > 2:
        return None  # the words that start a line higher; the next line picks them up
    if not is_items(kinds) and not (kinds & {"taxable", "cgst", "sgst", "igst"} and len(kinds) > 2):
        return None

    def add(line, columns, above=False):
        for c in cells(line):
            t = txt(c)
            for h in headings(c) or [["", c[0].x, c[-1].x2, t]]:
                on = max(columns, key=lambda k: (min(k[2], h[2]) - max(k[1], h[1]) > 0, -abs(k[1] + k[2] - h[1] - h[2])))
                if min(on[2], h[2]) - max(on[1], h[1]) > 0 or on[0] in ("cgst", "sgst", "igst", "gst", "total") and h[0] in ("price", "rate", "amount", ""):
                    on[1:] = [min(on[1], h[1]), max(on[2], h[2]), f"{h[3]} {on[3]}" if above else f"{on[3]} {h[3]}"]
                elif h[0]:
                    columns.append(h)
    end = n + 1
    while end < min(n + 8, len(lines)) and lines[end][0].y - lines[end - 1][0].y < 4 and not re.search(r"\d", plain(lines[end])) and (not re.search(r"[A-Za-z]{3}", txt(lines[end])) or FILL.fullmatch(plain(lines[end]))):
        if re.search(r"\w{2}|%", txt(lines[end])):
            add(lines[end], heads)
        end += 1
    if n and close(lines[n - 1], line) and not re.search(r"\d", plain(lines[n - 1])) and FILL.fullmatch(plain(lines[n - 1])):
        add(lines[n - 1], heads, above=True)
    for h in heads:
        m = HEAD.search(h[3])
        if m and h[0] in ("", "unit", "total", "amount", "gst", "price"):  # 'Unit' over 'Price', 'GST' over 'Rate', 'Total' over 'Tax Amount'
            h[0] = {"total": "tax" if re.search(r"total (tax|gst)", h[3], re.I) else "total"}.get(m.lastgroup, m.lastgroup)
    kinds = [h[0] for h in heads]
    if "cgst" in kinds and "gst" in kinds and "sgst" not in kinds:  # the S is easily lost
        heads[kinds.index("gst")][0] = "sgst"
    return sorted(heads, key=lambda h: h[1]), end


# ---- lines with a label and an amount
CHARGE = re.compile(r"(?:(?:add|plus)\W*)?(?:(?:freight|packing|packaging|forwarding|insurance|loading|unloading|cartage|carriage|transport(?:ation)?|courier|postage|delivery|shipping|handling|labou?r|hamali|coolie|octroi|toll|cess|tcs|other|misc\w*|service|installation|fitting)"
                    r"(?:\W*(?:and|charges?|amount|amt|exp\w*|cost|gta|outward|inward|paid|on sales?))*\W*)+", re.I)
TOTAL = re.compile(r"(?:(?:grand|g|net|invoice|inv|bill|final|tot|total|round(?:ed)?) ?)*(?:total|amount|amt|value|payable|to pay)(?: ?(?:amount|amt|value|payable|incl|including|inclusive|of|gst|tax|taxes|after|invoice|bill))*")
FIRM_TOTAL = re.compile(r"grand|^g |net|payable|to pay|inv|bill|after")
OWED = re.compile(r"(?!\W*(?:freight|cartage|delivery|transport|courier)).*(balance|\bbal\b|prev|\bold\b|advance|paid|receive|\bdue\b|outstanding|opening|earlier)", re.I)
NOT_BILL = re.compile(r"\W*(?:gst |tax )?(credit note|debit note|pro ?-?forma(?: invoice)?|quotation|estimate|delivery challan)\W*", re.I)
CLOSED = re.compile(r"(rupees|inr|indian rupee)\b|amount (chargeable|in words)|total in words|invoice amount in words|\bitems? ?: ?\d|total (qty|quantity|items)|carried|brought|\b[bc]\W?/?f\b|continue|e\.? ?& ?o|declaration|terms|bank (name|details)|thank you|goods once|authori[sz]ed", re.I)


def kind(text):
    """What a line of the totals is about: total, subtotal, taxable, cgst, sgst, igst, round_off, discount, charge or ""."""
    plain = re.sub(r"[\d.]+ ?%|\d+", " ", text)
    t = " ".join(re.sub(r"[^a-z']", " ", plain.lower()).replace("'", "").split())
    t = re.sub(r"\b(add|less|by|output|input|on sales?|rs|inr|at)\b ?", "", t).strip()
    if len(t.split()) > 7:
        return ""
    t = re.sub(r"\bl(?=gs)", "i", re.sub(r"gs+t", "gst", t))
    if m := re.fullmatch(r"(c|s|i|ut|su?t?)gst\w?( ?(?:utgst|paya?b?le|amount|amt|collected|tax|i))*|(central|state|integrated) tax( amount| amt)?", t):
        return {"c": "cgst", "i": "igst", "central": "cgst", "integrated": "igst"}.get(m[1] or m[3], "sgst")
    if re.fullmatch(r"(rounde?d?|rounding) ?(off?|of)?( amount| amt| adjustment| i)?|r off", t):
        return "round_off"
    if re.fullmatch(r"(trade|cash|special|scheme|total|bill|flat|additional)? ?disc(ount)?( amount| amt| allowed| given)?", t):
        return "discount"
    if re.fullmatch(r"(total |net )?(tax ?a?ble|assessable)( value| amount| amt)?|(total )?(amount|value) before tax|total before tax|total amount before tax", t):
        return "taxable"
    if re.fullmatch(r"sub ?total|gross (total|amount|value)|basic (amount|value)|(total )?(value|amount) of goods|goods value|items? total", t):
        return "subtotal"
    if CHARGE.fullmatch(t):
        return "charge"
    return "total" if TOTAL.fullmatch(t) and not re.search(r"total (tax|gst)\b(?!.*(incl|after))", t) and t not in ("amount", "value", "amt") else ""


def pairs(line):
    """[(label cells, number, its words)]: each label on the line with the last number before the next label."""
    out, label = [], []
    for c in cells(line):
        t = txt(c)
        if num(t) and not re.search(r"\d\s*%", t):
            if out and out[-1][0] is label:
                out.pop()
            out.append((label, num(t), c))
        elif re.search(r"[A-Za-z]{2}|\d *%|\(-\)", t) and not re.fullmatch(r"\W*(rs|inr)\W*", t, re.I) and not (label and measure(t)):  # 'Grand Total 267.00 Pcs 49,003.00'
            label = ([] if out and out[-1][0] is label else label) + [c]
            tail = re.fullmatch(r"(.*?[A-Za-z%).:]\W*?)\s*((?:\(-\)|-)?\s*(?:rs\.?|₹)?\s*[\d,]*\d\.\d\d)\W*", t, re.I)
            if tail and exact(tail[2]):  # label and number stood close
                out.append((label, num(tail[2]), c))
    return out


def about(label):
    """(kind, text) of a label, from its nearest cell, else from the whole."""
    texts = [txt(c) for c in label]
    return next(((k, " ".join(texts[-2:])) for k in (kind(texts[-1]), kind(" ".join(texts[-2:])), kind(" ".join(texts))) if k), ("", " ".join(texts))) if texts else ("", "")


# ---- tables
def percent(text):
    m = re.search(r"(\d+(?:\.\d+)?) ?%", text)
    return Decimal(m[1]) if m else None


def grid(rows):
    """The columns under a heading: [{"x", "x2", "last", "cells": {row: cell}}]. A cell joins the column it stands under in the row above, so slanting columns are followed."""
    out = []
    for r, row in enumerate(rows):
        for c in row:
            x, x2 = c[0].x, c[-1].x2
            over = [(min(x2, k["last"][1]) - max(x, k["last"][0]), i) for i, k in enumerate(out) if r not in k["cells"]]
            lap, i = max(over, default=(0, 0))
            if lap > 0 and lap > .3 * min(x2 - x, out[i]["last"][1] - out[i]["last"][0]):
                k = out[i]
                k["x"], k["x2"], k["last"] = min(k["x"], x), max(k["x2"], x2), (x, x2)
                k["cells"][r] = c
            else:
                out.append({"x": x, "x2": x2, "last": (x, x2), "cells": {r: c}})
    return sorted(out, key=lambda k: k["x"])


def name_columns(columns, heads):
    """Gives each column the kinds of the headings above it, nearest first."""
    for k in columns:
        texts = [txt(c) for c in k["cells"].values()]
        wordy = sum(bool(re.search(r"[A-Za-z]{2}", t)) for t in texts) > len(texts) / 2
        near_by = sorted((max(h[1] - k["x2"], k["x"] - h[2], 0), -(min(h[2], k["x2"]) - max(h[1], k["x"])), h[0]) for h in heads if not (wordy and h[0] == "sn"))
        k["kinds"] = [kd for gap, _, kd in near_by if not gap] or [kd for gap, _, kd in near_by[:1] if gap < 4]


def one_quantity(columns):
    """Puts '56.2' and 'Kg' back into one column when other rows have '12 Kg' as one cell."""
    for a, b in list(zip(columns, columns[1:])):
        if all({"qty", "unit"} & {*k["kinds"]} and any(map(value, k["cells"].values())) for k in (a, b)) and not any(value(a["cells"].get(r)) and value(c) for r, c in b["cells"].items()):
            b["cells"] = {r: sorted(a["cells"].get(r, []) + b["cells"].get(r, [])) for r in {*a["cells"], *b["cells"]}}
            b["x"] = a["x"]
            columns.remove(a)


def value(cell):
    """The number in a cell, with or without a unit after it."""
    if not cell:
        return ""
    t = txt(cell)
    m = re.fullmatch(r"(.*\d)[^\w%]*([A-Za-z¢]{1,8})\W*", t)
    return num(t) or (num(m[1]) if m else "")


def fits(q, p, a, off=None):
    """Whether quantity x price gives the amount, after a discount in percent or rupees."""
    slack = PAISA + q * Decimal("0.005") if q > 50 else PAISA  # the price may be printed rounded
    return any(abs(v - a) <= slack for v in ([q * p] if off is None else [q * p * (100 - off) / 100, q * p - off]))


def roles(columns, count):
    """Which columns are quantity, price, discount, amount, and tax inside the amount: by heading, then by which reading makes most of the first 20 rows multiply out."""
    numbers = {id(k): {r: Decimal(v) for r, c in k["cells"].items() if r < 20 and (v := value(c))} for k in columns}
    plain = [k for k in columns if numbers[id(k)]][:16]

    def under(*kinds): return [k for kd in kinds for k in plain if kd in k["kinds"]]

    def right(q, p, off, a, tax):
        n = 0
        for r in numbers[id(a)]:
            v = [numbers[id(k)].get(r) if k else None for k in (q, p, off, tax)]
            if v[0] and v[1]:
                n += fits(v[0], v[1], numbers[id(a)][r] - (v[3] or 0), v[2] if off else None)
        return n
    best, amounts = (0, None), under("taxable", "amount", "total", "tax")
    for qs, ps, offs, ams, taxes in ((under("qty"), under("price"), under("disc"), amounts, under("gst", "cgst", "igst")), (under("qty", "other", "unit") or plain, plain, plain, amounts or plain[-2:], [])):
        for a, q, p in itertools.product(ams, qs, ps):
            if len({id(a), id(q), id(p)}) == 3:
                for off, tax in itertools.product([None, *offs], [None, *taxes]):
                    if not any(k in (a, q, p) for k in (off, tax) if k):
                        n = right(q, p, off, a, tax)
                        best = (n, (q, p, off, a, tax)) if n > best[0] else best
        if best[0] >= max(min(count, 20) / 2, 1):
            break
    if best[1]:
        return best[1]
    return tuple((k or [None])[0] for k in (under("qty"), under("price"), under("disc"), amounts, []))


INLINE = re.compile(r"\W*(?:(\d+(?:\.\d+)?) ?([A-Za-z]{1,8}\.?)? ?|([A-Za-z]{1,8}) )[x×@*] ?(?:rs\.?|₹)? ?(\d[\d,]*(?:\.\d+)?)\W*", re.I)


def data(line, heads):
    """Whether the line holds an item's figures, not only words."""
    row = [c for c in cells(line) if num(txt(c)) and not re.search(r"\d\s*%", txt(c))]
    last = [h for h in heads if h[0] in ("amount", "taxable", "total")]
    paid = any(exact(txt(c)) for c in row) or any(h[1] - 1 < c[-1].x2 and c[0].x < h[2] + 1 for c in row for h in last)
    return paid and (len(row) > 1 or len(cells(line)) > 1) or any(INLINE.fullmatch(txt(c)) for c in cells(line))


def items(lines, n, heads, carry=False):
    """(items, other labelled lines, next line) from the table whose first row is line n. With carry, a table that goes on from the page before."""
    rows, loose, extra, end = [], [], [], len(lines)
    page = lines[n][0].at[0] if n < len(lines) else 0
    for i in range(n, len(lines)):
        line = lines[i]
        if line[0].at[0] != page or heading(lines, i):
            end = i
            break
        if not rows and re.search(r"brought|\bb\W?/?f\b", txt(line), re.I):
            continue  # the sum of the page before, printed above the first row
        label = [c for c in cells(line) if re.search(r"[A-Za-z]{2}", txt(c))]
        what, whole = about(label[:2]) if len(label) < 3 else ("", "")
        if CLOSED.search(txt(line)) or what in ("total", "subtotal", "taxable", "cgst", "sgst", "igst", "round_off") or rows and not label and len(cells(line)) == 1 and exact(txt(line)) and line[-1].x2 > max(lines[k][-1].x2 for k in rows) - 3:
            end = i
            break
        if what in ("charge", "discount") and pairs(line):
            extra.append(i)
        elif data(line, heads):
            rows.append(i)
        elif rows or not carry:
            loose.append(i)
    if not rows:
        return [], extra, end
    found, columns = [], grid([cells(lines[i], heads) for i in rows])
    name_columns(columns, heads)
    one_quantity(columns)
    q, p, off, a, tax = roles(columns, len(rows))
    codes = next((k for k in columns if "hsn" in k["kinds"] and "name" not in k["kinds"]), None) or next(
        (k for k in columns if k not in (q, p, a) and sum(bool(re.fullmatch(r"\d{4}|\d{6}|\d{8}", txt(c))) for c in k["cells"].values()) > len(k["cells"]) / 2), None)
    named = [k for k in columns if k not in (q, p, off, a, tax, codes) and "name" in k["kinds"]] or sorted((k for k in columns if k not in (q, p, off, a, tax, codes)), key=lambda k: -sum(len(re.findall(r"[A-Za-z]", txt(c))) for c in k["cells"].values()))[:1]
    counted = [k for k in columns if all(gst.unit(txt(c)) for c in k["cells"].values())]  # units under a heading that wasn't read
    edge = min((k["x"] for k in columns if named and k["x"] > named[-1]["x"] and k not in named), default=0)
    widest = max((c[-1].x2 for i in rows + loose for c in cells(lines[i], heads) if named and c[0].x < named[-1]["x2"] and c[-1].x2 > named[0]["x"] and re.search(r"[A-Za-z]{2}", txt(c))), default=0)
    edge = min(edge, widest + 1.5)  # the next heading often stands far from the end of the name's column
    for r, i in enumerate(rows):
        def cell(k): return k["cells"].get(r) if k else None
        it = {"name": " ".join(clean(txt(c)) for k in named if (c := cell(k)) and re.search(r"[A-Za-z]{2}", txt(c)) and not INLINE.fullmatch(txt(c))), "hsn": "", "qty": value(cell(q)), "unit": "", "price": value(cell(p)), "rate": "", "amount": value(cell(a))}
        code = re.sub(r"\D", "", txt(cell(codes) or []))
        it["hsn"] = code if not gst.hsn_error(code) and code[:2] != "00" and len(txt(cell(codes) or [])) < len(code) + 3 else ""
        units = [txt(c) for k in columns if (k is q or "unit" in k["kinds"] or k in counted) and (c := cell(k))]
        it["unit"] = next((u for t in units if (u := measure(t))), "")
        it["odd"] = next((m[1] for t in units if (m := re.fullmatch(r"[\W\d]*([A-Za-z]{2,8})\W*", t))), "")  # letters where the unit stands
        it.update(line=i, words=list(lines[i]), off=value(cell(off)), tax=value(cell(tax)), shares={}, paid={}, own=bool(it["name"]))
        for k in columns:
            c = cell(k)
            if c and k not in (q, p, off, a, tax, codes):
                share(it, k["kinds"], txt(c), txt(c))
        for k in (tax, off):
            if cell(k):
                share(it, k["kinds"], txt(cell(k)), "")
        for c in cells(lines[i]):
            inline(it, txt(c))
        found.append(it)
    for i in [i for i in extra if about(cells(lines[i])[:1])[0] == "discount"]:
        it, v = next((it for it in reversed(found) if it["line"] < i), found[0]), abs(Decimal(pairs(lines[i])[-1][1]))
        due = Decimal(it["qty"] or 0) * Decimal(it["price"] or 0) - v
        if due > 0 and it["amount"] and not it["off"] and near(it["amount"], due):  # the discount of one item, printed below it
            it["off"] = str(v)
            it["words"] += lines[i]
            extra.remove(i)
    for i in loose:
        y = lines[i][0].y
        above, below = next((it for it in reversed(found) if it["line"] < i), None), next((it for it in found if it["line"] > i), None)
        up, down = y - lines[above["line"]][0].y if above else 99, lines[below["line"]][0].y - y if below else 99
        it = above if up < .75 * down or below is None or below["own"] and above and down > .75 * up else below
        if min(up, down) > 6:
            continue
        for c in cells(lines[i]):
            t = clean(txt(c))
            if inline(it, txt(c)) or re.search(r"\bhsn\b|\bsac\b|disc|^gst\b", t, re.I):
                it["words"] += c
                continue
            on = [k for k in columns if min(k["x2"], c[-1].x2) - max(k["x"], c[0].x) > 0]
            kinds = [kd for k in on for kd in k["kinds"]]
            share(it, kinds, txt(c), "")
            if re.search(r"\d *%", t) or not re.search(r"[A-Za-z]{2}|\d ?[A-Za-z]\b", t):
                continue
            if on and (q in on or "unit" in kinds) and not it["unit"] and measure(t):
                it["unit"] = measure(t)
            elif it is below and not it["own"]:
                it["name"] = (it["name"] + " " + t).strip()
                it["words"] += c
            elif it is above and up < 6 and (named and on and on[0] in named or not on) and (not it["name"] or it["own"] and wraps(it, c, named, edge)):
                it["name"] = (it["name"] + " " + t).strip()  # a name that ran on; words that would have fitted above are a note, not part of the name
                it["words"] += c
    return found, extra, end


def clean(text):
    return text.strip(" |[]{}‘’'\"“”`*_~.,:;=-«»")


def wraps(it, c, named, edge):
    """Whether the first word of the next line would not have fitted at the end of the name."""
    first = [w for w in it["words"] if any(k["x"] <= w.x <= k["x2"] for k in named)]
    return bool(first) and edge > 0 and max(w.x2 for w in first) + .4 + c[0].x2 - c[0].x > edge - 1.2


def measure(text):
    """The unit in '40 Pcs', '(Kg)' or 'Pcs.'. Letters that are no known unit are taken for a misreading."""
    m = re.fullmatch(r"[\W\d]*([A-Za-z¢]{1,8})\W*", text)
    t = re.sub(r"^(p)[e¢](s)$", r"\1c\2", m[1], flags=re.I) if m else ""
    if t.lower() in ("ea", "each"):
        return "nos"
    return t if gst.unit(t) or re.fullmatch(r"tubes?|sach|sachets?|pac|rims?|trips?|months?|days?|visits?|vials?|amps?|gross|cft|cum|rft|bora|patti|tray", t, re.I) else ""


def share(it, kinds, text, plain):
    """Notes the GST in a cell: the rate under GST %, the halves under CGST and SGST, or the tax in rupees."""
    for kd in kinds:
        if kd in ("rate", "gst", "cgst", "sgst", "igst"):
            v = percent(text)
            m = re.match(r"\W*(\d+(?:\.\d+)?)(?=\D|$)", plain)
            v = v if v is not None else Decimal(m[1]) if m and Decimal(m[1]) <= 40 and (kd == "rate" or re.search(r"\+", plain) or num(plain)) else None
            if v is not None:
                it["shares"].setdefault(kd, v)
            if exact(text) and "%" not in text:
                it["paid"].setdefault(kd, Decimal(num(text)))
            return


def inline(it, text):
    """Picks up '2 PCS x 610.00', 'HSN 8414' and 'GST 18%' written as text."""
    m, hit = INLINE.fullmatch(text), False
    if m and num(m[4]):
        it["qty"], it["unit"], it["price"], hit = m[1] or "", measure(m[2] or m[3] or "") or it["unit"], num(m[4]), True
    if (m := re.search(r"\b(?:hsn|sac)\b\W*(?:code)?\W*(\d{4,8})\b", text, re.I)) and not gst.hsn_error(m[1]):
        it["hsn"], hit = it["hsn"] or m[1], True
    if m := re.search(r"\bgst\W*(\d+(?:\.\d+)?) ?%", text, re.I):
        it["shares"].setdefault("rate", Decimal(m[1]))
        hit = True
    if (m := re.search(r"\bdisc\w*\W*(\d+(?:\.\d+)?) ?%", text, re.I)) and not it["off"]:
        it["off"], hit = m[1], True
    return hit


def summary(lines, n, heads):
    """(rows, lines used) of a tax table: [{"key", "total": bool, "rate", "taxable", "cgst", ...}]. Text in the next box is left alone."""
    left, right = heads[0][1] - 4, heads[-1][2] + 4
    rows, used, empty = [], set(), 0
    for i in range(n, len(lines)):
        row = [c for c in cells(lines[i]) if c[-1].x2 > left and c[0].x < right]
        figures = [c for c in row if value(c) or percent(txt(c)) is not None]
        if lines[i][0].at[0] != lines[n - 1][0].at[0] or empty > 2 or heading(lines, i):
            break
        if len(figures) < 2:
            empty += 1
            continue
        out = {"key": txt([w for c in row if c not in figures or c is row[0] for w in c]), "at": {}, "used": row}
        for c in figures:
            h = min(heads, key=lambda h: (max(h[1] - c[-1].x2, c[0].x - h[2], 0), abs(h[1] + h[2] - c[0].x - c[-1].x2)))
            pct = percent(txt(c))
            if pct is not None:
                out[h[0] + "%"] = pct
            elif h[0] not in ("sn", "name", "hsn"):
                if h[0] == "rate":
                    out["rate%"] = Decimal(value(c))
                else:
                    out[h[0]], out["at"][h[0]] = value(c), c
            out["round_off" if h[0] == "other" and re.search("round", h[3], re.I) else "-"] = value(c)
        if m := re.fullmatch(r"\W*gst\W*(\d+(?:\.\d+)?)\W*%?", out["key"], re.I):
            out["rate%"] = Decimal(m[1])
        half = out.get("cgst%"), out.get("sgst%")
        out["rate"] = next((v for v in (out.get("rate%"), out.get("igst%"), out.get("gst%"), half[0] * 2 if half[0] is not None and half[0] == (half[1] if half[1] is not None else half[0]) else None) if v in RATES), None)
        due = Decimal(out.get("taxable") or 0)
        if out["rate"] is None and due and out.get("cgst") and out.get("cgst") == out.get("sgst"):  # the tax over the taxable value is a known rate, to the paisa
            out["rate"] = next((r for r in RATES if r and abs(due * r / 200 - Decimal(out["cgst"])) <= Decimal("0.01")), None)
        rows.append(out)
        used.add(i)
        empty = 0
        if re.search(r"\btotal\b", out["key"], re.I):
            break
    return rows, used


# ---- putting it together
def where(ws):
    """[page, x, y, w, h] around the words, in the picture."""
    boxes = [w.at for w in ws if w.at[0] == ws[0].at[0]]
    x, y = min(b[1] for b in boxes), min(b[2] for b in boxes)
    return [boxes[0][0], x, y, max(b[1] + b[3] for b in boxes) - x, max(b[2] + b[4] for b in boxes) - y]


def same(a, b):
    """Whether two pages are copies of one page (original, duplicate, triplicate)."""
    a, b = (collections.Counter(w.text for line in p for w in line if re.search(r"\d\D*\d", w.text)) for p in (a, b))
    return sum(a.values()) > 5 and sum((a & b).values()) > .8 * max(sum(a.values()), sum(b.values()))


def parties(bill, lines, top, own, say):
    """Fills in the seller: GSTIN, name, address and phone."""
    seen = gstins(lines, own)
    here = [(g, read, ws, n, side(lines, n, ws)) for g, read, ws, n in seen]
    others = [h for h in here if (h[0] != own or not own) and h[4] != "buyer"]
    theirs = next((h for h in others if h[0] and alike(h[0], others[0][1]) > .8), None)  # when the first is unclear, the next may be the transporter's
    mine = next((h for h in here if own and h[0] == own), None)
    if mine and not theirs and (mine[4] == "seller" or not mine[4] and any(BUYER.match(txt(c)) for line in lines[mine[3] + 1:top] for c in cells(line))):
        say("This looks like your own sales bill: the seller's GSTIN on it is yours. Enter it as a sale, not as a purchase.")
        return
    if theirs:
        bill["vendor_gstin"], bill["where"]["vendor_gstin"] = theirs[0], where(theirs[2])
    elif others:
        say(f"The seller's GSTIN isn't clear. It looks like {others[0][1]}, which fails the check digit. Type it from the bill.")
    else:
        say("No GSTIN of the seller was found. Type it in if the bill has one.")
    if own and not mine:
        say("Your own GSTIN wasn't found on this bill. Check that the bill is made out to you, or you can't claim its GST.")
    name, ws, at = seller(lines, top, mine and mine[3])
    if not name:
        say("The seller's name couldn't be read. Type it in.")
        return
    bill["vendor"], bill["where"]["vendor"] = name, where(ws)
    if at < top:
        bill["vendor_address"] = address(lines, top, ws, at)
    bill["vendor_phone"], ws = phone(lines, top, at if at < top else 0)
    if ws:
        bill["where"]["vendor_phone"] = where(ws)


def gather(lines, top, used):
    """{kind: [(number, its words, label)]} for the totals. "bare" holds amounts that stand alone on a line, "words" the total in words."""
    out = collections.defaultdict(list)
    for n, line in enumerate(lines[top:], top):
        left = [w for w in line if w.at not in used]
        for label, v, ws in pairs(left):
            what, text = about(label)
            if what == "charge" and kind(txt(label[-1])):
                text = txt(label[-1])
            if what == "round_off" and re.search(r"\(-\)|\bless\b", text, re.I) and not v.startswith("-"):
                v = "-" + v
            if what:
                out[what].append((v, ws, text))
            elif not label and exact(txt(ws)) and len(cells(left)) == 1:
                out["bare"].append((v, ws, ""))
            elif label and OWED.match(txt(label[-1])):
                out["owed"].append((v, ws, text))
            elif label and exact(txt(ws)) and re.search(r"[A-Za-z]{3}", txt(label[-1])) and Decimal(v) >= 1:
                out["unknown"].append((v, ws, txt(label[-1])))
        for c in cells(line):
            if not re.search(r"[A-Za-z]{3}", txt(c)):
                continue
            rest = [] if re.search(ONLY, txt(c), re.I) else [w for under in lines[n + 1:n + 4] for d in cells(under) if abs(d[0].x - c[0].x) < 2 and re.search(ONLY, txt(d), re.I) for w in d]
            for ws in (c + rest, c):
                text = txt(ws)
                v = said(text)
                if v and not re.search(r"tax am", txt(lines[n - 1] + line), re.I):
                    whole = re.search(ONLY, text, re.I) and re.search(r"rupee|\binr\b", text, re.I)
                    out["words"].append((f"{v:.2f}", ws, "in words" if whole else "part of the words"))
                    break
    ends = [line[0].y for line in lines[top:] if re.search(r"\b[csi]gst\b|round(ed|ing)? ?off|grand ?total|net (amount|payable)", txt([w for w in line if w.at not in used]), re.I)]
    for t in [t for t in out["total"] if not out["owed"] and not FIRM_TOTAL.search(t[2].lower()) and any(y > t[1][0].y + .6 for y in ends)]:
        out["total"].remove(t)
        out["subtotal"].append(t)
    return out


def taxes(seen, grids, kind):
    """The readings of one tax, best first: [(amount, words)]. Two lines for two rates are added up; so are the rows of a tax table that has no total row."""
    lines, out = [], []
    for v, ws, text in seen[kind]:
        if (v, percent(text)) not in [(a, percent(b)) for a, _, b in lines]:
            lines.append((v, ws, text))
    if lines:
        out.append((sum(Decimal(v) for v, _, _ in lines), lines[0][1]))
    for rows in grids:
        whole = [r for r in rows if re.search(r"\btotal\b", r["key"], re.I)]
        part = [r for r in rows if r not in whole]
        out += [(Decimal(r[kind]), r["at"][kind]) for r in whole if r.get(kind)]
        if part and all(r.get(kind) for r in part):
            out.append((sum(Decimal(r[kind]) for r in part), part[0]["at"][kind]))
    return [o for i, o in enumerate(out) if o[0] not in [p[0] for p in out[:i]]][:4]


def settle(seen, grids, found, extra, incl):
    """The readings of total, tax, round-off and discount that agree with each other and with the items. Printed values are only chosen between, never changed."""
    zero, none = Decimal(0), (Decimal(0), [])
    def dec(what): return [(abs(Decimal(v)) if what == "discount" else Decimal(v), ws, text) for v, ws, text in seen[what]]
    strips = [r for rows in grids for r in rows if r.get("round_off") and r.get("total")][:2]  # e-invoices print the totals as a row of their own
    totals = sorted(dec("words"), key=lambda t: t[2])[:3] + sorted(dec("total") + [(Decimal(r["total"]), r["at"]["total"], "grand total") for r in strips], key=lambda t: (not FIRM_TOTAL.search(t[2].lower()), -t[1][0].y))[:5]
    # with an old balance added, the last total isn't this bill's
    agreed = [] if seen["owed"] else [w[0] for w in totals if w[2] == "in words" and any(t[0] == w[0] for t in totals if "words" not in t[2])]
    totals = [t for t in totals if not agreed or t[0] in agreed]  # a total in figures and in words is no sub-total
    rounds = [(r[0], r[1], False) for r in dec("round_off")[:3]] + [(Decimal(r["round_off"]), r["used"][-1], False) for r in strips]
    rounds += [(-r, ws, True) for r, ws, _ in rounds if r]  # a minus sign is easily lost
    c, s, i = (taxes(seen, grids, k) for k in ("cgst", "sgst", "igst"))
    halves = [(a, b, False) for a in c for b in s if a[0] == b[0]]  # CGST and SGST are always equal, so one can stand in for the other in the check
    halves += [(a, (a[0], []), True) for a in c if a[0] not in [b[0] for b in s]] + [((b[0], []), b, True) for b in s if b[0] not in [a[0] for a in c]]
    named = taxes(seen, grids, "taxable")
    bases = named + [b[:2] for k in ("subtotal", "bare", "total") for b in dec(k)][:6]
    amounts = [it["net"] for it in found]
    def mend_all(skip): return [it["product"] if a is not None and it["product"] and not (skip and it["fits"]) and near(it["amount"], it["product"]) else a for it, a in zip(found, amounts)]
    sums = [(sum(m), m) for m in (mend_all(True), amounts, mend_all(False)) if m and None not in m]
    best = {"score": 0, "by_items": False, "inside": None, "base": None, "round": None, "off": none, "g": none, "tax": zero, "half": (none, none), "evened": False, "mended": amounts, "totals": totals, "unsure": bool(c or s or i), "due": None, "taxable": False}
    for t, r, (a, b, evened), g in itertools.product(totals, rounds or [(zero, [], False)], halves or [(none, none, False)], i or [none]):
        tax, spoken = a[0] + b[0] + g[0], any(t[0] == w[0] for w in totals if "words" in w[2])
        def tied(d): return abs(d) <= PAISA or not rounds and t[0] == int(t[0]) and abs(d) < 1  # rounded to the rupee, though no round-off was read
        for off in [none] + [d[:2] for d in dec("discount") if d[0]][:3]:
            def ties(x, tax): return tied(x - off[0] + extra + tax + r[0] - t[0])
            hit = next(((x, m, inside) for x, m in sums for inside in ((True, False) if incl else (False, True)) if ties(x, zero if inside else tax)), None)
            base = next((v for v in bases if any(tied(v[0] + e + tax + r[0] - t[0]) for e in {zero, extra, extra - off[0]})), None)
            proven = not tax or base or hit and not hit[2]
            score = 8 * bool(hit) + 5 * bool(base and tax) + 3 * spoken + bool(FIRM_TOTAL.search(t[2].lower())) - bool(off[0]) - r[2] - 2 * evened - bool(hit and hit[1] != amounts)
            if (hit or base and (tax or spoken)) and score > best["score"]:
                best.update(score=score, by_items=bool(hit), base=base, total=t, round=r if rounds else None, off=off, inside=hit[2] if hit and tax else None, mended=hit[1] if hit else amounts, unsure=not proven,
                            taxable=bool(base) and (base in named or bool(tax) and not extra and tied(base[0] + tax + r[0] - t[0])), **(dict(half=(a, b), evened=evened, g=g, tax=tax) if proven else {}))
    if not best["score"]:
        base = next(((v, m) for x, m in sums for v in bases if abs(x - v[0]) <= PAISA), None)
        half = next(((a, b) for a, b, evened in halves if not evened), None)
        if base:  # the items give the printed sub-total, though no total agrees
            best.update(by_items=True, base=base[0], taxable=base[0] in named, mended=base[1], inside=False if base[0] in named else None)
        if half:
            best.update(half=half, tax=2 * half[0][0], unsure=False)
        if base and best["tax"] and len(rounds) < 3:
            best["due"] = base[0][0] + extra + best["tax"] + (rounds[0][0] if rounds else 0)
    return best


def write_totals(bill, best, say):
    """Puts the chosen totals in the bill. Without agreement only what is certain stays."""
    def put(key, v, ws):
        if ws:
            bill[key], bill["where"][key] = f"{v:.2f}", where(ws)
    for key, v in zip(("cgst", "sgst", "igst"), (*best["half"], best["g"])):
        put(key, *v)
    if best["evened"]:
        half = bill["cgst"] or bill["sgst"]
        say(f"Only {'CGST' if bill['cgst'] else 'SGST'} of Rs {half} was read clearly. The total shows the other half of the GST is the same. Check the GST % of each item with the paper bill.")
    if best["unsure"]:
        say("The GST amounts weren't clear. Check the GST % of each item with the paper bill.")
    if best["taxable"]:
        put("taxable", *best["base"])
    if best["score"]:
        put("total", *next((t for t in best["totals"] if "words" not in t[2] and t[0] == best["total"][0]), best["total"])[:2])  # shown at the figures, not at the words
        put("discount", *best["off"])
        if "words" in best["total"][2] and not any(t[0] == best["total"][0] for t in best["totals"] if "words" not in t[2]):
            say(f"The total in figures wasn't clear, so Rs {bill['total']} was taken from the total in words.")
        if (written := [t[0] for t in best["totals"] if t[2] == "in words"]) and all(abs(v - best["total"][0]) >= 1 for v in written):
            say(f"The total in words is Rs {written[0]:.2f}, but the figures give Rs {bill['total']}. Check it with the paper bill.")
        if best["round"]:
            put("round_off", *best["round"][:2])
            if best["round"][2]:
                say(f"The round-off is {bill['round_off']}: the total shows that sign, though it wasn't clear on the paper.")
        return
    spoken, printed = [t for t in best["totals"] if t[2] == "in words"], [t for t in best["totals"] if "words" not in t[2]]
    if spoken and spoken[0][0] * 2 > sum(a for a in best["mended"] if a):
        put("total", *spoken[0][:2])
        say(f"The total of Rs {bill['total']} was taken from the total in words. The other figures don't give it, so check them with the paper bill.")
    elif printed:
        say(f"The total looks like Rs {printed[0][0]}, but the other figures " + (f"give Rs {best['due']:.2f}" if best["due"] else "don't give that") + ". Type it from the bill.")


def finish_items(bill, best, found, say):
    """Checks each item: quantity x price must give the amount. A figure with one digit misread is put right only when the item and the total both prove it; otherwise what doesn't agree stays empty."""
    sure = best["by_items"]
    paise, odd = any("." in it["amount"] for it in found), {}
    for n, it in enumerate(found, 1):
        name, q, p, a = it["name"] or "no name read", it["qty"], it["price"], best["mended"][n - 1]
        if a is not None and it["amount"] and a != it["net"]:
            say(f"Item {n} ({name}): the amount reads {it['amount']}, but {q} x {p} and the total both show {a:.2f}, so that was used.")
            it["fits"] = True
        elif q and p and a is not None and not it["fits"]:
            keep = 1 - Decimal(it["off"] or 0) / 100 if Decimal(it["off"] or 0) < 100 else 1
            fixes = [(k, v) for k, v in (("qty", a / keep / Decimal(p) if Decimal(p) else 0), ("price", a / keep / Decimal(q) if Decimal(q) else 0)) if v and v == round(v, 2) and near(it[k], round(v, 2))] if sure else []
            if len(fixes) == 1:
                (key, v), read = fixes[0], it[fixes[0][0]]
                it[key], it["fits"] = f"{v.normalize():f}" if key == "qty" else f"{v:.2f}", True
                say(f"Item {n} ({name}): the {'quantity' if key == 'qty' else 'price'} reads {read}, but the amount {a:.2f} and the total both show {it[key]}, so that was used.")
            else:
                say(f"Item {n} ({name}): {q} x {p} isn't {a:.2f}, so a figure was misread or there is a discount. Type them from the bill.")
                it["qty"] = it["price"] = ""
                a = a if sure else None
        elif missing := [w for w, v in (("quantity", q), ("price", "." in p or sure and it["fits"]), ("amount", a is not None and (it["fits"] or not paise or a != it["net"] or "." in it["amount"]))) if not v]:
            a = None if "amount" in missing else a
            it["price"] = p if "price" not in missing and not (a and Decimal(p) > a and not it["off"]) else ""  # whole rupees may be a lost point, and here nothing proves them
            missing = [w for w in missing if w != "price" or "amount" in missing]  # the page asks for the amount, not the price
            if missing:
                say(f"Item {n} ({name}): the {' and '.join(missing)} couldn't be read. Type it from the bill.")
        if it["odd"] and not gst.unit(it["unit"]):
            odd.setdefault(it["odd"], []).append(str(n))
        if not it["name"]:
            say(f"The name of item {n} couldn't be read.")
        amount = "" if a is None else str(a) if a == it["net"] else f"{a:.2f}"
        bill["items"].append({**{k: it[k] for k in ("name", "hsn", "qty", "unit", "price")}, "rate": it["rate"], "amount": amount})
        bill["where"][f"item:{n - 1}"] = where(it["words"])
    if odd:  # one note for the whole bill, so that it hides no other
        say("The app doesn't know the unit " + ", ".join(f"“{u}” (item{'s' * (len(ns) > 1)} {', '.join(ns)})" for u, ns in odd.items()) + ". Check the quantity.")


def by_value(grids, amounts, inside):
    """The rate of each item, when there is only one way to share the items out so that each rate's taxable value comes right. None otherwise."""
    for rows in grids[:4]:
        parts = [r for r in rows if not re.search(r"\btotal\b", r["key"], re.I)]
        if not 1 < len(parts) < 5 or len(parts) ** len(amounts) > 70000 or any(r["rate"] is None or not r.get("taxable") for r in parts):
            continue  # shortcut: about 16 items at two rates, search smarter if longer bills need it
        due = [Decimal(r["taxable"]) * (100 + r["rate"] * bool(inside)) / 100 for r in parts]
        ways = [w for w in itertools.product(range(len(parts)), repeat=len(amounts)) if all(abs(sum(a for a, k in zip(amounts, w) if k == n) - d) <= PAISA * (1 + len(amounts) * bool(inside)) for n, d in enumerate(due))]
        if len(ways) == 1:
            return [parts[k]["rate"] for k in ways[0]]
    return None


def by_tax(net, paid):
    """The only known rate that gives the tax printed beside the item, to the paisa, else None."""
    for kd, times in (("igst", 100), ("cgst", 200), ("sgst", 200), ("gst", 100)):
        if net and kd in paid:
            fit = [r for r in RATES if abs(net * r / times - paid[kd]) <= Decimal("0.01")]
            if len(fit) == 1:
                return fit[0]
    return None


def link_rates(bill, best, seen, grids, found, say):
    """The GST rate of each item: its own column, else the tax printed beside it, else the tax table through the HSN code, else the bill's only rate. Then checks that the rates give the printed tax."""
    by_code, only = collections.defaultdict(set), set()
    for r in (r for rows in grids for r in rows if not re.search(r"\btotal\b", r["key"], re.I)):
        only.add(r["rate"])  # None when it wasn't read, so that it isn't taken for a bill with one rate
        for code in re.findall(r"\b\d{4,8}\b", r["key"]):
            by_code[code].add(r["rate"])
    for kd, times in (("cgst", 2), ("igst", 1)):
        only |= {v * times for _, _, text in seen[kd] if (v := percent(text)) is not None and v * times in RATES}
    for it, net in zip(found, best["mended"]):
        s = it["shares"]
        half = s.get("cgst", s.get("sgst"))
        own = next((v for v in (s.get("rate"), by_tax(net, it["paid"]), s.get("igst"), half * 2 if half is not None and s.get("sgst", half) == half else None, s.get("gst")) if v in RATES), None)
        rate = own if own is not None else next(iter(by_code[it["hsn"]])) if len(by_code[it["hsn"]]) == 1 else next(iter(only)) if len(only) == 1 and best["tax"] else None
        it["rate"] = "" if rate is None else f"{rate.normalize():f}"
    if best["by_items"] and any(not it["rate"] for it in found) and (split := by_value(grids, best["mended"], best["inside"])):
        say("The GST rate isn't printed beside the items. Each item was given the rate under which the amounts in the tax table add up.")
        for it, r in zip(found, split):
            it["rate"] = f"{r.normalize():f}"
    rated = [(a, Decimal(it["rate"])) for it, a in zip(found, best["mended"]) if a is not None and it["rate"]]
    if best["by_items"] and best["tax"] and len(rated) == len(found):
        whole = sum(a for a, _ in rated)
        due = sum(a * r / (100 + r * bool(best["inside"])) for a, r in rated) * (whole - best["off"][0]) / whole
        charged = sum(Decimal(c["amount"]) for c in bill["charges"]) * max(r for _, r in rated) / 100
        if not due - RUPEE <= best["tax"] <= due + charged + RUPEE:
            say("The GST rates that were read don't give the GST printed on the bill, so they were left empty. Choose the rate of each item.")
            for it in found:
                it["rate"] = ""
            return
    only.discard(None)
    if found and any(not it["rate"] for it in found):
        say(f"This bill has GST at {' and '.join(f'{r.normalize():f}%' for r in sorted(only))}, but doesn't show which item has which. Choose the rate of each item." if len(only) > 1 else "The GST rate of some items wasn't found. Choose it.")


def adds_up(bill):
    """Whether the items, less discount, with charges, tax and round-off give the total within a rupee. Works on a bill the user has corrected too."""
    if not bill["items"] or not bill["total"] or not all(it["amount"] for it in bill["items"]):
        return False
    total = sum(Decimal(x["amount"]) for x in bill["items"] + bill["charges"]) - Decimal(bill["discount"] or 0) + Decimal(bill["round_off"] or 0)
    total += 0 if bill["inclusive"] else sum(Decimal(bill[k] or 0) for k in ("cgst", "sgst", "igst"))
    return abs(total - Decimal(bill["total"])) <= RUPEE


def multiplies(line):
    """Whether the last number on the line is the product of two before it."""
    v = [Decimal(value(c)) for c in cells(line)[-8:] if value(c)]
    return len(v) > 2 and v[-1] > 1 and any(a > 0 and b > 1 and fits(a, b, v[-1]) for a, b in itertools.combinations(v[:-1], 2))


def tables(lines):
    """(items, tax tables, places of words already used, line of the first heading)."""
    found, grids, used, top, n, heads = [], [], set(), None, 0, None
    def spend(ns): used.update(w.at for k in ns for w in lines[k])
    rows = [k for k in range(len(lines)) if multiplies(lines[k])]
    blind = rows[0] if len(rows) > 1 and not any((h := heading(lines, k)) and is_items([c[0] for c in h[0]]) for k in range(rows[0] + 1)) else None
    while n < len(lines):
        head = ([], n) if n == blind else heading(lines, n)
        if head and (n == blind or is_items([h[0] for h in head[0]])):
            heads, start = head
            top = n if top is None else top
        elif head:
            rows, on = summary(lines, head[1], head[0])
            if rows:
                grids.append(rows)
                used.update(w.at for r in rows for c in r["used"] for w in c)
                spend(range(n, head[1]))
            n = head[1]
            continue
        elif heads and n and lines[n][0].at[0] != lines[n - 1][0].at[0]:
            start = n  # the table goes on to a new page without its heading
        else:
            n += 1
            continue
        more, charges, end = items(lines, start, heads, carry=not head)
        found += more
        spend([n, *range(start, end)] if head else [it["line"] for it in more])
        used -= {w.at for k in charges for w in lines[k]}
        if heads and end < len(lines) and re.search(r"\btotal\b", txt(lines[end]), re.I):
            grids.append(summary(lines[:end + 1], end, heads)[0])  # the tax is often printed only below its columns
        if end < len(lines) and lines[end][0].at[0] == lines[start - 1 if head else start][0].at[0] and not re.search(r"carried|continue|\bc\W?/?f\b", txt(lines[end]), re.I):
            heads = None  # closed by a total
        n = max(end, n + 1)
    return found, grids, used, top


def read(pages, own_gstin=""):
    """The bill in the words of scan.run()["pages"]. See the keys below; "where" gives [page, x, y, w, h] in the picture, page 0 being the first."""
    bill = {"vendor": "", "vendor_gstin": "", "vendor_address": "", "vendor_phone": "", "bill_no": "", "date": "", "items": [], "charges": [], "discount": "", "taxable": "", "cgst": "", "sgst": "", "igst": "", "round_off": "", "total": "",
            "inclusive": None, "where": {}, "adds_up": False, "problems": []}
    say = bill["problems"].append
    laid, first = [], set()
    for n, page in enumerate(pages):
        if len(page["words"]) > MOST:
            say(f"Page {n + 1} has far more words than a bill, so only its first part was read.")
        lines = lay(page, n)
        number = {as_digits(v): v for v, _ in labelled(lines, NUMBER, bill_no)}
        if first and number and not first & {*number}:
            say(f"Page {n + 1} looks like another bill, number {next(iter(number.values()))}. Only the first bill was read. Add the other one by itself.")
            break
        first = first or {*number}
        if lines and not any(same(lines, other) for other in laid):
            laid.append(lines)
    lines = [line for p in laid for line in p]
    if not lines:
        say("No words could be read on this bill. Take the photo again in good light, or type the bill in.")
        return bill
    found, grids, used, top = tables(lines)
    head = top if top is not None else next((n for n, line in enumerate(lines) if line[0].y > lines[0][0].y + 25), len(lines))
    parties(bill, lines, head, re.sub(r"\W", "", own_gstin.upper()), say)
    if title := next((m[1] for line in lines[:head] for c in cells(line) if (m := NOT_BILL.fullmatch(txt(c)))), ""):
        say(f"This paper is headed {title.title()}, not Invoice. Don't enter it as a purchase unless you are sure it is one.")
    number = labelled(lines[:head], NUMBER, bill_no) or labelled(lines[:head], re.compile(r"^\W*no\b\W*|^\W*#", re.I), bill_no, True) or labelled(lines[head:], NUMBER, bill_no)
    when = labelled(lines[:head], re.compile(r"(invoice|bill|\binv|document|\bdoc|memo)\W*date?d?\b", re.I), date) or labelled(lines[:head], DATED, date, True)
    loose = [(date(txt(c)), c) for line in lines[:head] for c in cells(line) if date(txt(c)) and not NOT_OURS.search(txt(line))]
    when = when or loose[:1] * (len({d for d, _ in loose}) == 1)
    seen = gather(lines, top or 0, used)
    for v, ws, text in seen["charge"]:
        if Decimal(v) > 0:
            bill["charges"].append({"name": clean(re.sub(r"[\d.]+ ?%|@|\d[\d,.]*$", "", text)), "amount": v})
    goods = []
    for it in found:
        plain = re.sub(r"[^A-Za-z]+", " ", it["name"]).strip()
        if it["amount"] and (CHARGE.fullmatch(plain) or it["hsn"][:4] in ("9965", "9967")):  # the codes for carrying goods
            bill["charges"].append({"name": it["name"], "amount": it["amount"]})
        else:
            goods.append(it)
    for it in goods:
        q, p, a, off, tax = (Decimal(it[k]) if it[k] else None for k in ("qty", "price", "amount", "off", "tax"))
        it["net"] = a - tax if a is not None and tax else a
        it["product"] = None if q is None or p is None else min(q * p * (100 - (off or 0)) / 100, q * p - (off or 0), key=lambda v: abs(v - (it["net"] or 0))).quantize(Decimal("0.01"))
        it["fits"] = None not in (q, p, a) and fits(q, p, it["net"], off)
    incl = bool(re.search(r"\b(rates?|prices?)\b[^.]{0,25}\bincl", "\n".join(map(txt, lines)), re.I))
    extra = sum(Decimal(c["amount"]) for c in bill["charges"])
    best = settle(seen, grids, goods, extra, incl)
    for v, _, text in seen["unknown"][:6]:  # 'Tin coating 600.00' is a charge when the total proves it
        more = settle(seen, grids, goods, extra + Decimal(v), incl)
        if more["by_items"] and more["score"] and not (best["by_items"] and best["score"] and best["total"][0] >= more["total"][0]):
            best = more
            bill["charges"].append({"name": clean(re.sub(r"[\d,]*\d\.\d\d\W*$", "", text)), "amount": v})
            break
    write_totals(bill, best, say)
    clear = best["by_items"] or sum(it["fits"] for it in goods) >= max(len(goods) / 2, 1)
    if clear:
        link_rates(bill, best, seen, grids, goods, say)
        finish_items(bill, best, goods, say)
        if any(it["tax"] for it in goods):
            say("The amounts printed for the items include GST. They are shown here before GST.")
    else:
        say("The items couldn't be read clearly" + (", as often happens with handwriting. " if goods else ". ") + "Type them in by hand: name, quantity, price and GST rate.")
    if best["inside"] is not None:
        bill["inclusive"] = best["inside"]
    elif incl:
        bill["inclusive"] = True
    today = dt.date.today()
    if when and not (today - dt.timedelta(730)).isoformat() < when[0][0] <= (today + dt.timedelta(1)).isoformat():
        say(f"The date reads {'-'.join(when[0][0].split('-')[::-1])}, which is " + ("in the future" if when[0][0] > today.isoformat() else "over two years ago") + ". Check it with the paper bill.")
    for key, got, what in (("bill_no", number, "bill number"), ("date", when, "date")):
        if got and (clear or best["score"]):
            bill[key], bill["where"][key] = got[0][0], where(got[0][1])
        else:
            say(f"The {what} wasn't clear" + (f". It looks like {got[0][0]}" if got else "") + ". Type it from the bill.")
    if not bill["total"] and not any("total" in p for p in bill["problems"]):
        say("The total couldn't be read. Type it from the bill.")
    bill["adds_up"] = adds_up(bill) and all(it["fits"] or not (it["qty"] and it["price"]) for it in goods)
    if clear and bill["total"] and not bill["adds_up"]:
        say("The items, tax and round-off don't give the total. Check the figures with the paper bill.")
    return bill
