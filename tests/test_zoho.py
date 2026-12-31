"""Zoho Books. The pretend Zoho below does only what Zoho's own API pages describe. Run: python3 -B -m unittest tests.test_zoho"""
import collections
import contextlib
import csv
import http.client
import io
import json
import os
import re
import ssl
import sys
import threading
import unittest
import zipfile
from decimal import ROUND_HALF_UP, Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, parse_qsl, urlsplit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_books import TODAY, Base, fields, salary  # noqa: E402
from transfers import Refused, Transfers, Unsure, load, secrets, zoho, zoho_login  # noqa: E402

KEYS = {"client_id": "1000.CLIENTIDCLIENTID", "client_secret": "secretsecretsecret77", "refresh_token": "1000.refreshrefreshrefresh.refresh"}
ODD = "Sharma & Sons <b>\"T'est\"</b> शर्मा 😀"
HTTPConnection, PACE = http.client.HTTPConnection, zoho._pace
# path: (name in the answer, id, must have, may have, searches). From Zoho's pages. "UNSURE" holds what this tool sends although the page does not name it.
GOODS = {"reference_number", "date", "gst_treatment", "gst_no", "is_inclusive_tax", "line_items", "notes"}
DOCS = {
    "invoices": ("invoice", "invoice_id", {"customer_id", "line_items"}, GOODS | {"invoice_number", "due_date", "place_of_supply", "discount_type", "is_discount_before_tax", "adjustment", "adjustment_description", "shipping_address"},
                 {"invoice_number", "reference_number", "customer_id"}),
    "bills": ("bill", "bill_id", {"vendor_id", "bill_number"}, GOODS | {"due_date", "source_of_supply", "destination_of_supply", "is_item_level_tax_calc", "adjustment", "adjustment_description"}, {"bill_number", "reference_number", "vendor_id"}),
    "creditnotes": ("creditnote", "creditnote_id", {"customer_id", "date", "creditnote_number"}, GOODS | {"place_of_supply", "shipping_address"}, {"creditnote_number", "reference_number"}),
    "vendorcredits": ("vendor_credit", "vendor_credit_id", {"vendor_id"}, GOODS | {"vendor_credit_number", "source_of_supply", "destination_of_supply"}, {"vendor_credit_number"}),
    "customerpayments": ("payment", "payment_id", {"customer_id", "payment_mode", "amount", "date"}, {"reference_number", "description", "invoices", "account_id"}, {"reference_number"}),
    "vendorpayments": ("vendorpayment", "payment_id", {"vendor_id", "amount"}, {"bills", "date", "paid_through_account_id", "payment_mode", "description", "reference_number"}, {"reference_number"}),
    "expenses": ("expense", "expense_id", {"account_id", "date", "amount", "paid_through_account_id"}, {"reference_number", "description"}, {"reference_number"}),
    "journals": ("journal", "journal_id", {"journal_date", "line_items"}, {"reference_number", "notes", "journal_type", "status"}, {"reference_number"}),
    "contacts": ("contact", "contact_id", {"contact_name"}, {"contact_type", "billing_address", "place_of_contact", "gst_no", "gst_treatment"}, {"contact_name"}),
    "items": ("item", "item_id", {"name", "rate"}, {"product_type", "hsn_or_sac", "is_taxable", "account_id", "item_type", "purchase_rate", "purchase_account_id"}, {"name"}),
    "chartofaccounts": ("account", "account_id", {"account_name", "account_type"}, set(), set()),
    "settings/taxes": ("tax", "tax_id", set(), set(), set())}
UNSURE = {"creditnotes": {"adjustment", "adjustment_description"}, "vendorcredits": {"adjustment", "adjustment_description"}, "items": {"unit"}}
NUMBERS = {"invoices": "invoice_number", "bills": "bill_number", "creditnotes": "creditnote_number", "vendorcredits": "vendor_credit_number"}


def paise(x):
    return int((Decimal(str(x)) * 100).quantize(Decimal(1), ROUND_HALF_UP))


class No(Exception):
    pass


class Pretend(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Answer)
        self.log, self.hosts, self.mode, self.page_size, self.wrong_by = [], [], "", 200, 0
        self.orgs = [{"organization_id": "60000000001", "name": "AI TEST", "currency_code": "INR"}, {"organization_id": "60000000002", "name": "Real Company", "currency_code": "INR"}]
        self.rows, self.last = {p: [] for p in DOCS}, 460000000000
        for name, kind in (("Accounts Receivable", "accounts_receivable"), ("Accounts Payable", "accounts_payable"), ("Sales", "income"), ("Cost of Goods Sold", "cost_of_goods_sold"), ("Petty Cash", "cash"), ("Owner's Equity", "equity")):
            self.add("chartofaccounts", {"account_name": name, "account_type": kind})
        for r in (0, 5, 18):
            for n in ("GST", "IGST"):
                self.add("settings/taxes", {"tax_name": f"{n}{r}", "tax_percentage": r, "tax_type": "tax_group" if n == "GST" else "tax"})
        threading.Thread(target=self.serve_forever, args=(0.02,), daemon=True).start()

    def stop(self):
        self.shutdown()
        self.server_close()

    def handle_error(self, request, client_address):
        pass  # a connection dropped on purpose

    def add(self, path, row):
        self.last += 1
        row = {DOCS[path][1]: str(self.last), **row}
        self.rows[path].append(row)
        return row

    def get(self, path, number):
        for r in self.rows[path]:
            if r[DOCS[path][1]] == str(number):
                return r
        raise No(f"Invalid value passed for {DOCS[path][1]}")

    def connect(self, host, timeout=None, context=None):
        """Stands in for http.client.HTTPSConnection."""
        assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname and timeout, "the certificate must be checked"
        self.hosts.append(host)
        return HTTPConnection("127.0.0.1", self.server_port, timeout=5)

    def posted(self, path=None):
        return [(p, q, b) for m, p, q, b in self.log if m == "POST" and "oauth" not in p and path in (None, p)]

    # ---- what Zoho does with an entry
    def create(self, path, query, d):
        _, _, must, may, _ = DOCS[path]
        if must - set(d) or set(d) - must - may - UNSURE.get(path, set()):
            raise No(f"Invalid element {must - set(d) or set(d) - must - may}")
        for k, where in (("customer_id", "contacts"), ("vendor_id", "contacts"), ("account_id", "chartofaccounts"), ("paid_through_account_id", "chartofaccounts"), ("purchase_account_id", "chartofaccounts")):
            if k in d:
                self.get(where, d[k])
        name = {"contacts": "contact_name", "items": "name", "chartofaccounts": "account_name"}.get(path)
        if name:
            if any(r[name] == d[name] for r in self.rows[path]):
                raise No(f"{d[name]} already exists")
            if len(d[name]) > 100:
                raise No("Please ensure that the name has less than 100 characters")
            return self.add(path, {"status": "active", **d})
        if path in ("customerpayments", "vendorpayments"):
            return self.pay(path, d)
        if path == "journals":
            sums = collections.Counter()
            for ln in d["line_items"]:
                account = self.get("chartofaccounts", ln["account_id"])
                if (account["account_type"] in ("accounts_receivable", "accounts_payable")) != ("customer_id" in ln):
                    raise No("Accounts Receivable and Accounts Payable need a contact")
                if account["account_type"] in ("accounts_receivable", "accounts_payable") and self.get("contacts", ln["customer_id"])["contact_type"] != {"accounts_receivable": "customer", "accounts_payable": "vendor"}[account["account_type"]]:
                    raise No("Wrong kind of contact")
                sums[ln["debit_or_credit"]] += paise(ln["amount"])
            if sums["debit"] != sums["credit"]:
                raise No("Please ensure that the debits and credits are equal")
            return self.add(path, {**d, "total": sums["debit"] / 100})
        if path == "expenses":
            return self.add(path, {**d, "total": d["amount"]})
        return self.goods(path, query, d)

    def goods(self, path, query, d):
        number = NUMBERS[path]
        person = self.get("contacts", d.get("customer_id") or d.get("vendor_id"))
        if path != "bills" and query.get("ignore_auto_number_generation") != "true":
            raise No("Invoice numbers are made automatically")
        if any(r[number] == d[number] and (path != "bills" or r["vendor_id"] == d["vendor_id"]) for r in self.rows[path]):
            raise No(f"{d[number]} already exists")
        if person["contact_type"] != ("customer" if "customer_id" in d else "vendor") or (d["gst_treatment"] == "business_gst") != bool(d.get("gst_no")):
            raise No("Invalid GST details")
        states = [d["place_of_supply"], "JK"] if "place_of_supply" in d else [d["source_of_supply"], d["destination_of_supply"]]
        if not all(re.fullmatch("[A-Z]{2}", s) for s in states):
            raise No("Invalid place of supply")
        total = tax = 0
        for ln in d["line_items"]:
            self.get("items", ln["item_id"])
            t = self.get("settings/taxes", ln["tax_id"])
            if t["tax_name"].startswith("I") != (states[0] != states[1]):
                raise No("The tax does not fit the place of supply")
            off = Decimal(ln.get("discount", "0%").rstrip("%")) if path == "invoices" else 0
            if "discount" in ln and path != "invoices":
                raise No("Invalid element discount")
            amount, parts = Decimal(paise(ln["quantity"] * ln["rate"] * (100 - off) / 100)), 1 if t["tax_name"].startswith("I") else 2
            rate = Decimal(t["tax_percentage"])
            base = amount * 100 / (100 + rate) if d["is_inclusive_tax"] else amount
            its_tax = parts * int((base * rate / parts / 100).quantize(Decimal(1), ROUND_HALF_UP))
            total, tax = total + int(amount) + (0 if d["is_inclusive_tax"] else its_tax), tax + its_tax
        total += paise(d.get("adjustment", 0)) + self.wrong_by
        row = {**d, "customer_name" if "customer_id" in d else "vendor_name": person["contact_name"], "balance": total / 100, "status": "draft" if path in ("invoices", "creditnotes") else "open"}
        row["total"] = f"{total / 100:.2f}" if path == "invoices" else total / 100
        row |= {"taxes": [{"tax_name": "GST", "tax_amount": tax / 100}]} if path == "creditnotes" else {} if path == "vendorcredits" else {"tax_total": tax / 100}
        for k, where in (("invoice_id", "invoices"), ("bill_id", "bills")):
            if k in query:
                self.get(where, query[k])
        return self.add(path, row)

    def use(self, where, rows, limit):
        """Takes amounts off open invoices or bills."""
        id_ = DOCS[where][1]
        if sum(paise(r["amount_applied"]) for r in rows) > limit:
            raise No("The amount applied is more than the payment")
        for r in rows:
            doc = self.get(where, r[id_])
            if paise(r["amount_applied"]) > paise(doc["balance"]) or doc["status"] == "draft":
                raise No("The amount applied is more than the balance")
            doc["balance"] = (paise(doc["balance"]) - paise(r["amount_applied"])) / 100

    def pay(self, path, d):
        where = "invoices" if path == "customerpayments" else "bills"
        self.use(where, d[where], paise(d["amount"]))
        return self.add(path, d)

    def owes(self, name, kind):
        """What Zoho would show for one customer or vendor, in paise."""
        ids = {r["contact_id"] for r in self.rows["contacts"] if r["contact_name"] == name and r["contact_type"] == kind}
        docs, back, paid = ("invoices", "creditnotes", "customerpayments") if kind == "customer" else ("bills", "vendorcredits", "vendorpayments")
        sums = {p: sum(paise(r.get("total", r.get("amount"))) for r in self.rows[p] if r.get(f"{kind}_id") in ids and r.get("status") != "draft") for p in (docs, back, paid)}
        side = "debit" if kind == "customer" else "credit"
        return sums[docs] - sums[back] - sums[paid] + sum(paise(ln["amount"]) * (1 if ln["debit_or_credit"] == side else -1) for j in self.rows["journals"] for ln in j["line_items"] if ln.get("customer_id") in ids)


class Answer(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, status, d, **headers):
        body = d if isinstance(d, bytes) else json.dumps(d, default=float).encode()
        self.send_response(status)
        for k, x in {"Content-Length": str(len(body)), "Content-Type": "application/json", **headers}.items():
            self.send_header(k, x)
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        self.answer("POST")

    def do_GET(self):
        self.answer("GET")

    def answer(self, method):
        s, at = self.server, urlsplit(self.path)
        text = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode("utf-8")
        query = dict(parse_qsl(at.query, keep_blank_values=True))
        if at.path == "/oauth/v2/token":
            f = {k: x[0] for k, x in parse_qs(text).items()}
            s.log.append((method, at.path, query, f))
            if any(f.get(k) != KEYS[k] for k in ("client_id", "client_secret")) or f.get("code", "1000.goodcode") != "1000.goodcode" or f.get("refresh_token", KEYS["refresh_token"]) != KEYS["refresh_token"]:
                return self.reply(200, {"error": "invalid_code"})
            return self.reply(200, {"access_token": f"1000.access{len(s.log)}access.access", "api_domain": "https://www.zohoapis.in", "expires_in": 3600, "token_type": "Bearer",
                                    **({"refresh_token": KEYS["refresh_token"]} if f["grant_type"] == "authorization_code" else {})})
        path = at.path.removeprefix("/books/v3/")
        body = json.loads(text, parse_float=Decimal) if text else None
        s.log.append((method, path, query, body))
        token = self.headers["Authorization"].removeprefix("Zoho-oauthtoken ")
        mode = s.mode if method == "POST" or s.mode in ("busy", "logged out") else ""
        if mode == "logged out":
            return self.reply(401, {"code": 57, "message": f"You are not authorized: {token}"})
        if mode == "busy":
            return self.reply(429, {"code": 44, "message": "For security reasons you have been blocked for some time"})
        if mode == "refuses":
            return self.reply(400, {"code": 15, "message": f"Please check {token} and {KEYS['client_secret']} <b>"})
        if mode == "redirect":
            return self.reply(302, {}, Location="https://example.com/")
        try:
            if path == "organizations":
                return self.reply(200, {"code": 0, "organizations": s.orgs})
            if query.pop("organization_id", None) != "60000000001":
                raise No("Invalid organisation")
            d = self.work(method, path, query, body)
        except No as e:
            return self.reply(400, {"code": 1001, "message": str(e)})
        if mode == "drops":
            return self.connection.close()  # saved, but the answer never leaves
        self.reply(500 if mode == "breaks" else 201 if method == "POST" else 200, b"<html>" if mode in ("breaks", "garbled") else {"code": 0, "message": "success", **d})

    def work(self, method, path, query, body):
        s, parts = self.server, path.split("/")
        if method == "POST":
            if path in DOCS:
                return {DOCS[path][0]: s.create(path, query, body)}
            doc = s.get(*parts[:2])
            if parts[0] == "invoices" and parts[2:] == ["status", "sent"] or parts[0] == "creditnotes" and parts[2:] == ["status", "open"]:
                doc["status"] = parts[3]
                return {}
            where = parts[2]
            if (parts[0], where) not in (("creditnotes", "invoices"), ("vendorcredits", "bills")) or doc["status"] == "draft":
                raise No("Invalid URL")
            s.use(where, body[where], paise(doc["balance"]))
            doc["balance"] = (paise(doc["balance"]) - sum(paise(r["amount_applied"]) for r in body[where])) / 100
            return {}
        if path not in DOCS:
            return {DOCS[parts[0]][0]: s.get(*parts)}
        page, size = int(query.pop("page")), min(int(query.pop("per_page")), s.page_size)
        if set(query) - DOCS[path][4]:
            raise No(f"Invalid search {query}")
        rows = [r for r in s.rows[path] if all(r.get(k) == x for k, x in query.items())]
        if path == "customerpayments":  # the page shows no reference in this list
            rows = [{k: x for k, x in r.items() if k != "reference_number"} for r in rows]
        pages = {"page": page, "has_more_page": len(rows) > page * size}
        return {{"customerpayments": "customer_payments"}.get(path, parts[-1]): rows[(page - 1) * size:page * size], "page_context": [pages] if path in ("invoices", "expenses") else pages}  # as on Zoho's pages


class ZohoTest(Base):
    def setUp(self):
        super().setUp()
        folder = Path(self.dir.name) / "user"
        self.enterContext(mock.patch.object(secrets, "folder", lambda: folder))
        self.enterContext(mock.patch.object(zoho, "_pace", lambda: None))
        self.z = Pretend()
        self.addCleanup(self.z.stop)
        self.enterContext(mock.patch.object(http.client, "HTTPSConnection", self.z.connect))
        secrets.write("zoho", KEYS)
        zoho._tokens.clear()
        self.t = Transfers(self.b, {"zoho": {"live": True, "organisation_id": "60000000001", "names": {}}}, threading.Lock())
        self.options = self.t.options["zoho"]

    def make(self):
        return zoho.Zoho(self.options, self.b.cfg)

    def money(self, kind, party="", **more):
        c = self.card(fields(kind, party, **more))
        return self.confirm(self.say(c, choice="Rent") if "question" in c else c)

    def undo(self, posted, qty=None):
        c = self.f.card(self.f.start_reversal(posted["id"], "damaged & <wet>", TODAY))
        if qty is not None:
            self.f.edit(c["draft"], {**{x["name"]: x["value"] for x in c["preview"]["edits"]}, **{x["name"]: qty for x in c["preview"]["edits"] if x["name"].startswith("back")}})
            c = self.f.card(c["draft"])
        return self.confirm(c)

    def ready(self):
        """One purchase and one sale, with all their names already in Zoho."""
        ids = [self.buy()["id"], self.confirm(self.sell())["id"]]
        self.t.create_names("zoho", ids)
        self.z.log.clear()
        return [load(self.b, i) for i in ids]

    def send_all(self):
        ids = [r["id"] for r in self.t.waiting("zoho")]
        self.t.create_names("zoho", ids)
        return {r["id"]: r for r in self.t.send("zoho", ids)}

    def test_every_type_against_the_books(self):
        walnut, free = self.b.add_item("Walnut", "kg"), self.b.add_item("Khata book", "pcs")
        self.b.set_tax(walnut, "0802", "5", "2017-07-01")
        self.b.set_tax(free, "4820", "0", "2017-07-01")
        self.b.add_party("Lal Stores", "01", "Jammu", "01BBBBB1111B1Z1")
        got = {"far bill": self.buy(), "near bill": self.confirm(self.card(fields("purchase", "Lal Stores", [("Walnut", "50.5", "kg", "333.33"), ("Khata book", "9", "pcs", "20")], bill_no="G/7", discount="2.5"))),
               "no GST": self.confirm(self.say(self.card(fields("purchase", "Galaxy Traders", [("Walnut", "3", "kg", "9.99")], bill_no="G/8")), choice="none")),
               "sale": self.confirm(self.card(fields("sale", "Galaxy Traders", [("PVC pipe", "11", "nos", "1500.55"), ("Walnut", "3.125", "kg", "777.7755"), ("Khata book", "2", "pcs", "25")], discount="7.5", ship_to="Sopore, Kashmir"))),
               "included": self.confirm(self.card(fields("sale", "Delhi Pipes", [("Walnut", "7", "kg", "999.99")], gst_mode="included"))), "free": self.confirm(self.card(fields("sale", "Delhi Pipes", [("Khata book", "2", "pcs", "25")])))}
        got |= {"part return": self.undo(got["sale"], "1"), "whole return": self.undo(got["included"]), "bill return": self.undo(got["near bill"], "2")}
        got |= {"receipt": self.money("receipt", "Galaxy Traders", amount="1234.05", account="Bank"), "advance": self.money("receipt", "Galaxy Traders", amount="90000", account="Cash"),
                "payment": self.money("payment", "Delhi Pipes", amount="99.99", account="Bank"), "expense": self.money("expense", amount="300", account="Cash", category="kiraya"),
                "contra": self.money("journal", debit="Bank", credit="Cash", amount="500"), "capital": self.money("journal", debit="Bank", credit="Owner's capital", amount="700"),
                "journal": self.money("journal", debit="Furniture and equipment", credit="Loans taken", amount="0.05"),
                "salary": self.confirm(self.f.card(salary(self.b, self.f))), "pay": self.money("payment", "Bashir Ali", amount="9000", account="Bank"), "back": self.money("receipt", "Zoya Jan", amount="50", account="Cash")}
        for k in ("salary", "pay", "back", "receipt", "payment", "expense", "contra", "journal"):
            got["undo " + k] = self.undo(got[k])
        done = self.send_all()
        self.assertEqual({r["status"] for r in done.values()}, {"sent"}, done)
        vs = {k: load(self.b, p["id"]) for k, p in got.items()}
        for k, v in vs.items():
            with self.subTest(k):
                path, _, id_, number = zoho.KINDS[zoho._kind(v)]
                d = self.z.get(path, self.b.one("SELECT remote_id FROM sync WHERE voucher_id=?", v["id"])["remote_id"])
                self.assertEqual((d["reference_number"], d.get("date", d.get("journal_date")), paise(d.get("total", d.get("amount")))), (v["ref"], v["date"], v["total"]))
                if number:
                    self.assertEqual(d[number], v["bill_no"] if v["type"] == "purchase" else v["number"])
                    tax = abs(sum(e["amount"] for e in v["entries"] if "GST" in e["account"]))
                    self.assertEqual(paise(d["tax_total"] if "tax_total" in d else d["taxes"][0]["tax_amount"]) if path != "vendorcredits" else tax, tax)
                    self.assertEqual([(ln["quantity"], ln.get("hsn_or_sac", "")) for ln in d["line_items"]], [(ln["qty"], ln["hsn"]) for ln in v["lines"]])
                    self.assertNotEqual(d["status"], "draft")
                if path == "journals":
                    called = {"Debtors": "Accounts Receivable", "Creditors": "Accounts Payable", "Cash": "Petty Cash", "Owner's capital": "Owner's Equity"}
                    self.assertEqual([(self.z.get("chartofaccounts", ln["account_id"])["account_name"], paise(ln["amount"]) * (1 if ln["debit_or_credit"] == "debit" else -1)) for ln in d["line_items"]],
                                     [(called.get(e["account"], e["account"].removeprefix("Expense: ")), e["amount"]) for e in v["entries"]])
                    self.assertEqual([ln["description"] for ln in d["line_items"] if "description" in ln], [e["party"] for e in v["entries"] if e["account"] == "Staff"])
        self.assertFalse([c for c in self.z.rows["contacts"] if "Ali" in str(c) or "Zoya" in str(c)])  # a worker is not a customer or vendor
        self.assertEqual({a["account_type"] for a in self.z.rows["chartofaccounts"] if a["account_name"] in ("Staff", "PF payable", "ESI payable", "TDS payable")}, {"other_current_liability"})
        for name in ("Galaxy Traders", "Delhi Pipes", "Lal Stores"):
            party = self.b.find("parties", name)[0]["id"]
            for kind, account, sign in (("customer", "Debtors", 1), ("vendor", "Creditors", -1)):
                self.assertEqual(sum(self.z.owes(n, kind) for n in (name, f"{name} ({kind})")), sign * self.b.balance(account, party), (name, kind))
        sale = self.z.rows["invoices"][0]
        self.assertEqual((sale["place_of_supply"], sale["due_date"], sale["shipping_address"], sale["balance"]), ("JK", vs["sale"]["details"]["due"] or vs["sale"]["date"], {"address": "Sopore, Kashmir"}, 0))
        self.assertEqual({r["contact_name"]: r["contact_type"] for r in self.z.rows["contacts"]},
                         {"Delhi Pipes": "customer", "Delhi Pipes (vendor)": "vendor", "Lal Stores": "vendor", "Galaxy Traders": "customer", "Galaxy Traders (vendor)": "vendor"})
        self.assertEqual({m for m, *_ in self.z.log}, {"GET", "POST"})
        self.assertEqual(set(self.z.hosts), {"accounts.zoho.in", "www.zohoapis.in"})
        self.assertEqual(sum("oauth" in p for _, p, *_ in self.z.log), 1)  # Zoho gives out only a few keys, so one is kept and used again

    def test_payments_settle_the_oldest_first(self):
        self.t.mark_file("zoho", [self.buy()["id"]])
        first, second = self.confirm(self.sell("1")), self.confirm(self.sell("2"))
        self.money("receipt", "Galaxy Traders", amount="2000", account="Bank")
        self.z.page_size = 1
        self.send_all()
        one, two = (load(self.b, p["id"])["total"] for p in (first, second))
        self.assertEqual([paise(r["amount_applied"]) for r in self.z.rows["customerpayments"][0]["invoices"]], [one, 200000 - one])
        self.assertEqual([paise(r["balance"]) for r in self.z.rows["invoices"]], [0, one + two - 200000])

    def test_prepare_needs_no_network(self):
        ids = [self.buy()["id"], self.confirm(self.sell(discount="10"))["id"]]
        text = self.t.dry_run("zoho", ids)[1]["text"]
        self.assertEqual((self.z.log, self.z.hosts), ([], []))
        self.assertIn("https://www.zohoapis.in/books/v3/invoices?organization_id=60000000001&ignore_auto_number_generation=true", text)
        for part in ('"quantity": 11', '"rate": 1500', '"discount": "10%"', '"customer_id": "<customer Galaxy Traders>"', '"tax_id": "<tax GST18>"', load(self.b, ids[1])["ref"]):
            self.assertIn(part, text)
        for key in KEYS.values():
            self.assertNotIn(key, text)

    def test_wrong_company(self):
        for change, says in (({"company": "ai test"}, "is “AI TEST” in Zoho, not “ai test”"), ({"organisation_id": "60000000002"}, "is “Real Company” in Zoho"), ({"organisation_id": ""}, "AI TEST is 60000000001"), ({"organisation_id": "7"}, "no organisation 7")):
            with self.assertRaisesRegex(Refused, says):
                zoho.Zoho({**self.options, **change}, self.b.cfg).check()
        self.assertEqual(self.make().o["organisation_id"], zoho.Zoho({**self.options, "organisation_id": " 60000000001 "}, self.b.cfg).o["organisation_id"])  # every request uses the id that was checked
        self.options["company"] = "Other"
        with self.assertRaises(Refused):
            self.t.send("zoho", [self.buy()["id"]])
        self.assertEqual(self.z.posted(), [])
        self.z.orgs[0]["currency_code"] = "USD"
        with self.assertRaisesRegex(Refused, "rupees"):
            zoho.Zoho({**self.options, "company": "AI TEST"}, self.b.cfg).check()

    def test_not_linked(self):
        (secrets.folder() / "zoho.json").unlink()
        with self.assertRaisesRegex(Refused, "zoho_login.py"):
            self.make().check()
        secrets.write("zoho", {**KEYS, "client_secret": "changed"})
        with self.assertRaisesRegex(Refused, r"did not accept the login \(invalid_code\)"):
            self.make().check()

    def test_refused_and_no_secret_in_the_text(self):
        bill, sale = self.ready()
        for self.z.mode in ("refuses", "logged out"):
            with self.assertRaises(Refused) as e:
                self.make().send(bill)
            for secret in ("access", *KEYS.values()):
                self.assertNotIn(secret, str(e.exception))
        self.z.mode = ""
        self.assertEqual(self.z.rows["bills"], [])
        self.assertIsNone(e.exception.__cause__)

    def test_missing_names_stop_the_entry(self):
        v = load(self.b, self.buy()["id"])
        with self.assertRaisesRegex(Refused, "does not have the vendor “Delhi Pipes”"):
            self.make().send(v)
        self.assertEqual({(m["kind"], m["name"]) for m in self.make().missing([v])}, {("vendor", "Delhi Pipes"), ("item", "PVC pipe")})
        self.z.rows["settings/taxes"].clear()
        tax = next(m for m in self.make().missing([v]) if m["kind"] == "tax")
        self.assertIn("Name IGST18, 18%", tax["note"])
        self.assertEqual(self.make().create([tax]), [])

    def test_broken_connection_then_found(self):
        self.ready()
        ids = [r["id"] for r in self.t.waiting("zoho")]
        self.z.mode = "drops"
        self.assertEqual([r["status"] for r in self.t.send("zoho", ids)], ["unsure"])  # and the second entry is not tried
        self.z.mode = ""
        self.assertEqual([r["status"] for r in self.t.send("zoho", ids)], ["sent", "sent"])
        self.assertEqual((len(self.z.rows["bills"]), len(self.z.rows["invoices"]), len(self.z.posted("bills"))), (1, 1, 1))
        self.confirm(self.sell("1"))
        self.z.mode = "drops"
        self.t.send("zoho", [3])
        self.assertEqual(self.z.rows["invoices"][1]["status"], "draft")
        self.z.mode = ""
        self.t.send("zoho", [3])
        self.assertEqual((self.z.rows["invoices"][1]["status"], len(self.z.posted("invoices"))), ("sent", 2))  # the lost last step is done too

    def test_answer_that_says_nothing_is_unsure(self):
        bill, _ = self.ready()
        for self.z.mode in ("breaks", "garbled", "redirect"):
            self.z.rows["bills"].clear()
            with self.assertRaises(Unsure):
                self.make().send(bill)
        self.assertNotIn("example.com", self.z.hosts)

    def test_shapes_of_an_answer(self):
        for d in ({"vendorpayment": {"a": 1}}, {"vendorpayment": [{"a": 1}]}, {"a": 1}):
            self.assertEqual(zoho.Zoho._one(d, "vendorpayment")["a"], 1)

    def test_no_connection_sends_nothing(self):
        bill, _ = self.ready()
        with mock.patch.object(http.client, "HTTPSConnection", lambda *a, **k: mock.Mock(connect=mock.Mock(side_effect=ssl.SSLError("bad certificate")))), self.assertRaisesRegex(Refused, "could not be reached safely"):
            self.make().send(bill)

    def test_too_many_requests(self):
        self.ready()
        ids = [r["id"] for r in self.t.waiting("zoho")]
        z = self.make()
        self.z.mode = "busy"
        for i in ids:
            with self.assertRaisesRegex(Refused, "too many requests"):
                z.send(load(self.b, i))
        self.assertEqual(len(self.z.log), 1)  # after the first no, nothing more goes out

    def test_last_step_is_finished_by_the_next_send(self):
        _, sale = self.ready()
        call = zoho.Zoho._call

        def busy(z, path, *a, **k):
            if path.endswith("/sent"):
                self.z.mode = "busy"
            return call(z, path, *a, **k)
        with mock.patch.object(zoho.Zoho, "_call", busy):
            r = self.t.send("zoho", [sale["id"]])[0]
        self.assertEqual((r["status"], self.z.rows["invoices"][0]["status"]), ("unsure", "draft"))
        self.assertIn("one step is left: mark it as sent. Send it again", r["detail"])
        self.z.mode = ""
        self.assertEqual((self.t.send("zoho", [sale["id"]])[0]["status"], self.z.rows["invoices"][0]["status"], len(self.z.rows["invoices"])), ("sent", "sent", 1))

    def test_pace(self):
        clock, slept = [100.0], []

        def sleep(s):
            slept.append(s)
            clock[0] += s
        with mock.patch.object(zoho, "time", mock.Mock(monotonic=lambda: clock[0], sleep=sleep)), mock.patch.object(zoho, "_recent", collections.deque(maxlen=95)):
            for _ in range(96):
                PACE()
        self.assertEqual(slept, [60.0])

    def test_money_given_back_is_not_sent(self):
        for kind, name, amount in (("receipt", "Galaxy Traders", "500"), ("payment", "Galaxy Traders", "500")):
            paid = self.confirm(self.card(fields(kind, name, amount=amount, account="Cash")))
        with self.assertRaisesRegex(Refused, "money given back"):
            self.make().send(load(self.b, paid["id"]))

    def test_already_there(self):
        bill, sale = self.ready()
        z = self.make()
        self.assertEqual(z.find(sale), "")
        number = z.send(sale)
        self.assertEqual((self.make().find(sale), self.make().send(sale), len(self.z.posted("invoices"))), (number, number, 1))
        row = self.z.rows["invoices"][0]
        row["reference_number"] = "typed by hand"
        self.assertEqual(z.find(sale), number)
        self.assertIn("not sent from here", z.note)
        for change in ({"total": "1.00"}, {"date": "2026-01-01"}, {"customer_name": "Someone"}):
            with mock.patch.dict(row, change):
                self.assertIsNone(self.make().find(sale))
                with self.assertRaisesRegex(Refused, "another amount, date or name"):
                    self.make().send(sale)
        self.z.mode = "busy"
        self.assertIsNone(self.make().find(bill))
        self.z.mode = ""
        with mock.patch.object(Answer, "work", lambda *a: {}):  # an answer without a list does not say "not there"
            self.assertIsNone(self.make().find(bill))

    def test_same_bill_number_from_another_vendor(self):
        bill, _ = self.ready()
        self.make().send(bill)
        self.z.rows["bills"][0] |= {"vendor_name": "Someone", "vendor_id": "1", "reference_number": ""}
        self.assertEqual(self.make().find(bill), "")

    def test_another_total_is_shown_and_stays_a_draft(self):
        _, sale = self.ready()
        self.z.wrong_by = 1
        z = self.make()
        number = z.send(sale)
        self.assertEqual(self.z.get("invoices", number)["status"], "draft")
        self.assertEqual(z.note, "Zoho came to Rs 19,470.01 with GST of Rs 2,970.00. Here it is Rs 19,470.00 with GST of Rs 2,970.00. It was left as a draft in Zoho, so it does not count there yet. Correct it there.")

    def test_step_after_adding_fails(self):
        _, sale = self.ready()
        z, call = self.make(), zoho.Zoho._call

        def broken(self, path, *a, **k):
            if path.endswith("/sent"):
                raise Refused("Zoho said no: later")
            return call(self, path, *a, **k)
        with mock.patch.object(zoho.Zoho, "_call", broken):
            self.assertTrue(z.send(sale))
        self.assertEqual(z.note, "It is in Zoho, but one step is left: mark it as sent there. Zoho said no: later")

    def test_return_needs_its_invoice(self):
        self.t.mark_file("zoho", [self.buy()["id"]])
        sold = self.confirm(self.sell())
        back = load(self.b, self.undo(sold)["id"])
        self.t.create_names("zoho", [back["id"]])
        with self.assertRaisesRegex(Refused, "Send it first, then this return"):
            self.make().send(back)
        self.make().send(load(self.b, sold["id"]))
        for status, says in (("draft", "still a draft"), ("void", "is void")):
            with mock.patch.dict(self.z.rows["invoices"][0], status=status), self.assertRaisesRegex(Refused, says):
                self.make().send(back)
        self.assertEqual(self.z.rows["creditnotes"], [])
        self.make().send(back)
        self.assertEqual((self.z.rows["creditnotes"][0]["balance"], self.z.rows["invoices"][0]["balance"]), (0, 0))

    def test_odd_names(self):
        item = "Pipe 1/2\" & <x> कीमत 😀"
        self.b.add_party(ODD, "01", "12 <b>Main</b> Road & बाज़ार, " + "long " * 150)
        self.b.set_tax(self.b.add_item(item, "pcs"), "3917", "18", "2017-07-01")
        self.confirm(self.card(fields("purchase", "Delhi Pipes", [(item, "9", "pcs", "10")], bill_no="1&<2>/#?")))
        sold = self.confirm(self.card(fields("sale", ODD, [(item, "1", "pcs", "10")])))
        self.assertEqual({r["status"] for r in self.send_all().values()}, {"sent"})
        self.assertEqual((self.z.rows["bills"][0]["bill_number"], self.z.rows["invoices"][0]["customer_name"], self.z.rows["items"][0]["name"]), ("1&<2>/#?", ODD, item))
        self.assertEqual(self.make().find(load(self.b, sold["id"])), self.z.rows["invoices"][0]["invoice_id"])
        long = "Very long name " * 9
        self.b.add_party(long.strip(), "01", "Srinagar")
        v = load(self.b, self.confirm(self.card(fields("sale", long.strip(), [(item, "1", "pcs", "10")])))["id"])
        with self.assertRaisesRegex(Refused, "longer than 100 letters"):
            self.make().prepare(v)
        self.options["names"] = {long.strip(): "Short name"}
        self.assertIn("<customer Short name>", self.make().prepare(v))

    def test_chosen_names(self):
        self.options["names"] = {"Bank": "HDFC 1234", "GST18": "GST 18%", "Rent": "Shop rent"}
        self.z.rows["settings/taxes"][4]["tax_name"] = "GST 18 %"
        self.t.mark_file("zoho", [self.buy()["id"]])
        sold = self.confirm(self.sell())
        self.money("expense", amount="300", account="Bank", category="kiraya")
        self.assertEqual(self.files([sold["id"]])["invoices.csv"][0]["Item Tax"], "GST 18%")
        self.assertEqual({r["status"] for r in self.send_all().values()}, {"sent"})
        self.assertEqual([(r["account_name"], r["account_type"]) for r in self.z.rows["chartofaccounts"][6:]], [("Shop rent", "expense"), ("HDFC 1234", "bank")])
        self.z.add("chartofaccounts", {"account_name": "hdfc 1234", "account_type": "bank"})
        with self.assertRaisesRegex(Refused, "more than once"):
            self.make()._id("account", "Bank")

    def test_opening_is_for_the_file(self):
        rows = {"money": [{"account": "Cash", "amount": "5000"}], "parties": [{"name": "Galaxy Traders", "owes_me": "700"}, {"name": "Delhi Pipes", "i_owe": "300.50"}]}
        opening = self.confirm(self.f.card(self.f.start_opening(rows, "2026-04-01", TODAY)))
        for posted in (opening, self.undo(opening)):
            with self.assertRaisesRegex(Refused, "Settings, Opening Balances"):
                self.make().prepare(load(self.b, posted["id"]))
        files = self.files([opening["id"]])
        self.assertEqual((files["customers.csv"][0]["Opening Balance"], files["vendors.csv"][0]["Opening Balance"]), ("700.00", "300.50"))

    def files(self, ids):
        name, data = self.t.file("zoho", ids)
        self.assertEqual(name, "zoho-import.zip")
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            return {n: list(csv.DictReader(io.StringIO(z.read(n).decode("utf-8")))) if n.endswith(".csv") else z.read(n).decode("utf-8") for n in z.namelist()}

    def test_files(self):
        self.b.add_party(ODD, "01", "Lane 1,\n\"Srinagar\"")
        bought, sold = self.buy(price="1000.5"), self.confirm(self.sell("3", ODD, "99.99", discount="5"))
        paid = self.money("receipt", ODD, amount="5", account="Cash")
        files = self.files([bought["id"], sold["id"], paid["id"]])
        for sheet, posted, price in (("bills.csv", bought, "Rate"), ("invoices.csv", sold, "Item Price")):
            v, (row,) = load(self.b, posted["id"]), files[sheet]
            rate = Decimal(row["Item Tax %"])
            taxable = paise(Decimal(row["Quantity"]) * Decimal(row[price]) * (100 - Decimal(row.get("Discount") or 0)) / 100)
            tax = paise(Decimal(taxable) * rate / 10000) if row["Item Tax"].startswith("I") else 2 * paise(Decimal(taxable) * rate / 20000)
            self.assertEqual((taxable + tax + paise(row["Adjustment"]), row["Reference#"]), (v["total"], v["ref"]))
        self.assertEqual((files["bills.csv"][0]["Source of Supply"], files["bills.csv"][0]["Item Tax"], files["invoices.csv"][0]["Item Tax"], files["invoices.csv"][0]["Customer Name"]), ("DL", "IGST18", "GST18", ODD))
        self.assertEqual((files["customers.csv"][0]["Billing Address"], files["vendors.csv"][0]["GST Treatment"]), ("Lane 1,\n\"Srinagar\"", "business_registered_regular"))
        self.assertIn(f"{load(self.b, paid['id'])['number']}: not in the files", files["Read first.txt"])
        self.b.add_party("=1+1", "01", "@SUM(1)")
        row = self.files([self.confirm(self.sell("1", "=1+1", "10"))["id"]])["customers.csv"][0]
        self.assertEqual((row["Display Name"], row["Billing Address"]), ("'=1+1", "'@SUM(1)"))  # a spreadsheet shows this and does not calculate it
        with self.assertRaises(Refused):
            self.t.file("zoho", [paid["id"]])
        self.assertEqual(self.z.log, [])

    def test_only_listed_posts(self):
        z = self.make()
        for path in ("invoices/1", "invoices/1/status/void", "contacts/1/inactive", "invoices/1/../2", "creditnotes/1/void", "settings/taxes", "invoices/1/email"):
            with self.assertRaises(ValueError):
                z._call(path, text="{}")
        self.assertEqual(self.z.hosts, [])
        source = Path(zoho.__file__).read_text(encoding="utf-8")
        self.assertNotRegex(source, r"\"(DELETE|PUT|PATCH)\"|_create_unverified|CERT_NONE")
        self.assertFalse([s for s in zoho.SCOPES if not s.endswith((".READ", ".CREATE"))])

    def login(self, *typed):
        out = io.StringIO()
        (secrets.folder() / "zoho.json").unlink(missing_ok=True)
        with mock.patch("getpass.getpass", side_effect=typed), contextlib.redirect_stdout(out):
            try:
                zoho_login.main()
            except SystemExit as e:
                out.write(str(e))
        for key in (*KEYS.values(), "1000.goodcode"):
            self.assertNotIn(key, out.getvalue())
        return out.getvalue()

    def test_login(self):
        said = self.login(KEYS["client_id"], "\x16", KEYS["client_secret"], "1000.goodcode")
        self.assertEqual(secrets.read("zoho"), KEYS)
        self.assertIn("AI TEST: organisation id 60000000001", said)
        self.assertIn("ZohoBooks.invoices.CREATE", said)
        self.assertNotRegex(said, "UPDATE|DELETE|fullaccess")
        self.assertEqual({(m, tuple(q)) for m, p, q, _ in self.z.log if "oauth" in p}, {("POST", ())})  # no key in an address
        self.assertIn("did not accept the login", self.login(KEYS["client_id"], KEYS["client_secret"], "1000.oldcode99"))
        self.assertIsNone(secrets.read("zoho"))


if __name__ == "__main__":
    unittest.main()
