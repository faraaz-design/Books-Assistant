"""Adds entries to Tally through its own local connection, or makes one XML file for Tally's import screen."""
# Written from other people's notes and samples (TallyPrime 7.0 to 7.2). Not confirmed on a real copy of Tally:
# - item invoices as a whole. One sale was seen to work. Purchases, credit notes, debit notes, IGST and a round off next to items were never seen accepted.
# - where the original invoice number and date of a note go, and the tags for the address and HSN on an entry. Tally may ignore them without saying so.
# - the tags that give a new item its HSN and GST rate, a new unit (3 decimals, no GST unit code), a new sales or purchase ledger, and a new party's address and GSTIN.
# - names in Hindi or with emoji when adding (seen to work when reading), and how long a name or note may be.
# - that lists of units and items read like the list of ledgers, and that a service without a quantity is taken next to goods.
# - that "sq ft" and "sq m" work as unit names, that states with "and" are spelled with "&" (Tally's help writes Jammu & Kashmir), and that a new item may have no stock group.
# - the answer that names the active company. When it does not name one, only a single open company is accepted.
# - all wording of refusals beyond the ones in SAID, and that importing a file behaves like sending.
import codecs
import datetime as dt
import http.client
import re
import xml.etree.ElementTree as ET
from decimal import Decimal
from xml.sax.saxutils import escape

import gst
from books import PAYROLL
from transfers import Refused, Unsure
from xlsx import BAD

WAIT = 60  # seconds. Tally answers one request at a time
GOODS = {"sale": "Sales", "purchase": "Purchase", "credit_note": "Credit Note", "debit_note": "Debit Note"}
LISTS = {"ledger": "Ledger", "unit": "Unit", "item": "StockItem"}
HEADS = {"CGST": "CGST", "SGST": "SGST/UTGST", "IGST": "IGST"}  # Tally drops other spellings without a word
GROUPS = {"Debtors": "Sundry Debtors", "Creditors": "Sundry Creditors", "Sales": "Sales Accounts", "Purchases": "Purchase Accounts",
          "Loans taken": "Loans (Liability)", "Furniture and equipment": "Fixed Assets", **dict.fromkeys(("Staff", *PAYROLL), "Current Liabilities")}
KINDS = {"asset": "Current Assets", "liability": "Current Liabilities", "equity": "Capital Account", "income": "Indirect Incomes", "expense": "Indirect Expenses"}
THEIRS = {"Jammu and Kashmir": "Jammu & Kashmir", "Andaman and Nicobar Islands": "Andaman & Nicobar Islands",
          "Dadra and Nagar Haveli and Daman and Diu": "Dadra & Nagar Haveli and Daman & Diu"}
SAID = (("voucher date is missing",
         "Tally did not take the date. In Educational mode it only takes the 1st, 2nd and 31st of a month. With a licence, the date is outside the years this company covers."),
        ("^(.+?) '(.*)' does not exist", "Tally has no {0} named “{1}”. Add the missing names first, then send this again."),
        ("voucher number cannot be left blank", "Tally did not take the number of this entry. In Tally, set the numbering of this voucher type to Automatic (Manual Override)."),
        ("totals do not match", "Tally says the two sides of this entry are not equal. One of its names may be set up differently in Tally."),
        ("could not set 'svcurrentcompany'", "Your company is no longer open in Tally. Open it and try again."),
        ("under stock-in-hand", "Tally does not allow a stock ledger in this entry. Pick another ledger for it under Transfers, Connection."),
        ("duplicate entry", "Tally already uses this name, perhaps as the second name of something else."))
NO_REASON = "Tally refused this and gave no reason. The usual ones: the number is already used in Tally, stock is switched off for the company (F11), or a date outside its years."
OPENING = "Opening balances are typed in Tally itself: money and names under Alter, Ledger, and goods under Alter, Stock Item. Leave this entry out here."
SILENT = "Tally did not give a complete answer. Look at the Tally window: an open message there blocks it. Close it and try again."


def el(name, inside, **attrs):
    """One XML element. `inside` is text, or a list of finished elements."""
    head = name + "".join(f' {k}="{clean(a, True)}"' for k, a in attrs.items())
    return f"<{head}>" + ("\n" + "\n".join(inside) + "\n" if isinstance(inside, list) else clean(inside)) + f"</{name}>"


def clean(s, quotes=False):
    return escape(BAD.sub("", str(s)), {'"': "&quot;"} if quotes else {})


def encode(text, wide=False):
    """(bytes, content type). Tally answers in the letters it was asked in, and turns Hindi into ? when asked in the plain ones."""
    return (codecs.BOM_UTF16_LE + text.encode("utf-16-le"), "text/xml; charset=utf-16") if wide or not text.isascii() else (text.encode(), "text/xml")


def decode(raw):
    if raw[:2] in (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE):
        return raw.decode("utf-16", "replace")
    return raw.decode("utf-16-le" if raw[1:2] == b"\0" else "utf-8-sig", "replace")


def read(text):
    """Tally writes signs that XML forbids, such as &#4;, so those go first."""
    def allowed(m):
        n = int(m[1][1:], 16) if m[1][0] in "xX" else int(m[1])
        return m[0] if n < 0x110000 and not BAD.match(chr(n)) else ""
    return ET.fromstring(BAD.sub("", re.sub(r"&#([xX][0-9a-fA-F]+|[0-9]+);", allowed, text)))


def text_of(row, name):
    return (row.findtext(name) or "").strip()


def called(row):
    return (row.get("NAME") or text_of(row, "NAME")).strip()


def fold(name):
    """Tally takes names as the same whatever their capitals, spaces, - / and full stops."""
    # Other signs go too: taking a new name for an old one is safe, the reverse overwrites a ledger.
    return re.sub(r"[\s!-/:-@\[-`{-~]+", "", name).lower() or name


def near(name):
    """Closer than fold: names equal by this are taken for each other in an entry. For the rest Tally's answer is not known."""
    return re.sub(r"[\s/-]+", " ", name).strip().lower()


def money(p):
    """Our plus is debit. Tally marks a debit Yes and writes it with a minus, and needs the two in this order."""
    return [el("ISDEEMEDPOSITIVE", "Yes" if p > 0 else "No"),
            el("AMOUNT", f"{'-' if p > 0 else ''}{abs(p) // 100}.{abs(p) % 100:02d}")]


def number(d):
    return format(Decimal(d).normalize(), "f")


def price(ln):
    """Price of one unit before tax. The typed price when it gives the taxable value exactly, otherwise worked back from it."""
    taxable = abs(ln["taxable"])
    return number(ln["price"] if gst.paise(ln["qty"] * Decimal(ln["price"])) == taxable else (gst.rupees(taxable) / ln["qty"]).quantize(Decimal("0.0001")))


def reason(said):
    if not said:
        return NO_REASON
    for pattern, text in SAID:
        m = re.search(pattern, said, re.I)
        if m:
            return text.format(*(g.lower() if i == 0 else g for i, g in enumerate(m.groups())))
    return f"Tally said: {said[:300]}"


class Tally:
    def __init__(self, options, cfg):
        self.o, self.cfg = options, cfg
        self.company = options["company"].strip()
        self.lists = {}  # what Tally was last seen to have
        self.kept_in = {}  # the unit of each item there
        self.names = {**THEIRS, **(options["names"] or {})}
        self.money = cfg["cash_accounts"] + cfg["bank_accounts"]
        ours = ["Sales", "Purchases", "Round off", "Stock", "Opening balance", "Profit & Loss A/c", *self.money, *cfg["other_accounts"], "Staff", *PAYROLL, "Expense: Salaries", "Expense: Employer PF and ESI"]
        ours += ["Expense: " + c for c in cfg["expense_categories"]]
        self.accounts = {fold(self.name(a)) for a in ours + [f"{side} {t}" for side in ("Output", "Input") for t in HEADS]}

    def name(self, ours):
        """What Tally calls one of our accounts, parties, items, units or states."""
        short = ours.removeprefix("Expense: ")  # the page shows and asks for categories without it
        return " ".join(BAD.sub("", str(self.names.get(ours) or self.names.get(short) or short)).split())

    def ledger(self, e):
        if e["account"] not in ("Debtors", "Creditors", "Staff") or not e["party"]:
            return self.name(e["account"])
        name = self.name(e["party"])
        if fold(name) in self.accounts:  # Tally keeps parties and accounts in one list
            raise Refused(f"“{e['party']}” is also the name of an account in Tally, so the two would be mixed up. "
                          f"Give this party another name in these books, such as “{e['party']} customer”.")
        return name

    # ---- talking to Tally
    def _ask(self, method, path, body=None, kind=""):
        """Refused when Tally was never reached. Unsure when the connection broke later."""
        host, port = self.o["host"], int(self.o["port"])
        conn = http.client.HTTPConnection(host, port, timeout=min(WAIT, 10))
        try:
            try:
                conn.connect()
            except OSError:
                raise Refused(f"Tally did not answer at {host}:{port}. Open Tally and your company. In Tally, F1 (Help), Settings, Connectivity, "
                              f"Client/Server configuration must say: TallyPrime acts as Both, port {port}. Nothing was sent.") from None
            try:
                conn.sock.settimeout(WAIT)
                conn.request(method, path, body, {"Content-Type": kind} if kind else {})
                r = conn.getresponse()
                raw = r.read()
            except (OSError, http.client.HTTPException):
                raise Unsure("Tally did not answer after this was sent. Look at the Tally window and close any open message, then send again. "
                             "The tool looks for the entry first, so it is not added twice.") from None
        finally:
            conn.close()
        if r.status != 200:
            raise Unsure(f"Tally answered with error {r.status}, so it is not clear whether this was added.")
        return decode(raw)

    def _collect(self, title, static, tdl, wanted=""):
        """One list from Tally. Refused unless the answer is complete."""
        text = el("ENVELOPE", [el("HEADER", [el("VERSION", 1), el("TALLYREQUEST", "Export"), el("TYPE", "Collection"), el("ID", title)]),
                               el("BODY", [el("DESC", [el("STATICVARIABLES", static), el("TDL", [el("TDLMESSAGE", tdl)])])])])
        try:
            root = read(self._ask("POST", "/", *encode(text, not wanted.isascii())))
        except (Unsure, ET.ParseError):
            raise Refused(SILENT) from None
        rows = root.find("BODY/DATA/COLLECTION")
        if rows is None or text_of(root, "HEADER/STATUS") != "1":
            raise Refused(SILENT)
        return rows

    def _rows(self, kind, fetch, wanted="", days=None):
        """The rows of one kind. `wanted`: names that must come back letter by letter. `days`: first and last date, as Tally writes them."""
        static, more = [el("SVEXPORTFORMAT", "$$SysName:XML")], []
        if kind != "Company":
            static.append(el("SVCURRENTCOMPANY", self.company))
        if days:  # the dates choose what Tally opens, only the formula chooses the rows
            static += [el("SVFROMDATE", days[0], TYPE="Date"), el("SVTODATE", days[1], TYPE="Date")]
            more = [el("SYSTEM", f'$Date >= $$Date:"{days[0]}" AND $Date <= $$Date:"{days[1]}"', TYPE="Formulae", NAME="BooksDays")]
        inside = [el("TYPE", kind), el("FETCH", fetch)] + ([el("FILTERS", "BooksDays")] if days else [])
        rows = self._collect("BooksList", static, more + [el("COLLECTION", inside, NAME="BooksList", ISMODIFY="No")], wanted)
        return rows.findall(kind.upper())

    def _import(self, text):
        """Posts one new thing. Returns Tally's id for it."""
        answer = self._ask("POST", "/", *encode(text))
        try:
            root = read(answer)
            said = " ".join(" ".join((x.text or "").split()) for x in root.iter("LINEERROR"))
            if root.find(".//CREATED") is None:
                if said or "unknown request" in answer.lower():  # Tally could not use the request at all
                    raise Refused(reason(said) if said else "Tally could not read this entry, so nothing was added.")
                raise Unsure("Tally's answer could not be read, so it is not clear whether this was added.")
            n = {k: int(text_of(root, f".//{k}") or 0) for k in ("CREATED", "ALTERED", "ERRORS", "EXCEPTIONS")}
        except (Refused, Unsure):
            raise
        except (ET.ParseError, ValueError):
            raise Unsure("Tally's answer could not be read, so it is not clear whether this was added.") from None
        if n == {"CREATED": 1, "ALTERED": 0, "ERRORS": 0, "EXCEPTIONS": 0} and not said:
            return text_of(root, ".//LASTVCHID")
        if not n["CREATED"] and not n["ALTERED"]:
            raise Refused(reason(said))
        if n["ALTERED"]:
            raise Unsure("Tally says it changed something instead of adding it. It also says so when it refused this before and took it now. Try again: it is looked up first.")
        raise Unsure(f"Tally added this but also reported a problem. {reason(said)} Look at it in Tally.")

    def check(self):
        """Tally is running, and the right company is the one that is open."""
        if not self.company:
            raise Refused("Type the company name under Transfers, Connection, exactly as Tally shows it.")
        try:
            status = self._ask("GET", "/status")
        except Unsure:
            raise Refused(SILENT) from None
        if not re.search("tally.*server is running", status, re.I | re.S):
            raise Refused(f"Something answers at {self.o['host']}:{self.o['port']}, but it is not Tally. "
                          "Another program may use this port. Check the port in Tally and under Transfers, Connection.")
        names = [called(r) for r in self._rows("Company", "NAME", self.company)]
        if names.count(self.company) != 1:
            if self.company in names:
                raise Refused(f"Two companies named {self.company} are open in Tally. Close the wrong one.")
            there = f"Open there: {', '.join(names)}. Open {self.company}, or correct the name under Transfers, Connection." if names else "Open it there first."
            raise Refused(f"{self.company} is not open in Tally. {there}")
        if len(names) > 1:
            row = self._collect("CompanyInfo", [], [el("OBJECT", [el("LOCALFORMULA", "CurrentCompany:##SVCURRENTCOMPANY")], NAME="CurrentCompany"),
                                                    el("COLLECTION", [el("OBJECTS", "CurrentCompany")], NAME="CompanyInfo")], self.company)
            said = {str(x).strip() for e in row.iter() for x in (e.text, *e.attrib.values())}  # which tag holds the name is not known
            if said & set(names) != {self.company}:
                raise Refused(f"Several companies are open in Tally: {', '.join(names)}. Close all but {self.company}.")
        return f"Connected to {self.company} in Tally"

    # ---- one entry
    def _goods(self, v, kind, about):
        """An item invoice, or a note that takes goods back."""
        det, party, old = v["details"], v["party"], v["original"]
        sold = v["type"] in ("sale", "credit_note")
        book = "Sales" if sold else "Purchases"
        legs = [(self.ledger(e), e) for e in v["entries"] if e["account"] != book]
        who = next(name for name, e in legs if e["account"] in ("Debtors", "Creditors"))
        paper, dated = (old["bill_no"] or old["number"], old["date"]) if old else (v["bill_no"] or v["number"], v["date"])
        state, place = (self.name(gst.STATES.get(c, "")) for c in (party["state_code"], det["place_of_supply"]))
        ship = det.get("ship_to")

        def address(tag, text):
            lines = [el(tag, x.strip()) for x in text.splitlines() if x.strip()]
            return [el(tag + ".LIST", lines, TYPE="String")] if lines else []
        out = about + [el("REFERENCE", paper), el("REFERENCEDATE", dated.replace("-", ""))]
        if old:
            out += [el("ORIGINVOICENUMBER", paper), el("ORIGINVOICEDATE", dated.replace("-", ""))]
        out += [el("PARTYLEDGERNAME", who), el("PARTYNAME", who), el("BASICBASEPARTYNAME", who), el("PARTYMAILINGNAME", party["name"]), *address("ADDRESS", party["address"]),
                el("STATENAME", state), el("PLACEOFSUPPLY", place), el("COUNTRYOFRESIDENCE", "India"),
                el("GSTREGISTRATIONTYPE", "Regular" if party["gstin"] else "Unregistered/Consumer"), el("VATDEALERTYPE", "Regular"),
                *([el("PARTYGSTIN", party["gstin"])] if party["gstin"] else [])]
        if sold:
            out += [el("BASICBUYERNAME", party["name"]), *address("BASICBUYERADDRESS", ship or party["address"]), el("CONSIGNEEMAILINGNAME", party["name"]),
                    el("CONSIGNEESTATENAME", place if ship else state), el("CONSIGNEECOUNTRYNAME", "India")]
        out += [el("PERSISTEDVIEW", "Invoice Voucher View"), el("VCHENTRYMODE", "Item Invoice"), el("ISINVOICE", "Yes")]
        for name, e in legs:  # in an invoice Tally silently drops these under the tag the other entries use
            bill = []
            if e["account"] in ("Debtors", "Creditors"):
                bill = [el("BILLALLOCATIONS.LIST", [el("NAME", paper), el("BILLTYPE", "Agst Ref" if old else "New Ref"), money(e["amount"])[1]])]
            out.append(el("LEDGERENTRIES.LIST", [el("LEDGERNAME", name), *money(e["amount"]), *bill]))
        for ln in v["lines"]:
            sides, unit = money(-ln["taxable"] if sold else ln["taxable"]), self.name(ln["unit"])
            qty = [el(k, f"{number(ln['qty'])} {unit}") for k in ("ACTUALQTY", "BILLEDQTY")]
            hsn = [el("GSTHSNNAME", ln["hsn"])] if ln["hsn"] else []
            stock = not ln["hsn"].startswith("99")  # a service moves no stock, so Tally gets its amount and no quantity
            out.append(el("ALLINVENTORYENTRIES.LIST", [
                el("STOCKITEMNAME", self.name(ln["name"])), *hsn, sides[0], *([el("RATE", f"{price(ln)}/{unit}")] if stock else []), sides[1],
                *(qty + [el("BATCHALLOCATIONS.LIST", [el("GODOWNNAME", self.name("Main Location")), el("BATCHNAME", "Primary Batch"), sides[1], *qty])] if stock else []),
                el("ACCOUNTINGALLOCATIONS.LIST", [el("LEDGERNAME", self.name(book)), *sides])]))
        return el("VOUCHER", out, REMOTEID=v["ref"], VCHTYPE=kind, ACTION="Create", OBJVIEW="Invoice Voucher View")

    def _voucher(self, v):
        det, old = v["details"], v["original"]
        if "opening" in (v["type"], old and old["type"]):
            raise Refused(OPENING)
        into, out = (any(e["account"] in self.money and e["amount"] * s > 0 for e in v["entries"]) for s in (1, -1))
        kind = GOODS.get(v["type"]) or ("Contra" if into and out else "Receipt" if into else "Payment" if out else "Journal")
        day = v["date"].replace("-", "")
        note = [v["ref"], v["number"], f"against {old['number']}" if old else "", det.get("reason") or det.get("note") or ""]
        about = [el("DATE", day), el("EFFECTIVEDATE", day), el("VOUCHERTYPENAME", kind), el("VOUCHERNUMBER", v["number"]),
                 el("NARRATION", " ".join(x for x in note if x))]
        if v["type"] in GOODS:
            return self._goods(v, kind, about)
        legs = [(self.ledger(e), e) for e in sorted(v["entries"], key=lambda e: e["amount"] < 0)]
        if kind in ("Receipt", "Payment"):
            about.append(el("PARTYLEDGERNAME", next(name for name, e in legs if e["account"] not in self.money)))
        return el("VOUCHER", about + [el("ALLLEDGERENTRIES.LIST", [el("LEDGERNAME", name), *money(e["amount"])]) for name, e in legs],
                  REMOTEID=v["ref"], VCHTYPE=kind, ACTION="Create", OBJVIEW="Accounting Voucher View")

    def _envelope(self, report, things):
        return el("ENVELOPE", [el("HEADER", [el("TALLYREQUEST", "Import Data")]), el("BODY", [el("IMPORTDATA", [
            el("REQUESTDESC", [el("REPORTNAME", report), el("STATICVARIABLES", [el("SVCURRENTCOMPANY", self.company)])]),
            el("REQUESTDATA", [el("TALLYMESSAGE", [x], **{"xmlns:UDF": "TallyUDF"}) for x in things])])])])

    def prepare(self, v):
        return self._envelope("Vouchers", [self._voucher(v)])

    def _look(self, v):
        """Tally's id for this entry, or "" when it is not there. Refused when that cannot be known."""
        self.check()
        first = dt.date.fromisoformat(v["date"]).replace(day=1)
        month = (f"{first:%Y%m%d}", f"{(first + dt.timedelta(days=32)).replace(day=1):%Y%m%d}")  # Educational mode ignores a last date other than the 1st, 2nd or 31st
        for days in (month, ("20170401", f"{first.year + 1}1231")):
            rows = self._rows("Voucher", "DATE, NARRATION, MASTERID", days=days)
            for r in rows:
                if v["ref"] in text_of(r, "NARRATION"):
                    return text_of(r, "MASTERID") or v["ref"]
            if not all(days[0] <= text_of(r, "DATE") <= days[1] for r in rows):
                raise Refused("Tally listed other dates than it was asked for, so the tool cannot tell whether this entry is already there. Nothing was sent.")
            if rows:  # an empty list is no proof, so then all years are read too
                return ""
        if any((text_of(r, "ALTVCHID") or "0") != "0" for r in self._rows("Company", "NAME, ALTVCHID", self.company) if called(r) == self.company):
            raise Refused("Tally has entries but listed none, so the tool cannot tell whether this one is already there. Nothing was sent. "
                          "If Tally really has no entries, type any one there by hand, then send again.")
        return ""

    def find(self, v):
        try:
            return self._look(v)
        except Refused:
            return None

    def send(self, v):
        """Looks first, because sending the same entry again would overwrite it in Tally."""
        text = self.prepare(v)
        there = self._look(v)
        if there:
            return there
        if self._lacking(self._needs([v])):  # once Tally has refused an entry it reports the next try as a change, so what it lacks is found out before
            lacking = self.missing([v])
            if lacking:
                raise Refused(f"Tally does not have: {', '.join(m['name'] for m in lacking)}. Add the missing names first, then send this again.")
        return self._import(text) or v["ref"]

    def file(self, vs):
        """One XML with all entries, for Import, Transactions in Tally."""
        out = []
        for v in vs:
            try:
                out.append(self._voucher(v))
            except Refused as e:
                raise Refused(f"{v['number']}: {e}") from None
        return "tally-entries.xml", encode(self._envelope("Vouchers", out))[0]

    # ---- names
    def _group(self, account):
        if account in GROUPS:
            return GROUPS[account]
        if account in self.money:
            return "Cash-in-Hand" if account in self.cfg["cash_accounts"] else "Bank Accounts"
        if account.startswith(("Output ", "Input ")):
            return "Duties & Taxes"
        return KINDS[self.cfg["other_accounts"].get(account, "expense")]

    def _have(self, kind):
        """{folded name: the names Tally has}"""
        # Always letter by letter, or “Noor (नूर)” comes back as “Noor (???)” and is taken for “Noor”.
        rows, out = self._rows(LISTS[kind], "NAME, BASEUNITS" if kind == "item" else "NAME, PARENT", "हिन्दी"), {}
        if kind == "ledger" and not rows:  # every company has a Cash ledger, so this is not a real answer
            raise Refused(SILENT)
        if kind == "item":
            self.kept_in = {fold(called(r)): text_of(r, "BASEUNITS") for r in rows}
        for r in rows:
            for n in (r.get("NAME") or "", *(x.text or "" for x in r.iter("NAME"))):
                out.setdefault(fold(n.strip()), set()).add(n.strip())
        return out

    def _needs(self, vs):
        """{kind: {name: how to add it}} for some entries."""
        need = {k: {} for k in LISTS}
        since = min((v["date"] for v in vs), default="")
        since = since and f"20{gst.fy(dt.date.fromisoformat(since))[:2]}0401"
        for v in sorted(vs, key=lambda v: ((v["original"] or v)["date"], v["id"])):  # the newest entry knows today's rate, address and GSTIN. A return repeats old ones
            try:
                self._voucher(v)
            except Refused:
                continue  # it will not be sent, so it needs no names
            for ln in v["lines"]:
                unit, item = self.name(ln["unit"]), self.name(ln["name"])
                need["unit"].setdefault(unit, {"kind": "unit", "name": unit})
                row = need["item"].setdefault(item, {"kind": "item", "name": item, "unit": unit, "hsn": ln["hsn"], "rate": number(ln["rate"]), "from": since})
                if v["details"]["gst_mode"] != "none":  # a vendor who charges no GST says nothing about the rate
                    row |= {"hsn": ln["hsn"], "rate": number(ln["rate"])}
            for e in v["entries"]:
                name, account, party = self.ledger(e), e["account"], v["party"]
                row = {"kind": "ledger", "name": name, "group": self._group(account)}
                if row["group"] == "Duties & Taxes":
                    row["tax"] = HEADS[account.split()[-1]]
                if account in ("Debtors", "Creditors") and party:
                    row |= {"address": party["address"], "gstin": party["gstin"], "state": self.name(gst.STATES.get(party["state_code"], "")), "from": since}
                need["ledger"][name] = row
        return need

    def _lacking(self, need):
        out = []
        for kind, rows in need.items():
            new = {}
            for r in rows.values():
                key = fold(r["name"])
                have = self.lists.get(kind, {}).get(key) or new.get(key)
                if not have:
                    out.append(r)
                    new[key] = {r["name"]}
                elif kind == "unit" and r["name"] not in have:  # Tally wants the unit letter by letter in an entry
                    raise Refused(f"Tally calls this unit “{min(have)}” and these books call it “{r['name']}”. "
                                  f"Under Transfers, Connection, set the Tally name of {r['name']} to {min(have)}.")
                elif near(r["name"]) not in map(near, have):
                    raise Refused(f"Tally may take “{r['name']}” and “{min(have)}” for one name. Under Transfers, Connection, set the Tally name of {r['name']}: "
                                  f"to {min(have)} if they are the same, or to a clearly different name.")
                elif kind == "item" and not r["hsn"].startswith("99") and (self.kept_in.get(key) or r["unit"]) != r["unit"]:
                    raise Refused(f"Tally keeps {r['name']} in “{self.kept_in[key]}” and these books keep it in “{r['unit']}”. Under Transfers, Connection, "
                                  f"set another Tally name for this item, or set the Tally name of {r['unit']} if it is the same unit.")
        return out

    def missing(self, vs):
        need = self._needs(vs)
        self.lists.update({kind: self._have(kind) for kind, rows in need.items() if rows})
        return self._lacking(need)

    def _master(self, m):
        inside = [el("NAME", m["name"])]
        if m["kind"] == "unit":
            inside += [el("ISSIMPLEUNIT", "Yes"), el("DECIMALPLACES", 3)]
        elif m["kind"] == "item":
            inside += [el("PARENT", ""), el("BASEUNITS", m["unit"]), el("GSTAPPLICABLE", "Applicable"),
                       el("GSTTYPEOFSUPPLY", "Services" if m["hsn"].startswith("99") else "Goods")]
            if Decimal(m["rate"]):
                rates = {"CGST": Decimal(m["rate"]) / 2, "SGST/UTGST": Decimal(m["rate"]) / 2, "IGST": m["rate"]}
                inside.append(el("GSTDETAILS.LIST", [el("APPLICABLEFROM", m["from"]), el("TAXABILITY", "Taxable"), el("STATEWISEDETAILS.LIST", [el("STATENAME", "Any")] + [
                    el("RATEDETAILS.LIST", [el("GSTRATEDUTYHEAD", k), el("GSTRATEVALUATIONTYPE", "Based on Value"), el("GSTRATE", number(r))]) for k, r in rates.items()])]))
            if m["hsn"]:
                inside.append(el("HSNDETAILS.LIST", [el("APPLICABLEFROM", m["from"]), el("HSNCODE", m["hsn"]), el("SRCOFHSNDETAILS", "Specify Details Here")]))
        else:
            inside.append(el("PARENT", m["group"]))
            if m.get("tax"):
                inside += [el("TAXTYPE", "GST"), el("GSTDUTYHEAD", m["tax"])]
            if m["group"] in ("Sales Accounts", "Purchase Accounts"):
                inside.append(el("AFFECTSSTOCK", "Yes"))
            if "state" in m:
                lines = [el("ADDRESS", x.strip()) for x in m["address"].splitlines() if x.strip()]
                inside += [el("ISBILLWISEON", "Yes"),
                           el("LEDMAILINGDETAILS.LIST", [el("APPLICABLEFROM", m["from"]), *([el("ADDRESS.LIST", lines, TYPE="String")] if lines else []),
                                                         el("MAILINGNAME", m["name"]), el("COUNTRY", "India"), el("STATE", m["state"])]),
                           el("LEDGSTREGDETAILS.LIST", [el("APPLICABLEFROM", m["from"]), el("GSTREGISTRATIONTYPE", "Regular" if m["gstin"] else "Unregistered/Consumer"),
                                                        el("PLACEOFSUPPLY", m["state"]), *([el("GSTIN", m["gstin"])] if m["gstin"] else [])])]
        return el(LISTS[m["kind"]].upper(), inside, NAME=m["name"], ACTION="Create")

    def create(self, missing):
        """Adds names one by one, units and items before ledgers. Tally overwrites a name it already has, so its lists are read again first."""
        self.check()
        made = []
        for kind in ("unit", "item", "ledger"):
            rows = [m for m in missing if m["kind"] == kind]
            have = set(self._have(kind)) if rows else set()
            for m in rows:
                if fold(m["name"]) in have:
                    continue
                try:
                    self._import(self._envelope("All Masters", [self._master(m)]))
                except (Refused, Unsure) as e:
                    raise type(e)(f"{m['name']}: {e}" + (f" Added before that: {', '.join(made)}." if made else "")) from None
                have.add(fold(m["name"]))
                made.append(m["name"])
        taxes = {m["name"]: m["tax"] for m in missing if m.get("tax") and m["name"] in made}
        if taxes:  # Tally can drop the kind of tax without a word, and it cannot be sent again later
            lost = [called(r) for r in self._rows("Ledger", "NAME, GSTDUTYHEAD", "".join(taxes)) if text_of(r, "GSTDUTYHEAD") != taxes.get(called(r), text_of(r, "GSTDUTYHEAD"))]
            if lost:
                raise Refused("The names were added, but Tally did not keep the kind of tax. In Tally, under Alter, Ledger, set the tax type: "
                              + ", ".join(f"{n} to {taxes[n]}" for n in lost) + ".")
        return made
