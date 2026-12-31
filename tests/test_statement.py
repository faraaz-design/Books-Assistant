"""Bank statements in every kind of file, built here in code. Run: python -m unittest discover tests -p test_statement.py     Made-up names only."""
import io
import os
import struct
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import statement  # noqa: E402
import xlsx  # noqa: E402

HEAD = "Date,Narration,Chq./Ref.No.,Value Dt,Withdrawal Amt.,Deposit Amt.,Closing Balance"
ROWS = [["01/12/26", "UPI-NOOR STORE-NOOR@YBL-JAKA0000001-633512345601-BILL 7", "0000633512345601", "01/12/26", "", "1,500.00", "11,500.00"],
        ["02/12/26", "NEFT DR-SBIN0001234-GALAXY TRADERS-NETBANK, MUM-N336261234567", "N336261234567", "02/12/26", "4,000.00", "", "7,500.00"],
        ["02/12/26", "CHQ PAID-MICR CTS-KO-HILAL AGENCIES", "0000000000000457", "02/12/26", "500.25", "", "6,999.75"]]
PAISE = [(150000, 1150000), (-400000, 750000), (-50025, 699975)]


def csv_of(rows, head=HEAD):
    return head + "\n" + "\n".join(",".join(f'"{c}"' if "," in c else c for c in r) for r in rows) + "\n"


# ---- an old Excel file, record by record
def record(kind, body=b""):
    return struct.pack("<HH", kind, len(body)) + body


def ole(files):
    """The outer file: a table of 512-byte sectors, a folder, and each file padded to the size above which it has sectors of its own."""
    fat, body, folder = [0xFFFFFFFD], b"", [("Root Entry", 5, 0xFFFFFFFE, 0)]

    def add(data):
        start, n = len(fat), -(-len(data) // 512)
        fat.extend([*range(start + 1, start + n), 0xFFFFFFFE])
        return start, data.ljust(n * 512, b"\0")
    for name, data in files.items():
        data = data.ljust(4096, b"\0")
        start, more = add(data)
        folder.append((name, 2, start, len(data)))
        body += more
    entries = b"".join((n.encode("utf-16-le") + b"\0\0").ljust(64, b"\0") + struct.pack("<HBB", len(n) * 2 + 2, kind, 1) + b"\xff" * 12 + b"\0" * 36 + struct.pack("<III", start, size, 0) for n, kind, start, size in folder)
    at, more = add(entries.ljust(-(-len(entries) // 512) * 512, b"\0"))
    head = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 16 + struct.pack("<HHHHH", 0x3E, 3, 0xFFFE, 9, 6) + b"\0" * 10 + struct.pack("<IIIIIIIII", 1, at, 0, 4096, 0xFFFFFFFE, 0, 0xFFFFFFFE, 0, 0) + b"\xff" * 432
    return head + struct.pack("<128I", *(fat + [0xFFFFFFFF] * (128 - len(fat)))) + body + more


def old_xls(from_1904=0):
    """Headings and three rows that use every way to store a cell. The shared texts are cut in the middle of a word, where the letters also change from one byte to two."""
    texts = ["Txn Date", "Description", "Cheque No", "Debit", "Credit", "Balance", "UPI/DR/633512345601/NOOR STORE/JAKA", "CASH DEPOSIT", "ACCOUNT NO 0011223344"]
    shared = struct.pack("<II", 9, 9) + b"".join(struct.pack("<HB", len(t), 0) + t.encode() for t in texts)
    cut = shared.index(b"STORE/JAKA")
    rest = shared[cut:]
    first, second = shared[:cut], b"\1" + rest[:10].decode().encode("utf-16-le") + rest[10:]
    book = record(0x809, struct.pack("<HHHH", 0x600, 5, 0, 0)) + record(0x22, struct.pack("<H", from_1904)) + record(0x41E, struct.pack("<HHB", 170, 10, 0) + b"dd\\-mm\\-yy")
    book += b"".join(record(0xE0, struct.pack("<HH", 0, code) + b"\0" * 16) for code in (0, 170, 4))
    end = record(0xFC, first) + record(0x3C, second) + record(0x0A)
    place = len(book) + len(record(0x85, b"\0" * 14)) + len(end)
    book += record(0x85, struct.pack("<IHBB", place, 0, 6, 0) + b"Sheet1") + end

    def number(kind, row, col, style, v): return record(kind, struct.pack("<HHH", row, col, style) + (struct.pack("<d", v) if kind == 0x203 else v))
    def small(v): return struct.pack("<I", v << 2 | 3)  # whole number of paise, squeezed
    sheet = record(0x809, struct.pack("<HHHH", 0x600, 0x10, 0, 0)) + record(0xFD, struct.pack("<HHHI", 0, 0, 0, 8))
    sheet += b"".join(record(0xFD, struct.pack("<HHHI", 2, c, 0, c)) for c in range(6))
    day = 46357 - 1462 * from_1904  # 1 Dec 2026
    sheet += number(0x203, 3, 0, 1, day) + record(0xFD, struct.pack("<HHHI", 3, 1, 0, 6)) + number(0x27E, 3, 3, 2, small(25050)) + number(0x203, 3, 5, 2, 749.5)
    sheet += number(0x203, 4, 0, 1, day + 1) + record(0xFD, struct.pack("<HHHI", 4, 1, 0, 7)) + record(0xBD, struct.pack("<HH", 4, 4) + struct.pack("<H", 2) + small(100000) + struct.pack("<H", 2) + small(174950) + struct.pack("<H", 5))
    sheet += number(0x203, 5, 0, 1, day + 2) + record(0x06, struct.pack("<HHH", 5, 1, 0) + b"\0" * 6 + b"\xff\xff" + b"\0" * 6) + record(0x207, struct.pack("<HB", 11, 0) + b"SMS CHARGES")
    sheet += number(0x27E, 5, 3, 2, small(1770)) + record(0x06, struct.pack("<HHH", 5, 5, 2) + struct.pack("<d", 1731.8) + b"\0" * 6) + record(0x0A)
    return ole({"Workbook": book + sheet})


def words(*lines, high=14):
    """A page as scan.run() gives it: (place from the left, text) with 10 dots to a letter, lines 20 apart."""
    out = []
    for n, line in enumerate(lines):
        for x, text in line:
            for w in text.split(" "):
                out.append([w, x, n * 20, len(w) * 10, high])
                x += len(w) * 10 + 10
    return {"width": 2000, "height": 2800, "words": out, "how": "text"}


def right(x, text):
    return x - len(text) * 10, text


class Statement(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)

    def read(self, data, **more):
        path = os.path.join(self.dir.name, "file.bin")
        with open(path, "wb") as f:
            f.write(data.encode() if isinstance(data, str) else data)
        return statement.read(path, **more)

    def pages(self, *pages, how="text", **more):
        with mock.patch("scan.run", lambda *a, **k: {"pages": [{**p, "how": how} for p in pages]}):
            return self.read(b"%PDF-1.4", **more)

    def right(self, r, money=PAISE, checked=True):
        self.assertEqual(([(x["amount"], x["balance"]) for x in r["rows"]], r["checked"]), (money, checked), r["problems"])
        return r

    def fails(self, data, word, kind=statement.Problem, **more):
        with self.assertRaises(kind) as e:
            self.read(data, **more)
        self.assertIn(word, str(e.exception))
        return e.exception

    # ---- kinds of files
    def test_text_kinds(self):
        text = "\n\nStatement for,a made-up shop\nAccount No :,XXXXXXXX2626\n" + csv_of(ROWS) + "\nSTATEMENT SUMMARY\nOpening Balance,Dr Count,Cr Count,Debits,Credits,Closing Bal\n\"10,000.00\",2,1,\"4,500.25\",\"1,500.00\",\"6,999.75\"\n"
        for data in (text.encode("utf-8-sig"), text.encode("utf-16"), text.encode("utf-16-le"), text.replace("shop", "caf\xe9").encode("cp1252"), text.encode()):
            r = self.right(self.read(data))
            self.assertEqual((r["account"], r["opening"], r["closing"], r["problems"]), ("2626", 1000000, 699975, []))
        self.assertEqual([(x["date"], x["ref"]) for x in r["rows"]], [("2026-12-01", "633512345601"), ("2026-12-02", "N336261234567"), ("2026-12-02", "000457")])
        self.right(self.read(csv_of(ROWS, "Date,Transaction Reference,Ref.No./Chq.No.,Value Dt,Debit,Credit,Balance")))  # SBI's emailed statement
        plain = [[c.replace(",", "") for c in x] for x in ROWS]
        self.assertEqual(self.right(self.read("\n".join(",".join('="%s"' % c if n == 2 else c for n, c in enumerate(x)) for x in [HEAD.split(","), *plain])))["rows"][2]["ref"], "000457")
        for mark in "\t;|":
            self.right(self.read("\n".join(mark.join(x) for x in [HEAD.split(","), *plain])))
        self.right(self.read("\n".join("  ".join(c.rjust(w) if n > 3 else c.ljust(w) for n, (c, w) in enumerate(zip(x, (9, 66, 17, 9, 16, 13, 16)))) for x in [HEAD.split(","), *ROWS])))

    def test_unquoted_comma(self):
        self.right(self.read("\n".join(",".join(c.replace(",", "") if n != 1 else c for n, c in enumerate(x)) for x in [HEAD.split(","), *ROWS])))

    def test_lone_quote_mark(self):
        rows = csv_of(ROWS).splitlines()
        r = self.right(self.read("\n".join([*rows, '03/12/26,"GALAXY,,,999.75,,6000.00', "04/12/26,HILAL,,,1000.00,,5000.00"])), [*PAISE, (-99975, 600000), (-100000, 500000)])
        self.assertEqual(r["problems"], [])

    def test_web_table_named_xls(self):
        head = "".join(f"<th>{c}</th>" for c in HEAD.split(","))
        body = "".join("<tr>" + "".join(f"<td nowrap>{c.replace('-NETBANK', '<br>-NETBANK')}&nbsp;</td>" for c in r) + "</tr>" for r in ROWS)
        r = self.right(self.read(f"<html><style>td {{x}}</style><!-- <tr><td>no</td></tr> --><table><tr><td colspan=7>Account No : 0011222626</td></tr><tr>{head}</tr>{body}</table></html>"))
        self.assertEqual((r["account"], r["rows"][1]["text"]), ("2626", "NEFT DR-SBIN0001234-GALAXY TRADERS -NETBANK, MUM-N336261234567"))

    def test_xlsx(self):
        path = os.path.join(self.dir.name, "made.xlsx")
        columns = [("Txn Date", "date"), ("Description", "text"), ("Ref No./Cheque No.", "text"), ("Debit", "money"), ("Credit", "money"), ("Balance", "money")]
        rows = [["2026-12-01", "BY TRANSFER-NEFT*JAKA0000001*N336261234567*NOOR STORE--", "", None, 150000, 1150000], ["2026-12-02", "ATM WDL", "", 400000, None, 750000], ["2026-12-03", "TO TRANSFER", "", 50025, None, 699975]]
        xlsx.write(path, [{"name": "Statement", "title": "Made-up bank", "subtitle": "", "banner": "", "sections": [{"title": "", "columns": columns, "rows": rows, "total": None}], "notes": []}])
        r = self.right(statement.read(path))
        self.assertEqual([x["date"] for x in r["rows"]], ["2026-12-01", "2026-12-02", "2026-12-03"])

    def test_xlsx_with_shared_texts_and_1904_days(self):
        texts = ["Date", "Particulars", "Withdrawals", "Deposits", "Balance", "NOOR <STORE>"]
        cell = {c: f'<c r="{l}1" t="s"><v>{n}</v></c>' for n, (l, c) in enumerate(zip("ABCDE", texts))}
        row = '<row><c r="A{0}" s="1"><v>{1}</v></c><c r="B{0}" t="s"><v>5</v></c><c r="D{0}"><v>1500</v></c><c r="E{0}"><v>{2}</v></c></row>'
        data = {"xl/workbook.xml": '<workbook xmlns:r="r"><workbookPr date1904="1"/><sheets><sheet name="a" r:id="i"/></sheets></workbook>', "xl/_rels/workbook.xml.rels": '<R><Relationship Id="i" Target="worksheets/s.xml"/></R>',
                "xl/sharedStrings.xml": "<sst>" + "".join(f"<si><r><t>{t[:3]}</t></r><r><t>{t[3:]}</t></r></si>".replace("<STORE>", "&lt;STORE&gt;") for t in texts) + "</sst>", "xl/styles.xml": '<s><numFmts><numFmt numFmtId="170" formatCode="dd\\-mmm\\-yy"/></numFmts><cellXfs><xf numFmtId="0"/><xf numFmtId="170"/></cellXfs></s>',
                "xl/worksheets/s.xml": "<worksheet><sheetData><row>" + "".join(cell.values()) + "</row>" + row.format(2, 44895, "1500.0000000000002") + row.format(3, 44896, 3000) + "</sheetData></worksheet>"}
        f = io.BytesIO()
        with zipfile.ZipFile(f, "w") as z:
            for name, text in data.items():
                z.writestr(name, text)
        r = self.right(self.read(f.getvalue()), [(150000, 150000), (150000, 300000)])
        self.assertEqual([(x["date"], x["text"]) for x in r["rows"]], [("2026-12-01", "NOOR <STORE>"), ("2026-12-02", "NOOR <STORE>")])

    def test_old_xls(self):
        for from_1904 in (0, 1):
            r = self.right(self.read(old_xls(from_1904)), [(-25050, 74950), (100000, 174950), (-1770, 173180)])
            self.assertEqual([(x["date"], x["text"], x["ref"]) for x in r["rows"]], [("2026-12-01", "UPI/DR/633512345601/NOOR STORE/JAKA", "633512345601"), ("2026-12-02", "CASH DEPOSIT", ""), ("2026-12-03", "SMS CHARGES", "")])
            self.assertEqual(r["account"], "3344")

    # ---- PDF
    def test_pdf(self):
        head = [(0, "Date"), (120, "Narration"), (640, "Chq./Ref.No."), right(1000, "Withdrawal Amt."), right(1160, "Deposit Amt."), right(1340, "Closing Balance")]
        def row(y, text, ref, out, into, left): return [(0, y), (120, text), (640, ref), right(1000, out), right(1160, into), right(1340, left)]
        one = words([(0, "Account No : 0011222626")], head, row("01/12/26", "UPI-NOOR STORE-NOOR@YBL-JAKA0000001-633512345", "0000633512345601", "", "1,500.00", "11,500.00"), [(120, "601-BILL 7")],
                    row("02/12/26", "NEFT DR-SBIN0001234-GALAXY TRADERS", "N336261234567", "4,000.00", "", "7,500.00"), [], [], [], [(300, "Page No : 1")])
        two = words(row("02/12/26", "CHQ PAID-MICR CTS-KO-HILAL AGENCIES", "0000000000000457", "500.25", "", "6,999.75"), [], [], [(300, "This is a computer generated statement")])
        r = self.right(self.pages(one, two))
        self.assertEqual([x["text"] for x in r["rows"]], ["UPI-NOOR STORE-NOOR@YBL-JAKA0000001-633512345601-BILL 7", "NEFT DR-SBIN0001234-GALAXY TRADERS", "CHQ PAID-MICR CTS-KO-HILAL AGENCIES"])
        self.assertEqual((r["account"], r["problems"]), ("2626", []))
        self.right(self.pages(one, two, how="ocr"))
        with self.assertRaisesRegex(statement.Problem, "scan"):
            self.pages(one, words(row("02/12/26", "CHQ PAID", "", "500.25", "", "6,989.75")), how="ocr")

    def test_pdf_with_text_above_and_below_the_day(self):
        head = [(0, "Txn Date"), (120, "Description"), right(900, "Debit"), right(1060, "Credit"), right(1240, "Balance")]
        lines, left = [head], 1000000
        texts = [("BY TRANSFER FROM NOOR", "STORE"), ("BY TRANSFER FROM", "GALAXY TRADERS"), ("BY TRANSFER FROM HILAL", "AGENCIES"), ("UPI/DR/633512345601/NOORSTORESRINA", "GAR")]  # a word too long for a line is cut at its edge
        for n, (above, below) in enumerate(texts, 1):
            left += n * 10000
            lines += [[], [(120, above)], [(0, f"0{n} Dec 2026"), right(1060, f"{n}00.00"), right(1240, f"{left // 100}.00Cr")], [(120, below)]]
        r = self.pages(words(*lines))
        self.assertEqual([x["text"] for x in r["rows"]], ["BY TRANSFER FROM NOOR STORE", "BY TRANSFER FROM GALAXY TRADERS", "BY TRANSFER FROM HILAL AGENCIES", "UPI/DR/633512345601/NOORSTORESRINAGAR"])
        self.assertTrue(r["checked"])

    def test_pdf_with_lines_close_to_the_table(self):
        """The period stands right above the headings, and a sentence right below the last row."""
        head = [(0, "Txn Date"), (150, "Value Date"), (400, "Particulars"), right(860, "Withdrawals"), right(1100, "Deposits"), right(1400, "Balance")]
        def row(day, text, out, into, left): return [(0, day), (150, day), (400, text), right(860, out), right(1100, into), right(1400, left)]
        r = self.pages(words([(0, "Statement from 01-12-2026 to 31-12-2026")], head, [(400, "OPENING"), right(1400, "10,000.00Cr")], [(400, "BALANCE")], [], row("01-12-2026", "NOOR", "", "5.00", "10,005.00Cr"),
                             row("02-12-2026", "GALAXY", "4.00", "", "10,001.00Cr"), [(0, "Unless-the-constituent-notifies-the-bank-immediately-of-any-discrepancy-found-by-him-in-this-stat ement-of-account-it-is-correct")]))
        self.right(r, [(500, 1000500), (-400, 1000100)])
        self.assertEqual(([x["text"] for x in r["rows"]], r["opening"], r["problems"]), (["NOOR", "GALAXY"], 1000000, []))

    def test_pdf_with_number_and_two_days_in_one_cell(self):
        head = [(0, "Sl Txn Date Value Date"), (300, "Description"), right(900, "Debit"), right(1060, "Credit"), right(1240, "Balance")]
        rows = [[(0, f"{n} 0{n}-12-2026 0{n}-12-2026"), (300, "NOOR STORE"), right(900, x[4]), right(1060, x[5]), right(1240, x[6])] for n, x in enumerate(ROWS, 1)]
        self.assertEqual([x["date"] for x in self.right(self.pages(words(head, *rows)))["rows"]], ["2026-12-01", "2026-12-02", "2026-12-03"])

    def test_pdf_page_that_begins_with_text_above_the_day(self):
        """The first line under the heading is no third line of the heading, and the end of the payment before stays with it."""
        head = [(0, "Date"), (120, "Particulars"), right(740, "Withdrawals"), right(1000, "Deposits"), right(1290, "Balance")]
        def row(n, above, below): return [[], [(120, above)], [(0, ROWS[n][0]), right(740, ROWS[n][4]), right(1000, ROWS[n][5]), right(1290, ROWS[n][6])], [(120, below)]]
        r = self.right(self.pages(words(head, *row(0, "CASH DEPOSIT", "SELF"), *row(1, "NEFT GALAXY", "TRADERS")[:3]), words(head, [(120, "TRADERS")], *row(2, "CHQ PAID TO HILAL", "AGENCIES"))))
        self.assertEqual([x["text"] for x in r["rows"]], ["CASH DEPOSIT SELF", "NEFT GALAXY TRADERS", "CHQ PAID TO HILAL AGENCIES"])

    def test_pdf_letters_that_hang_below_the_line(self):
        """Clg is taller than a number, but the day half a line further down doesn't stand beside it."""
        def at(y, h, *cells): return [[t, x, y, len(t) * 10, h] for x, t in cells]
        lines = at(0, 28, (0, "Date"), (300, "Particulars"), (700, "Withdrawals"), (900, "Deposits"), (1100, "Balance"))
        for n, x in enumerate(ROWS):
            lines += at(100 + 120 * n, 38, (300, "Clg")) + at(122 + 120 * n, 30, (0, x[0])) + at(125 + 120 * n, 34, (700, x[4] or "-"), (900, x[5] or "-"), (1100, x[6])) + at(147 + 120 * n, 28, (300, "633512"))
        r = self.right(self.pages({"words": lines}))
        self.assertEqual([x["date"] for x in r["rows"]], ["2026-12-01", "2026-12-02", "2026-12-02"])

    def test_pdf_with_headings_nobody_knows(self):
        def row(r): return [(0, r[0]), (120, r[1].replace("  ", " ")), right(900, r[4]), right(1100, r[5]), right(1300, r[6])]
        page = words([(0, "Aa"), (120, "Bb"), right(900, "Cc"), right(1100, "Dd"), right(1300, "Ee")], *map(row, [*ROWS, ROWS[0][:4] + ["", "1.00", "7,000.75"]]))
        with self.assertRaises(statement.Unknown) as e:
            self.pages(page)
        start = next(i for i, r in enumerate(e.exception.table) if r[0] == "01/12/26")
        self.right(self.pages(page, columns={"start": start, "date": 0, "text": 1, "out": 2, "in": 3, "balance": 4}), [*PAISE, (100, 700075)])

    def test_pdf_line_without_a_day(self):
        """It stands far below the last payment. It is a payment where every day has its balance beside it, and told in any case."""
        head = [(0, "Date"), (120, "Particulars"), right(740, "Withdrawals"), right(1000, "Deposits"), right(1290, "Balance")]
        def page(rows): return words(head, *([(0, r[0]), (120, "NOOR"), right(740, r[4]), right(1000, r[5]), right(1290, r[6])] for r in rows), [], [], [], [], [], [(120, "GALAXY"), right(740, "999.75"), right(1290, "6,000.00")])
        r = self.right(self.pages(page(ROWS)), [*PAISE, (-99975, 600000)])
        self.assertIn("it was given the day of the row above it: GALAXY", r["problems"][0])
        r = self.right(self.pages(page([ROWS[0], [*ROWS[1][:6], ""], ROWS[2]])), [PAISE[0], (-400000, None), PAISE[2]])
        self.assertIn("looks like a payment without a day, so it was left out: GALAXY", r["problems"][0])

    def test_real_pdf(self):
        lines = [((40, "Date"), (120, "Particulars"), (330, "Withdrawals"), (420, "Deposits"), (500, "Balance"))] + [((40, r[0]), (120, "NOOR STORE"), (330, r[4]), (420, r[5]), (500, r[6])) for r in ROWS]
        text = b"BT /F1 9 Tf " + b"".join(b"1 0 0 1 %d %d Tm (%s) Tj " % (x, 700 - 14 * n, t.encode()) for n, line in enumerate(lines) for x, t in line if t) + b"ET"
        parts = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>", b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>", b"<</Length %d>>stream\n%s\nendstream" % (len(text), text), b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
        r = self.right(self.read(b"%PDF-1.4\n" + b"".join(b"%d 0 obj %s endobj\n" % (n, p) for n, p in enumerate(parts, 1)) + b"trailer <</Root 1 0 R/Size 6>>\n%%EOF"))
        self.assertEqual([x["text"] for x in r["rows"]], ["NOOR STORE"] * 3)

    def test_locked_pdf(self):
        with mock.patch("scan.run", lambda *a, **k: {"error": "This PDF is locked. Type its password.", "password": True}):
            self.assertTrue(self.fails(b"%PDF-1.4", "password").password_needed)

    # ---- layouts
    def test_jk_bank(self):
        """The two layouts its uploaded statements are described with. No real file was at hand."""
        a = "Date,Particulars,Withdrawals,Deposits,Balance\n,B/F,,,11184.00Cr\n01-12-2026,UPI/JAKA/633512345601/DR/NOOR STORE,184.00,,11000.00Cr\n02-12-2026,mTFR/9000000001/HILAL,,500.00,11500.00Cr\n,Page Total,184.00,500.00,\nDate,Particulars,Withdrawals,Deposits,Balance\n,B/F,,,11500.00Cr\n03-12-2026,CHRGS/SWT,23.60,,11476.40Cr\n,Grand Total,207.60,500.00,11476.40Cr\n"
        r = self.right(self.read(a), [(-18400, 1100000), (50000, 1150000), (-2360, 1147640)])
        self.assertEqual((r["opening"], r["closing"], r["problems"]), (1118400, 1147640, []))
        b = "Sl No,Txn Date,Description,Cheque No,Withdrawal,Deposits,Balance\n1,01-Dec-2026 10:20,TO CASH,,\"5,000.00\",0.00,\"45,000.00Dr\"\n2,02-Dec-2026,BY CLG,123456,-,\"60,000.00\",\"15,000.00Cr\"\n"
        r = self.right(self.read(b), [(-500000, -4500000), (6000000, 1500000)])
        self.assertEqual((r["opening"], r["rows"][1]["ref"]), (-4000000, "123456"))

    def test_marks_brackets_and_signs(self):
        for rows, head in ((("1500.00 CR,11500.00 CR", "4000.00 DR,7500.00 CR", "500.25 DR,6999.75 CR"), "Amount,Balance"), (("1500.00,11500", '"(4,000.00)",7500', "(500.25),6999.75"), "Amount (INR),Balance"), (("1500.00,11500", "4000.00-,7500", "-500.25,6999.75"), "Transaction Amount,Balance"),
                           (("1500.00,CR,11500,CR", "4000.00,DR,7500,CR", "500.25,DR,6999.75,CR"), "Amount,Dr / Cr,Balance,Dr / Cr"), (("CR,1500.00,11500", "DR,4000.00,7500", "DR,500.25,6999.75"), "Type,Amount,Balance"), (("₹1500.00,11500", "Rs. 4000.00 (Dr),7500", "500.25(Dr),6999.75"), "Amount,Balance")):
            self.right(self.read(f"Date,Remarks,{head}\n" + "\n".join(f"0{n}/12/2026,NOOR STORE,{r}" for n, r in enumerate(rows, 1))))

    def test_one_amount_and_no_sign(self):
        text = "Date,Remarks,Amount,Balance\n01/12/2026,BY NOOR,1500.00,11500\n02/12/2026,GALAXY,4000.00,7500\n03/12/2026,HILAL,500.25,6999.75\n"
        self.right(self.read(text))
        r = self.right(self.read(text.replace("BY NOOR", "NOOR")), [(-150000, 1150000), *PAISE[1:]], False)
        self.assertIn("doesn't say if this was money in or out", r["problems"][0])
        self.fails(text.replace(",Balance", ",Note").replace("11500", "a").replace("7500", "b").replace("6999.75", "c"), "money in", statement.Unknown)

    def test_overdrawn_balance_without_a_mark(self):
        text = "Date,Particulars,Debit,Credit,Balance\n01/12/2026,GALAXY,500.00,,10500.00\n02/12/2026,NOOR,,1500.00,9000.00\n03/12/2026,HILAL,2000.00,,11000.00\n"
        for above, notes in (("Overdraft account\n", 0), ("", 1)):
            r = self.right(self.read(above + text), [(-50000, -1050000), (150000, -900000), (-200000, -1100000)])
            self.assertEqual((r["opening"], r["closing"], len(r["problems"])), (-1000000, -1100000, notes))

    # ---- order and proof
    def test_newest_first_and_order_within_a_day(self):
        self.right(self.read(csv_of(ROWS[::-1])))
        self.right(self.read(csv_of([ROWS[0], ROWS[2], ROWS[1]])))
        three = [["03/12/26", "GALAXY", "", "", "999.75", "", "6,000.00"], ["03/12/26", "HILAL", "", "", "", "1.00", "6,001.00"], ["03/12/26", "NOOR", "", "", "", "2.00", "6,003.00"]]
        self.right(self.read(csv_of([three[1], three[2], three[0], *ROWS])), [*PAISE, (-99975, 600000), (100, 600100), (200, 600300)])

    def test_days_out_of_order(self):
        """An Excel set to the American order turns 1 December into 12 January."""
        r = self.right(self.read(csv_of([ROWS[0], ["2026-02-12", *ROWS[1][1:]], ROWS[2]])))
        self.assertIn("NEFT DR-SBIN0001234-GALAXY TRADERS-NETBANK...", r["problems"][0])
        self.assertIn("mixed up day and month", r["problems"][0])

    def test_day_drawn_in_pieces_or_after_a_number(self):
        self.assertEqual([statement.date(x) for x in ("1 1-12-2026", "1 01-12-2026", "7 11-12-26 12-12-26", "12 1 Dec 2026")], ["2026-12-11", "2026-12-01", "2026-12-11", ""])

    def test_day_outside_the_period(self):
        text = "Statement from 01-12-2026 to 31-12-2026\n" + csv_of(ROWS)
        self.assertEqual(self.right(self.read(text))["problems"], [])
        r = self.right(self.read(text.replace("01/12/26,UPI", "01/12/25,UPI")))
        self.assertIn("1 Dec 2025, UPI-NOOR STORE-NOOR@YBL-JAKA0000001-633512..., Rs 1,500.00 in: its day is not between 1 Dec 2026 and 31 Dec 2026", r["problems"][0])

    def test_row_without_a_day(self):
        rows = [ROWS[0], ["", *ROWS[1][1:]], ["", *ROWS[2][1:]]]
        self.assertEqual(self.right(self.read(csv_of(rows)))["problems"], [])  # the bank prints a day once
        r = self.right(self.read(csv_of([*ROWS, ["", "GALAXY", "", "", "999.75", "", "6,000.00"]])), [*PAISE, (-99975, 600000)])
        self.assertIn("it was given the day of the row above it: GALAXY", r["problems"][0])

    def test_swapped_columns(self):
        r = self.right(self.read(csv_of(ROWS, HEAD.replace("Withdrawal", "X").replace("Deposit", "Withdrawal").replace("X", "Deposit"))))
        self.assertIn("were turned", r["problems"][0])
        r = self.read(csv_of([*ROWS, ["03/12/26", "GALAXY", "", "", "10.00", "", "5.00"]], HEAD.replace("Withdrawal", "X").replace("Deposit", "Withdrawal").replace("X", "Deposit")))
        self.assertFalse(r["checked"])  # one row still doesn't fit, so nothing was turned
        self.assertEqual(r["rows"][0]["amount"], -150000)

    def test_wrong_balance_and_missing_row(self):
        r = self.read(csv_of([ROWS[0], ROWS[2]]))
        self.assertEqual((r["checked"], len(r["problems"])), (False, 1))
        self.assertIn("2 Dec 2026, CHQ PAID-MICR CTS-KO-HILAL AGENCIES, Rs 500.25 out: the balance should be Rs 10,999.75 here, but the statement says Rs 6,999.75.", r["problems"][0])
        r = self.read(csv_of(ROWS) + "Closing Balance,,,,,,\"6,000.00\"\n")
        self.assertIn("closes at Rs 6,000.00, but its rows end at Rs 6,999.75", r["problems"][0])

    def test_no_row_is_dropped_in_silence(self):
        bad = [["31/11/26", "NOOR", "", "", "", "5.00", "7,004.75"], ["03/12/26", "HILAL", "", "", "abc", "", "6,000.00"], ["04/12/26", "GALAXY", "", "", "", "", ""]]
        r = self.right(self.read(csv_of(ROWS + bad)))
        self.assertEqual([p.partition(":")[0] for p in r["problems"]], ["This row has no day that can be read, so it was left out", "This row has no amount that can be read, so it was left out"])
        r = self.read(csv_of([*ROWS, ["03/12/26", "GALAXY", "", "", "10,00", "", "6,989.75"]]))
        self.assertIn("no amount that can be read", r["problems"][0])  # 10.00 with the wrong mark is not a thousand
        many = self.read(csv_of([[*r[:6], "1.00"] for r in ROWS * 20]))
        self.assertEqual((len(many["problems"]), many["checked"]), (31, False))

    def test_no_balance_and_one_row(self):
        self.assertIn("no running balance", self.read("Date,Details,Debit,Credit\n01/12/2026,NOOR,5,\n")["problems"][0])
        r = self.read(csv_of(ROWS[:1]))
        self.assertEqual((r["checked"], len(r["problems"])), (False, 1))
        self.assertTrue(self.read("Opening Balance,10000.00\n" + csv_of(ROWS[:1]))["checked"])

    def test_two_accounts_in_one_file(self):
        r = self.right(self.read("Account No,1111112626\n" + csv_of(ROWS) + "Account No,3333334444\n" + csv_of(ROWS)))
        self.assertIn("4444", r["problems"][0])

    def test_long_narration_in_the_next_row(self):
        self.assertEqual(self.read(csv_of([ROWS[0], ["", "PAID TO A/C NO 99887766"], *ROWS[1:]]))["rows"][0]["text"], ROWS[0][1] + " PAID TO A/C NO 99887766")

    # ---- the user points at the columns
    def test_columns_from_the_user(self):
        text = "Made-up bank\n" + csv_of(ROWS, "When,What,No,Other,A,B,C")
        e = self.fails(text, "Show which column is which", statement.Unknown)
        start = next(i for i, r in enumerate(e.table) if r[0] == "01/12/26")
        self.right(self.read(text, columns={"start": start, "date": 0, "text": 1, "ref": 2, "out": 4, "in": 5}))
        r = self.right(self.read(text, columns={"start": start, "date": 0, "text": 1, "ref": None, "out": 5, "in": 4}))
        self.assertIn("were turned", r["problems"][0])
        far = "\n".join(["note"] * 50) + "\n" + "When,What,A,S,C\n01/12/2026,NOOR,1500.00,C,11500.00\n02/12/2026,HILAL,4000.00,D,7500.00\n"
        e = self.fails(far, "Show which", statement.Unknown)
        self.assertLessEqual(len(e.table), 30)
        start = next(i for i, r in enumerate(e.table) if r[0] == "01/12/2026")
        self.right(self.read(far, columns={"start": start, "date": 0, "text": 1, "amount": 2, "side": 3, "balance": 4}), PAISE[:2])
        for wrong in ({"start": 0, "date": 0, "text": 1}, {"start": "x"}, {"start": -5, "date": 0, "text": 1, "out": 4, "in": 5}, [1]):
            self.fails(text, "Choose the columns", columns=wrong)

    # ---- damaged and hostile files
    def test_not_a_statement(self):
        for data in (b"", b"hello", b"\0\1\2" * 500, b"\x89PNG", os.urandom(5000), b"Name,Phone\nNOOR,9000000001\n", b"<html><table><tr><td>1"):
            with self.assertRaises(statement.Problem):
                self.read(data)
        self.fails(ole({"EncryptedPackage": b"x", "EncryptionInfo": b"x"}), "without the password")

    def test_damaged_old_xls(self):
        good = old_xls()
        for size in range(0, len(good), 97):
            try:
                self.read(good[:size])
            except statement.Problem:
                pass
        loop = bytearray(good)
        struct.pack_into("<I", loop, 512 + 4 * 1, 1)  # the first sector of the book leads to itself
        self.fails(bytes(loop), "damaged")
        struct.pack_into("<II", loop, 68, 3, 1)  # the list of tables leads into the book
        self.fails(bytes(loop), "damaged")

    def test_hostile_xlsx(self):
        def pack(sheet, book='<workbook xmlns:r="r"><sheets><sheet name="a" r:id="i"/></sheets></workbook>'):
            f = io.BytesIO()
            with zipfile.ZipFile(f, "w", zipfile.ZIP_DEFLATED) as z:
                for name, text in (("xl/workbook.xml", book), ("xl/_rels/workbook.xml.rels", '<R><Relationship Id="i" Target="worksheets/s.xml"/></R>'), ("xl/worksheets/s.xml", sheet)):
                    z.writestr(name, text)
            return f.getvalue()
        self.fails(pack(b"<a>" + b" " * 26_000_000), "too big")
        self.fails(pack('<!DOCTYPE a [<!ENTITY b "bb"><!ENTITY c "&b;&b;">]><a>&c;</a>'), "damaged")
        self.fails(pack("<worksheet><row>"), "damaged")
        self.fails(pack('<worksheet><row><c t="s"><v>9</v></c></row></worksheet>'), "damaged")
        self.fails(pack("<worksheet/>")[:-30], "damaged")
        long = '<row><c t="inlineStr"><is>' + "<t>x</t>" * 50_000 + "</is></c></row>"
        self.fails(pack("<worksheet>" + long + "</worksheet>"), "No list")

    def test_hostile_text(self):
        self.fails("1\n" * 200_000, "too big")
        self.fails(csv_of(ROWS * 7000), "too big")
        self.fails(b"x" * 26_000_000, "too big")
        self.fails("<html><" + "a" * 5_000_000, "No list")
        r = self.read(csv_of([ROWS[0], ["02/12/26", '=cmd|" /C calc"!A0', "", "", "4000.00", "", "7500.00"], ROWS[2]]))
        self.assertEqual(len(r["rows"]), 3)

    # ---- narrations
    def test_party(self):
        for text, name in (("UPI/JAKA/633512345601/DR/NOOR STORE", "Noor Store"), ("UPI/CR/633512345601/NOOR STOR/SBIN", "Noor Stor"), ("mTFR/9000000001/HILAL AHMAD", "Hilal Ahmad"), ("UPI-NOOR STORE-NOOR@YBL-JAKA0000001-633512345601-BILL", "Noor Store"),
                           ("UPI/633512345601/Bill 7/noorstore@okicici/ICICI Bank", "noorstore"), ("UPI/633512345601/Bill/9000000001@ybl/JK Bank", ""), ("UPI/P2M/633512345601/NOOR STORE/YES BANK/Bill", "Noor Store"), ("UPI IN/633512345601/noor@okaxis/NOOR STORE", "Noor Store"), ("UPI/NOOR STORE/633512345601/Bill", "Noor Store"),
                           ("TO TRANSFER-UPI/DR/633512345601/NOOR S/JAKA/noor@okaxis/Bill--", "Noor S"), ("BY TRANSFER-NEFT*JAKA0000001*N336261234567*GALAXY TRADERS--", "Galaxy Traders"), ("NEFT CR-JAKA0000001-GALAXY TRADERS-MY SHOP-N336261234567", "Galaxy Traders"), ("NEFT-JAKAN336261234567-GALAXY TRADERS", "Galaxy Traders"),
                           ("NEFT:GALAXY TRADERS JAKAN336261234567", "Galaxy Traders"), ("RTGS/JAKAR52026120112345678/GALAXY TRADERS/SBI", "Galaxy Traders"), ("MMT/IMPS/633512345601/Freight/HILAL LOGISTICS/JAKA0000001", "Hilal Logistics"), ("IMPS-633512345601-HILAL AHMAD-JAKA-XXXXXXX1234-ADVANCE", "Hilal Ahmad"),
                           ("50100012345678-TPT-RENT DEC-HILAL AHMAD", "Hilal Ahmad"), ("BIL/INFT/EDC1234567/advance/ HILAL AHMAD", "Hilal Ahmad"), ("CHQ PAID-MICR CTS-KO-HILAL AGENCIES", "Hilal Agencies"), ("HILAL AGENCIES-MICR INWARD CLG (CTS)", "Hilal Agencies"), ("By Clg/000459/HILAL AGENCIES", "Hilal Agencies"),
                           ("POS 416021XXXXXX4321 HILAL STORES POS DEBIT", "Hilal Stores"), ("ACH D- TP ACH HILAL FINANCE-4567890", "Hilal Finance"), ("CHQ DEP - MICR CTS - SRINAGAR - 000123", ""), ("TO CLEARING-CHEQUE 000123", ""), ("BY CASH", ""), ("ATM WDL ATM CASH 3591 LAL CHOWK", ""), ("SMS CHARGES FOR DEC", ""), ("INT.PD:01-07-2026 TO 30-09-2026", ""), ("RENT FOR DECEMBER", ""), ("", "")):
            self.assertEqual(statement.party(text), name, text)

    def test_sort(self):
        for text, amount, sort in (("SMS CHARGES FOR DEC", -1, "charges"), ("CHRGS/SWT", -1, "charges"), (".IMPS P2A CHARGES 633512345601 INCL GST", -1, "charges"), ("DEBIT-ATMCard AMC 4591XXXX1234", -1, "charges"), ("MIN BAL CHGS", -1, "charges"), ("CGST ON CHARGES", -1, "charges"), ("REVERSAL OF SMS CHARGES", 1, "charges"),
                                   ("INT.PD:01-07-2026 TO 30-09-2026", 1, "interest"), ("CREDIT INTEREST", 1, "interest"), ("INTEREST ON CASH CREDIT", -1, "interest"), ("ATM WDL ATM CASH 3591", -1, "cash"), ("ATW-416021XXXXXX4321-LAL CHOWK", -1, "cash"), ("BY CASH DEPOSIT", 1, "cash"), ("CWDR/123/0112261020", -1, "cash"), ("TO SELF", -1, "cash"),
                                   ("UPI/DR/633512345601/NOOR STORE/SBIN", -1, ""), ("UPI-NOOR STORE-NOOR@YBL-633512345601-CASH", -1, ""), ("GST PAYMENT DEC 2026 CHALLAN CIN 2612010000", -1, ""), ("NEFT-JAKAN336261234567-CASH AND CARRY", -1, ""), ("CASHBACK", 1, ""), ("NOOR STORE", 1, "")):
            self.assertEqual(statement.sort_of(text, amount), sort, text)


if __name__ == "__main__":
    unittest.main()
