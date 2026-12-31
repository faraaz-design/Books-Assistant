"""Tally, against a pretend one that follows the behaviour other people measured on real copies. Nobody here has the real program."""
import codecs
import copy
import datetime as dt
import http.server
import json
import os
import re
import socket
import sys
import tempfile
import threading
import unittest
import xml.etree.ElementTree as ET
from collections import Counter
from decimal import Decimal
from unittest import mock
from xml.sax.saxutils import escape, quoteattr

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from books import Books  # noqa: E402
from flow import Flow  # noqa: E402
from test_books import salary  # noqa: E402
from transfers import Refused, Transfers, Unsure, load, tally  # noqa: E402

with open(os.path.join(ROOT, "config.json"), encoding="utf-8") as _f:
    CFG = json.load(_f)
TODAY = dt.date(2026, 12, 26)
VENDOR_GSTIN = "07AAAAA0000A1Z4"
UNKNOWN = "<RESPONSE>Unknown Request, cannot be processed</RESPONSE>"
COUNTERS = ("CREATED", "ALTERED", "DELETED", "LASTVCHID", "LASTMID", "COMBINED", "IGNORED", "ERRORS", "CANCELLED", "EXCEPTIONS")
CASH = ("Cash-in-Hand", "Bank Accounts")
GROUPS = CASH + ("Sundry Debtors", "Sundry Creditors", "Sales Accounts", "Purchase Accounts", "Duties & Taxes", "Indirect Expenses",
                 "Indirect Incomes", "Fixed Assets", "Current Assets", "Current Liabilities", "Loans (Liability)", "Capital Account")
TYPES = ("Sales", "Purchase", "Credit Note", "Debit Note", "Receipt", "Payment", "Contra", "Journal")
AMOUNT = re.compile(r"-?\d+\.\d\d")


def same(name):
    return re.sub(r"[\s/.-]", "", name).lower()


class Company:
    def __init__(self):
        self.ledgers = {"cash": {"NAME": "Cash", "PARENT": "Cash-in-Hand"}, same("Profit & Loss A/c"): {"NAME": "Profit & Loss A/c", "PARENT": ""}}
        self.units, self.items, self.vouchers, self.refused, self.made = {}, {}, {}, set(), 0


class No(Exception):
    """Tally's refusal: its text, and whether it counts as an error or an exception."""


class PretendTally(http.server.HTTPServer):
    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.companies, self.active = {"AI TEST": Company()}, "AI TEST"
        self.mode, self.education, self.numbering, self.status = "", False, "manual", "TallyPrime Server is Running"
        self.follows_dates, self.lists_nothing, self.names_active, self.seen, self.go = True, False, True, [], threading.Event()
        threading.Thread(target=self.serve_forever, args=(0.01,), daemon=True).start()

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], OSError):
            super().handle_error(request, client_address)

    def close(self):
        self.go.set()
        self.shutdown()
        self.server_close()

    @property
    def co(self):
        return self.companies["AI TEST"]

    def company(self, name):
        return next((c for n, c in self.companies.items() if n.strip().lower() == name.strip().lower()), None)

    def answer(self, text):
        try:
            root = ET.fromstring(text)
        except ET.ParseError:
            return UNKNOWN
        kind = root.findtext("HEADER/TALLYREQUEST").strip()
        return self.export(root) if kind == "Export" else self.import_(root) if kind == "Import Data" else UNKNOWN

    # ---- reading
    def export(self, root):
        desc = root.find("BODY/DESC")
        title, col = root.findtext("HEADER/ID"), desc.find("TDL/TDLMESSAGE/COLLECTION")
        assert col.get("NAME") == title
        if col.find("OBJECTS") is not None:
            assert desc.find(".//SVCURRENTCOMPANY") is None  # it would only hear its own words back
            return self.rows([f'<OBJECT NAME="CurrentCompany"><CURRENTCOMPANY>{escape(self.active)}</CURRENTCOMPANY></OBJECT>' if self.names_active else "<OBJECT/>"])
        kind, fetch = col.findtext("TYPE"), {x.strip() for x in col.findtext("FETCH").split(",")}
        if kind == "Company":
            return self.rows([self.row("COMPANY", n, {"NAME": n, "ALTVCHID": f" {c.made}"}, fetch) for n, c in self.companies.items()])
        co = self.company(desc.findtext("STATICVARIABLES/SVCURRENTCOMPANY", self.active))
        if not co or self.lists_nothing:
            return self.rows([])
        if kind in ("Ledger", "Unit", "StockItem"):
            return self.rows([self.row(kind.upper(), m["NAME"], m, fetch) for m in {"Ledger": co.ledgers, "Unit": co.units, "StockItem": co.items}[kind].values()])
        assert kind == "Voucher"
        formula = desc.findtext("TDL/TDLMESSAGE/SYSTEM")
        first, last = re.fullmatch(r'\$Date >= \$\$Date:"(\d{8})" AND \$Date <= \$\$Date:"(\d{8})"', formula).groups()
        assert desc.find("TDL/TDLMESSAGE/SYSTEM").get("NAME") == col.findtext("FILTERS")
        return self.rows([f'<VOUCHER REMOTEID="guid-{v["MASTERID"]:08x}">'  # not the id it was sent with
                          + "".join(f"<{k}>{escape(str(v[k]))}</{k}>" for k in ("DATE", "NARRATION", "MASTERID") if k in fetch) + "</VOUCHER>"
                          for v in co.vouchers.values() if first <= v["DATE"] <= last or not self.follows_dates])

    def row(self, tag, name, values, fetch):
        found = {k: ("&#4; " if k == "PARENT" else "") + escape(v) for k, v in values.items() if k in fetch and isinstance(v, str)}
        inside = "".join(f'<{k} TYPE="String">{v}</{k}>' for k, v in found.items())
        return f"<{tag} NAME={quoteattr(name)} RESERVEDNAME=\"\">{inside}</{tag}>"

    def rows(self, rows):
        return ("<ENVELOPE><HEADER><VERSION>1</VERSION><STATUS>1</STATUS></HEADER><BODY><DESC><CMPINFO><COMPANY>0</COMPANY></CMPINFO></DESC>"
                "<DATA><COLLECTION>\x05" + "".join(rows) + "</COLLECTION></DATA></BODY></ENVELOPE>")

    # ---- adding
    def import_(self, root):
        said, n = "", dict.fromkeys(COUNTERS, 0)
        name = root.findtext("BODY/IMPORTDATA/REQUESTDESC/STATICVARIABLES/SVCURRENTCOMPANY")
        co, report = self.company(name), root.findtext("BODY/IMPORTDATA/REQUESTDESC/REPORTNAME")
        if report == "All Masters" and not co:
            return f"<RESPONSE><LINEERROR>Could not set 'SVCurrentCompany' to '{escape(name)}'</LINEERROR></RESPONSE>"
        co = co or self.companies[self.active]  # an unknown name on a voucher lands in whatever is open
        for message in root.findall("BODY/IMPORTDATA/REQUESTDATA/TALLYMESSAGE"):
            for x in message:
                assert x.get("ACTION") == "Create", "only adding is allowed"
                try:
                    n[(self.voucher if report == "Vouchers" else self.master)(co, x, n)] += 1
                except No as e:
                    said, counter = e.args
                    n[counter] += 1
        return "<RESPONSE>" + (f"<LINEERROR>{escape(said)}</LINEERROR>" if said else "") + "".join(f"<{k}>{v}</{k}>" for k, v in n.items()) + "</RESPONSE>"

    def master(self, co, x, n):
        name, book = x.get("NAME"), {"LEDGER": co.ledgers, "UNIT": co.units, "STOCKITEM": co.items}[x.tag]
        if x.findtext("NAME") != name:
            raise No("", "EXCEPTIONS")
        m = {**{c.tag: c.text or "" for c in x if len(c) == 0}, "xml": x}
        if x.tag == "LEDGER" and m["PARENT"] not in GROUPS:
            raise No(f"Group '{m['PARENT']}' does not exist!", "EXCEPTIONS")
        if x.tag == "STOCKITEM" and m["BASEUNITS"] not in [u["NAME"] for u in co.units.values()]:
            raise No(f"Unit '{m['BASEUNITS']}' does not exist!", "EXCEPTIONS")
        if m.get("GSTDUTYHEAD") not in ("CGST", "IGST", "State Tax", "SGST/UTGST", "UT Tax", "Cess", None):
            del m["GSTDUTYHEAD"]
        there = same(name) in book
        book[same(name)] = m
        return "ALTERED" if there else "CREATED"

    def money(self, x):
        tags = [c.tag for c in x]
        yes, amount = x.findtext("ISDEEMEDPOSITIVE"), x.findtext("AMOUNT")
        if tags.index("ISDEEMEDPOSITIVE") > tags.index("AMOUNT") or not AMOUNT.fullmatch(amount) or (yes == "Yes") != (amount[0] == "-"):
            raise No("", "EXCEPTIONS")
        return Decimal(amount)

    def ledger(self, co, name):
        if same(name) not in co.ledgers:
            raise No(f"Ledger '{name}' does not exist!", "EXCEPTIONS")
        return co.ledgers[same(name)]

    def voucher(self, co, x, n):
        ref, day, kind, number = x.get("REMOTEID"), x.findtext("DATE"), x.findtext("VOUCHERTYPENAME"), x.findtext("VOUCHERNUMBER") or ""
        try:
            v = {**{c.tag: c.text or "" for c in x if len(c) == 0}, "legs": [], "items": [], "bills": [], "xml": x}
            if kind not in TYPES or kind != x.get("VCHTYPE"):
                raise No(f"Voucher type '{kind}' does not exist!", "EXCEPTIONS")
            if not re.fullmatch(r"\d{8}", day) or self.education and day[6:] not in ("01", "02", "31"):
                raise No(f"Voucher date is missing for: '{kind}' voucher {number}.", "EXCEPTIONS")
            invoice = x.findtext("ISINVOICE") == "Yes"
            assert x.get("OBJVIEW") == ("Invoice Voucher View" if invoice else "Accounting Voucher View")
            for leg in x.findall("LEDGERENTRIES.LIST" if invoice else "ALLLEDGERENTRIES.LIST"):  # the other tag is dropped without a word
                ledger = self.ledger(co, leg.findtext("LEDGERNAME"))
                v["legs"].append((ledger["NAME"], self.money(leg)))
                if ledger.get("ISBILLWISEON") == "Yes":  # dropped without a word otherwise
                    v["bills"] += [(b.findtext("NAME"), b.findtext("BILLTYPE"), Decimal(b.findtext("AMOUNT"))) for b in leg.findall("BILLALLOCATIONS.LIST")]
            for it in x.findall("ALLINVENTORYENTRIES.LIST"):
                item = co.items.get(same(it.findtext("STOCKITEMNAME")))
                if not item:
                    raise No("", "EXCEPTIONS")
                amount, share = self.money(it), it.find("ACCOUNTINGALLOCATIONS.LIST")
                qty = it.findtext("ACTUALQTY")
                if qty and not re.fullmatch(r"\d+(\.\d+)? " + re.escape(item["BASEUNITS"]), qty) or qty and not it.findtext("RATE").endswith("/" + item["BASEUNITS"]):
                    raise No("", "EXCEPTIONS")
                assert it.findtext("BILLEDQTY") == qty and self.money(share) == amount
                for b in it.findall("BATCHALLOCATIONS.LIST"):
                    got = [b.findtext(k) for k in ("AMOUNT", "ACTUALQTY", "GODOWNNAME", "BATCHNAME")]
                    assert got == [it.findtext("AMOUNT"), qty, "Main Location", "Primary Batch"]
                v["legs"].append((self.ledger(co, share.findtext("LEDGERNAME"))["NAME"], amount))
                v["items"].append((item["NAME"], Decimal(qty.split()[0]) if qty else None, it.findtext("RATE"), amount, it.findtext("GSTHSNNAME")))
            groups = [(self.ledger(co, name)["PARENT"] in CASH, a) for name, a in v["legs"]]
            debit, credit = -sum(a for _, a in v["legs"] if a < 0), sum(a for _, a in v["legs"] if a > 0)
            if debit != credit or not v["legs"]:
                raise No(f"Voucher totals do not match! Dr: {debit} Cr: {credit} Diff: {abs(debit - credit)}", "EXCEPTIONS")
            right = {"Contra": all(c for c, _ in groups), "Receipt": any(c and a < 0 for c, a in groups), "Payment": any(c and a > 0 for c, a in groups),
                     "Journal": not any(c for c, _ in groups)}
            if not right.get(kind, invoice):
                raise No("", "EXCEPTIONS")
            if not number and self.numbering != "automatic":
                raise No("Voucher Number cannot be left BLANK!", "ERRORS")
            if self.numbering == "automatic":
                v["VOUCHERNUMBER"] = str(1 + sum(o["VOUCHERTYPENAME"] == kind for o in co.vouchers.values()))
            elif any(o["VOUCHERTYPENAME"] == kind and o["VOUCHERNUMBER"] == number and r != ref for r, o in co.vouchers.items()):
                raise No("", "EXCEPTIONS")
        except No:
            co.refused.add(ref)
            raise
        there = co.vouchers.get(ref)
        co.made += 1
        v["MASTERID"] = there["MASTERID"] if there else 1 + max((o["MASTERID"] for o in co.vouchers.values()), default=294)
        co.vouchers[ref], n["LASTVCHID"] = v, v["MASTERID"]
        return "ALTERED" if there or ref in co.refused else "CREATED"  # measured: a new entry counts as changed when the same id was refused before


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, raw, kind="text/xml", more=0):
        self.send_response(500 if self.server.mode == "error" else 200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(raw) + more))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        assert self.path == "/status"
        self.reply(f"<RESPONSE>{self.server.status}</RESPONSE>".encode())

    def do_POST(self):
        s, raw = self.server, self.rfile.read(int(self.headers["Content-Length"]))
        kind, wide = self.headers["Content-Type"], "utf-16" in self.headers["Content-Type"]
        assert self.path == "/" and kind.startswith("text/xml")
        if wide != raw.startswith(codecs.BOM_UTF16_LE):
            return self.reply(UNKNOWN.encode())
        text = raw.decode("utf-16") if wide else raw.decode("ascii", "replace")
        adding = "Import Data" in text
        s.seen.append(text)
        if adding and s.mode == "breaks before":
            self.close_connection = True
            return self.connection.shutdown(socket.SHUT_RDWR)
        out = s.answer(text)
        if adding and s.mode in ("breaks after", "silent"):
            if s.mode == "silent":
                s.go.wait(5)
            self.close_connection = True
            return self.connection.shutdown(socket.SHUT_RDWR)
        out = {"nonsense": "<html>?</html", "no counters": "<RESPONSE></RESPONSE>", "not understood": UNKNOWN}.get(s.mode, out) if adding else out
        raw = out.encode("utf-16-le") if wide else out.encode("ascii", "replace")
        self.reply(raw[:-20] if adding and s.mode == "half" else raw, kind, 20 if adding and s.mode == "half" else 0)


class WithTally(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.b = Books(copy.deepcopy(CFG), folder.name)
        self.addCleanup(self.b.db.close)
        self.f = Flow(self.b)
        self.tally = PretendTally()
        self.addCleanup(self.tally.close)
        self.names = {}
        self.b.add_party("Galaxy Traders", "01", "Lal Chowk, Srinagar")
        self.b.add_party("Delhi Pipes", "07", "Karol Bagh, Delhi", VENDOR_GSTIN)
        for name, unit, hsn, rate in (("PVC pipe", "nos", "3917", "18"), ("Walnuts", "kg", "0802", "5"), ("Fitting work", "job", "9954", "18")):
            self.b.set_tax(self.b.add_item(name, unit), hsn, rate, "2017-07-01")

    def program(self, **options):
        return tally.Tally({"host": "127.0.0.1", "port": self.tally.server_port, "company": "AI TEST", "names": self.names, **options}, self.b.cfg)

    def transfers(self):
        return Transfers(self.b, {"tally": {"live": True, "port": self.tally.server_port, "names": self.names}}, threading.Lock())

    def post(self, draft):
        card = self.f.card(draft)
        while "question" in card:
            self.assertRegex(card["question"]["ask"], "^stock", card["question"]["text"])
            self.f.answer(draft, card["question"]["ask"], {"choice": "yes"})
            card = self.f.card(draft)
        self.assertEqual(card["preview"]["blocked"], [])
        self.f.confirm(draft, card["preview"]["hash"])
        return self.b.one("SELECT id FROM vouchers WHERE draft_id=?", draft)["id"]

    def entry(self, intent, party="", items=(), date="2026-12-05", **more):
        f = {"intent": intent, "party": party, "date": date, "gst_mode": "extra", "items": [dict(zip(("name", "qty", "unit", "price"), i)) for i in items], **more}
        return self.post(self.f.start("test", f, TODAY, typed=True))

    def undo(self, voucher_id, **qty):
        draft = self.f.start_reversal(voucher_id, "damaged <in> transit & sent back", TODAY)
        if qty:
            edits = {x["name"]: x["value"] for x in self.f.card(draft)["preview"]["edits"]}
            self.f.edit(draft, {**edits, **{k: q for k in edits if k.startswith("back") for q in qty.values()}})
        return self.post(draft)

    def opening(self):
        return self.post(self.f.start_opening({"money": [{"account": "Cash", "amount": "90000"}], "parties": [{"name": "Galaxy Traders", "owes_me": "700"}],
                                               "items": [{"name": "Walnuts", "qty": "10", "unit": "kg", "cost": "600"}]}, "2026-04-01", TODAY))

    def every_kind(self):
        """One of each, and the number Tally should file it under."""
        out = {}

        def add(kind, voucher_id):
            out[voucher_id] = kind
            return voucher_id
        bill = add("Purchase", self.entry("purchase", "Delhi Pipes", [("PVC pipe", "100", "nos", "1000.55"), ("Walnuts", "12.5", "kg", "640")], bill_no="DP/77"))
        self.b.add_party("Noor & Sons", "01", "Sopore\nBaramulla 193201", "")
        add("Purchase", self.entry("purchase", "Noor & Sons", [("Walnuts", "33.333", "kg", "701.35")], bill_no="9", gst_mode="none"))
        self.b.add_party("Lal-Chowk/Hardware", "01", "Srinagar", "01AAAAB0000A1ZF")
        add("Purchase", self.entry("purchase", "Lal-Chowk/Hardware", [("PVC pipe", "7", "nos", "33.33")], bill_no="10"))
        near = add("Sales", self.entry("sale", "Galaxy Traders", [("PVC pipe", "11", "nos", "1499.99"), ("Walnuts", "2.5", "kg", "33.33"),
                                                                     ("Fitting work", "1", "job", "350")], discount="7.5"))
        far = add("Sales", self.entry("sale", "Delhi Pipes", [("PVC pipe", "3", "nos", "1500")], gst_mode="included"))
        add("Sales", self.entry("sale", "Galaxy Traders", [("PVC pipe", "1", "nos", "1500")], ship_to="Karol Bagh, Delhi"))
        undone = [add("Receipt", self.entry("receipt", "Galaxy Traders", amount="1234.56", account="Bank")),
                  add("Payment", self.entry("payment", "Delhi Pipes", amount="0.05", account="Cash")),
                  add("Payment", self.entry("expense", amount="300", account="Cash", category="Rent", note="Shop \"rent\" < December > & water")),
                  add("Contra", self.entry("journal", debit="Bank", credit="Cash", amount="500"))]
        add("Receipt", self.entry("journal", debit="Bank", credit="Owner's capital", amount="10000"))
        add("Payment", self.entry("journal", debit="Furniture and equipment", credit="Bank", amount="999.99"))
        add("Journal", self.entry("journal", debit="Interest and bank charges", credit="Loans taken", amount="45"))
        undone += [add("Journal", self.post(salary(self.b, self.f))), add("Payment", self.entry("payment", "Bashir Ali", amount="9000", account="Bank")), add("Receipt", self.entry("receipt", "Zoya Jan", amount="50", account="Cash"))]
        add("Credit Note", self.undo(near, some="0.5"))
        add("Credit Note", self.undo(far))
        add("Debit Note", self.undo(bill, some="4"))
        for old, kind in zip(undone, ("Payment", "Receipt", "Receipt", "Contra", "Journal", "Receipt", "Payment")):
            add(kind, self.undo(old))
        return out

    def agree(self, voucher_id):
        """Every amount and quantity in Tally is the one in the books."""
        v = load(self.b, voucher_id)
        there, theirs, ours = self.tally.co.vouchers[v["ref"]], Counter(), Counter()
        for name, amount in there["legs"]:
            theirs[name] -= int(amount * 100)
        for e in v["entries"]:
            name = e["party"] if e["account"] in ("Debtors", "Creditors", "Staff") else e["account"].replace("Expense: ", "")
            ours[self.names.get(name, name)] += e["amount"]
        self.assertEqual(theirs, ours, v["number"])
        goods = [ln for ln in v["lines"]]
        self.assertEqual([(i[0], i[1], abs(i[3]) * 100, i[4]) for i in there["items"]],
                         [(ln["name"], None if ln["hsn"].startswith("99") else ln["qty"], abs(ln["taxable"]), ln["hsn"] or None) for ln in goods])
        self.assertEqual((there["DATE"], there["VOUCHERNUMBER"]), (v["date"].replace("-", ""), v["number"]))
        self.assertIn(v["ref"], there["NARRATION"])
        return v, there


class Everything(WithTally):
    def test_every_kind_of_entry(self):
        kinds, t = self.every_kind(), self.transfers()
        ids = list(kinds)
        names = t.missing("tally", ids)
        self.assertEqual([m["name"] for m in names if m["kind"] != "ledger"], ["nos", "kg", "job", "PVC pipe", "Walnuts", "Fitting work"])
        self.assertNotIn("Cash", [m["name"] for m in names])
        self.assertEqual(self.tally.co.units, {})  # looking adds nothing
        made = t.create_names("tally", ids)
        self.assertEqual((sorted(made), t.missing("tally", ids)), (sorted(m["name"] for m in names), []))
        self.assertEqual({r["status"] for r in t.send("tally", ids)}, {"sent"}, t.rows("tally", status="refused"))
        for voucher_id, kind in kinds.items():
            v, there = self.agree(voucher_id)
            self.assertEqual(there["VOUCHERTYPENAME"], kind, v["number"])
        self.assertEqual(len(self.tally.co.vouchers), len(ids))
        for _ in range(2):
            t.send("tally", ids)
        self.assertEqual((len(self.tally.co.vouchers), self.tally.co.made, t.counts("tally")["waiting"]), (len(ids), len(ids), 0))

    def test_what_an_invoice_and_its_return_carry(self):
        self.entry("purchase", "Delhi Pipes", [("PVC pipe", "9", "nos", "10")], bill_no="DP/77")
        sold = self.entry("sale", "Delhi Pipes", [("PVC pipe", "2", "nos", "100")], discount="10")
        back = self.undo(sold, some="1")
        t, ids = self.transfers(), [1, sold, back]
        t.create_names("tally", ids)
        t.send("tally", ids)
        v, there = self.agree(sold)
        self.assertEqual({k: there.get(k) for k in ("PARTYLEDGERNAME", "PARTYGSTIN", "STATENAME", "PLACEOFSUPPLY", "GSTREGISTRATIONTYPE", "REFERENCE", "NARRATION")},
                         {"PARTYLEDGERNAME": "Delhi Pipes", "PARTYGSTIN": VENDOR_GSTIN, "STATENAME": "Delhi", "PLACEOFSUPPLY": "Delhi",
                          "GSTREGISTRATIONTYPE": "Regular", "REFERENCE": v["number"],
                          "NARRATION": f"{v['ref']} {v['number']}"})
        self.assertEqual([x.text for x in there["xml"].iter("ADDRESS")], ["Karol Bagh, Delhi"])
        self.assertEqual((there["items"], there["bills"]), ([("PVC pipe", Decimal(2), "90/nos", Decimal("180.00"), "3917")], [(v["number"], "New Ref", Decimal("-212.00"))]))
        self.assertEqual(dict(there["legs"])["Output IGST"], Decimal("32.40"))
        _, note = self.agree(back)
        self.assertEqual((note["ORIGINVOICENUMBER"], note["ORIGINVOICEDATE"], note["bills"]), (v["number"], "20261205", [(v["number"], "Agst Ref", Decimal("106.00"))]))
        _, bought = self.agree(1)
        self.assertEqual((bought["REFERENCE"], bought["VOUCHERNUMBER"], bought["PLACEOFSUPPLY"], bought["STATENAME"]), ("DP/77", "PUR/26-27/0001", "Jammu & Kashmir", "Delhi"))

    def test_what_new_names_carry(self):
        ids = [self.entry("purchase", "Delhi Pipes", [("PVC pipe", "9", "nos", "10")], bill_no="1"), self.entry("receipt", "Galaxy Traders", amount="5", account="Bank")]
        self.transfers().create_names("tally", ids)
        co = self.tally.co
        self.assertEqual({m["NAME"]: m["PARENT"] for m in co.ledgers.values()},
                         {"Cash": "Cash-in-Hand", "Profit & Loss A/c": "", "Purchases": "Purchase Accounts", "Input IGST": "Duties & Taxes", "Round off": "Indirect Expenses",
                          "Bank": "Bank Accounts", "Delhi Pipes": "Sundry Creditors", "Galaxy Traders": "Sundry Debtors"})
        self.assertEqual((co.ledgers["inputigst"]["GSTDUTYHEAD"], co.items["pvcpipe"]["BASEUNITS"]), ("IGST", "nos"))
        party, item = co.ledgers["delhipipes"]["xml"], co.items["pvcpipe"]["xml"]
        self.assertEqual([party.findtext(x) for x in ("LEDMAILINGDETAILS.LIST/ADDRESS.LIST/ADDRESS", "LEDMAILINGDETAILS.LIST/STATE",
                                                      "LEDGSTREGDETAILS.LIST/GSTIN", "LEDGSTREGDETAILS.LIST/APPLICABLEFROM")],
                         ["Karol Bagh, Delhi", "Delhi", VENDOR_GSTIN, "20260401"])
        self.assertEqual((item.findtext("HSNDETAILS.LIST/HSNCODE"), [x.text for x in item.iter("GSTRATE")]), ("3917", ["9", "9", "18"]))

    def test_new_names_know_what_later_entries_know(self):
        self.b.add_party("Farmer", "01", "Sopore")
        ids = [self.entry("purchase", "Farmer", [("Walnuts", "9", "kg", "10")], bill_no="1", gst_mode="none"), self.entry("receipt", "Galaxy Traders", amount="5", account="Cash")]
        self.b.update_party(self.b.find("parties", "Galaxy Traders")[0]["id"], gstin="01AAAAB0000A1ZF")
        ids.append(self.entry("sale", "Galaxy Traders", [("Walnuts", "1", "kg", "20")]))
        self.b.set_tax(self.b.find("items", "Walnuts")[0]["id"], "0802", "18", "2026-12-06")
        ids.append(self.undo(ids[-1]))  # made today, with the rate of the sale
        for more, rate in ([], "5"), ([self.entry("sale", "Galaxy Traders", [("Walnuts", "1", "kg", "20")], date="2026-12-07")], "18"):
            rows = {m["name"]: m for m in self.transfers().missing("tally", more + ids)}
            self.assertEqual((rows["Walnuts"]["rate"], rows["Galaxy Traders"]["gstin"]), (rate, "01AAAAB0000A1ZF"))

    def test_a_category_with_another_name(self):
        self.names = {"Rent": "Shop Rent"}
        spent = self.entry("expense", amount="5", account="Cash", category="Rent")
        self.assertEqual([m["name"] for m in self.transfers().missing("tally", [spent])], ["Shop Rent"])

    def test_opening_balances_are_left_to_the_user(self):
        first = self.opening()
        back = self.undo(first)
        rows = self.transfers().dry_run("tally", [first, back])
        self.assertEqual([(r["text"], "Leave this entry out" in r["problem"]) for r in rows], [("", True)] * 2)
        self.assertEqual(self.transfers().missing("tally", [first, back]), [])

    def test_the_file(self):
        ids = [i for i in self.every_kind()]
        name, data = self.transfers().file("tally", ids)
        root = ET.fromstring(data)
        self.assertEqual((name, len(root.findall(".//VOUCHER")), root.findtext(".//SVCURRENTCOMPANY")), ("tally-entries.xml", len(ids), "AI TEST"))
        self.transfers().create_names("tally", ids)
        self.assertIn(f"<CREATED>{len(ids)}</CREATED>", self.tally.answer(data.decode()))
        for i in ids:
            self.agree(i)
        with self.assertRaisesRegex(Refused, "^OB/26-27/0001: Opening"):
            self.transfers().file("tally", ids + [self.opening()])

    def test_dry_run_is_word_for_word(self):
        ids = [self.entry("receipt", "Galaxy Traders", amount="5", account="Bank")]
        t = self.transfers()
        t.create_names("tally", ids)
        text = t.dry_run("tally", ids)[0]["text"]
        t.send("tally", ids)
        self.assertEqual([x for x in self.tally.seen if "<VOUCHER " in x], [text])


class Trouble(WithTally):
    def setUp(self):
        super().setUp()
        self.t = self.transfers()
        self.id = self.entry("receipt", "Galaxy Traders", amount="500", account="Cash")
        self.v = load(self.b, self.id)

    def ready(self):
        self.t.create_names("tally", [self.id])

    def send(self):
        return self.t.send("tally", [self.id])[0]

    def test_check(self):
        self.assertEqual(self.t.test("tally"), "Connected to AI TEST in Tally")
        self.tally.companies["Old books"] = Company()
        self.assertEqual(self.t.test("tally"), "Connected to AI TEST in Tally")  # two open, and ours is the active one
        self.tally.active = "Old books"
        self.assertRaisesRegex(Refused, "Several companies are open in Tally: AI TEST, Old books. Close all but AI TEST", self.t.test, "tally")
        self.tally.active, self.tally.names_active = "AI TEST", False
        self.assertRaisesRegex(Refused, "Several companies", self.t.test, "tally")
        del self.tally.companies["AI TEST"]
        self.assertRaisesRegex(Refused, "AI TEST is not open in Tally. Open there: Old books", self.t.test, "tally")
        self.tally.companies = {"Ai Test": Company()}
        self.assertRaisesRegex(Refused, "not open", self.t.test, "tally")
        self.tally.companies = {}
        self.assertRaisesRegex(Refused, "Open it there first", self.t.test, "tally")
        self.assertRaisesRegex(Refused, "Type the company name", self.program(company=" ").check)
        self.tally.status = "Something else"
        self.assertRaisesRegex(Refused, "it is not Tally", self.t.test, "tally")
        self.tally.close()
        self.assertRaisesRegex(Refused, "Open Tally and your company", self.t.test, "tally")

    def test_wrong_company_gets_nothing(self):
        self.ready()
        wrong = self.tally.companies["Another"] = Company()
        self.tally.active = "Another"
        for do in (self.program().send, self.program().check):
            self.assertRaises(Refused, do, *([self.v] if do.__name__ == "send" else []))
        self.assertRaises(Refused, self.program().create, [{"kind": "ledger", "name": "X", "group": "Capital Account"}])
        self.assertIsNone(self.program().find(self.v))
        self.assertEqual((wrong.vouchers, self.tally.co.vouchers, len(wrong.ledgers)), ({}, {}, 2))

    def test_company_switched_between_two_entries(self):
        self.ready()
        p = self.program()
        p.check()
        self.tally.companies = {"Another": Company()}
        self.tally.active = "Another"
        self.assertRaisesRegex(Refused, "AI TEST is not open", p.send, self.v)
        self.assertEqual(self.tally.companies["Another"].vouchers, {})

    def test_missing_names_are_told_before_sending(self):
        r = self.send()
        self.assertEqual((r["status"], r["detail"]), ("refused", "Tally does not have: Galaxy Traders. Add the missing names first, then send this again."))
        self.assertFalse(any("<VOUCHER " in x for x in self.tally.seen))
        self.ready()
        self.assertEqual(self.send()["status"], "sent")
        self.agree(self.id)

    def test_refused_then_corrected(self):
        self.ready()
        self.tally.education = True
        r = self.send()
        self.assertEqual((r["status"], "Educational mode" in r["detail"], self.tally.co.vouchers), ("refused", True, {}))
        self.tally.education = False
        self.assertEqual(self.send()["status"], "unsure")  # Tally calls this new entry a change
        self.assertEqual(self.send()["status"], "sent")  # so it is looked up, not sent again
        self.assertEqual((len(self.tally.co.vouchers), self.tally.co.made), (1, 1))
        self.agree(self.id)

    def test_lists_are_read_once_for_many_entries(self):
        self.ready()
        ids = [self.id] + [self.entry("receipt", "Galaxy Traders", amount=str(n), account="Cash") for n in range(1, 6)]
        self.tally.seen.clear()
        self.assertEqual({r["status"] for r in self.t.send("tally", ids)}, {"sent"})
        self.assertEqual(sum("<TYPE>Ledger</TYPE>" in x for x in self.tally.seen), 1)

    def test_reasons(self):
        self.ready()
        p = self.program()
        p.missing([self.v])
        ledgers, self.tally.co.ledgers = self.tally.co.ledgers, {}  # deleted in Tally in the meantime
        self.assertRaisesRegex(Refused, "Tally has no ledger named “Cash”", p.send, self.v)
        self.tally.co.ledgers = ledgers
        other = load(self.b, self.entry("receipt", "Galaxy Traders", amount="1", account="Cash"))
        self.program().send(other)
        same_number = {**other, "ref": "BA-other"}
        self.assertRaisesRegex(Refused, "the number is already used in Tally", self.program().send, same_number)
        for said, plain in (("Voucher Number cannot be left BLANK!", "Manual Override"), ("Voucher totals do not match! Dr: 1 Cr: 2 Diff: 1", "two sides"),
                            ("Stock Item 'A' does not exist!", "no stock item named “A”"),
                            ("Could not set 'SVCurrentCompany' to 'x'", "no longer open"), ("Cannot use 'S': Ledger under Stock-in-Hand!", "stock ledger"),
                            ("Duplicate Entry!", "already uses"), ("Odd", "Tally said: Odd"), ("", "no reason")):
            self.assertIn(plain, tally.reason(said))

    def test_broken_connection_after_sending(self):
        self.ready()
        for mode in ("breaks after", "half", "nonsense", "no counters"):
            with self.subTest(mode):
                self.tally.mode = mode
                self.assertEqual(self.send()["status"], "unsure")
                self.tally.mode = ""
                self.assertEqual(self.send()["status"], "sent")
                self.assertEqual((len(self.tally.co.vouchers), self.tally.co.made), (1, 1))
                self.tally.co.vouchers, self.tally.co.made = {}, 0
                self.b.db.execute("DELETE FROM sync")

    def test_broken_connection_before_it_was_added(self):
        self.ready()
        self.tally.mode = "breaks before"
        self.assertEqual(self.send()["status"], "unsure")
        self.assertEqual(self.program().find(self.v), "")
        self.tally.mode = ""
        self.assertEqual(self.send()["status"], "sent")
        self.assertEqual(len(self.tally.co.vouchers), 1)

    def test_a_message_box_blocks_tally(self):
        self.ready()
        self.tally.mode = "silent"
        with mock.patch.object(tally, "WAIT", 0.3):
            r = self.send()
        self.assertEqual((r["status"], "Look at the Tally window" in r["detail"]), ("unsure", True))
        self.tally.go.set()

    def test_error_answers(self):
        self.ready()
        self.tally.mode = "not understood"
        self.assertEqual(self.send(), {"id": self.id, "status": "refused", "detail": "Tally could not read this entry, so nothing was added."})
        self.tally.mode = "error"
        self.assertRaisesRegex(Refused, "Look at the Tally window", self.t.test, "tally")

    def test_already_there_is_never_sent(self):
        self.ready()
        self.assertEqual(self.program().find(self.v), "")
        first = self.program().send(self.v)
        self.assertEqual((first, self.program().find(self.v), self.program().send(self.v)), ("295", "295", "295"))
        self.assertEqual(sum("<VOUCHER " in x for x in self.tally.seen), 1)  # also when the books forgot that it was sent
        self.assertEqual(self.tally.co.made, 1)

    def test_find_does_not_guess(self):
        self.ready()
        p, other = self.program(), load(self.b, self.entry("receipt", "Galaxy Traders", amount="1", account="Cash", date="2026-11-30"))
        p.send(other)
        self.assertEqual(p.find(self.v), "")  # nothing in December, but other months were listed
        self.tally.follows_dates = False
        self.assertIsNone(p.find(self.v))
        self.tally.follows_dates, self.tally.lists_nothing = True, True
        self.assertIsNone(p.find(self.v))
        self.assertRaisesRegex(Refused, "cannot tell.*type any one there by hand", p.send, self.v)
        self.assertRaises(Refused, p.missing, [self.v])  # no company is without ledgers
        self.tally.close()
        self.assertIsNone(p.find(self.v))
        self.assertEqual(len(self.tally.co.vouchers), 1)

    def test_names_that_are_there_stay_as_they_are(self):
        co = self.tally.co
        co.ledgers["galaxytraders"] = {"NAME": "GALAXY-TRADERS ", "PARENT": "Current Assets"}
        self.assertEqual(self.t.missing("tally", [self.id]), [])
        self.assertEqual(self.program().create([{"kind": "ledger", "name": "Galaxy Traders", "group": "Sundry Debtors"}]), [])
        self.assertEqual(co.ledgers["galaxytraders"]["PARENT"], "Current Assets")
        self.assertEqual(self.send()["status"], "sent")

    def test_a_longer_name_with_hindi_is_another_name(self):
        self.tally.co.ledgers["x"] = {"NAME": "Galaxy Traders (गैलेक्सी)", "PARENT": "Sundry Debtors"}
        self.assertEqual([m["name"] for m in self.t.missing("tally", [self.id])], ["Galaxy Traders"])

    def test_unit_spelled_another_way(self):
        ids = [self.entry("purchase", "Delhi Pipes", [("PVC pipe", "9", "nos", "10")], bill_no="1")]
        self.tally.co.units["nos"] = {"NAME": "Nos"}
        self.assertRaisesRegex(Refused, "set the Tally name of nos to Nos", self.t.missing, "tally", ids)
        self.names = {"nos": "Nos", "Purchases": "Purchase A/c", "Input IGST": "IGST Input 18%"}
        t = self.transfers()
        self.assertEqual(t.create_names("tally", ids), ["PVC pipe", "Delhi Pipes", "Purchase A/c", "IGST Input 18%", "Round off"])
        self.assertEqual(t.send("tally", ids)[0]["status"], "sent")
        self.agree(ids[0])

    def test_an_item_kept_in_another_unit(self):
        co, sold = self.tally.co, [self.entry("purchase", "Delhi Pipes", [("Walnuts", "9", "kg", "10")], bill_no="1")]
        co.units, co.items["walnuts"] = {"kg": {"NAME": "kg"}, "bag": {"NAME": "bag"}}, {"NAME": "Walnuts", "BASEUNITS": "bag"}
        self.assertRaisesRegex(Refused, "Tally keeps Walnuts in “bag” and these books keep it in “kg”", self.t.missing, "tally", sold)
        self.names = {"Walnuts": "Walnuts loose"}
        self.assertIn("Walnuts loose", self.transfers().create_names("tally", sold))

    def test_adding_names_stops_at_the_first_problem(self):
        self.ready()
        rows = [{"kind": "ledger", "name": n, "group": g} for n, g in (("One", "Capital Account"), ("Two", "No such group"), ("Three", "Capital Account"))]
        self.assertRaisesRegex(Refused, "Two: Tally has no group named “No such group”.*Added before that: One.", self.program().create, rows)
        self.tally.mode = "breaks after"
        self.assertRaisesRegex(Unsure, "^Three: ", self.program().create, rows[2:])
        self.tally.mode = ""
        self.assertEqual(self.program().create(rows[2:]), [])
        tax = {"kind": "ledger", "name": "Tax", "group": "Duties & Taxes", "tax": "SGST"}  # a spelling Tally drops
        self.assertRaisesRegex(Refused, "did not keep the kind of tax.*Tax to SGST", self.program().create, [tax])

    def test_a_party_named_like_an_account(self):
        self.b.add_party("Cash", "01", "Jammu")
        bad = self.entry("receipt", "Cash", amount="1", account="Bank")
        self.assertIn("also the name of an account", self.t.dry_run("tally", [bad])[0]["problem"])
        self.f.edit_party(self.b.find("parties", "Cash")[0]["id"], {"name": "Cash customer"})  # what the text tells the user to do
        self.assertIn("<LEDGERNAME>Cash customer</LEDGERNAME>", self.t.dry_run("tally", [bad])[0]["text"])

    def test_names_that_only_look_alike(self):
        """Tally drops full stops and spaces when a name is added, so the second of these must not end up on the first."""
        for name in ("Pipe 1.5 inch", "Pipe 15 inch"):
            self.b.set_tax(self.b.add_item(name, "nos"), "3917", "18", "2017-07-01")
        self.b.add_party("Alnoor", "01", "Jammu")
        self.b.add_party("Al Noor", "01", "Sopore")
        ids = [self.entry("receipt", "Alnoor", amount="5", account="Cash"), self.entry("receipt", "Al Noor", amount="6", account="Cash"),
               self.entry("purchase", "Delhi Pipes", [("Pipe 1.5 inch", "2", "nos", "10"), ("Pipe 15 inch", "2", "nos", "900")], bill_no="1")]
        self.t.create_names("tally", [self.id, ids[0]])
        self.assertEqual([r["status"] for r in self.t.send("tally", ids[:2])], ["sent", "refused"])
        self.assertRaisesRegex(Refused, "“Al Noor” and “Alnoor” for one name", self.t.missing, "tally", ids[1:2])
        self.assertRaisesRegex(Refused, "“Pipe 15 inch” and “Pipe 1.5 inch” for one name", self.t.missing, "tally", ids[2:])
        self.names = {"Al Noor": "Al Noor Sopore", "Pipe 15 inch": "Pipe fifteen inch"}
        t = self.transfers()
        t.create_names("tally", ids)
        self.assertEqual([r["status"] for r in t.send("tally", ids)], ["sent"] * 3)
        for i in ids[:2]:
            self.agree(i)


class OddNames(WithTally):
    NAMES = ['Ram & Sons <Traders> "Best" \'Shop\'', "काली शॉल भंडार, श्रीनगर", "Rose 🌹 Boutique", "Long " + "name " * 200 + "end", "Bad\x04Name\ud800", "]]><!-- &amp; &#4;"]

    def test_names_survive(self):
        ids = []
        for i, name in enumerate(self.NAMES):
            clean = name.encode("utf-8", "ignore").decode()  # the database itself cannot hold half a character
            self.b.add_party(clean, "01", f"{clean}\n2nd line")
            self.b.set_tax(self.b.add_item("Item " + clean, "nos"), "3917", "18", "2017-07-01")
            ids.append(self.entry("purchase", clean, [("Item " + clean, "2", "nos", "10.01")], bill_no=clean[:20], gst_mode="none"))
            ids.append(self.entry("expense", amount="5", account="Cash", category="Rent", note=clean))
        t = self.transfers()
        t.create_names("tally", ids)
        self.assertEqual({r["status"] for r in t.send("tally", ids)}, {"sent"}, t.rows("tally", status="refused"))
        there = [v for v in self.tally.co.vouchers.values() if v["VOUCHERTYPENAME"] == "Purchase"]
        for name, v in zip(self.NAMES, there):
            want = " ".join(name.replace("\x04", "").replace("\ud800", "").split())
            self.assertEqual((v["PARTYLEDGERNAME"], v["items"][0][0]), (want, "Item " + want))
        self.assertEqual(t.missing("tally", ids), [])  # Hindi and emoji come back letter by letter, so nothing is taken for new
        self.assertEqual(len(ET.fromstring(t.file("tally", ids)[1]).findall(".//VOUCHER")), len(ids))

    def test_hindi_company(self):
        self.tally.companies = {"मेरी दुकान": Company()}
        self.tally.active = "मेरी दुकान"
        self.assertEqual(self.program(company="मेरी दुकान").check(), "Connected to मेरी दुकान in Tally")

    def test_letters(self):
        self.assertEqual(tally.encode("abc"), (b"abc", "text/xml"))
        self.assertEqual(tally.encode("अ"), (b"\xff\xfe\x05\x09", "text/xml; charset=utf-16"))
        for raw in ("<a>&#4;&#x1F;&#233;\x05é&#1114112;</a>".encode(c) for c in ("utf-8", "utf-8-sig", "utf-16", "utf-16-le")):
            self.assertEqual(tally.read(tally.decode(raw)).text, "éé")


if __name__ == "__main__":
    unittest.main()
