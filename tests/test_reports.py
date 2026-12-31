"""Reports, the Excel writer and the CA pack. Made-up names, temporary folders. Run: python -m unittest tests.test_reports"""
import copy
import datetime as dt
import json
import os
import random
import re
import sys
import tempfile
import unittest
import zipfile
from decimal import Decimal
from xml.etree import ElementTree

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import pack  # noqa: E402
import reports  # noqa: E402
import xlsx  # noqa: E402
from books import Books  # noqa: E402
from flow import Flow  # noqa: E402

try:
    import openpyxl
except ImportError:
    openpyxl = None
with open(os.path.join(ROOT, "config.json"), encoding="utf-8") as _f:
    CFG = json.load(_f)
TODAY = dt.date(2026, 12, 26)
APRIL = ("2026-04-01", "2026-04-30")


def rs(text):
    return int((Decimal(text.replace(",", "")) * 100).to_integral_exact())


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.b = Books(copy.deepcopy(CFG), self.dir.name)
        self.f = Flow(self.b)

    def tearDown(self):
        self.b.db.close()
        self.dir.cleanup()

    def post(self, draft):
        card = self.f.card(draft)
        while "question" in card and card["question"]["ask"].startswith("stock"):
            self.f.answer(draft, card["question"]["ask"], {"choice": "yes"})
            card = self.f.card(draft)
        self.assertIn("preview", card, card.get("question"))
        self.assertEqual(card["preview"]["blocked"], [])
        self.f.confirm(draft, card["preview"]["hash"])
        return self.b.one("SELECT id FROM vouchers WHERE draft_id=?", draft)["id"]

    def entry(self, intent, date, party="", items=(), today=TODAY, **more):
        f = {"intent": intent, "party": party, "date": date, "gst_mode": "extra", "items": [dict(zip(("name", "qty", "unit", "price"), i)) for i in items], **more}
        return self.post(self.f.start("test", f, today, typed=True))

    def back(self, voucher, date, qty=None, today=TODAY):
        draft = self.f.start_reversal(voucher, "damaged", today)
        edits = {x["name"]: x["value"] for x in self.f.card(draft)["preview"]["edits"]}
        self.f.edit(draft, {**{k: qty if qty and k.startswith("back") else v for k, v in edits.items()}, "date": date})
        return self.post(draft)

    def run_(self, key, start="2026-04-01", end="2026-04-30", **more):
        r = reports.run(self.b, key, start, end, **more)
        self.assertEqual(list(r), ["key", "title", "period", "sections", "notes"])
        for s in r["sections"]:
            for row in s["rows"] + ([s["total"]] if s["total"] else []):
                self.assertEqual(len(row), len(s["columns"]), key)
                for v, (label, kind) in zip(row, s["columns"]):
                    self.assertIsInstance(v, {"text": str, "pct": str, "money": int, "qty": Decimal, "date": str}[kind] if v is not None else type(None), f"{key} {label}")
        return r["sections"]


def lines(section):
    return {r[0]: r[-1] for r in section["rows"]}


class ByHand(Base):
    """April 2026 worked out on paper. Pipe is 18%, rice is nil rated. Walnut Stores is in Delhi with a GSTIN, Galaxy is local without one.

    Pipe: 10 at 100 + 40 at 110 = 50 for 5,400, so 108 each. Sold 5, sold 10, 3 came back, 2 sold and undone, 5 went back to the vendor for 550.
    That leaves 33 worth 38 x 108 - 550 = 3,554. Rice: bought 100 for 4,000, sold 20, leaving 80 worth 3,200."""

    def setUp(self):
        super().setUp()
        b = self.b
        self.galaxy = b.add_party("Galaxy Traders", "01", "Lal Chowk, Srinagar")
        self.walnut = b.add_party("Walnut Stores", "07", "Karol Bagh, Delhi", "07BBBBB1111B1ZP")
        self.vendor = b.add_party("Delhi Pipes", "07", "Karol Bagh, Delhi", "07AAAAA0000A1Z4")
        b.add_party("Rice Farmer", "01", "Sopore")
        self.pipe, self.rice = b.add_item("PVC pipe", "nos"), b.add_item("Rice", "kg")
        b.set_tax(self.pipe, "3917", "18", "2017-07-01")
        b.set_tax(self.rice, "1006", "0", "2017-07-01")
        b.set_tax(b.add_item("Shawl", "nos"), "6214", "5", "2017-07-01")
        self.post(self.f.start_opening({"money": [{"account": "Cash", "amount": "10000"}], "parties": [{"name": "Galaxy Traders", "owes_me": "1000"},
                                                            {"name": "Delhi Pipes", "i_owe": "500"}],
                                        "items": [{"name": "PVC pipe", "qty": "10", "unit": "nos", "cost": "100"}]}, "2026-04-01", TODAY))
        bill = self.entry("purchase", "2026-04-05", "Delhi Pipes", [("PVC pipe", "40", "nos", "110")], bill_no="B-7")           # 4,400 + IGST 792 = 5,192
        self.entry("sale", "2026-04-10", "Galaxy Traders", [("PVC pipe", "5", "nos", "200")], discount="10")                     # 1,000 less 10% = 900 + 81 + 81 = 1,062
        far = self.entry("sale", "2026-04-12", "Walnut Stores", [("PVC pipe", "10", "nos", "200")])                              # 2,000 + IGST 360 = 2,360
        self.entry("purchase", "2026-04-13", "Rice Farmer", [("Rice", "100", "kg", "40")], bill_no="1", gst_mode="none")         # 4,000
        self.entry("sale", "2026-04-15", "Galaxy Traders", [("Rice", "20", "kg", "50")])                                         # 1,000, bill of supply
        self.back(far, "2026-04-20", "3")                                                                                        # 600 + IGST 108 = 708
        self.back(self.entry("sale", "2026-04-21", "Galaxy Traders", [("PVC pipe", "2", "nos", "150")]), "2026-04-22")           # 300 + 27 + 27 = 354, undone
        self.entry("expense", "2026-04-25", amount="300", account="Cash", category="Tea and refreshments", note="guests")
        self.entry("receipt", "2026-04-26", "Walnut Stores", amount="1000", account="Bank")
        self.entry("payment", "2026-04-27", "Delhi Pipes", amount="3000", account="Cash")
        self.back(bill, "2026-04-28", "5")                                                                                       # 550 + IGST 99 = 649

    def test_profit(self):
        goods, spent, result = self.run_("profit_loss")
        self.assertEqual(lines(goods), {"Sales": rs("4200"), "Less sales returns": -rs("900"), "Less opening stock": -rs("1000"), "Less purchases": -rs("8400"),
                                        "Add purchase returns": rs("550"), "Add closing stock": rs("6754")})
        self.assertEqual((goods["total"][1], lines(spent), result["total"][1]), (rs("1204"), {"Tea and refreshments": rs("300")}, rs("904")))
        [items] = self.run_("item_profit")
        self.assertEqual([r[2:] for r in items["rows"]], [[Decimal(12), rs("2300"), rs("1296"), rs("1004"), "43.7%"], [Decimal(20), rs("1000"), rs("800"), rs("200"), "20.0%"]])
        self.assertEqual(items["total"][3:6], [rs("3300"), rs("2096"), rs("1204")])

    def test_next_month_starts_from_the_old_stock_and_keeps_round_off(self):
        self.entry("sale", "2026-05-02", "Galaxy Traders", [("PVC pipe", "1", "nos", "99.99")])  # 99.99 + 9.00 + 9.00 = 117.99, rounded to 118
        goods, other, spent, result = self.run_("profit_loss", "2026-05-01", "2026-05-31")
        self.assertEqual([r[1] for r in goods["rows"]], [rs("99.99"), 0, -rs("6754"), 0, 0, rs("6646.30")])  # 6,754 less one pipe at 3,554 / 33 = 107.70
        self.assertEqual((lines(other), spent["rows"], result["total"][1]), ({"Round off": 1}, [], -rs("7.70")))

    def test_balance_sheet_and_trial_balance(self):
        have, owe, own, check = self.run_("balance_sheet", "", "2026-04-30")
        self.assertEqual(lines(have), {"Stock at average cost": rs("6754"), "Customers owe you (Debtors)": rs("3714"), "Bank": rs("1000"), "Cash": rs("6700"),
                                       "Input IGST": rs("693")})
        self.assertEqual(lines(owe), {"You owe vendors (Creditors)": rs("6043"), "Output CGST": rs("81"), "Output SGST": rs("81"), "Output IGST": rs("252")})
        self.assertEqual(lines(own), {"Opening balance": rs("11500"), "Profit this year, 2026-27": rs("904")})
        self.assertEqual([r[1] for r in check["rows"]] + [check["total"][1]], [rs("18861"), rs("18861"), 0])
        [t] = self.run_("trial_balance", "", "2026-04-30")
        self.assertEqual({r[0]: (r[2] or 0) - (r[3] or 0) for r in t["rows"]}, {
            "Bank": rs("1000"), "Cash": rs("6700"), "Debtors": rs("3714"), "Input IGST": rs("693"), "Opening stock": rs("1000"), "Creditors": -rs("6043"),
            "Output CGST": -rs("81"), "Output SGST": -rs("81"),
            "Output IGST": -rs("252"), "Opening balance": -rs("11500"), "Sales": -rs("3300"), "Purchases": rs("7850"), "Expense: Tea and refreshments": rs("300")})
        self.assertEqual(t["total"][2:], [rs("21257"), rs("21257")])

    def test_registers(self):
        [s] = self.run_("sales_register")
        self.assertEqual([(r[2], r[6], r[-1]) for r in s["rows"]], [("Tax invoice", rs("900"), rs("1062")), ("Tax invoice", rs("2000"), rs("2360")), ("Bill of supply",
                                                            rs("1000"), rs("1000")), ("Credit note", -rs("600"), -rs("708")),
                                                                   ("Tax invoice", rs("300"), rs("354")), ("Credit note", -rs("300"), -rs("354"))])
        self.assertEqual(s["total"], [None, "Total", None, None, None, None, rs("3300"), rs("81"), rs("81"), rs("252"), 0, rs("3714")])
        self.assertEqual(self.run_("purchase_register")[0]["total"][6:], [rs("7850"), 0, 0, rs("693"), 0, rs("8543")])
        self.assertEqual(len(self.run_("day_book")[0]["rows"]), 13)
        self.assertEqual([r[2:] for r in self.run_("expenses")[0]["rows"]], [[rs("300")]])
        self.assertEqual(self.run_("expenses")[1]["rows"][0][3:], ["Cash", "guests", rs("300")])

    def test_gst(self):
        heads = self.run_("gst_summary")[0]
        self.assertEqual([r[1:] for r in heads["rows"]], [[rs("81"), 0, rs("81")], [rs("81"), 0, rs("81")], [rs("252"), rs("693"), -rs("441")]])
        b2b, large, others, cdnr, cdnur, nil, hsn_b, hsn_c, issued = self.run_("gstr1")
        self.assertEqual(b2b["rows"], [["Walnut Stores", "07BBBBB1111B1ZP", "T/26-27/0002", "2026-04-12", rs("2360"), "07 Delhi", "18%", rs("2000"), 0, 0, rs("360")]])
        self.assertEqual((large["rows"], cdnur["rows"]), ([], []))
        self.assertEqual(others["rows"], [["01 Jammu and Kashmir", "18%", rs("900"), rs("81"), rs("81"), 0]])
        self.assertEqual(cdnr["rows"][0][2:], ["CN/26-27/0001", "2026-04-20", "T/26-27/0002", "2026-04-12", rs("708"), "07 Delhi", "18%", rs("600"), 0, 0, rs("108")])
        self.assertEqual(nil["rows"], [["Within the state, without GSTIN", rs("1000")]])
        self.assertEqual([r[:5] for r in hsn_b["rows"] + hsn_c["rows"]], [["3917", "NOS", Decimal(7), "18%", rs("1400")], ["1006", "KGS", Decimal(20), "0%", rs("1000")],
                                                            ["3917", "NOS", Decimal(5), "18%", rs("900")]])
        self.assertEqual(issued["rows"], [["Invoices", "T/26-27/0001", "T/26-27/0004", Decimal(4), Decimal(0)], ["Credit notes", "CN/26-27/0001", "CN/26-27/0002",
                                                            Decimal(2), Decimal(0)]])
        sales, away, inp = self.run_("gstr3b")
        self.assertEqual([r[1:] for r in sales["rows"]], [[rs("2300"), rs("81"), rs("81"), rs("252")], [rs("1000"), None, None, None]])
        self.assertEqual((away["rows"], inp["rows"][0][1:]), ([], [0, 0, rs("693")]))
        self.assertEqual([r[:5] for r in self.run_("hsn_summary")[1]["rows"]], [["1006", "KGS", Decimal(100), "0%", rs("4000")], ["3917", "NOS", Decimal(35), "18%", rs("3850")]])

    def test_large_interstate_sale_without_gstin(self):
        self.b.add_party("Delhi Buyer", "07", "Karol Bagh, Delhi")
        small = self.entry("sale", "2026-06-01", "Delhi Buyer", [("PVC pipe", "10", "nos", "8474.57")])  # 84,745.70 + 15,254.23 rounds to 1,00,000, not above the limit
        big = self.entry("sale", "2026-06-02", "Delhi Buyer", [("PVC pipe", "10", "nos", "9000")])       # 90,000 + 16,200 = 1,06,200
        self.back(big, "2026-06-03", "1")                                                                # 9,000 + 1,620, part of a large invoice
        self.back(small, "2026-06-04", "1")                                                              # 8,474.57 + 1,525.42, taken off the small sales
        b2b, large, others, cdnr, cdnur, *_ = self.run_("gstr1", "2026-06-01", "2026-06-30")
        self.assertEqual((b2b["rows"], cdnr["rows"]), ([], []))
        self.assertEqual([r[4:] for r in large["rows"]], [["07 Delhi", "18%", rs("90000"), 0, 0, rs("16200")]])
        self.assertEqual([r[7:] for r in cdnur["rows"]], [["18%", rs("9000"), 0, 0, rs("1620")]])
        self.assertEqual(others["rows"], [["07 Delhi", "18%", rs("76271.13"), 0, 0, rs("13728.81")]])
        self.assertEqual(self.run_("gstr3b", "2026-06-01", "2026-06-30")[1]["rows"], [["07 Delhi", rs("157271.13"), rs("28308.81")]])

    def test_ledgers(self):
        rows = self.run_("party_ledger", "2026-04-20", "2026-04-30", party=self.walnut)[0]
        self.assertEqual([r[4:] for r in rows["rows"]], [[None, None, rs("2360")], [None, rs("708"), rs("1652")], [None, rs("1000"), rs("652")]])
        self.assertEqual(rows["total"][4:], [0, rs("1708"), rs("652")])
        cash, bank = self.run_("cash_book", "2026-04-20", "2026-04-30")
        self.assertEqual((cash["title"], [r[-1] for r in cash["rows"]], cash["total"][5:]), ("Cash", [rs("10000"), rs("9700"), rs("6700")], [0, rs("3300"), rs("6700")]))
        self.assertEqual(bank["total"][5:], [rs("1000"), 0, rs("1000")])
        [stock] = self.run_("stock_summary")
        self.assertEqual(stock["rows"], [["PVC pipe", "nos", Decimal(10), Decimal(45), Decimal(22), Decimal(33), rs("107.70"), rs("3554")], ["Rice", "kg", Decimal(0),
                                                            Decimal(100), Decimal(20), Decimal(80), rs("40"), rs("3200")]])
        [moves] = self.run_("stock_moves", item=self.pipe)
        self.assertEqual((moves["rows"][-1][6], moves["total"][4:7]), (Decimal(33), [Decimal(55), Decimal(22), Decimal(33)]))

    def test_ageing(self):
        by, bills = self.run_("receivables", "", "2026-05-20")
        self.assertEqual(by["rows"], [["Galaxy Traders", None, rs("3062"), None, None, rs("3062"), None], ["Walnut Stores", None, rs("652"), None, None, rs("652"), None]])
        self.assertEqual([(r[1], r[4]) for r in bills["rows"] if r[0] == "Galaxy Traders"], [("Opening balance", Decimal(49)), ("T/26-27/0001", Decimal(40)),
                                                            ("T/26-27/0003", Decimal(35))])
        early = self.run_("receivables", "", "2026-04-21")[0]  # before the undo, the return is in and nothing is paid yet
        self.assertEqual([r[5] for r in early["rows"]], [rs("3416"), rs("1652")])
        self.b.save_rule("terms", str(self.galaxy), 60)
        self.entry("sale", "2026-05-01", "Galaxy Traders", [("Rice", "1", "kg", "50")])  # due on 30 June
        self.assertEqual(self.run_("receivables", "", "2026-07-01")[1]["rows"][3][3:5], ["2026-06-30", Decimal(1)])
        self.entry("payment", "2026-05-02", "Rice Farmer", amount="4500", account="Cash")
        self.assertEqual(self.run_("payables", "", "2026-05-20")[0]["rows"], [["Delhi Pipes", None, rs("2043"), None, None, rs("2043"), None], ["Rice Farmer", None, None,
                                                            None, None, None, rs("500")]])

    def test_dashboard(self):
        self.entry("expense", "2026-05-10", amount="50", account="Cash", category="Other")
        d = reports.dashboard(self.b, dt.date(2026, 5, 20))
        json.dumps(d)
        # last month is counted up to 20 April
        self.assertEqual((d["month"], d["last_month"]), ({"sales": 0, "purchases": 0, "expenses": rs("50")}, {"sales": rs("3300"), "purchases": rs("8400"), "expenses": 0}))
        self.assertEqual((d["money"], d["receivables"], d["payables"]["total"]), ([{"account": "Cash", "balance": rs("6650")}, {"account": "Bank", "balance": rs("1000")}],
                                                            {"total": rs("3714"), "over_30": rs("3714")}, rs("6043")))
        self.assertEqual((len(d["months"]), d["months"][0]["month"], d["months"][-2]), (12, "2025-06", {"month": "2026-04", "sales": rs("3300"), "purchases": rs("7850"),
                                                            "expenses": rs("300")}))
        self.assertEqual((d["turnover"], d["top_customers"], d["ca_to_confirm"], d["low_stock"]), (rs("3300"), [{"name": "Galaxy Traders", "sales": rs("1900")},
                                                            {"name": "Walnut Stores", "sales": rs("1400")}], 3, []))
        self.assertEqual(reports.dashboard(self.b, dt.date(2026, 4, 30))["gst"], {"output": rs("414"), "input": rs("693"), "net": -rs("279")})
        self.assertEqual(reports.dashboard(self.b, dt.date(2026, 3, 31))["last_month"], {"sales": 0, "purchases": 0, "expenses": 0})

    def test_low_stock_counts_everything_that_moved(self):
        self.entry("purchase", "2026-05-01", "Delhi Pipes", [("Shawl", "5", "nos", "500")], bill_no="S-1")
        self.entry("sale", "2026-05-02", "Galaxy Traders", [("Shawl", "13", "nos", "900")])
        self.entry("purchase", "2026-05-03", "Delhi Pipes", [("Shawl", "5", "nos", "500")], bill_no="S-2")
        self.assertEqual(reports.dashboard(self.b, dt.date(2026, 5, 20))["low_stock"], [{"name": "Shawl", "unit": "nos", "stock": "-3"}])

    def test_a_refund_of_charges_names_the_account_it_went_to(self):
        self.entry("journal", "2026-05-02", amount="50", debit="Bank", credit="Interest and bank charges")
        [row] = self.run_("expenses", "2026-05-01", "2026-05-31")[1]["rows"]
        self.assertEqual((row[1], row[3], row[5]), ("Interest and bank charges", "Bank", -rs("50")))

    def test_exempt_goods_do_not_count_for_the_eway_bill(self):
        self.entry("sale", "2026-05-02", "Galaxy Traders", [("Rice", "60", "kg", "1000")])
        self.entry("sale", "2026-05-03", "Galaxy Traders", [("Rice", "30", "kg", "1000"), ("PVC pipe", "20", "nos", "1500")])  # 30,000 exempt + 35,400
        big = self.entry("sale", "2026-05-04", "Galaxy Traders", [("Rice", "1", "kg", "1"), ("PVC pipe", "1", "nos", "45000")])  # 53,100 without the rice
        found = [x["number"] for x in pack.preview(self.b, "2026-05")["exceptions"] if x["check"] == "E-way bill size"]
        self.assertEqual(found, [self.b.one("SELECT number FROM vouchers WHERE id=?", big)["number"]])

    def test_age_limits(self):
        for end, column in (("2026-05-12", 1), ("2026-05-13", 2), ("2026-06-11", 2), ("2026-06-12", 3), ("2026-07-11", 3), ("2026-07-12", 4)):
            row = self.run_("receivables", "", end)[0]["rows"][1]  # 30, 31, 60, 61, 90 and 91 days after 12 April
            self.assertEqual([i for i in range(1, 5) if row[i]], [column], end)

    def test_an_invoice_with_two_rates_counts_once(self):
        self.entry("sale", "2026-07-01", "Walnut Stores", [("PVC pipe", "1", "nos", "100"), ("Shawl", "1", "nos", "100")])  # 118 + 105 = 223
        self.assertEqual(self.run_("gstr1", "2026-07-01", "2026-07-31")[0]["total"][4:], [rs("223"), None, None, rs("200"), 0, 0, rs("23")])

    def test_a_year_still_being_typed(self):
        for r in reports.LIST:
            self.run_(r["key"], "0002-01-01", "0002-12-31", party=1, item=1)

    def test_bad_choices(self):
        for args, text in ((("nothing", *APRIL), "No such report"), (("day_book", "", "2026-04-30"), "choose the dates"), (("day_book", "2026-05-01", "2026-04-30"),
                                                            "after the last"), (("party_ledger", *APRIL), "a name")):
            with self.assertRaisesRegex(ValueError, text):
                reports.run(self.b, *args)
        with self.assertRaisesRegex(ValueError, "choose an item"):
            reports.run(self.b, "stock_moves", *APRIL, item=99)

    def test_pack(self):
        p = pack.preview(self.b, "2026-04")
        self.assertEqual([s["key"] for s in p["sheets"]], [k for k, _, _ in pack.SHEETS])
        self.assertTrue(all(s["on"] for s in p["sheets"]))
        self.assertEqual({x["check"] for x in p["exceptions"]}, {"HSN and GST rate: CA to confirm", "Entered after the month ended"})
        self.assertEqual({s["key"]: s["rows"] for s in p["sheets"]}["credit_debit_notes"], 3)
        month = pack._summary(self.b, *APRIL)[0]
        self.assertEqual([r[1] for r in month[0]["rows"]], [rs(x) for x in ("3300", "7850", "1204", "300", "904")])
        self.assertEqual([r[2] for r in pack._summary(self.b, "2026-05-01", "2026-05-31")[0][0]["rows"]], [rs(x) for x in ("3300", "7850", "1204", "300", "904")])
        with self.assertRaisesRegex(ValueError, "month"):
            pack.preview(self.b, "2026-13")

    def test_layout(self):
        got = pack.arrange([{"key": "stock", "name": "Godown", "on": True}, {"key": "gst", "name": " Tax ", "on": False}, {"key": "stock", "on": False}, {"key": "nonsense",
                                                            "on": True}, {"key": "gstr1", "on": False}])
        self.assertEqual([(s["key"], s["name"], s["on"]) for s in got[:3]], [("stock", "Godown", True), ("gst", "Tax", True), ("gstr1", "GSTR-1 working", False)])
        self.assertEqual(sorted(s["key"] for s in got), sorted(k for k, _, _ in pack.SHEETS))
        self.assertTrue(all(s["on"] == s["core"] for s in got[3:]))  # core sheets are put back, the others stay off
        path = os.path.join(self.dir.name, "p.xlsx")
        pack.build(self.b, "2026-04", path, [{"key": "exceptions", "name": "To check", "on": False}, {"key": "summary", "name": "History", "on": True}])
        with zipfile.ZipFile(path) as z:
            names = re.findall(r'<sheet name="([^"]+)"', z.read("xl/workbook.xml").decode())
        self.assertEqual(names, ["To check", "History sheet", "Sales register", "Purchase register", "Credit and debit notes", "GST", "HSN summary", "Trial balance"])

    def test_transfers(self):
        ids = [r["id"] for r in self.b.all("SELECT id FROM vouchers ORDER BY id")]
        rows = [{"target": "Tally", "voucher_id": i, "status": "sent", "remote_id": "x", "remote_total": None} for i in ids]
        rows[1]["remote_total"], rows[2]["status"], rows[3]["remote_total"] = rs("5192"), "refused", rs("1")
        [counts, problems] = pack._transfers(self.b, *APRIL, rows[:-1])[0]
        self.assertEqual((counts["rows"][0][0], counts["rows"][0][1], counts["rows"][0][3], counts["rows"][0][5]), ("Tally", Decimal(13), Decimal(11), Decimal(2)))
        self.assertEqual([(r[2], r[6], r[7]) for r in problems["rows"]], [("T/26-27/0001", None, "Refused"), ("T/26-27/0002", rs("1"), "Different amount"),
                                                            ("DN/26-27/0001", None, "Not sent")])
        self.assertEqual([s["rows"] for s in pack._transfers(self.b, *APRIL, None)[0]], [[], []])


class Exceptions(Base):
    def test_each_check(self):
        b = self.b
        b.add_party("Delhi Pipes", "07", "Karol Bagh, Delhi", "07AAAAA0000A1Z4")
        lost = b.add_party("No Number", "07", "Delhi", "07BBBBB1111B1ZP")
        b.add_party("Galaxy Traders", "01", "Lal Chowk, Srinagar")
        for name, unit, hsn, rate in (("PVC pipe", "nos", "3917", "18"), ("Odd thing", "nos", "8471", "17")):
            b.set_tax(b.add_item(name, unit), hsn, rate, "2017-07-01")
        b.ca_approve(1, "Approved")
        self.entry("purchase", "2026-04-05", "Delhi Pipes", [("PVC pipe", "10", "nos", "100.33")], bill_no="B/007")
        self.entry("purchase", "2026-04-06", "Delhi Pipes", [("PVC pipe", "3", "nos", "100")], bill_no="B-007")
        undone = self.entry("purchase", "2026-04-06", "Delhi Pipes", [("PVC pipe", "4", "nos", "100")], bill_no="b007")
        self.back(undone, "2026-04-07")
        self.entry("purchase", "2026-04-07", "No Number", [("PVC pipe", "1", "nos", "100")], bill_no="9")
        self.entry("sale", "2026-04-08", "Galaxy Traders", [("PVC pipe", "20", "nos", "3000")])
        self.entry("purchase", "2026-04-09", "Delhi Pipes", [("PVC pipe", "50", "nos", "100"), ("Odd thing", "1", "nos", "100")], bill_no="B-9")
        self.entry("expense", "2026-04-10", amount="5", account="Cash", category="Other")
        b.db.execute("DROP TRIGGER vouchers_no_update")  # details the app would refuse, as if they came from elsewhere
        b.db.execute("UPDATE vouchers SET details=json_set(details,'$.party.gstin','') WHERE party_id=?", (lost,))
        b.db.execute("UPDATE vouchers SET details=json_set(details,'$.party.address','') WHERE type='sale'")
        self.entry("sale", "2026-04-30", "Galaxy Traders", [("PVC pipe", "1", "nos", "10")])
        b.db.execute("UPDATE vouchers SET seq=4, number='T/26-27/0004' WHERE number='T/26-27/0002'")
        odd = pack.preview(b, "2026-04")["exceptions"]
        late = [x for x in odd if x["check"] == "Entered after the month ended"]
        self.assertEqual(len(late), b.one("SELECT COUNT(*) n FROM vouchers")["n"])
        self.assertEqual([(x["check"], x["number"], x["text"]) for x in odd if x not in late], [
            ("Vendor charged GST but has no GSTIN", "PUR/26-27/0004", "Input tax of Rs 18.00 needs the vendor's GSTIN"),
            ("Invoice without the buyer's address", "T/26-27/0001", "Total Rs 70,800.00"),
            ("Stock below zero", "T/26-27/0001", "Fell to -6 nos"),
            ("Cash below zero", "EXP/26-27/0001", "Fell to Rs -5.00"),
            ("Gap in the numbers", "T/26-27/0004", "Numbers missing just before this one: 2"),
            ("Bill looks repeated", "PUR/26-27/0002", "Bill B-007 has almost the same bill number as bill B/007, entry PUR/26-27/0001"),
            ("Unusual GST rate", "PUR/26-27/0005", "Odd thing at 17%"),
            ("HSN and GST rate: CA to confirm", "PUR/26-27/0005", "HSN 8471 at 17%, used in 1 entry this month"),
            ("E-way bill size", "T/26-27/0001", "Rs 70,800.00, within the state"),
            ("Bill total was rounded", "PUR/26-27/0001", "Round off of Rs 0.11")])


class ManyEntries(Base):
    """A few hundred random entries over two financial years, posted the way a user would."""

    def test_everything_agrees(self):
        rnd, b = random.Random(7), self.b
        people = [("Near One", "01", ""), ("Near Two", "01", "01CCCCC2222C1ZM"), ("Far One", "07", ""), ("Far Two", "07", "07BBBBB1111B1ZP"), ("Vendor", "07", "07AAAAA0000A1Z4")]
        for name, state, g in people:
            b.add_party(name, state, "Some Road", g)
        for i, (hsn, rate) in enumerate((("3917", "18"), ("0802", "5"), ("1006", "0"), ("9954", "18"), ("6204", "0.25"))):
            b.set_tax(b.add_item(f"Item {i}", ("nos", "kg", "kg", "job", "g")[i]), hsn, rate, "2017-07-01")
        self.post(self.f.start_opening({"money": [{"account": "Cash", "amount": "50000"}, {"account": "Loans taken", "amount": "20000"}], "parties": [{"name": "Near One",
                                                            "owes_me": "1200.50"}, {"name": "Vendor", "i_owe": "900"}],
                                        "items": [{"name": "Item 0", "qty": "20", "unit": "nos", "cost": "99.99"}]}, "2025-04-01", TODAY))
        undo, n, date = [], 0, dt.date(2025, 4, 2)
        while n < 300:
            n, date = n + 1, min(date + dt.timedelta(days=rnd.randint(0, 4)), dt.date(2026, 12, 20))
            what = rnd.choice(["sale"] * 5 + ["purchase"] * 3 + ["receipt", "payment", "expense", "journal"] + ["back"] * 2)
            goods = [(f"Item {i}", str(Decimal(rnd.randint(1, 40000)) / 1000), "", str(Decimal(rnd.randint(1, 900000)) / 100)) for i in rnd.sample(range(5), rnd.randint(1, 3))]
            goods = [(g[0], g[1], ("nos", "kg", "kg", "job", "g")[int(g[0][-1])], g[3]) for g in goods]
            amount, on = str(rnd.randint(1, 90000)), str(date)
            if what == "sale":
                undo.append(self.entry("sale", on, rnd.choice(people[:4])[0], goods, gst_mode=rnd.choice(("extra", "included")), discount=rnd.choice(("", "7.5"))))
            elif what == "purchase":
                undo.append(self.entry("purchase", on, rnd.choice(("Vendor", "Near Two")), goods, bill_no=f"B{n}"))
            elif what in ("receipt", "payment"):
                undo.append(self.entry(what, on, rnd.choice(people)[0], amount=amount, account=rnd.choice(("Cash", "Bank"))))
            elif what == "expense":
                undo.append(self.entry(what, on, amount=amount, account="Cash", category=rnd.choice(CFG["expense_categories"])))
            elif what == "journal":
                undo.append(self.entry(what, on, amount=amount, debit=rnd.choice(("Cash", "Interest and bank charges")), credit=rnd.choice(("Bank", "Other income"))))
            elif undo:
                old = undo.pop(rnd.randrange(len(undo)))
                left = [q for _, q in self.f._can_return(b.one("SELECT * FROM vouchers WHERE id=?", old)).values()]
                self.back(old, on, str(min(left) / 2 if min(left) * 1000 % 2 == 0 else min(left)) if left and rnd.random() < 0.6 else None)

        for end in ("2025-04-01", "2025-12-31", "2026-03-31", "2026-04-01", "2026-12-26"):
            [t], sheet = self.run_("trial_balance", "", end), self.run_("balance_sheet", "", end)
            self.assertEqual(t["total"][2], t["total"][3])
            self.assertEqual(sheet[-1]["total"][1], 0)
            self.assertEqual(sheet[-1]["rows"][0][1], sheet[-1]["rows"][1][1])
            net = {k: sum(r[5] or 0 for r in s["rows"]) - sum(r[6] or 0 for r in s["rows"]) for k in ("receivables", "payables") for s in self.run_(k, "", end)[:1]}
            both = {r[0]: (r[2] or 0) - (r[3] or 0) for r in t["rows"]}
            self.assertEqual((net["receivables"], net["payables"]), (both.get("Debtors", 0), -both.get("Creditors", 0)))
        for kind in ("sale", "purchase"):  # the same open bills as the rest of the app shows
            mine = {pid: [(number, date, left) for number, date, _, left in bills] for pid, (_, bills, _) in reports.open_items(b, kind, "2026-12-26").items() if bills}
            theirs = {p["id"]: bills for p in b.all("SELECT id FROM parties") for bills in [b.open_bills(kind, p["id"])] if bills}
            self.assertEqual(mine, theirs)

        years = [("2025-04-01", "2026-03-31"), ("2026-04-01", "2026-12-26")]
        profit = [self.run_("profit_loss", *y)[-1]["total"][1] for y in years]
        own = lines(self.run_("balance_sheet", "", "2026-12-26")[2])
        self.assertEqual([own["Profit from earlier years"], own["Profit this year, 2026-27"]], profit)
        for start, end in years + [("2026-02-01", "2026-02-28")]:
            sales, gross = self.run_("sales_register", start, end)[0]["total"], self.run_("profit_loss", start, end)[0]["total"][1]
            items = self.run_("item_profit", start, end)[0]["total"]
            self.assertEqual((items[3], items[5]), (sales[6], gross))
            b2b, large, others, cdnr, cdnur, nil, hsn_b, hsn_c, _ = self.run_("gstr1", start, end)

            def tax(s, back=0): return s["total"][-4 - back:len(s["total"]) - back] if s["total"] else [0] * 4
            parts = [x + y + z - p - q for x, y, z, p, q in zip(*map(tax, (b2b, large, others, cdnr, cdnur)))]
            parts[0] += sum(r[1] for r in nil["rows"])
            self.assertEqual(parts, sales[6:10])
            self.assertEqual([x + y for x, y in zip(tax(hsn_b, 1), tax(hsn_c, 1))], sales[6:10])
            taxed, free = self.run_("gstr3b", start, end)[0]["rows"]
            self.assertEqual([taxed[1] + free[1], *taxed[2:]], sales[6:10])
            ledger = reports.ledgers(b, start, end)
            self.assertEqual(sum(x[3] for x in ledger),
                             sum(b.one("SELECT COALESCE(SUM(amount),0) s FROM entries e JOIN vouchers v ON v.id=e.voucher_id WHERE account=? AND date<=?", a,
                                       end)["s"] for a in ("Debtors", "Creditors")))
        d = reports.dashboard(b, TODAY)
        self.assertEqual(sum(m["sales"] for m in d["months"]), self.run_("sales_register", "2026-01-01", "2026-12-26")[0]["total"][6])
        for r in reports.LIST:
            self.run_(r["key"], "2026-01-01", "2026-12-26", party=1, item=1)


class Excel(unittest.TestCase):
    NASTY = ["=1+1", "+91 99", "-5 off", "@SUM(A1)", "<b>&\"'", "bad\x00\x0b\ud800end", "दुकान", "=HYPERLINK(\"http://x\")"]

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "x.xlsx")
        rows = [["2026-04-05", self.NASTY[i % len(self.NASTY)], p, Decimal("2.5"), "18%"] for i, p in enumerate((123456789, -123456789, 5, -5, 10**12, -10**9, 0, -12345678))]
        one = [reports.section("=Heading", "Date:date, Name, Amount:money, Quantity:qty, Rate:pct", rows)]
        base = {"title": "=T", "subtitle": "", "banner": "", "notes": ["=note"]}
        xlsx.write(self.path,
                   [{"name": "A/B:C*?[x]\\" + "y" * 40, "sections": one, **base}, {"name": "a b c x " + "y" * 40, "sections": one * 2, **base},
                    {"name": "'", "sections": [reports.section("", "Name", [])], **base}])

    def tearDown(self):
        self.dir.cleanup()

    def test_parts_are_valid_xml(self):
        with zipfile.ZipFile(self.path) as z:
            for n in z.namelist():
                ElementTree.fromstring(z.read(n))
            sheet = z.read("xl/worksheets/sheet1.xml").decode()
        self.assertNotIn("<f>", sheet)
        self.assertIn("<v>-1234567.89</v>", sheet)
        self.assertIn("<v>10000000000</v>", sheet)
        self.assertIn('state="frozen"', sheet)

    def test_a_cell_never_holds_more_than_excel_allows(self):
        xlsx.write(self.path, [{"name": "A", "title": "", "subtitle": "", "banner": "", "notes": [], "sections": [reports.section("", "Name", [["😀" * 40000]])]}])
        with zipfile.ZipFile(self.path) as z:
            cells = [t.text for t in ElementTree.fromstring(z.read("xl/worksheets/sheet1.xml")).iter() if t.tag.endswith("}t")]
        self.assertLessEqual(max(len(x.encode("utf-16-le")) // 2 for x in cells), 32767)

    def test_names(self):
        names = xlsx.safe_names(["A/B", "a b", "x" * 40, "x" * 40, "", "history", "😀" * 20])
        self.assertEqual(names[:2] + names[4:6], ["A B", "a b 2", "Sheet", "history sheet"])
        self.assertTrue(all(len(n.encode("utf-16-le")) <= 62 for n in names))
        self.assertEqual(len({n.lower() for n in names}), len(names))

    @unittest.skipUnless(openpyxl, "openpyxl is not installed")
    def test_opens_elsewhere(self):
        book = openpyxl.load_workbook(self.path)
        self.assertTrue(all(len(n) <= 31 for n in book.sheetnames))
        sheet = book.worksheets[0]
        head = next(r[0].row for r in sheet.iter_rows() if r[0].value == "Date")
        self.assertEqual((sheet.freeze_panes, book.worksheets[1].freeze_panes), (f"A{head + 1}", None))
        self.assertEqual((sheet.page_setup.orientation, sheet.page_setup.fitToWidth, sheet.sheet_properties.pageSetUpPr.fitToPage), ("landscape", 1, True))
        first = sheet[head + 1]
        self.assertEqual((first[0].value, first[2].value, first[3].value), (dt.datetime(2026, 4, 5), 1234567.89, 2.5))
        for i, text in enumerate(self.NASTY):
            cell = sheet.cell(head + 1 + i, 2)
            self.assertEqual((cell.data_type, cell.value), ("s", text.replace("\x00\x0b\ud800", "")))
        self.assertEqual([sheet.cell(head + 1 + i, 3).number_format.count("\\,") for i in (1, 3, 5, 7)], [2, 0, 3, 2])  # minus 12 lakh, 5 paise, 1 crore, 1 lakh
        self.assertTrue(sheet.cell(head, 1).font.b and sheet.cell(head + 9, 2).font.b)


class Dates(unittest.TestCase):
    def test_financial_year(self):
        self.assertEqual([reports.year_start(d) for d in ("2026-03-31", "2026-04-01", "2026-12-26")], ["2025-04-01", "2026-04-01", "2026-04-01"])


if __name__ == "__main__":
    unittest.main()
