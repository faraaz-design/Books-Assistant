"""Busy and Marg. The pretend Busy below does only what BUSY's own document describes: GET, everything in headers, answers in Result and Description.
Run: python3 -B -m unittest tests.test_busy_marg"""
import io
import json
import os
import re
import socket
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
import xml.etree.ElementTree as ET
import zipfile
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock
from xml.sax.saxutils import quoteattr

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gst  # noqa: E402
from test_books import ROOT, TODAY, Base, fields, salary  # noqa: E402
from transfers import DEFAULTS, Refused, Transfers, Unsure, load, secrets, set_busy_password  # noqa: E402
from transfers.busy import LIMIT, Busy  # noqa: E402
from transfers.marg import BILLS, MONEY, Marg  # noqa: E402

PASSWORD = "Ki#9 secret"
START = {1: ["Sundry Debtors", "Sundry Creditors", "Cash-in-hand", "Bank Accounts", "Expenses (Indirect/Admn.)", "Capital Account", "Duties & Taxes", "Sale", "Purchase",
        "Income (Indirect)"], 2: ["Cash", "Sales"],
         5: ["General"], 6: [], 8: ["Pcs."], 9: ["Rounded Off (+)", "Rounded Off (-)"], 11: ["Main Store"], 13: ["L/GST-ItemWise", "I/GST-ItemWise"], 14: ["L/GST-ItemWise",
                 "I/GST-ItemWise"], 21: ["Main"], 25: ["GST 18%", "GST 5%"]}
ODD = "Śri & Söns <Co> \"A\" हिन्दी 😀"


class PretendBusy(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def answer(self, result, description="", body=b""):
        self.send_response(200)
        self.send_header("Result", result)
        self.send_header("Description", description)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def hang_up(self):
        self.close_connection = True
        self.connection.shutdown(socket.SHUT_RDWR)

    def do_GET(self):
        s, h = self.server, self.headers
        s.asked.append((h["SC"], h["Qry"] or h["VchXML"] or h["MasterXML"]))
        assert self.path == "/" and h["Content-Length"] is None, "Busy takes everything in the headers"
        assert h["SC"] in ("1", "2", "5"), "only reading and adding"
        if s.mode == "not busy":
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{s.other}/")
            self.send_header("Content-Length", "0")
            return self.end_headers()
        if (h["UserName"], h["Pwd"]) != ("a", PASSWORD):
            return self.answer("F", f"Invalid password {h['Pwd']} for user")
        if h["SC"] == "1":
            assert h["Qry"].startswith("SELECT ")
            if s.mode == "breaks while reading":
                return self.hang_up()
            try:
                rows = [dict(r) for r in s.db.execute(h["Qry"].replace(" LEFT(", " LEFTPART("))]
            except sqlite3.Error as e:
                return self.answer("F", str(e))
            cells = "".join("<z:row " + " ".join(f"{k}={quoteattr(str(x))}" for k, x in r.items() if x is not None) + "/>" for r in rows)
            return self.answer("T",
                    body=("<xml xmlns:s='uuid:BDC6E3F0-6DA3-11d1-A2A3-00AA00C14882' xmlns:rs='urn:schemas-microsoft-com:rowset'"
                                          " xmlns:z='#RowsetSchema'><s:Schema id='RowsetSchema'/>"
                                          f"<rs:data>{cells}</rs:data></xml>").encode())
        if s.mode == "refuses":
            return self.answer("F", "Voucher date is not in this financial year")
        if s.mode == "breaks before saving":
            return self.hang_up()
        x = ET.fromstring(h["VchXML"] or h["MasterXML"])
        code = s.add_master(int(h["MasterType"]), x) if h["SC"] == "5" else s.add_voucher(int(h["VchType"]), x)
        if s.mode == "breaks after saving":
            return self.hang_up()
        if s.mode == "no number":
            return self.answer("T")
        self.answer("F", code) if isinstance(code, str) else self.answer("T", body=str(code).encode())


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, company="AI TEST"):
        super().__init__(("127.0.0.1", 0), PretendBusy)
        self.asked, self.mode, self.vouchers = [], "ok", {}
        self.db = sqlite3.connect(":memory:", check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.create_function("LEFTPART", 2, lambda s, n: s[:n])  # older SQLite cannot name a function LEFT
        self.db.executescript("CREATE TABLE Company(Name); CREATE TABLE Master1(Code INTEGER PRIMARY KEY, MasterType, Name, CM1);"
                              "CREATE TABLE Tran1(VchCode INTEGER PRIMARY KEY, VchType, VchNo); CREATE TABLE VchOtherInfo(VchCode, Narration1)")
        self.db.execute("INSERT INTO Company VALUES(?)", (company,))
        self.db.executemany("INSERT INTO Master1(MasterType,Name) VALUES(?,?)", [(k, n) for k, names in START.items() for n in names])
        self.thread = threading.Thread(target=self.serve_forever, args=(0.02,), daemon=True)
        self.thread.start()

    def stop(self):
        self.shutdown()
        self.thread.join()
        self.server_close()
        self.db.close()

    def names(self, kind):
        return [r["Name"] for r in self.db.execute("SELECT Name FROM Master1 WHERE MasterType=? ORDER BY Code", (kind,))]

    def add_master(self, kind, x):
        name = x.findtext("Name")
        if name in self.names(kind):
            return "Duplicate name"
        need = [(1, x.findtext("ParentGroup"))] if kind == 2 else [(5, x.findtext("ParentGroup")), (8, x.findtext("MainUnit"))] if kind == 6 else []
        for k, n in need:
            if n not in self.names(k):
                return f"{n} not found"
        return self.db.execute("INSERT INTO Master1(MasterType,Name,CM1) VALUES(?,?,(SELECT Code FROM Master1 WHERE MasterType=8 AND Name=?))", (kind, name, x.findtext("MainUnit"))).lastrowid

    def add_voucher(self, kind, x):
        need = [(2, e) for e in x.iter("AccountName")] + [(2, e) for e in x.iter("MasterName1")] + [(6, e) for e in x.iter("ItemName")] + [(8,
                e) for e in x.iter("UnitName")] + [(11, e) for e in x.iter("MC")]
        need += [(13, e) for e in x.iter("STPTName")] + [(21, e) for e in x.iter("VchSeriesName")] + [(9, e) for e in x.iter("BSName")] + [(25,
                e) for e in x.iter("ItemTaxCategory")]
        for k, e in need:
            if e.text not in self.names(k):
                return f"{e.text} not found"
        code = self.db.execute("INSERT INTO Tran1(VchType,VchNo) VALUES(?,?)", (kind, (x.findtext("VchNo") or "").rjust(25))).lastrowid
        self.db.execute("INSERT INTO VchOtherInfo VALUES(?,?)", (code, x.findtext(".//Narration1")[:94]))
        self.vouchers[code] = x
        return code


def paise(text):
    assert re.fullmatch(r"-?\d+\.\d\d", text), text
    return int(text.replace(".", ""))


def cell(text):
    """Paise from a number cell."""
    return int((Decimal(text) * 100).to_integral_exact())


class Entries(Base):
    """Books with every type of entry, made the way a user makes them."""

    def setUp(self):
        super().setUp()
        folder = Path(self.dir.name) / "user"
        self.enterContext(mock.patch.object(secrets, "folder", lambda: folder))
        self.enterContext(mock.patch.dict(os.environ, {"http_proxy": "http://127.0.0.1:9", "HTTP_PROXY": "http://127.0.0.1:9"}))

    def undo(self, posted, qty=None):
        c = self.f.card(self.f.start_reversal(posted["id"], "damaged & <wet>", TODAY))
        if qty is not None:
            self.f.edit(c["draft"], {**{x["name"]: x["value"] for x in c["preview"]["edits"]}, **{x["name"]: qty for x in c["preview"]["edits"] if x["name"].startswith("back")}})
            c = self.f.card(c["draft"])
        return self.confirm(c)

    def money(self, kind, party="", **more):
        c = self.card(fields(kind, party, **more))
        return self.confirm(self.say(c, choice="Rent") if "question" in c else c)

    def all_types(self):
        """{what: the loaded entry}"""
        walnut = self.b.add_item("Walnut", "kg")
        self.b.set_tax(walnut, "0802", "5", "2017-07-01")
        free = self.b.add_item("Khata book", "pcs")
        self.b.set_tax(free, "4820", "0", "2017-07-01")
        self.b.add_party("Lal Stores", "01", "Jammu", "01BBBBB1111B1Z1")
        got = {"purchase far": self.buy(), "purchase near": self.confirm(self.card(fields("purchase", "Lal Stores", [("Walnut", "50.5", "kg", "333.33"), ("Khata book", "9",
                "pcs", "20")], bill_no="G/7"))),
               "purchase without GST": self.confirm(self.say(self.card(fields("purchase", "Galaxy Traders", [("Walnut", "3", "kg", "9.99")], bill_no="G/8")), choice="none")),
               "sale near": self.confirm(self.card(fields("sale", "Galaxy Traders", [("PVC pipe", "11", "nos", "1500.55"), ("Walnut", "3.125", "kg", "777.77"), ("Khata book",
               "2", "pcs", "25")], discount="7.5"))),
               "sale far": self.confirm(self.card(fields("sale", "Delhi Pipes", [("Walnut", "7", "kg", "999.99")], gst_mode="included"))),
               "sale free": self.confirm(self.card(fields("sale", "Delhi Pipes", [("Khata book", "2", "pcs", "25")])))}
        got["part return"], got["whole return"], got["purchase return"] = self.undo(got["sale near"], "1"), self.undo(got["sale far"]), self.undo(got["purchase near"], "2")
        got["receipt"], got["payment"] = self.money("receipt", "Galaxy Traders", amount="1234.05", account="Bank"), self.money("payment", "Delhi Pipes", amount="99.99",
                account="Bank")
        got["expense"] = self.money("expense", amount="300", account="Cash", category="kiraya")
        got["contra"] = self.money("journal", debit="Bank", credit="Cash", amount="500")
        got["capital"], got["plain journal"] = self.money("journal", debit="Bank", credit="Owner's capital", amount="700"), self.money("journal",
                debit="Furniture and equipment", credit="Loans taken", amount="0.05")
        salary(self.b, self.f)  # only for the two workers: the month itself has a test of its own
        got["pay"] = self.money("payment", "Bashir Ali", amount="9000", account="Bank")
        for k in ("receipt", "payment", "expense", "contra", "plain journal", "pay"):
            got["undo " + k] = self.undo(got[k])
        return {k: load(self.b, p["id"]) for k, p in got.items()}

    def odd_sale(self):
        self.b.add_party(ODD, "01", "12 <b>Main</b> Road & बाज़ार, " + "long " * 60)
        self.b.set_tax(self.b.add_item("Pipe 1/2\" & \"T\" <x> कीमत 😀", "pcs"), "3917", "18", "2017-07-01")
        self.confirm(self.card(fields("purchase", "Delhi Pipes", [("Pipe 1/2\" & \"T\" <x> कीमत 😀", "9", "pcs", "10")], bill_no="1&<2>")))
        return self.confirm(self.card(fields("sale", ODD, [("Pipe 1/2\" & \"T\" <x> कीमत 😀", "1", "pcs", "10")])))


class BusyTest(Entries):
    def setUp(self):
        super().setUp()
        self.busy = Server()
        self.addCleanup(self.busy.stop)
        secrets.write("busy", {"password": PASSWORD})
        self.options = {**DEFAULTS["busy"], "live": True, "port": self.busy.server_port, "user": "a", "names": {}}
        self.t = Transfers(self.b, {"busy": self.options}, threading.Lock())
        self.options = self.t.options["busy"]

    def make(self):
        return Busy(self.options, self.b.cfg)

    def send_new(self):
        ids = [r["id"] for r in self.t.waiting("busy")]
        self.t.create_names("busy", ids)
        return {r["id"]: r for r in self.t.send("busy", ids)}

    def stock_up(self):
        """A local sale ready to go, with every name Busy needs. The purchase before it only goes by file."""
        self.t.mark_file("busy", [self.buy()["id"]])
        sold = self.confirm(self.sell())
        self.t.create_names("busy", [sold["id"]])
        self.busy.asked.clear()
        return load(self.b, sold["id"])

    def adding(self):
        return [x for sc, x in self.busy.asked if sc == "2"]

    def same_as_books(self, v, x, ledger):
        """Every amount in the XML against the entry in the books."""
        books = {}
        for e in v["entries"]:
            books[e["party"] or e["account"]] = books.get(e["party"] or e["account"], 0) + e["amount"]
        self.assertEqual(x.findtext("Date"), "-".join(reversed(v["date"].split("-"))))
        self.assertTrue(x.findtext(".//Narration1").startswith(f"{v['ref']} {v['number']}"))
        if ledger:
            theirs = {"CGST Output": "Output CGST", "SGST Output": "Output SGST", "IGST Output": "Output IGST", "CGST Input": "Input CGST", "SGST Input": "Input SGST",
                    "IGST Input": "Input IGST", "Rent": "Expense: Rent"}
            self.assertEqual({theirs.get(a.findtext("AccountName"), a.findtext("AccountName")): abs(paise(a.findtext("AmtMainCur"))) * {"1": 1,
                    "2": -1}[a.findtext("AmountType")] for a in x.iter("AccDetail")}, books)
        if v["type"] not in ("sale", "purchase", "credit_note", "debit_note"):
            return
        self.assertEqual(books.pop(x.findtext("MasterName1")), v["total"] * (1 if v["type"] in ("sale", "debit_note") else -1))
        round_off = sum(paise(b.findtext("Amt")) * (1 if b.findtext("BSName").endswith("(+)") else -1) for b in x.iter("BSDetail"))
        self.assertEqual(sum(paise(a.text) for a in x.iterfind("ItemEntries/ItemDetail/Amt")) + round_off, v["total"])
        self.assertEqual(abs(books.pop("Round off", 0)), abs(round_off))
        self.assertEqual(sum(paise(a.text) for a in x.iter("NettAmount")), abs(books.pop("Sales", 0) or books.pop("Purchases", 0)))
        self.assertEqual(sum(paise(a.text) for a in x.iter("STAmount")), sum(map(abs, books.values())))
        self.assertEqual(sum(paise(a.text) for t in ("TaxBeforeSurcharge", "TaxBeforeSurcharge1") for a in x.iter(t)), sum(map(abs, books.values())))
        for ln, i in zip(v["lines"], x.iter("ItemDetail"), strict=True):
            rate = sum(Decimal(i.findtext(t) or 0) for t in ("STPercent", "STPercent1"))
            self.assertEqual((i.findtext("ItemName"), Decimal(i.findtext("Qty")), rate, i.findtext("ItemHSNCode")), (ln["name"], ln["qty"], Decimal(ln["rate"]), ln["hsn"]))
            self.assertAlmostEqual(Decimal(i.findtext("Price")) * ln["qty"] * 100, Decimal(abs(ln["taxable"])), delta=1)

    def test_every_type(self):
        entries = self.all_types()
        by_id = {v["id"]: k for k, v in entries.items()}
        self.busy.db.executemany("INSERT INTO Master1(MasterType,Name) VALUES(2,?)", [("Furniture and equipment",), ("Loans taken",)])  # these two are added by hand
        got = {by_id[i]: r for i, r in self.send_new().items()}
        self.assertEqual({k for k, r in got.items() if r["status"] != "sent"}, {"purchase far", "purchase near", "purchase without GST", "purchase return", "contra",
                "undo contra", "part return", "whole return"})
        for k in ("purchase far", "purchase return", "contra", "part return", "whole return"):
            self.assertRegex(got[k]["detail"], "not confirmed yet. Save them as a file")
        saved = {x.findtext(".//Narration1")[:39]: x for x in self.busy.vouchers.values()}
        self.assertEqual(len(saved), len(entries) - 8)
        roots = {}
        for k, v in entries.items():
            if v["ref"] in saved:
                x = saved[v["ref"]]
                roots[k] = (x.tag, x.findtext("VchType"))
                self.same_as_books(v, x, ledger=x.find("AccEntries") is not None)
        self.assertEqual(roots, {"sale near": ("Sale", "9"), "sale far": ("Sale", "9"), "sale free": ("Sale", "9"), "receipt": ("Receipt", "14"), "pay": ("Payment", "19"), "undo pay": ("Receipt", "14"),
                                 "payment": ("Payment", "19"), "expense": ("Payment", "19"), "capital": ("Receipt", "14"), "plain journal": ("Journal", "16"),
                                 "undo receipt": ("Payment", "19"),
                                 "undo payment": ("Receipt", "14"), "undo expense": ("Receipt", "14"), "undo plain journal": ("Journal", "16")})
        self.assertEqual([saved[entries[k]["ref"]].findtext("STPTName") for k in ("sale near", "sale far", "sale free")], ["L/GST-ItemWise", "I/GST-ItemWise",
                "I/GST-ItemWise"])
        self.assertEqual([i.findtext("Exempted") for i in saved[entries["sale near"]["ref"]].iter("ItemDetail")], [None, None, "True"])

    def test_file(self):
        kinds = self.all_types()
        entries = list(kinds.values())
        name, data = self.make().file(entries)
        self.assertEqual(name, "busy 2026-12-26 to 2026-12-26.zip")
        z = zipfile.ZipFile(io.BytesIO(data))
        files = [n for n in z.namelist() if n.startswith("entries/")]
        self.assertEqual(len(files), len(entries))
        made = {}
        for k, v, n in zip(kinds, entries, files):
            self.assertRegex(n, r"^entries/\d{4} [A-Za-z0-9-]+\.xml$")
            x = made[k] = ET.fromstring(z.read(n))
            self.same_as_books(v, x, ledger=True)
            if v["type"] in ("sale", "purchase"):  # a real export has the debit side of these with a minus
                self.assertEqual(sum(paise(a.text) for a in x.iter("AmtMainCur")), 0)
        self.assertEqual([(made[k].tag, made[k].findtext("VchType"), made[k].findtext("STPTName"), made[k].findtext("OrgSalePurcDet/VchNo")) for k in ("part return", "whole return")],
                         [("SaleReturn", "3", t, kinds[k]["number"]) for t, k in (("L/GST-ItemWise", "sale near"), ("I/GST-ItemWise", "sale far"))])
        help_text = z.read("Read me first.txt").decode("utf-8-sig")
        self.assertIn("moves between cash and bank, purchase returns, purchases, sale returns", help_text)
        self.assertIn("  account: Galaxy Traders\r\n", help_text)
        self.assertEqual(self.busy.asked, [])

    def test_opening_is_refused(self):
        opening = self.confirm(self.f.card(self.f.start_opening({"money": [{"account": "Cash", "amount": "5"}]}, "2026-04-01", TODAY)))
        for i in (opening["id"], self.undo(opening)["id"]):
            for do in (self.make().prepare, self.make().send, Marg(DEFAULTS["marg"], self.b.cfg).prepare):
                with self.assertRaisesRegex(Refused, "Opening balances are typed in"):
                    do(load(self.b, i))
            with self.assertRaisesRegex(Refused, "^(OB|REV)/.*Leave this entry out"):
                self.make().file([load(self.b, i)])
        self.assertEqual(self.busy.asked, [])

    def test_preview_is_what_is_sent(self):
        v = self.stock_up()
        text = self.make().prepare(v)
        self.assertEqual(self.busy.asked, [])
        self.assertNotIn(PASSWORD, text)
        self.make().send(v)
        self.assertEqual(text, f"SC: 2\nVchType: 9\nVchXML: {self.adding()[0]}")

    def test_wrong_company(self):
        v = self.stock_up()
        for name, answer in (("REAL SHOP", None), ("ai test", None), ("AI TEST 2", None), ("AI TEST                        (2026-27)", "Connected to AI TEST in Busy"),
                ("AI TEST", "Connected to AI TEST in Busy")):
            self.busy.db.execute("UPDATE Company SET Name=?", (name,))
            if answer:
                self.assertEqual(self.make().check(), answer)
                continue
            for do in (lambda: self.t.send("busy", [v["id"]]), lambda: self.make().send(v), lambda: self.make().create([{"kind": "unit", "name": "zz"}])):
                with self.assertRaisesRegex(Refused, f"Busy has “{name}” open, not “AI TEST”"):
                    do()
        self.assertEqual({sc for sc, _ in self.busy.asked}, {"1"})

    def test_company_name_that_cannot_be_read(self):
        v = self.stock_up()
        self.options["company_checked"] = True  # no switch gets around this
        for change in ("INSERT INTO Company VALUES('REAL SHOP')", "DROP TABLE Company"):
            self.busy.db.execute(change)
            for do in (lambda: self.t.test("busy"), lambda: self.t.send("busy", [v["id"]]), lambda: self.make().send(v), lambda: self.make().create([{"kind": "unit", "name": "zz"}])):
                with self.assertRaisesRegex(Refused, "does not tell which company is open, so nothing was sent. Save the entries as a file"):
                    do()
        self.assertEqual({sc for sc, _ in self.busy.asked}, {"1"})

    def test_item_in_another_unit(self):
        v = self.stock_up()
        self.busy.db.execute("UPDATE Master1 SET CM1=(SELECT Code FROM Master1 WHERE Name='Pcs.') WHERE Name='PVC pipe'")
        with self.assertRaisesRegex(Refused, "Busy counts “PVC pipe” in “Pcs.”, here it is in “nos”"):
            self.make().send(v)
        self.assertEqual(self.adding(), [])
        self.options["names"] = {"nos": "Pcs."}
        self.assertEqual(self.t.send("busy", [v["id"]])[0]["status"], "sent")

    def test_other_name_for_an_expense(self):
        rent = self.money("expense", amount="300", account="Cash", category="kiraya")
        marg = Transfers(self.b, {"marg": {"names": {"Rent": "Shop rent"}}}, threading.Lock())
        self.options["names"] = {"Rent": "Shop rent"}
        self.assertIn("<AccountName>Shop rent<", self.t.dry_run("busy", [rent["id"]])[0]["text"])
        self.assertIn("\nParty or Ledger: Shop rent\n", marg.dry_run("marg", [rent["id"]])[0]["text"])

    def test_busy_cannot_say_if_it_is_there(self):
        v = load(self.b, self.money("journal", debit="Furniture and equipment", credit="Loans taken", amount="5")["id"])
        self.busy.db.executemany("INSERT INTO Master1(MasterType,Name) VALUES(2,?)", [("Furniture and equipment",), ("Loans taken",)])
        self.make().send(v)
        self.busy.db.execute("ALTER TABLE VchOtherInfo RENAME COLUMN Narration1 TO Other")
        with self.assertRaisesRegex(Refused, "could not say whether this entry is already there"):
            self.make().send(v)
        self.assertEqual(len(self.busy.vouchers), 1)

    def test_address_that_cannot_be_one(self):
        for host, port in (("my pc", 981), ("127.0.0.1\r\nSC: 7", 981), ("x..y", 981), ("127.0.0.1", ""), ("127.0.0.1", 99999)):
            self.options.update(host=host, port=port)
            with self.assertRaisesRegex(Refused, "^Busy did not answer at .*Open Busy"):
                self.make().check()

    def test_company_is_checked_before_each_entry(self):
        v, w = self.stock_up(), load(self.b, self.confirm(self.sell("1"))["id"])
        busy = self.make()
        busy.send(v)
        self.busy.db.execute("UPDATE Company SET Name='REAL SHOP'")
        with self.assertRaisesRegex(Refused, "REAL SHOP"):
            busy.send(w)

    def test_password(self):
        v = self.stock_up()
        secrets.write("busy", {"password": "wrong one"})
        with self.assertRaisesRegex(Refused, "Busy said no: Invalid password … for user"):
            self.t.test("busy")
        secrets.write("busy", {"password": "two  spaces"})
        with self.assertRaisesRegex(Refused, "Busy said no: Invalid password … for user"):
            self.t.test("busy")
        for bad in ("a\r\nSC: 7", "a\nb", "पास", " a"):
            secrets.write("busy", {"password": bad})
            with self.assertRaisesRegex(Refused, "^The Busy password has letters"):
                self.make().check()
        (secrets.folder() / "busy.json").unlink()
        with self.assertRaisesRegex(Refused, "set_busy_password.py"):
            self.make().send(v)
        secrets.write("busy", {"password": ""})
        self.options["user"] = ""
        with self.assertRaisesRegex(Refused, "Type your Busy user name"):
            self.make().check()
        everything = json.dumps([[tuple(r) for r in self.b.all(f"SELECT * FROM {t}")] for t in ("sync", "log")])
        self.assertNotIn(PASSWORD, everything)
        self.assertEqual(self.adding(), [])

    def test_refused_entry(self):
        v = self.stock_up()
        self.busy.mode = "refuses"
        self.assertEqual(self.t.send("busy", [v["id"]]), [{"id": v["id"], "status": "refused", "detail": "Busy said no: Voucher date is not in this financial year"}])
        self.busy.mode = "ok"
        self.assertEqual(self.t.send("busy", [v["id"]])[0]["status"], "sent")

    def test_missing_names_stop_an_entry(self):
        self.buy()
        v = load(self.b, self.confirm(self.sell())["id"])
        with self.assertRaisesRegex(Refused, "does not have .*“PVC pipe” .item"):
            self.make().send(v)
        self.assertEqual(self.adding(), [])

    def test_broken_connection_after_saving(self):
        v = self.stock_up()
        self.busy.mode = "breaks after saving"
        self.assertEqual(self.t.send("busy", [v["id"]])[0]["status"], "unsure")
        self.busy.mode = "ok"
        self.assertEqual(self.t.send("busy", [v["id"]])[0]["status"], "sent")
        self.assertEqual((len(self.adding()), len(self.busy.vouchers)), (1, 1))

    def test_broken_connection_before_saving(self):
        v = self.stock_up()
        self.busy.mode = "breaks before saving"
        self.assertEqual(self.t.send("busy", [v["id"]])[0]["status"], "unsure")
        self.assertEqual(self.make().find(v), "")
        self.busy.mode = "breaks while reading"
        self.assertIsNone(self.make().find(v))  # a broken look-up is not a "no"
        with self.assertRaisesRegex(Refused, "broke while reading"):
            self.make().send(v)
        self.busy.mode = "ok"
        self.assertEqual(self.t.send("busy", [v["id"]])[0]["status"], "sent")
        self.assertEqual(len(self.busy.vouchers), 1)

    def test_saved_without_a_number(self):
        v = self.stock_up()
        self.busy.mode = "no number"
        self.assertEqual(self.make().send(v), "1")
        self.busy.vouchers.clear()
        w = load(self.b, self.confirm(self.sell("1"))["id"])
        with mock.patch.object(Busy, "find", side_effect=["", None]), self.assertRaisesRegex(Unsure, "gave no number"):
            self.make().send(w)

    def test_already_there(self):
        v = self.stock_up()
        first = self.make().send(v)
        self.assertEqual((self.make().send(v), len(self.adding())), (first, 1))
        self.busy.db.execute("UPDATE VchOtherInfo SET Narration1='typed by hand'")
        self.assertIsNone(self.make().find(v))
        with self.assertRaisesRegex(Refused, "already has an entry numbered T/26-27/0001 that did not come from here"):
            self.make().send(v)
        self.assertEqual(len(self.adding()), 1)

    def test_not_busy_at_all(self):
        other = Server()
        self.addCleanup(other.stop)
        self.busy.mode, self.busy.other = "not busy", other.server_port
        with self.assertRaisesRegex(Refused, "not the way Busy does"):
            self.make().check()
        self.assertEqual(other.asked, [])  # never follows to another address
        with self.assertRaisesRegex(Unsure, "could not be read"):
            self.make()._ask(2, adding=True)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.options["port"] = s.getsockname()[1]
            with self.assertRaisesRegex(Refused, "Open Busy, log in to AI TEST"):
                self.make().check()

    def test_unreadable_list_is_not_an_empty_list(self):
        v = self.stock_up()
        for body in (b"", b"<html>x</html>", b"<xml", "<xml xmlns:rs='urn:schemas-microsoft-com:rowset'>é".encode("cp1252")):
            with mock.patch.object(Busy, "_ask", lambda *a, **k: body):
                self.assertIsNone(self.make().find(v))
                with self.assertRaisesRegex(Refused, "could not be read"):
                    self.make().missing([v])

    def test_odd_names(self):
        sold = self.odd_sale()
        self.assertEqual(self.t.create_names("busy", [sold["id"]]), [ODD, "Pipe 1/2\" & \"T\" <x> कीमत 😀"])
        self.assertEqual(self.t.missing("busy", [sold["id"]]), [])
        self.assertEqual(self.t.send("busy", [sold["id"]])[0]["status"], "sent")
        x = self.busy.vouchers[1]
        self.same_as_books(load(self.b, sold["id"]), x, ledger=False)
        self.assertEqual((x.findtext("MasterName1"), x.findtext("BillingDetails/PartyName")), (ODD, ODD))
        self.assertEqual(x.findtext("BillingDetails/Address1"), "12 <b>Main</b> Road & बाज़ार, long long")
        for _, sent in self.busy.asked:
            self.assertRegex(sent, r"^[ -~]+$")  # one line of plain letters
        self.assertIsNone(x.find(".//b"))

    def test_names_that_do_not_fit(self):
        long = " ".join(["Very long name"] * 5)
        self.b.add_party(long, "01", "Lal Chowk")
        self.buy()
        sold = self.confirm(self.sell(party=long))
        self.assertIn("at most 40 letters", self.t.dry_run("busy", [sold["id"]])[0]["problem"])
        self.assertEqual(self.t.missing("busy", [sold["id"]]), [])
        self.options["names"] = {long: "Long name", "PVC pipe": "Pipe PVC", "nos": "Pcs.", "L/GST-ItemWise": "Local-ItemWise"}
        text = self.t.dry_run("busy", [sold["id"]])[0]["text"]
        for x in ("<MasterName1>Long name<", "<ItemName>Pipe PVC<", "<UnitName>Pcs.<", "<STPTName>Local-ItemWise<"):
            self.assertIn(x, text)
        self.b.add_party("Cash", "01", "Lal Chowk")
        paid = self.money("receipt", "Cash", amount="5", account="Bank")
        self.assertIn("take it for the account “Cash”. Give it another name under Customers and vendors", self.t.dry_run("busy", [paid["id"]])[0]["problem"])
        self.b.update_party(self.b.find("parties", "Cash")[0]["id"], name="Counter buyer")
        self.assertIn("<AccountName>Counter buyer<", self.t.dry_run("busy", [paid["id"]])[0]["text"])

    def test_too_long_for_a_header(self):
        for i in range(25):
            self.b.set_tax(self.b.add_item(f"Item {i}", "pcs"), "3917", "18", "2017-07-01")
        items = [(f"Item {i}", "1", "pcs", "10") for i in range(25)]
        bought = self.confirm(self.card(fields("purchase", "Delhi Pipes", items, bill_no="9")))
        v = load(self.b, self.confirm(self.card(fields("sale", "Galaxy Traders", items)))["id"])
        with self.assertRaisesRegex(Refused, f"the limit is {LIMIT}.*Save it as a file"):
            self.make().send(v)
        self.assertEqual(self.busy.asked, [])
        z = zipfile.ZipFile(io.BytesIO(self.make().file([load(self.b, bought["id"]), v])[1]))
        self.same_as_books(v, ET.fromstring(z.read(z.namelist()[1])), ledger=True)

    def test_missing_and_create(self):
        self.buy()
        sold = self.confirm(self.sell(party="Delhi Pipes"))
        rent = self.money("expense", amount="3", account="Bank", category="kiraya")
        chair = self.money("journal", debit="Furniture and equipment", credit="Loans taken", amount="9")
        self.busy.db.execute("DELETE FROM Master1 WHERE Name='I/GST-ItemWise' OR MasterType=21")
        ids = [sold["id"], rent["id"], chair["id"]]
        missing = self.t.missing("busy", ids)
        self.assertEqual({(m["kind"], m["name"]) for m in missing}, {("account", "Delhi Pipes"), ("account", "Bank"), ("account", "Rent"), ("account",
                "Furniture and equipment"), ("account", "Loans taken"),
                                                                     ("item", "PVC pipe"), ("unit", "nos"), ("sale type",
                                                                     "I/GST-ItemWise")})  # no series at all in Busy's list means it is kept elsewhere
        self.assertTrue(all(m["note"] for m in missing))
        self.assertEqual(self.t.create_names("busy", ids), ["nos", "Delhi Pipes", "Rent", "Bank", "PVC pipe"])
        self.assertEqual({m["name"] for m in self.t.missing("busy", ids)}, {"I/GST-ItemWise", "Furniture and equipment", "Loans taken"})  # these need a person
        made = {ET.fromstring(x).findtext("Name"): ET.fromstring(x) for sc, x in self.busy.asked if sc == "5"}
        party = made["Delhi Pipes"]
        self.assertEqual((party.findtext("ParentGroup"), party.findtext("Address/GSTNo"), party.findtext("Address/StateName"), made["Bank"].findtext("ParentGroup")),
                ("Sundry Debtors", "07AAAAA0000A1Z4", "Delhi", "Bank Accounts"))
        self.assertEqual(self.make().create(missing), [])  # nothing that exists is touched again

    def test_create_stops_when_refused(self):
        self.busy.db.execute("DELETE FROM Master1 WHERE Name='Sundry Debtors'")
        self.buy()
        sold = self.confirm(self.sell())
        with self.assertRaisesRegex(Refused, "“Galaxy Traders”: Busy has no group called Sundry Debtors.*Already added: nos"):
            self.t.create_names("busy", [sold["id"]])
        self.busy.mode = "breaks after saving"
        with self.assertRaisesRegex(Unsure, "“zz”: The connection to Busy broke"):
            self.make().create([{"kind": "unit", "name": "zz"}])
        self.busy.mode = "ok"
        self.assertEqual(self.make().create([{"kind": "unit", "name": "zz"}]), [])

    def test_no_way_to_change_or_delete(self):
        with open(os.path.join(ROOT, "transfers", "busy.py"), encoding="utf-8") as f:
            code = f.read()
        self.assertEqual(set(re.findall(r"_ask\((\d+)", code)), {"1", "2", "5"})
        self.assertIsNone(re.search(r"(?i)\b(delete|update|modify|insert)\b|\bSC=[346789]", code))


class SecretsTest(unittest.TestCase):
    def test_outside_the_project(self):
        self.assertNotIn(Path(ROOT), secrets.folder().parents)
        with tempfile.TemporaryDirectory() as d, mock.patch.object(secrets, "folder", lambda: Path(d) / "a" / "b"):
            self.assertIsNone(secrets.read("busy"))
            secrets.write("busy", {"password": "पास"})
            secrets.write("busy", {"password": "two"})
            self.assertEqual(secrets.read("busy"), {"password": "two"})
            file = Path(d) / "a" / "b" / "busy.json"
            self.assertEqual([p.name for p in file.parent.iterdir()], ["busy.json"])
            if os.name != "nt":
                self.assertEqual((stat.S_IMODE(file.stat().st_mode), stat.S_IMODE(file.parent.stat().st_mode)), (0o600, 0o700))
            for bad in ("", "{", "[1]"):
                file.write_text(bad, encoding="utf-8")
                self.assertIsNone(secrets.read("busy"))

    def test_password_script(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(secrets, "folder", lambda: Path(d)), mock.patch("sys.stdout", io.StringIO()) as shown:
            for typed in (["one", "two"], ["पास", "पास"]):
                with mock.patch("getpass.getpass", side_effect=typed), self.assertRaises(SystemExit):
                    set_busy_password.main()
            self.assertIsNone(secrets.read("busy"))
            with mock.patch("getpass.getpass", side_effect=[PASSWORD, PASSWORD]):
                set_busy_password.main()
            self.assertEqual(secrets.read("busy"), {"password": PASSWORD})
            self.assertNotIn(PASSWORD, shown.getvalue())

    @unittest.skipIf(os.name == "nt", "Windows reads the keys straight from the console")
    def test_password_script_starts_from_any_folder(self):
        with tempfile.TemporaryDirectory() as d:
            r = subprocess.run([sys.executable, "-B", os.path.join(ROOT, "transfers", "set_busy_password.py")], input="one\ntwo\n", text=True, capture_output=True, cwd=d,
                    timeout=60,
                               env={**os.environ, "HOME": d, "APPDATA": d}, start_new_session=True)
            self.assertIn("did not match", r.stderr)


class MargTest(Entries):
    def setUp(self):
        super().setUp()
        self.t = Transfers(self.b, {"marg": {"live": True}}, threading.Lock())
        self.marg = Marg(self.t.options["marg"], self.b.cfg)

    def book(self, vs):
        """{sheet: rows as text}, read back from the file"""
        z = zipfile.ZipFile(io.BytesIO(self.marg.file(vs)[1]))
        ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
        out = {}
        for i, s in enumerate(ET.fromstring(z.read("xl/workbook.xml")).iterfind("m:sheets/m:sheet", ns), 1):
            rows = {int(r.get("r")): {re.match("[A-Z]+",
                    c.get("r"))[0]: "".join(c.itertext()) for c in r} for r in ET.fromstring(z.read(f"xl/worksheets/sheet{i}.xml")).iter("{%s}row" % ns["m"])}
            out[s.get("name")] = rows
        return out

    def test_never_live(self):
        self.buy()
        for do in (lambda: self.t.test("marg"), lambda: self.t.send("marg", [1]), lambda: self.marg.send(load(self.b, 1)), lambda: self.t.create_names("marg", [1])):
            with self.assertRaisesRegex(Refused, "nothing can be sent to it directly. Save these entries as a file"):
                do()
        self.assertEqual(self.b.all("SELECT * FROM sync"), [])

    def test_every_type(self):
        entries = self.all_types()
        book = self.book(list(entries.values()))
        self.assertEqual(list(book), ["Sales", "Purchases", "Receipts and payments", "Sales returns", "Purchase returns", "How to import"])
        by_ref = {v["ref"]: v for v in entries.values()}
        seen = {}
        for sheet, rows in list(book.items())[:5]:
            columns = [label for label, _ in (MONEY if "payments" in sheet else BILLS)]
            letters = [chr(65 + i) for i in range(len(columns))]
            self.assertEqual([rows[3][a] for a in letters], columns)
            self.assertEqual(min(k for k in rows if k > 3), 4)
            for n in sorted(k for k in rows if k > 3):
                r = dict(zip(columns, (rows[n].get(a, "") for a in letters)))
                seen.setdefault(r["Entry Mark"], (sheet, []))[1].append(r)
        self.assertEqual(set(seen), set(by_ref))
        for ref, (sheet, rows) in seen.items():
            v = by_ref[ref]
            books = {}
            for e in v["entries"]:
                books[e["party"] or e["account"]] = e["amount"]
            if v["type"] in ("sale", "purchase", "credit_note", "debit_note"):
                self.assertEqual(sheet, {"sale": "Sales", "purchase": "Purchases", "credit_note": "Sales returns", "debit_note": "Purchase returns"}[v["type"]])

                def total(label): return sum(cell(r[label]) for r in rows)
                self.assertEqual({(cell(r["Bill Total"]), r["Bill Round Off"]) for r in rows}, {(v["total"], rows[0]["Bill Round Off"])})
                self.assertEqual(total("Line Total") + cell(rows[0]["Bill Round Off"]), abs(books[rows[0]["Party Name"]]))
                self.assertEqual(total("Taxable Value"), abs(books.get("Sales", 0) or books.get("Purchases", 0)))
                for t in ("CGST", "SGST", "IGST"):
                    self.assertEqual(total(t), abs(books.get(f"Output {t}", 0) or books.get(f"Input {t}", 0)))
                self.assertEqual([(r["Item Name"], Decimal(r["Quantity"]), r["HSN"]) for r in rows], [(ln["name"], ln["qty"], ln["hsn"]) for ln in v["lines"]])
                self.assertEqual(rows[0]["Main Flag"], {"sale": "S", "purchase": "P"}.get(v["type"], ""))
            else:
                r, = rows
                side = 1 if r["Dr or Cr"] == "Dr" else -1
                names = {k.removeprefix("Expense: "): a for k, a in books.items()}
                self.assertEqual(names, {r["Party or Ledger"]: side * cell(r["Amount"]), r["Other Ledger"]: -side * cell(r["Amount"])})
        self.assertEqual(seen[entries["purchase near"]["ref"]][1][0]["Bill Number"], "G/7")
        self.assertEqual(seen[entries["part return"]["ref"]][1][0]["Against Bill"], entries["sale near"]["number"])
        self.assertEqual({k: seen[entries[k]["ref"]][1][0]["Voucher Type"] for k in ("receipt", "payment", "expense", "contra", "capital", "plain journal", "undo receipt")},
                         {"receipt": "Receipt", "payment": "Payment", "expense": "Payment", "contra": "Contra", "capital": "Receipt", "plain journal": "Journal",
                                 "undo receipt": "Payment"})

    def test_salaries(self):
        """Busy takes the whole journal. The file for Marg has room for two sides only."""
        v = load(self.b, self.confirm(self.f.card(salary(self.b, self.f)))["id"])
        x = ET.fromstring(Busy({**DEFAULTS["busy"], "names": {}}, self.b.cfg)._voucher(v)[2])
        self.assertEqual((x.tag, sorted((a.findtext("AccountName"), (1 if a.findtext("AmountType") == "1" else -1) * paise(a.findtext("AmtMainCur").strip("-"))) for a in x.iter("AccDetail"))),
                         ("Journal", sorted((e["party"] or e["account"].removeprefix("Expense: "), e["amount"]) for e in v["entries"])))
        self.assertIn("more than two sides", self.t.dry_run("marg", [v["id"]])[0]["problem"])

    def test_rate_gives_the_taxable_value(self):
        for qty, rate in (("20000", "1"), ("9999", "0.35"), ("12345.678", "2.17")):
            v = load(self.b, self.confirm(self.card(fields("purchase", "Delhi Pipes", [("PVC pipe", qty, "nos", rate)], bill_no=qty, gst_mode="included")))["id"])
            row = self.book([v])["Purchases"][4]
            self.assertEqual(gst.paise(Decimal(row["J"]) * Decimal(row["K"])), cell(row["L"]))

    def test_party_named_like_an_account(self):
        self.b.add_party("Cash", "01", "Lal Chowk")
        paid = self.money("receipt", "Cash", amount="5", account="Bank")
        self.assertIn("take it for the account “Cash”", self.t.dry_run("marg", [paid["id"]])[0]["problem"])
        self.b.update_party(self.b.find("parties", "Cash")[0]["id"], name="Counter buyer")  # what the message asks for
        self.assertIn("\nParty or Ledger: Counter buyer\nDr or Cr: Cr\nAmount: 5.00\nOther Ledger: Bank\n", self.t.dry_run("marg", [paid["id"]])[0]["text"])

    def test_odd_names_and_preview(self):
        v = load(self.b, self.odd_sale()["id"])
        self.assertEqual(self.book([v])["Sales"][4]["D"], ODD)
        text = self.t.dry_run("marg", [v["id"]])[0]["text"]
        self.assertTrue(text.startswith("Sheet: Sales\n\nMain Flag: S\nBill Number: T/26-27/0001\nBill Date: 2026-12-26\nParty Name: " + ODD))
        self.assertIn("\nQuantity: 1\nRate before GST: 10\nTaxable Value: 10.00\nGST %: 18\n"
                      "CGST: 0.90\nSGST: 0.90\nIGST: 0.00\nLine Total: 11.80\nBill Round Off: 0.20\nBill Total: 12.00\n", text)
        with self.assertRaisesRegex(Refused, "at least one"):
            self.marg.file([])


if __name__ == "__main__":
    unittest.main()
