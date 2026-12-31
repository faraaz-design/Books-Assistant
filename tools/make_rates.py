"""Makes rates.json from the official CBIC notifications. For a developer, not for the app: needs the internet and pdftotext (poppler).

    python tools/make_rates.py FOLDER_FOR_DOWNLOADS

When it stops with a new notification, read that PDF, add it to SOURCES and CHANGES (or to NOT_RATES if it changes no rate), and run it again.
Not in the table: other notifications with their own conditions. The list of drugs and of musical instruments in the annexures of 10/2025 and List 1 of 9/2025 are not rows either.
"""
import base64
import datetime as dt
import html
import json
import re
import ssl
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
API = "https://taxinformation.cbic.gov.in/api/cbic-notification-msts/"
# id on the CBIC site, name, date, in force from
SOURCES = [("1010436", "9/2025-Central Tax (Rate)", "2025-09-17", "2025-09-22"), ("1010437", "10/2025-Central Tax (Rate)", "2025-09-17", "2025-09-22"),
           ("1010467", "Corrigendum to 9/2025-Central Tax (Rate)", "2025-09-18", "2025-09-22"), ("1010534", "19/2025-Central Tax (Rate)", "2025-12-31", "2026-02-01"),
           ("1010645", "01/2026-Central Tax (Rate)", "2026-04-30", "2026-05-01"), ("1010799", "02/2026-Central Tax (Rate)", "2026-10-27", "2026-11-01"),
           ("1010800", "03/2026-Central Tax (Rate)", "2026-10-27", "2026-11-01"), ("1010441", "14/2025-Central Tax (Rate)", "2025-09-17", "2025-09-22"),
           ("1010440", "13/2025-Central Tax (Rate), only for handicrafts", "2025-09-17", "2025-09-22")]
NOT_RATES = {"1010472"}  # corrigendum to 10/2025: the site gives an error for the file. Its twins for the other taxes (1010470, 1010471) only renumber the list of instruments
# Left edge of columns 2 and 3 in points, from the ruled lines of the PDF tables
COLUMNS = {"I": (146, 266), "II": (134, 254), "III": (134, 254), "IV": (134, 234), "V": (140, 234), "VI": (140, 234), "VII": (134, 234), "Nil": (100, 227),
           "Bricks": (118, 279), "Handicrafts": (72, 134, 497)}
SOFT = re.compile(r"(?<=\w)-$")
# source, schedule, serial number, heading, description. None keeps what is there. Every text is checked against the PDF of that source.
CHANGES = [
    (3, "II", "4A", "2403 19 21, 2403 19 29", "Biris"),
    (3, "III", "14", "2106 90 20", "Pan masala"),
    (3, "III", "15", "2401", "Unmanufactured tobacco; tobacco refuse [other than tobacco leaves]"),
    (3, "III", "16", "2402", "Cigars, cheroots, cigarillos and cigarettes, of tobacco or of tobacco substitutes"),
    (3, "III", "17", "2403 (other than 2403 19 21, 2403 19 29)", "Other manufactured tobacco and manufactured tobacco substitutes; homogenised or reconstituted tobacco; "
     "tobacco extracts and essences [other than biris]"),
    (3, "III", "18", "2404 11 00", "Products containing tobacco or reconstituted tobacco and intended for inhalation without combustion"),
    (3, "III", "19", "2404 19 00", "Products containing tobacco or nicotine substitutes and intended for inhalation without combustion"),
    (4, "I", "150", "2202 99 21, 2202 99 29", None),
    (4, "I", "151", "22029931, 22029939", None),
    (4, "III", "2", "2202 91 00, 2202 99 91, 2202 99 99", None),
    (4, "III", "3", "2202 99 91, 2202 99 99", None),
    (5, "I", "237", None, "All goods i.e. animal or vegetable fertilisers or organic fertilisers pre-packaged and labelled. Explanation. – This entry includes, sea-weed extract "
     "based bio-stimulants, as registered under Schedule VI to the Fertiliser (Inorganic, Organic or Mixed) (Control) Order, 1985."),
    (5, "I", "272A", "4012", "Retreaded tractor tyres"),
    (5, "II", "138", None, "Retreaded or used pneumatic tyres of rubber (other than retreaded tractor tyres); solid or cushion tyres, tyre treads and tyre flaps, of rubber"),
    (6, "Nil", "87A", "1211 90 13", "Psyllium seeds (Isobgul/Isobgol)"),
]


def get(path):
    """JSON from the CBIC site. It sometimes drops a connection, so three tries."""
    context = ssl.create_default_context()
    context.load_verify_locations(ROOT / "sectigo_ov_r36.pem")  # the site leaves this public certificate out of its answer
    context.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
    for wait in (3, 10, 0):
        try:
            with urllib.request.urlopen(urllib.request.Request(API + path, headers={"language": "en", "User-Agent": "make-rates/1.0"}), timeout=120, context=context) as r:
                return json.load(r)
        except (OSError, ValueError) as e:  # ValueError: a "Request Rejected" page in place of JSON
            problem = e
            time.sleep(wait)
    raise SystemExit(f"Could not read {API + path}: {problem}")


def newer():
    """Notifications on the CBIC list that name the lists read here and are not known here."""
    known, out = {s[0] for s in SOURCES} | NOT_RATES, []
    for year in range(2025, dt.date.today().year + 1):
        found = get("fetchNotificationByYearAndCategory?" + urllib.parse.urlencode({"page": 0, "size": 100, "year": year, "category": "Central Tax (Rate)", "taxId": 1000001}))
        if len(found) == 100:
            raise SystemExit(f"The list for {year} is cut at 100. Read the next page too.")
        out += [f"{n['id']} {n['notificationNo']}: {n['notificationName']}" for n in found
                if str(n["id"]) not in known and re.search(r"\b0?(9|1[034])/2025|\b21/2018", n["notificationName"] or "")]
    return out


def words(pdf):
    """[(page, top, left, word)] from pdftotext."""
    xml = subprocess.run(["pdftotext", "-bbox", str(pdf), "-"], check=True, capture_output=True).stdout.decode("utf-8")
    out, page = [], 0
    for m in re.finditer(r'<page |<word xMin="([\d.]+)" yMin="([\d.]+)"[^>]*>(.*?)</word>', xml):
        if not m[1]:
            page += 1
            continue
        out.append((page, float(m[2]), float(m[1]), html.unescape(m[3])))
    return out


def lines(found):
    """Words on the same line, left to right."""
    out = []
    for w in sorted(found):
        if out and out[-1][0][0] == w[0] and w[1] - out[-1][0][1] < 5:
            out[-1].append(w)
        else:
            out.append([w])
    return [sorted(ln, key=lambda w: w[2]) for ln in out]


def join(parts):
    """Lines of one cell as one text. A hyphen at the end of a line belongs to the word."""
    out = ""
    for p in parts:
        out += p if not out or SOFT.search(out) else " " + p
    return out


def tables(found, plain="Nil"):
    """{schedule: (central tax rate, [[serial, heading, description]])} read by the place of each word on the page. plain: name of a table that prints none.
    A row of the handicrafts table also has its own rate at the end."""
    out, name, on, rows = {}, None, False, []
    for ln in lines(found):
        text = " ".join(w[3] for w in ln)
        title = re.fullmatch(r"Schedule ([IVX]+) ?– ?([\d.]+) ?%|(SCHEDULE|TABLE)", text)
        if title:
            name, on = title[1] or plain, False
            rows = []
            out[name] = (title[2] or "0", rows)
        elif text in ("(1) (2) (3)", "(1) (2) (3) (4)"):
            on = name is not None
        elif re.match(r"List 1 \[See|Explanation.{1,4}For the purposes of this (notification|Schedule),|2\. This notification shall come into force", text):
            on, name = False, None
        elif on:
            edges = COLUMNS[name]
            cells = [""] * (len(edges) + 1)
            for w in ln:
                i = sum(w[2] >= edge - 1 for edge in edges)
                cells[i] += " " * bool(cells[i]) + w[3]
            if cells[0]:
                rows.append([cells[0].rstrip("."), *([] for _ in edges)])
            for i in range(1, len(cells)):
                if cells[i]:
                    rows[-1][i].append(cells[i])
    return {k: (rate, [[n, *map(join, more)] for n, *more in rows]) for k, (rate, rows) in out.items()}


def check(source, found, heading, text):
    """Stops when the words typed in CHANGES are not in the PDF. Its small tables are read column by column."""
    ways = [" ".join(w[3] for ln in lines(found) for w in ln if a <= w[2] < b) for a, b in ((0, 999), (0, 255), (255, 999))]
    for wanted in (heading, text):
        if wanted and not any(wanted in w for w in ways):
            raise SystemExit(f"{SOURCES[source][1]} does not say: {wanted}")


def main(folder):
    folder.mkdir(parents=True, exist_ok=True)
    late = newer()
    if late:
        raise SystemExit("New notifications to read first:\n" + "\n".join(late))
    pdfs = []
    for number, name, *_ in SOURCES:
        pdfs.append(folder / f"{number}.pdf")
        pdfs[-1].write_bytes(base64.b64decode(get(f"download/{number}/ENG")["data"]))
    found = [words(p) for p in pdfs]
    schedules = tables(found[0]) | tables(found[1]) | tables(found[7], "Bricks") | tables(found[8], "Handicrafts")
    if set(schedules) != set(COLUMNS):
        raise SystemExit(f"Expected the schedules {', '.join(COLUMNS)} but found {', '.join(schedules)}")
    out = {}
    for name, (rate, rows) in schedules.items():
        if [r[0] for r in rows] != [str(i + 1) for i in range(len(rows))] or not all(all(r) for r in rows):
            raise SystemExit(f"Schedule {name}: a serial number, heading or description is missing")
        src = {"Nil": 1, "Bricks": 7, "Handicrafts": 8}.get(name, 0)
        rate = "6" if name == "Bricks" else rate
        out[name] = [{"s": name, "n": n, "hsn": h, "text": t, "rate": format((Decimal(own[0].rstrip(" %") if own else rate) * 2).normalize(), "f"), "from": SOURCES[src][3], "src": src}
                     for n, h, t, *own in rows]
        print(f"Schedule {name}: {len(rows)} entries as first notified")

    letters = re.findall(r"for “(\w)\.”, read “(\w)\.”", " ".join(w[3] for ln in lines(found[2]) for w in ln))
    boards = out["I"][291]  # the only list in 9/2025 that runs from b to i
    for old, new in letters:
        if boards["text"].count(f" {old}. ") != 1:
            raise SystemExit("The corrigendum does not fit Schedule I, 292")
        boards["text"] = boards["text"].replace(f" {old}. ", f" {new}. ")

    check(7, found[7], None, "hereby notifies the rate of the central tax of 6 per cent")
    check(3, found[3], None, "the Schedule VII – 14%, and the entries relating thereto shall be omitted")
    del out["VII"]
    for src, name, n, heading, text in CHANGES:
        check(src, found[src], f"{n}. {heading}" if heading and text else heading, text)
        rows, new = out[name], {"from": SOURCES[src][3], "src": src}
        same = [r for r in rows if r["n"] == n]
        if heading and text:
            if same:
                raise SystemExit(f"Schedule {name}, {n} is already there")
            at = sum(int(re.match(r"\d+", r["n"])[0]) <= int(re.match(r"\d+", n)[0]) for r in rows)
            rows.insert(at, {"s": name, "n": n, "hsn": heading, "text": text, "rate": rows[0]["rate"], **new})
        else:
            same[0].update(new, **({"hsn": heading} if heading else {"text": text}))

    result = {"made": str(dt.date.today()), "sources": [{"notification": f"Notification No. {name}" if name[0].isdigit() else name, "date": date, "from": start,
                                                         "link": f"https://taxinformation.cbic.gov.in/view-pdf/{number}/ENG/Notifications"} for number, name, date, start in SOURCES]}
    rows = [r for name in out for r in out[name]]
    body = json.dumps(result, ensure_ascii=False, indent=1)[:-2] + ',\n "rows": [\n' + ",\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n]}\n"
    json.loads(body)
    (ROOT / "rates.json").write_text(body, encoding="utf-8", newline="\n")
    print(", ".join(f"{name} {len(out[name])}" for name in out), f"= {len(rows)} rows in force on {result['made']}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    main(Path(sys.argv[1]))
