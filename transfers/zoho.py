"""Adds entries to Zoho Books India through Zoho's own web service, or makes files for its import screens."""
# Written from Zoho's published API pages and its help pages (December 2026). Not confirmed on a real Zoho company:
# - that the list of taxes also holds the tax groups GST5, GST18 and so on, which sales inside the state need. The page only speaks of "simple and compound taxes".
# - "adjustment" (round off) and "rate" on credit notes and vendor credits, and "unit" on a new item. Zoho has these fields, but its API pages leave them out of the request.
# - that a credit note or vendor credit made for an invoice or bill can be set against it in a second step, as done here.
# - that a payment with an empty list of invoices is kept as an advance.
# - that a journal may put a customer or vendor and a bank account side by side. Zoho's help only says such a journal gives no usable credit. Needed to undo money received or paid.
# - how Zoho rounds GST. The result is compared after each entry, and an invoice that differs stays a draft.
# - AD for Andhra Pradesh: one help page says AD, one API example says AP.
# - whether Zoho keeps names with <, > or emoji. If it does not, it says so and nothing is added.
# - the column names in the files, apart from the GST ones. Zoho's import has a step where columns are matched by hand.
import collections
import csv
import http.client
import io
import json
import re
import ssl
import time
import zipfile
from decimal import Decimal
from urllib.parse import urlencode

import gst
from books import PAYROLL
from transfers import Refused, Unsure, secrets

ACCOUNTS, API = "accounts.zoho.in", "www.zohoapis.in"  # the only two places this file ever talks to
LOGIN = "Run: python transfers/zoho_login.py"
SCOPES = {"settings.READ": "check the company, and look up items and GST rates", "settings.CREATE": "add missing items (Zoho counts items as settings)",
          "contacts.READ": "look up customers and vendors", "contacts.CREATE": "add missing customers and vendors",
          "invoices.READ": "see if an invoice is already there, and what is unpaid", "invoices.CREATE": "add invoices",
          "bills.READ": "see if a bill is already there, and what is unpaid", "bills.CREATE": "add purchase bills",
          "creditnotes.READ": "see if a credit note is already there", "creditnotes.CREATE": "add credit notes for sales returns",
          "debitnotes.READ": "see if a vendor credit is already there", "debitnotes.CREATE": "add vendor credits for purchase returns",
          "customerpayments.READ": "see if money received is already there", "customerpayments.CREATE": "add money received",
          "vendorpayments.READ": "see if money paid is already there", "vendorpayments.CREATE": "add money paid",
          "expenses.READ": "see if an expense is already there", "expenses.CREATE": "add expenses",
          "accountants.READ": "look up accounts, and see if a journal is already there", "accountants.CREATE": "add journals and missing accounts"}
# Everything that can ever be posted. There is no path here that changes, cancels or deletes something.
ADD = re.compile(r"contacts|items|chartofaccounts|invoices|bills|creditnotes|vendorcredits|customerpayments|vendorpayments|expenses|journals"
                 r"|invoices/\d+/status/sent|creditnotes/\d+/status/open|creditnotes/\d+/invoices|vendorcredits/\d+/bills")
# our type: (path, name of the entry in the answer, its id, the field with its number)
KINDS = {"sale": ("invoices", "invoice", "invoice_id", "invoice_number"), "credit_note": ("creditnotes", "creditnote", "creditnote_id", "creditnote_number"),
         "purchase": ("bills", "bill", "bill_id", "bill_number"), "debit_note": ("vendorcredits", "vendor_credit", "vendor_credit_id", "vendor_credit_number"),
         "receipt": ("customerpayments", "payment", "payment_id", ""), "payment": ("vendorpayments", "vendorpayment", "payment_id", ""),
         "expense": ("expenses", "expense", "expense_id", ""), "journal": ("journals", "journal", "journal_id", ""), "reversal": ("journals", "journal", "journal_id", "")}
STATES = dict(zip(gst.STATES, "JK HP PB CH UK HR DL RJ UP BR SK AR NL MN MZ TR ML AS WB JH OD CG MP GJ DN MH KA GA LD KL TN PY AN TS AD LA".split()))
THEIRS = {"Debtors": "Accounts Receivable", "Creditors": "Accounts Payable", "Purchases": "Cost of Goods Sold", "Cash": "Petty Cash", "Owner's capital": "Owner's Equity",
          "Owner's drawings": "Drawings", "Interest and bank charges": "Bank Fees and Charges"}  # Zoho's usual name, used when ours is not there


def _kind(v):
    """Pay, and money paid to or by a worker, go to Zoho as journals, because a worker is neither a customer nor a vendor there."""
    return "journal" if v["type"] == "salary" or v["type"] in ("receipt", "payment") and v["entries"][-1]["account"] == "Staff" else v["type"]


OPENING = ("Zoho keeps opening balances on a screen of its own. Type them there once: Settings, Opening Balances. "
           "Customers and vendors with their balances can also come from the file for Zoho.")
TOO_MANY = "Zoho has had too many requests. It takes 100 a minute and a fixed number a day. Wait a minute and send the rest again. If it says this again, wait until tomorrow."
FILE_HELP = "\r\n".join(("Import these in Zoho Books in this order. Every screen has the menu with three dots, then Import. Dates are year-month-day.", "1. Sales, Customers: customers.csv",
                         "2. Purchases, Vendors: vendors.csv", "3. Sales, Invoices: invoices.csv. Choose not to number them automatically. They come in as drafts.", "4. Purchases, Bills: bills.csv",
                         "Choose to skip names and numbers that are already there. On the page Map Fields check that every column went to the right place, then look at the preview.",
                         "A name that starts with = + - or @ has a ' in front, so that a spreadsheet does not calculate it. Take the ' away in Zoho.",
                         "Items must be in Zoho before the invoices. If you also send entries straight to Zoho, do not import the same ones.", ""))

_tokens = {}  # saved key -> (short-lived key, when it ends). Only in memory, and shared, because Zoho hands out just a few in ten minutes
_recent = collections.deque(maxlen=95)  # when the last requests went out. Zoho allows 100 a minute


def _pace():
    if len(_recent) == _recent.maxlen and time.monotonic() - _recent[0] < 60:
        time.sleep(60 - (time.monotonic() - _recent[0]))
    _recent.append(time.monotonic())


def _request(host, method, path, body, headers):
    """(status, answer or None). Straight to Zoho with its certificate checked. A redirect is never followed."""
    conn = http.client.HTTPSConnection(host, timeout=60, context=ssl.create_default_context())
    try:
        try:
            conn.connect()
        except OSError:
            raise Refused("Zoho could not be reached safely, so nothing was sent. Check the internet connection and try again.") from None
        try:
            conn.request(method, path, body, headers)
            r = conn.getresponse()
            raw = r.read()
        except (OSError, http.client.HTTPException):
            raise Unsure("The connection to Zoho broke before it answered.") from None
        try:
            data = json.loads(raw, parse_float=Decimal)
        except ValueError:
            data = None
        return r.status, data if isinstance(data, dict) else None
    finally:
        conn.close()


def ask_token(**fields):
    """Zoho's answer to a login. The keys travel in the body, never in the address."""
    try:
        data = _request(ACCOUNTS, "POST", "/oauth/v2/token", urlencode(fields), {"Content-Type": "application/x-www-form-urlencoded"})[1] or {}
    except Unsure:
        raise Refused("Zoho did not answer the login. Try again in a minute.") from None
    if not data.get("access_token"):
        reason = re.sub(r"[^a-z_ ]", "", str(data.get("error", "")).lower())[:40] or "no reason given"
        raise Refused(f"Zoho did not accept the login ({reason}). If you tried many times, wait ten minutes. Otherwise link Zoho again. {LOGIN}")
    return data


def _paise(x):
    return gst.paise(Decimal(str(x or 0)))


def _rs(p):
    return Decimal(p).scaleb(-2)


def _same(a, b):
    return " ".join(str(a).split()).casefold() == " ".join(str(b).split()).casefold()


def _json(body):
    """JSON with exact numbers: a Decimal is written digit by digit and never becomes a float."""
    return re.sub(r'"\\u0000(-?[\d.]+)\\u0000"', r"\1", json.dumps(body, ensure_ascii=False, indent=1, default=lambda d: f"\0{d:f}\0"))


def _rate(ln):
    """Price after discount. Only Zoho's invoices are documented to take a discount."""
    return Decimal(ln["price"]) * (100 - Decimal(ln["discount"])) / 100


class Zoho:
    def __init__(self, options, cfg):
        self.o, self.cfg = {**options, "organisation_id": str(options.get("organisation_id", "")).strip()}, cfg
        self.note = ""  # what the user should know about the entry that was just sent
        self.stopped, self.lists, self.ids = "", {}, {}

    # ---- talking to Zoho
    def _token(self):
        keys = secrets.read("zoho")
        if not keys or not all(keys.get(k) for k in ("client_id", "client_secret", "refresh_token")):
            raise Refused(f"Zoho is not linked yet. {LOGIN}")
        token, until = _tokens.get(keys["refresh_token"], ("", 0))
        if time.monotonic() >= until:
            data = ask_token(grant_type="refresh_token", **{k: keys[k] for k in ("client_id", "client_secret", "refresh_token")})
            token = data["access_token"]
            _tokens[keys["refresh_token"]] = token, time.monotonic() + int(data.get("expires_in", 3600)) - 120
        return token, [token, *keys.values()]

    def _call(self, path, query=None, text=None):
        """One request: adds something when there is a text, otherwise only reads. After a lost connection or too many requests nothing more goes out."""
        if self.stopped:
            raise Refused(self.stopped)
        adding = text is not None
        if adding and not ADD.fullmatch(path):
            raise ValueError(f"{path} is not on the list")
        query = {**({} if path == "organizations" else {"organization_id": self.o["organisation_id"]}), **(query or {})}
        try:
            token, hidden = self._token()
            _pace()
            status, data = _request(API, "POST" if adding else "GET", f"/books/v3/{path}" + (f"?{urlencode(query)}" if query else ""), text.encode() if adding else None,
                                    {"Authorization": f"Zoho-oauthtoken {token}", "Content-Type": "application/json"})
        except Refused as e:
            self.stopped = str(e)
            raise
        except Unsure:
            if adding:
                raise
            raise Refused("The connection to Zoho broke while looking something up. This entry was not sent.") from None
        if status == 429:
            self.stopped = TOO_MANY
            raise Refused(TOO_MANY)
        if status == 401:
            _tokens.clear()
            raise Refused(f"Zoho did not accept the saved login. Try once more. If it says this again, link Zoho again. {LOGIN}")
        if status // 100 == 2 and data and data.get("code") == 0:
            return data
        if adding and status // 100 != 4 and not (status // 100 == 2 and data and data.get("code")):
            raise Unsure("Zoho's answer did not say whether the entry was added.")
        said = str((data or {}).get("message") or f"it gave no reason (code {status})")
        for h in hidden:
            said = said.replace(str(h), "…")
        raise Refused(f"Zoho said no: {re.sub(r'1000[.][0-9A-Za-z.]{16,}', '…', said)[:300]}")

    def _all(self, path, **query):
        """Every row of a list, over all its pages."""
        out, page = [], 1
        while True:
            data = self._call(path, {**query, "page": page, "per_page": 200})
            rows = data.get(path.split("/")[-1], data.get("customer_payments"))
            if rows is None:  # not the same as an empty list, which means "not there"
                raise Refused("Zoho's answer did not hold the list that was asked for, so nothing was sent. Try again later.")
            out += rows if isinstance(rows, list) else [rows]
            if not self._one(data, "page_context").get("has_more_page"):  # an object, or a list of one for invoices and expenses
                return out
            page += 1

    def _list(self, path):
        if path not in self.lists:
            self.lists[path] = self._all(path)
        return self.lists[path]

    @staticmethod
    def _one(data, key):
        """The entry inside an answer. Zoho's pages show it as an object, as a list of one, or spread out."""
        d = data.get(key, data)
        return (d[0] if d else {}) if isinstance(d, list) else d

    def check(self):
        want, number = self.o["company"], self.o["organisation_id"]
        rows = self._call("organizations").get("organizations") or []
        mine = next((r for r in rows if str(r["organization_id"]) == number), None)
        if not mine:
            seen = "; ".join(f"{r['name']} is {r['organization_id']}" for r in rows[:10]) or "no company"
            raise Refused((f"This login has no organisation {number}." if number else "Type the organisation id of your company under Connection.") + f" Zoho shows: {seen}.")
        if mine["name"] != want:
            raise Refused(f"Organisation {number} is “{mine['name']}” in Zoho, not “{want}”. Correct the company or the id under Connection. Nothing was sent.")
        if mine.get("currency_code") != "INR":
            raise Refused(f"“{want}” is not kept in rupees in Zoho. Nothing was sent.")
        return f"Connected to {want} in Zoho Books"

    # ---- names
    def _called(self, name):
        """Zoho's name for one of ours: the one chosen under Connection, or else ours first and Zoho's usual one next."""
        chosen = self.o["names"].get(name) or self.o["names"].get(name.removeprefix("Expense: "))
        return [chosen] if chosen else [name.removeprefix("Expense: "), *([THEIRS[name]] if name in THEIRS else [])]

    def _rows(self, kind, called, name):
        """What Zoho has under one name. Names are compared without regard to capitals and spaces."""
        if kind == "account":
            return "account_id", [r for r in self._list("chartofaccounts") if _same(r["account_name"], called)]
        if kind == "tax":  # "GST18" and "GST 18%" are the same, and the percentage has to agree
            def bare(s): return re.sub(r"[^a-z0-9.]", "", s.lower())
            return "tax_id", [r for r in self._list("settings/taxes") if bare(r["tax_name"]) == bare(called) and Decimal(str(r["tax_percentage"])) == Decimal(name.lstrip("IGST"))]
        if kind == "item":
            return "item_id", [r for r in self._all("items", name=called) if _same(r["name"], called)]
        return "contact_id", [r for r in self._all("contacts", contact_name=called) if _same(r["contact_name"], called)]

    def _known(self, kind, name):
        """(id or "", the name in Zoho)"""
        if (kind, name) in self.ids:
            return self.ids[kind, name]
        person = kind in ("customer", "vendor")
        names = self._called(name) if kind == "account" else self._called(name)[:1]
        names += [f"{names[0]} ({kind})"] if person else []  # Zoho keeps customers and vendors apart, so a firm that is both gets a second name
        called = names[0]
        for n in names:
            key, rows = self._rows(kind, n, name)
            hits = [r for r in rows if not person or r["contact_type"] == kind]
            if len(hits) > 1:
                raise Refused(f"Zoho has “{n}” more than once ({kind}). Rename one of them there, or choose another name under Connection.")
            if hits:
                self.ids[kind, name] = str(hits[0][key]), n
                return self.ids[kind, name]
            called = names[-1] if rows else called
        return "", called

    def _id(self, kind, name, **_):
        number, called = self._known(kind, name)
        if not number:
            raise Refused(f"Zoho does not have the {kind} “{called}”. Add the missing names first. Nothing was sent.")
        return number

    # ---- one entry as Zoho wants it
    def _build(self, v, use):
        """(path, query, body). `use` turns a name into Zoho's id. The same steps make the preview, the list of missing names and the real request."""
        kind, det, was = _kind(v), v["details"], v["original"] or {}
        if "opening" in (kind, was.get("type")):
            raise Refused(OPENING)
        path, _, _, number = KINDS[kind]
        party = v["party"]
        person = {k: x for k, x in party.items() if k != "name"} if party else {}

        def who(role, name, **more):
            if len(self._called(name)[0]) > 100:
                raise Refused(f"“{name[:40]}…” is longer than 100 letters, which is Zoho's limit. Choose a shorter name for it under Connection.")
            return use(role, name, **more)
        said = f"{v['number']} {det.get('note') or det.get('reason') or ''}".strip()
        if kind in ("journal", "reversal"):
            lines = []
            for e in v["entries"]:
                role = {"Debtors": "customer", "Creditors": "vendor"}.get(e["account"])
                lines.append({"account_id": use("account", e["account"]), **({"customer_id": who(role, party["name"], **person)} if role else {}),
                              "amount": _rs(abs(e["amount"])), "debit_or_credit": "debit" if e["amount"] > 0 else "credit", **({"description": e["party"]} if e["account"] == "Staff" else {})})
            return path, {}, {"journal_date": v["date"], "reference_number": v["ref"], "notes": said, "journal_type": "both", "status": "published", "line_items": lines}
        body = {"date": v["date"], "reference_number": v["ref"]}
        if kind == "expense":
            return path, {}, {"account_id": use("account", f"Expense: {det['category']}"), **body, "amount": _rs(v["total"]), "paid_through_account_id": use("account", det["account"]), "description": said[:100]}
        ours = kind in ("sale", "credit_note", "receipt")
        if [kind, v["entries"][-1]["account"]] in (["receipt", "Creditors"], ["payment", "Debtors"]):
            raise Refused(f"{v['number']} is money given back after a return or an advance. Enter it in Zoho yourself, as a refund of the credit note or the payment.")
        body = {"customer_id" if ours else "vendor_id": who("customer" if ours else "vendor", party["name"], **person), **body}
        if kind in ("receipt", "payment"):
            return path, {}, {**body, "amount": _rs(v["total"]), "payment_mode": "cash" if det["account"] in self.cfg["cash_accounts"] else "banktransfer",
                              "account_id" if ours else "paid_through_account_id": use("account", det["account"]), "description": said,
                              "invoices" if ours else "bills": f"<unpaid {'invoices' if ours else 'bills'} of {party['name']}, oldest first. Anything left over is an advance>"}
        own, theirs = self.cfg["company"]["state_code"], det["place_of_supply"] if ours else party["state_code"]
        body |= {number: self._number(v), "gst_treatment": "business_gst" if party["gstin"] else "business_none", **({"gst_no": party["gstin"]} if party["gstin"] else {}),
                 **({"place_of_supply": STATES[theirs]} if ours else {"source_of_supply": STATES[theirs], "destination_of_supply": STATES[own]}), "is_inclusive_tax": det["gst_mode"] == "included"}
        invoice = kind == "sale"
        body["line_items"] = [{"item_id": who("item", ln["name"], **{k: ln[k] for k in ("hsn", "unit", "price")}, bought=not ours), **({"hsn_or_sac": ln["hsn"]} if ln["hsn"] else {}),
                               "quantity": ln["qty"], **({"unit": ln["unit"]} if kind != "credit_note" else {}), "rate": Decimal(ln["price"]) if invoice else _rate(ln),
                               **({"discount": ln["discount"] + "%"} if invoice and Decimal(ln["discount"]) else {}),
                               "tax_id": use("tax", f"{'IGST' if theirs != own else 'GST'}{Decimal(ln['rate']).normalize():f}")} for ln in v["lines"]]
        off = v["total"] - self._taxable(v) - self._tax(v)
        if off:
            body |= {"adjustment": _rs(off), "adjustment_description": "Round off"}
        if invoice:
            body |= {"discount_type": "item_level", "is_discount_before_tax": True}
        if kind in ("sale", "purchase"):
            body["due_date"] = det.get("due") or v["date"]
        if kind == "purchase":
            body["is_item_level_tax_calc"] = True
        if kind != "sale":
            body["notes"] = said
        if ours and det.get("ship_to"):
            body["shipping_address"] = {"address": det["ship_to"]}
        query = {} if kind == "purchase" else {"ignore_auto_number_generation": "true"}
        if was:
            query |= {"invoice_id" if ours else "bill_id": use("invoice" if ours else "bill", was["number"])}
        return path, query, body

    @staticmethod
    def _number(v):
        return v["bill_no"] or v["number"] if v["type"] == "purchase" else v["number"]

    @staticmethod
    def _taxable(v):
        return abs(sum(ln["taxable"] for ln in v["lines"]))

    @staticmethod
    def _tax(v):
        return abs(sum(ln[k] for ln in v["lines"] for k in ("cgst", "sgst", "igst")))

    def prepare(self, v):
        path, query, body = self._build(v, lambda kind, name, **_: f"<{kind} {self._called(name)[0]}>")
        then = {"sale": "Then, if Zoho's total and GST are the same: mark it as sent, so it counts. Zoho sends no mail for this.", "credit_note": "Then: set it against the invoice.",
                "debit_note": "Then: set it against the bill."}.get(v["type"])
        query = {"organization_id": self.o["organisation_id"], **query}
        return f"POST https://{API}/books/v3/{path}?{'&'.join(f'{k}={x}' for k, x in query.items())}\n{_json(body)}" + (f"\n{then}" if then else "")

    # ---- names Zoho does not have yet
    def missing(self, vs):
        need = {}

        def use(kind, name, **more):
            if kind not in ("invoice", "bill"):
                need.setdefault((kind, name), more)
            return ""
        for v in vs:
            try:
                self._build(v, use)
            except Refused:
                pass  # this entry cannot be sent, and the preview says why
        if any(kind == "item" and not self._known(kind, name)[0] for kind, name in need):  # a new item needs both of these
            use("account", "Sales")
            use("account", "Purchases")
        out = {}
        for (kind, name), more in sorted(need.items(), key=lambda x: x[0][0] == "vendor"):  # when a firm is both, the customer keeps the plain name
            number, called = self._known(kind, name)
            if number:
                continue
            if any({k, kind} == {"customer", "vendor"} and _same(n, called) for k, n in out):
                called = f"{called} ({kind})"  # both sides of one firm are new
            row = {"kind": kind, "name": called}
            if kind == "tax":
                row["note"] = f"Add this one in Zoho yourself: Settings, Taxes. Name {called}, {name.lstrip('IGST')}%."
            elif kind == "account" and name in ("Debtors", "Creditors"):
                row["note"] = "Zoho makes this account itself. Choose its name under Connection."
            else:
                row |= {"type": self._type(name)} if kind == "account" else more
            out[kind, called] = row
        return list(out.values())

    def _type(self, account):
        c = self.cfg
        return ("cash" if account in c["cash_accounts"] else "bank" if account in c["bank_accounts"] else "income" if account == "Sales" else "cost_of_goods_sold" if account == "Purchases" else "other_current_liability" if account in ("Staff", *PAYROLL) else
                {"asset": "other_current_asset", "liability": "other_current_liability", "equity": "equity", "income": "other_income"}.get(c["other_accounts"].get(account), "expense"))

    def create(self, missing):
        """Accounts first, because an item needs them. Rows with a note are for the user to add."""
        made, order = [], ("account", "customer", "vendor", "item")
        for m in sorted((m for m in missing if not m.get("note")), key=lambda m: order.index(m["kind"])):
            name = m["name"]
            try:
                if m["kind"] == "account":
                    self._call("chartofaccounts", text=_json({"account_name": name, "account_type": m["type"]}))
                    self.lists.clear()
                elif m["kind"] == "item":
                    price = Decimal(m["price"])
                    self._call("items", text=_json({
                        "name": name, "unit": m["unit"], "rate": 0 if m["bought"] else price, "purchase_rate": price if m["bought"] else 0, "item_type": "sales_and_purchases", "is_taxable": True,
                        "product_type": "service" if m["hsn"].startswith("99") else "goods", "account_id": self._id("account", "Sales"), "purchase_account_id": self._id("account", "Purchases"),
                        **({"hsn_or_sac": m["hsn"]} if m["hsn"] else {})}))
                else:
                    self._call("contacts", text=_json({
                        "contact_name": name, "contact_type": m["kind"], "gst_treatment": "business_gst" if m["gstin"] else "business_none", **({"gst_no": m["gstin"]} if m["gstin"] else {}),
                        "place_of_contact": STATES[m["state_code"]], "billing_address": {"address": m["address"][:500], "state": gst.STATES[m["state_code"]], "country": "India"}}))
            except (Refused, Unsure) as e:
                raise type(e)(f"{name}: {e}" + (f" Added before that: {', '.join(made)}." if made else "")) from None
            made.append(name)
        self.ids.clear()
        return made

    # ---- sending
    def _there(self, kind, ref, number, name):
        """Zoho's rows for one of our entries: by our own mark, or else by its number, and for a bill its vendor too."""
        path, _, _, field = KINDS[kind]
        if path != "vendorcredits":  # Zoho's page names no search by reference for these
            rows = [r for r in self._all(path, reference_number=ref) if r.get("reference_number", ref) == ref]
            if rows:
                return rows
        return [r for r in self._all(path, **{field: number}) if str(r.get(field)) == number and (path != "bills" or _same(r["vendor_name"], name))] if field else []

    def _look(self, v):
        """The entry as Zoho has it, "" when it is not there, None when something else sits under its number."""
        path, key, id_, field = KINDS[_kind(v)]
        name = self._known("customer" if v["type"] in ("sale", "credit_note") else "vendor", v["party"]["name"])[1] if field else ""
        for r in self._there(_kind(v), v["ref"], self._number(v), name):
            if "reference_number" not in r and _paise(r.get("total", r.get("amount"))) != v["total"]:
                continue
            doc = self._one(self._call(f"{path}/{r[id_]}"), key)
            if doc.get("reference_number") == v["ref"]:
                return doc
            if field:  # typed in by hand, or by another copy of these books
                return doc if _paise(doc["total"]) == v["total"] and doc["date"] == v["date"] and _same(doc.get("customer_name", doc.get("vendor_name")), name) else None
        return ""

    def find(self, v):
        """Also finishes the last steps of an entry whose answer got lost."""
        self.note = ""
        try:
            doc = self._look(v)
            return self._settle(v, doc) if doc else doc
        except (Refused, Unsure):
            return None

    def _original(self, v):
        """Zoho's row for the invoice or bill that goods came back from."""
        old, name = v["original"], self._known("customer" if v["type"] == "credit_note" else "vendor", v["party"]["name"])[1]
        rows = self._there(old["type"], "BA-" + old["uid"], old["bill_no"] or old["number"], name)
        if len(rows) != 1:
            raise Refused(f"{old['number']} is not in Zoho yet. Send it first, then this return.")
        if rows[0].get("status") in ("draft", "void"):
            raise Refused(f"{old['number']} is {'still a draft' if rows[0]['status'] == 'draft' else 'void'} in Zoho, so it does not count there. Put that right first, then send this return.")
        return rows[0]

    def _oldest_first(self, v, path, id_, who):
        """How one payment is spread over what is unpaid, oldest first, the way these books count it."""
        left, out = v["total"], []
        for r in sorted(self._all(path, **who), key=lambda r: (r["date"], int(r[id_]))):
            use = min(left, _paise(r["balance"]))
            if use > 0 and r["status"] not in ("draft", "void") and r["date"] <= v["date"]:
                out.append({id_: r[id_], "amount_applied": _rs(use)})
                left -= use
        return out

    def send(self, v):
        self.note = ""
        doc = self._look(v)  # cheap, and it saves the day when these books were put back from an older copy
        if doc is None:
            raise Refused(f"Zoho already has {self._number(v)} with another amount, date or name. Compare the two. Nothing was sent.")
        if doc:
            return self._settle(v, doc)
        path, query, body = self._build(v, lambda kind, name, **_: str(self._original(v)[f"{kind}_id"]) if kind in ("invoice", "bill") else self._id(kind, name))
        for field, id_, who in (("invoices", "invoice_id", "customer_id"), ("bills", "bill_id", "vendor_id")):
            if field in body:
                body[field] = self._oldest_first(v, field, id_, {who: body[who]})
        doc = self._one(self._call(path, query, _json(body)), KINDS[_kind(v)][1])
        if not doc.get(KINDS[_kind(v)][2]):
            raise Unsure("Zoho said yes, but not under which number it saved the entry.")
        return self._settle(v, doc)

    def _difference(self, v, doc):
        total, tax = _paise(doc.get("total", doc.get("amount"))), None
        if v["lines"]:
            tax = _paise(doc["tax_total"]) if "tax_total" in doc else sum(_paise(t["tax_amount"]) for t in doc["taxes"]) if isinstance(doc.get("taxes"), list) else None
        if total == v["total"] and tax in (None, self._tax(v)):
            return ""
        return (f"Zoho came to Rs {gst.show(total)}" + ("" if tax is None else f" with GST of Rs {gst.show(tax)}")
                + f". Here it is Rs {gst.show(v['total'])}" + (f" with GST of Rs {gst.show(self._tax(v))}" if v["lines"] else "") + ".")

    def _settle(self, v, doc):
        """The steps after an entry is in Zoho. It stays there whatever happens now, so trouble becomes a note or Unsure, never a refusal."""
        path, _, id_, _ = KINDS[_kind(v)]
        number, wrong, draft = str(doc[id_]), self._difference(v, doc), doc.get("status") == "draft"
        if doc.get("reference_number", v["ref"]) != v["ref"]:
            self.note = "It was already in Zoho under this number, not sent from here. It was left as it is."
            return number
        notes = [wrong] if wrong else []
        step = "mark it as sent" if path == "invoices" else "open it"
        try:
            if draft and wrong:
                notes.append("It was left as a draft in Zoho, so it does not count there yet. Correct it there.")
            elif draft and path in ("invoices", "creditnotes"):
                self._call(f"{path}/{number}/status/{'sent' if path == 'invoices' else 'open'}", text="")
            elif draft or doc.get("status") == "void":
                notes.append("It is a draft in Zoho. Publish it there." if draft else "Someone made it void in Zoho, so it does not count there.")
            if v["original"] and v["type"] in ("credit_note", "debit_note") and not (draft and wrong):
                what, their = ("invoices", "invoice_id") if path == "creditnotes" else ("bills", "bill_id")
                step, old = f"set it against {v['original']['number']}", self._original(v)
                use = min(_paise(doc.get("balance")), _paise(old["balance"]))
                if use > 0:
                    self._call(f"{path}/{number}/{what}", text=_json({what: [{their: old[their], "amount_applied": _rs(use)}]}))
        except (Refused, Unsure) as e:
            if not str(e).startswith("Zoho said no"):  # no connection or too many requests, so another try can finish it
                raise Unsure(f"It is in Zoho, but one step is left: {step}. Send it again to finish it, or do it there.") from None
            notes.append(f"It is in Zoho, but one step is left: {step} there. {e}")
        if v["type"] == "reversal" and v["original"]["type"] in ("receipt", "payment") and v["entries"][-1]["account"] != "Staff":
            notes.append(f"The balance in Zoho is right, but {'invoices' if v['original']['type'] == 'receipt' else 'bills'} that {v['original']['number']} settled still show as paid there.")
        self.note = " ".join(notes)
        return number

    # ---- files for the import screens
    def file(self, vs):
        """A zip of CSV files: names, invoices and bills."""
        own, people, sheets, left = self.cfg["company"]["state_code"], {}, {"invoices": [], "bills": []}, []
        for v in vs:
            p, det = v["party"], v["details"]
            if v["type"] == "opening":
                for e in v["entries"]:
                    if e["party"] and e["account"] != "Staff":
                        role, sign = ("customers", 1) if e["account"] == "Debtors" else ("vendors", -1)
                        row = people.setdefault((role, self._called(e["party"])[0]), {})
                        row["Opening Balance"] = _rs(sign * e["amount"]) + row.get("Opening Balance", 0)
                left.append(f"{v['number']}: only the balances of customers and vendors are in the files. Type the other opening balances in Zoho: Settings, Opening Balances.")
                continue
            if v["type"] not in ("sale", "purchase"):
                left.append(f"{v['number']}: not in the files. Zoho's import is used here for names, invoices and bills only. Send it, or type it in Zoho.")
                continue
            sale = v["type"] == "sale"
            theirs, name = det["place_of_supply"] if sale else p["state_code"], self._called(p["name"])[0]
            tax = {"GST Treatment": "business_registered_regular" if p["gstin"] else "business_unregistered", "GST Identification Number (GSTIN)": p["gstin"]}
            people.setdefault(("customers" if sale else "vendors", name), {}).update({**tax, "Place of Contact": STATES[p["state_code"]], "Billing Address": p["address"],
                                                                                     "Billing State": gst.STATES[p["state_code"]], "Billing Country": "India"})
            what = "Invoice" if sale else "Bill"
            head = {f"{what} Date": v["date"], f"{what} Number": self._number(v), f"{what} Status": "Draft" if sale else "Open", "Customer Name" if sale else "Vendor Name": name, **tax,
                    **({"Place of Supply": STATES[theirs]} if sale else {"Source of Supply": STATES[theirs], "Destination of Supply": STATES[own]}), "Due Date": det.get("due") or v["date"],
                    "Reference#": v["ref"], "Is Inclusive Tax": "true" if det["gst_mode"] == "included" else "false", "Adjustment": _rs(v["total"] - self._taxable(v) - self._tax(v)),
                    "Adjustment Description": "Round off"}
            for ln in v["lines"]:
                sheets["invoices" if sale else "bills"].append({
                    **head, "Item Name": self._called(ln["name"])[0], "HSN/SAC": ln["hsn"], "Quantity": ln["qty"], "Usage unit": ln["unit"], "Item Price" if sale else "Rate": Decimal(ln["price"]) if sale else _rate(ln),
                    **({"Discount": ln["discount"]} if sale else {"Account": self._called("Purchases")[-1]}),
                    "Item Tax": self._called(f"{'IGST' if theirs != own else 'GST'}{Decimal(ln['rate']).normalize():f}")[0], "Item Tax %": ln["rate"]})
        for role in ("customers", "vendors"):
            sheets[role] = [{"Display Name": name, **row} for (r, name), row in people.items() if r == role]
        if not any(sheets.values()):
            raise Refused("Files for Zoho hold only names, invoices and bills, and none of the chosen entries is one. Send them, or type them in Zoho.")
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            for name, rows in sheets.items():
                if rows:
                    text = io.StringIO()
                    w = csv.DictWriter(text, list(dict.fromkeys(k for r in rows for k in r)), restval="")
                    w.writeheader()
                    w.writerows({k: f"{x:f}" if isinstance(x, Decimal) else "'" + x if x[:1] in ("=", "+", "-", "@", "\t") else x for k, x in r.items()} for r in rows)
                    z.writestr(f"{name}.csv", text.getvalue().encode("utf-8"))
            z.writestr("Read first.txt", FILE_HELP + "".join(f"\r\n{x}" for x in left))
        return "zoho-import.zip", out.getvalue()
