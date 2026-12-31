"""Adds entries to Busy through its built-in web service, or makes XML files for Busy's own import screen."""
# Written from BUSY's partner document and sample code (copies on GitHub), one real BUSY 21 export and the table list of an older Busy database.
# Not confirmed on a real copy of Busy:
# - that a query may read the name of the open company from the table Company. In some versions that table sits in another file. Then nothing is sent, only files are made.
# - how long a header Busy accepts (LIMIT is a guess on the safe side), and how it stores Hindi and emoji, which are sent as &#2350; and the like.
# - that Busy works out its own ledger lines for a sale sent without them. BUSY's sample leaves them out, so sent sales do too. Files carry them the way a real export does.
# - the tags of a line with IGST. They follow a sample with one tax instead of two halves.
# - the tags of a sale return beyond the names seen in an export, and <Purchase>, <PurchaseReturn> and <Contra>. These go into files only and are never sent.
# - the default names of sale types, tax categories, account groups and state names, and which of them a company has. missing() looks before anything is sent.
# - that a new item or unit can be added with these few tags, and that names hold at most 40 characters in every version.
import http.client
import io
import re
import xml.etree.ElementTree as ET
import zipfile
from decimal import Decimal
from textwrap import wrap
from xml.sax.saxutils import escape

import gst
from books import PAYROLL
from transfers import Refused, Unsure, secrets
from xlsx import BAD

LIMIT = 8000  # characters of XML in one header. BUSY's own two-item sample is 3,049
ONE_LINE = re.compile(r"(?:[!-~](?:[ -~]*[!-~])?)?")  # what a header can carry: one line, plain letters and signs, no space at the ends
GOODS = {"sale": ("Sale", 9), "credit_note": ("SaleReturn", 3), "purchase": ("Purchase", 2), "debit_note": ("PurchaseReturn", 10)}
MONEY = {"Receipt": 14, "Contra": 15, "Journal": 16, "Payment": 19}
FILE_ONLY = {"SaleReturn": "Sale returns", "Purchase": "Purchases", "PurchaseReturn": "Purchase returns", "Contra": "Moves between cash and bank"}
LISTS = {"account group": 1, "account": 2, "item group": 5, "item": 6, "unit": 8, "bill sundry": 9, "material centre": 11,
         "sale type": 13, "purchase type": 14, "voucher series": 21, "tax category": 25}
THEIRS = {**{f"{a} {t}": f"{t} {a}" for a in ("Output", "Input") for t in ("CGST", "SGST", "IGST")}, "kg": "Kgs.", "pcs": "Pcs.", "dozen": "Dozen"}
OPENING = "Opening balances are typed in {0} itself, on each account and item. Leave this entry out here."
TAKEN = "“{1}” is a person or firm here, but {0} would take it for the account “{1}”. Give it another name under Customers and vendors."


def rupees(p):
    return f"{'-' if p < 0 else ''}{abs(p) // 100}.{abs(p) % 100:02d}"


def plain(d):
    return format(Decimal(d).normalize(), "f")


def price(ln):
    """Price of one unit before tax. The typed price when it gives the taxable value exactly, otherwise worked back from it, with as many decimals as that needs."""
    taxable = abs(ln["taxable"])
    worked_back = ((gst.rupees(taxable) / ln["qty"]).quantize(Decimal(1).scaleb(-n)) for n in range(4, 16))
    return plain(next(p for p in (Decimal(ln["price"]), *worked_back) if gst.paise(ln["qty"] * p) == taxable))


def money_kind(v, accounts):
    """Receipt, Payment, Contra or Journal, from which side cash and bank are on."""
    into, out = (any(e["account"] in accounts and e["amount"] * s > 0 for e in v["entries"]) for s in (1, -1))
    return "Contra" if into and out else "Receipt" if into else "Payment" if out else "Journal"


def ledgers(cfg):
    """Our own accounts a person or firm must never share a name with."""
    return ["Sales", "Purchases", "Round off", *cfg["cash_accounts"], *cfg["bank_accounts"], *cfg["other_accounts"], "Staff", *PAYROLL, *(f"Expense: {c}" for c in ("Salaries", "Employer PF and ESI", *cfg["expense_categories"]))]


def is_opening(v):
    return "opening" in (v["type"], (v["original"] or {}).get("type"))


def tidy(s):
    return " ".join(BAD.sub("", str(s)).split())


def cut(s, size):
    return s.encode("utf-16-le")[:size * 2].decode("utf-16-le", "ignore")  # an emoji takes two places


def tag(name, value):
    """Plain English letters only, so it fits in a header and in a file of any encoding."""
    return f"<{name}>{escape(tidy(value))}</{name}>".encode("ascii", "xmlcharrefreplace").decode()


def address(party):
    return "".join(tag(f"Address{i}", a) for i, a in enumerate(wrap(tidy(party["address"]), 40)[:4], 1))


def day(iso):
    return "-".join(reversed(iso.split("-")))


class Busy:
    def __init__(self, options, cfg):
        self.o, self.cfg = options, cfg
        self.money = cfg["cash_accounts"] + cfg["bank_accounts"]
        self.known = {}

    # ---- talking to Busy
    def _ask(self, sc, adding=False, **headers):
        """One request. Busy takes everything in the headers. The only codes used here are 1 (read), 2 (add entry) and 5 (add name)."""
        o, saved = self.o, secrets.read("busy") or {}
        if not o["user"] or "password" not in saved:
            raise Refused("Type your Busy user name under Connection." if not o["user"] else "Busy needs your password. Run: python transfers/set_busy_password.py")
        headers = {"SC": str(sc), **headers, "UserName": o["user"], "Pwd": saved["password"]}
        for k, h in headers.items():
            if not ONE_LINE.fullmatch(h):
                what = {"UserName": "The Busy user name", "Pwd": "The Busy password"}.get(k, "This entry")
                raise Refused(what + " has letters or signs that Busy cannot be sent. Use plain English letters, digits and signs.")
        where = f"{o['host']}:{o['port']}"
        try:
            conn = http.client.HTTPConnection(o["host"], int(o["port"]), timeout=5)
            conn.connect()
        except (OSError, ValueError, OverflowError, http.client.InvalidURL):  # the last three: an address that cannot be one
            raise Refused(f"Busy did not answer at {tidy(where)}. Open Busy, log in to {o['company']} and check that its web server is on. Nothing was sent.") from None
        try:
            try:
                conn.sock.settimeout(60)
                conn.request("GET", "/", headers=headers)
                r = conn.getresponse()
                body = r.read(50_000_000)
            except (OSError, http.client.HTTPException):
                raise (Unsure("The connection to Busy broke before it answered.") if adding else Refused("The connection to Busy broke while reading. Nothing was sent.")) from None
        finally:
            conn.close()
        result = (r.getheader("Result") or "").strip().upper()
        if result == "T":
            return body
        if result == "F":
            said = r.getheader("Description") or ""
            if saved["password"]:
                said = re.sub(rf"(?<!\w){re.escape(saved['password'])}(?!\w)", "…", said)  # before tidy, which changes spaces
            raise Refused(f"Busy said no: {tidy(said)[:300] or 'it gave no reason'}")
        if adding:
            raise Unsure("Busy gave an answer that could not be read.")
        raise Refused(f"Something answered at {where}, but not the way Busy does. Check the port in Busy's web server setting.")

    def _rows(self, select):
        """The rows of one query, as {column in small letters: text}."""
        body = self._ask(1, Qry=select)
        try:
            try:
                root = ET.fromstring(body)
            except ET.ParseError:
                root = ET.fromstring(body.decode("cp1252", "replace"))  # Windows letters without saying so
        except ET.ParseError:
            raise Refused("Busy's answer to a question could not be read. Nothing was sent.") from None
        if root.find("{urn:schemas-microsoft-com:rowset}data") is None:
            raise Refused("Busy's answer to a question could not be read. Nothing was sent.")
        return [{k.lower(): x for k, x in row.attrib.items()} for row in root.iter("{#RowsetSchema}row")]

    def _list(self, kind):
        """Every name of one kind in the open company, in small letters."""
        if kind not in self.known:
            self.known[kind] = {tidy(r.get("name", "")).casefold() for r in self._rows(f"SELECT Name FROM Master1 WHERE MasterType={LISTS[kind]}")}
        return self.known[kind]

    def check(self):
        want = self.o["company"]
        try:
            found = [r["name"].strip() for r in self._rows("SELECT Name FROM Company") if r.get("name", "").strip()]
        except Refused:
            found = []
        if len(found) != 1:
            self._rows("SELECT Code FROM Master1 WHERE MasterType=21")  # says why when Busy is closed or the password is wrong
            raise Refused(f"Busy answered, but it does not tell which company is open, so nothing was sent. Save the entries as a file and import that in {want} instead.")
        if want not in (found[0], re.sub(r"\s+\(\d{4}-\d\d(\d\d)?\)$", "", found[0])):  # Busy may write the year after the name
            raise Refused(f"Busy has “{tidy(found[0])}” open, not “{want}”. Open {want} in Busy, then try again. Nothing was sent.")
        return f"Connected to {want} in Busy"

    # ---- building the entry
    def _theirs(self, ours):
        short = ours.removeprefix("Expense: ")  # the user only sees and types the short name
        return tidy(self.o["names"].get(ours) or self.o["names"].get(short) or THEIRS.get(ours) or short)

    def _name(self, ours):
        name = self._theirs(ours)
        if cut(name, 40) != name:
            raise Refused(f"Busy holds at most 40 letters in a name, and “{name}” is longer. Choose a shorter name for it in the Busy settings.")
        return name

    def _group(self, account):
        """Where a new account goes in Busy. Blank when only a person can tell, such as furniture or a loan."""
        if account in self.money:
            return "Cash-in-hand" if account in self.cfg["cash_accounts"] else "Bank Accounts"
        if account.startswith(("Input ", "Output ")):
            return "Duties & Taxes"
        kind = "expense" if account.startswith("Expense: ") or account == "Round off" else self.cfg["other_accounts"].get(account)
        groups = {"expense": "Expenses (Indirect/Admn.)", "income": "Income (Indirect)", "equity": "Capital Account"}
        return {"Sales": "Sale", "Purchases": "Purchase"}.get(account) or groups.get(kind, "")

    def _voucher(self, v, file=False):
        """(Busy's tag, Busy's number for that type, the XML, the names it uses)"""
        if is_opening(v):
            raise Refused(OPENING.format("Busy"))
        root, code = GOODS.get(v["type"]) or (money_kind(v, self.money), 0)
        code, used, det = code or MONEY[root], {}, v["details"]
        reserved = {self._theirs(a).casefold() for a in ledgers(self.cfg)}

        def use(kind, ours, **more):
            name = self._name(ours)
            used.setdefault((kind, name.casefold()), {"kind": kind, "name": name, **more})
            return name

        def account(e):
            if not e["party"]:
                group = self._group(e["account"])
                return use("account", e["account"], group=group, note=f"Goes under {group}" if group else "Add this one in Busy yourself")
            group = "Sundry Debtors" if e["account"] == "Debtors" else "Sundry Creditors"
            name = use("account", e["party"], group=group, note=f"Goes under {group}", party=v["party"])
            if name.casefold() in reserved:
                raise Refused(TAKEN.format("Busy", name))
            return name

        def ledger(entries, debit):
            """Our own ledger lines. Busy marks the side with 1 for debit and 2 for credit."""
            x = ""
            for i, e in enumerate(entries, 1):
                x += "<AccDetail>" + tag("SrNo", i) + tag("AccountName", account(e)) + tag("AmountType", 1 if e["amount"] > 0 else 2)
                x += tag("AmtMainCur", rupees(debit * e["amount"] if e["amount"] > 0 else -e["amount"])) + "</AccDetail>"
            return f"<AccEntries>{x}</AccEntries>"
        date, note = day(v["date"]), cut(tidy(f"{v['ref']} {v['number']} {det.get('reason') or det.get('note') or ''}"), 94)  # the field holds 94 letters
        head = tag("VchSeriesName", use("voucher series", self.o["series"], note="Add this one in Busy yourself")) + tag("Date", date) + tag("VchType", code)
        head += tag("VchNo", v["number"]) if root != "Journal" else ""  # BUSY's own journal sample has no number
        if root in MONEY:
            entries = sorted(v["entries"], key=lambda e: e["account"] in self.money)  # cash or bank last, as in the samples
            return root, code, f"<{root}>{head}<VchOtherInfoDetails>{tag('Narration1', note)}</VchOtherInfoDetails>{ledger(entries, 1)}</{root}>", used

        ours, by_hand = v["type"] in ("sale", "credit_note"), {"note": "Add this one in Busy yourself"}
        there = ours and det.get("place_of_supply") or v["party"]["state_code"]
        outside = any(ln["igst"] for ln in v["lines"]) or not any(ln["cgst"] for ln in v["lines"]) and there != self.cfg["company"]["state_code"]
        place = use("material centre", self.o["place"], **by_hand)
        party = account(next(e for e in v["entries"] if e["party"]))
        x = head + tag("STPTName", use("sale type" if ours else "purchase type", "I/GST-ItemWise" if outside else "L/GST-ItemWise", **by_hand))
        x += tag("MasterName1", party) + tag("MasterName2", place)
        if ours:
            x += "<BillingDetails>" + tag("PartyName", v["party"]["name"]) + address(v["party"]) + "</BillingDetails>"
        bill = "" if ours else tag("PurchaseBillNo", v["bill_no"]) + tag("PurchaseBillDate", day((v["original"] or v)["date"]))
        x += f"<VchOtherInfoDetails>{bill}{tag('Narration1', note)}</VchOtherInfoDetails>"
        if v["original"]:
            x += "<OrgSalePurcDet>" + tag("VchNo", v["original"]["bill_no"] or v["original"]["number"]) + tag("VchDate", day(v["original"]["date"]))
            x += "</OrgSalePurcDet><OrgSalePurcDetProvided>True</OrgSalePurcDetProvided>"
        x += "<ItemEntries>"
        for i, ln in enumerate(v["lines"], 1):
            taxable, cgst, sgst, igst = (abs(ln[k]) for k in ("taxable", "cgst", "sgst", "igst"))
            rate, tax = Decimal(ln["rate"]), cgst + sgst + igst
            unit = use("unit", ln["unit"], note="Set its GST unit code in Busy afterwards")
            item = use("item", ln["name"], unit=unit, note="Set its HSN and GST tax category in Busy afterwards")
            x += "<ItemDetail>" + tag("SrNo", i) + tag("ItemName", item) + tag("UnitName", unit) + tag("Qty", plain(ln["qty"]))
            x += tag("ItemHSNCode", ln["hsn"]) if ln["hsn"] else ""
            x += tag("ItemTaxCategory", use("tax category", f"GST {plain(rate)}%", **by_hand)) if rate else ""
            x += tag("Price", price(ln)) + tag("Amt", rupees(taxable + tax)) + tag("NettAmount", rupees(taxable))
            if not rate:
                x += tag("Exempted", "True")
            elif outside:
                x += tag("STAmount", rupees(tax)) + tag("STPercent", plain(rate)) + tag("TaxBeforeSurcharge", rupees(igst))
            else:
                x += tag("STAmount", rupees(tax)) + tag("STPercent", plain(rate / 2)) + tag("STPercent1", plain(rate / 2))
                x += tag("TaxBeforeSurcharge", rupees(cgst)) + tag("TaxBeforeSurcharge1", rupees(sgst))
            x += tag("MC", place) + "</ItemDetail>"
        x += "</ItemEntries>"
        off = v["total"] - abs(sum(ln[k] for ln in v["lines"] for k in ("taxable", "cgst", "sgst", "igst")))
        if off:
            sundry = use("bill sundry", f"Rounded Off ({'+' if off > 0 else '-'})", **by_hand)
            x += "<BillSundries><BSDetail>" + tag("SrNo", 1) + tag("BSName", sundry) + tag("Amt", rupees(abs(off))) + "</BSDetail></BillSundries>"
        return root, code, f"<{root}>{x}{ledger(v['entries'], -1) if file else ''}</{root}>", used  # a real export writes the debit side of a sale with a minus

    def _ready(self, v):
        root, code, xml, used = self._voucher(v)
        if root in FILE_ONLY:
            raise Refused(f"{FILE_ONLY[root]} cannot be sent straight to Busy, because the exact layout Busy wants for them is not confirmed yet. "
                          "Save them as a file and import it into a test company first.")
        if len(xml) > LIMIT:
            raise Refused(f"This entry is too long to send straight to Busy ({len(xml)} letters, the limit is {LIMIT}). Save it as a file and import that in Busy.")
        return {"VchType": str(code), "VchXML": xml}, used

    def prepare(self, v):
        return "\n".join(f"{k}: {h}" for k, h in {"SC": "2", **self._ready(v)[0]}.items())

    # ---- names
    def missing(self, vs):
        used = {}
        for v in vs:
            try:
                root, _, _, names = self._voucher(v)
                used = {**used, **(self._voucher(v, file=True)[3] if root in FILE_ONLY else names), **used}  # first come, first kept
            except Refused:
                continue  # prepare() says why for this entry
        # an empty list of the other kinds means Busy keeps them elsewhere
        return [m for (kind, name), m in used.items() if name not in self._list(kind) and (self._list(kind) or kind in ("account", "item", "unit"))]

    def create(self, missing):
        """Units first, because an item needs its unit. Kinds that only a person can set up are left out and stay on the missing list."""
        self.check()
        self.known, made = {}, []  # look again, someone may have added a name in the meantime
        for kind in ("unit", "account", "item"):
            for m in (m for m in missing if m["kind"] == kind and m["name"].casefold() not in self._list(kind) and m.get("group") != ""):
                x, party = tag("Name", m["name"]) + tag("PrintName", m["name"]), m.get("party")
                group = m["group"] if kind == "account" else "General"
                try:
                    if kind != "unit" and group.casefold() not in self._list(f"{kind} group"):
                        raise Refused(f"Busy has no group called {group}. Add this name in Busy yourself")
                    if kind == "item":
                        x += tag("ParentGroup", group) + tag("MainUnit", m["unit"]) + tag("AltUnit", m["unit"]) + tag("ConversionFactor", 1)
                    if kind == "account":
                        x += tag("ParentGroup", group)
                    if party:
                        x += "<Address>" + address(party) + (tag("GSTNo", party["gstin"]) if party["gstin"] else "")
                        x += tag("CountryName", "India") + tag("StateName", self._name(gst.STATES[party["state_code"]])) + "</Address>"
                        x += tag("TypeOfDealerGST", "Registered") if party["gstin"] else ""
                    self._ask(5, adding=True, MasterType=str(LISTS[kind]), MasterXML=f"<{kind.title()}>{x}</{kind.title()}>")
                except (Refused, Unsure) as e:
                    raise type(e)(f"“{m['name']}”: {e}" + (f". Already added: {', '.join(made)}" if made else "")) from None
                made.append(m["name"])
                self._list(kind).add(m["name"].casefold())
        return made

    # ---- sending
    def _taken(self, v, code):
        """Is there an entry of this type with our number? Busy keeps spaces in front of some numbers."""
        number = v["number"].replace("'", "''")
        return code != str(MONEY["Journal"]) and bool(self._rows(f"SELECT VchCode FROM Tran1 WHERE VchType={code} AND LTRIM(RTRIM(VchNo))='{number}'"))

    def find(self, v):
        ref = v["ref"].replace("'", "''")
        try:
            rows = self._rows(f"SELECT T.VchCode FROM Tran1 T INNER JOIN VchOtherInfo O ON T.VchCode=O.VchCode WHERE LEFT(O.Narration1,{len(v['ref'])})='{ref}'")
            return rows[0]["vchcode"] if rows else None if self._taken(v, self._ready(v)[0]["VchType"]) else ""  # our number without our mark: a person has to look
        except (Refused, KeyError):
            return None

    def send(self, v):
        request, used = self._ready(v)
        self.check()
        there = self.find(v)
        if there:
            return there
        if self._taken(v, request["VchType"]):
            raise Refused(f"Busy already has an entry numbered {v['number']} that did not come from here. Nothing was sent.")
        if there is None:
            raise Refused("Busy could not say whether this entry is already there, so nothing was sent.")
        gone = self.missing([v])
        if gone:
            raise Refused("Busy does not have " + ", ".join(f"“{m['name']}” ({m['kind']})" for m in gone) + ". Add the missing names first. Nothing was sent.")
        items = [m for m in used.values() if m["kind"] == "item"]
        units = {tidy(r["itemname"]).casefold(): tidy(r["unitname"]) for r in self._rows("SELECT I.Name AS ItemName, U.Name AS UnitName FROM Master1 I INNER JOIN Master1 U ON I.CM1=U.Code "
                                                                                          "WHERE I.MasterType=6 AND U.MasterType=8")} if items else {}
        for m in items:
            theirs = units.get(m["name"].casefold(), m["unit"])
            if theirs.casefold() != m["unit"].casefold():
                raise Refused(f"Busy counts “{m['name']}” in “{theirs}”, here it is in “{m['unit']}”. If both mean the same, link the two unit names under Connection. "
                              "If not, type this entry in Busy yourself. Nothing was sent.")
        code = self._ask(2, adding=True, **request).decode("ascii", "replace").strip()
        code = code if code.isdigit() else self.find(v)
        if not code:
            raise Unsure("Busy said it saved the entry but gave no number for it.")
        return code

    # ---- file for Busy's own import screen
    def file(self, vs):
        out, used, unsure = io.BytesIO(), {}, set()
        if not vs:
            raise Refused("Choose at least one entry")
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            for i, v in enumerate(vs, 1):
                try:
                    root, _, xml, names = self._voucher(v, file=True)
                except Refused as e:
                    raise Refused(f"{v['number']}: {e}") from None
                used |= names
                unsure |= {FILE_ONLY[root]} if root in FILE_ONLY else set()
                z.writestr(f"entries/{i:04d} {re.sub(r'[^A-Za-z0-9-]+', '-', v['number'])}.xml", '<?xml version="1.0" encoding="iso8859-1"?>' + xml)
            z.writestr("Read me first.txt", "\r\n".join([
                "How to bring these entries into Busy", "",
                "1. Take a backup in Busy, and try this in a test company first.",
                f"2. Unzip this file. Open {self.o['company']} in Busy.",
                "3. Add the names below in Busy if they are not there yet. The spelling must be the same, letter for letter.",
                "4. Administration > Data Export Import > Data Export/Import (XML) > Import Data. Choose the folder called entries.",
                "5. Compare the Day Book in Busy with your entries here. Import each file only once.", "",
                *([f"Not confirmed yet: the layout Busy wants for {', '.join(sorted(unsure)).lower()}. "
                   "If Busy refuses these files, type those entries by hand.", ""] if unsure else []),
                "Names these entries use:", *sorted(f"  {m['kind']}: {m['name']}" for m in used.values()), ""]).encode("utf-8-sig"))
        days = sorted(v["date"] for v in vs)
        return f"busy {days[0]} to {days[-1]}.zip", out.getvalue()
