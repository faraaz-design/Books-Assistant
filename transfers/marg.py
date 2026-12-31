"""Makes an Excel workbook for Marg's own import screen (ERP Bridger). Marg has no way for another program to add bills, so nothing is ever sent."""
# Marg's help pages could only be read as search extracts, and nothing here was run against a real Marg.
# Not confirmed: that ERP Bridger opens .xlsx (if not, save the file again as .xls in Excel),
# the menu names, the full list of fields it can take in, and how it marks a row as a receipt, a payment or a return.
import io
from decimal import Decimal

import xlsx
from transfers import Refused
from transfers.busy import OPENING, TAKEN, is_opening, ledgers, money_kind, plain, price, rupees, tidy

NOT_LIVE = "Marg has no way for another program to add bills or payments, so nothing can be sent to it directly. " \
           "Save these entries as a file and import it in Marg under Transactions > ERP Bridger."
BILLS = [("Main Flag", "text"), ("Bill Number", "text"), ("Bill Date", "date"), ("Party Name", "text"), ("Party GSTIN", "text"), ("Party State Code", "text"),
         ("Item Name", "text"), ("HSN", "text"), ("Unit", "text"), ("Quantity", "qty"), ("Rate before GST", "qty"),
         ("Taxable Value", "money"), ("GST %", "qty"), ("CGST", "money"), ("SGST", "money"), ("IGST", "money"),
         ("Line Total", "money"), ("Bill Round Off", "money"), ("Bill Total", "money"), ("Against Bill", "text"), ("Against Date", "date"),
         ("Entry Number", "text"), ("Entry Mark", "text")]
MONEY = [("Voucher Number", "text"), ("Voucher Date", "date"), ("Voucher Type", "text"), ("Party or Ledger", "text"), ("Dr or Cr", "text"), ("Amount", "money"),
         ("Other Ledger", "text"), ("Note", "text"), ("Entry Mark", "text")]
# Returns stay apart, so they can never be taken for new bills.
SHEETS = {"sale": "Sales", "purchase": "Purchases", "credit_note": "Sales returns", "debit_note": "Purchase returns"}
HELP = ["Take a backup in Marg, and try this in a test company first. Import each file only once.",
        "It is not confirmed that ERP Bridger opens .xlsx files. If it does not, save this file again as .xls in Excel.",
        "In every sheet the headings are in row 3 and the entries start in row 4, so set “Data from line” to 4.",
        "Sales and Purchases: make a method once under Masters > MARG Setups > Advanced Features > ERP Bridger- Import Inventory. "
        "Match each field to the letter of its column. Main Flag is S for sale and P for purchase. "
        "Then run Transactions > ERP Bridger > Import Inventory.",
        "Receipts and payments: make a method under Masters > MARG Setups > Advanced Features > ERP Bridger- Import-Accounts, "
        "then run Transactions > ERP Bridger > Import Accounts. "
        "If amounts land in Round Off, match “Voucher Amount” and “Voucher All fields” to the same column. "
        "Column C says whether a row is a receipt, a payment, a move between cash and bank (Contra) or a journal. "
        "How ERP Bridger tells them apart is not confirmed, so check each kind in the test company or type them by hand.",
        "Bill Round Off and Bill Total repeat on every line of a bill. They are not to be added up.",
        "Returns have their own sheets. How ERP Bridger takes in returns is not confirmed, so check them in the test company or type them by hand.",
        "Names of parties, items and ledgers must be spelled as they are in Marg."]


class Marg:
    def __init__(self, options, cfg):
        self.names, self.money = options["names"], cfg["cash_accounts"] + cfg["bank_accounts"]
        self.reserved = {self._name(a).casefold() for a in ledgers(cfg)}

    def check(self):
        raise Refused(NOT_LIVE)

    def send(self, v):
        raise Refused(NOT_LIVE)

    def find(self, v):
        return None

    def missing(self, vs):
        return []

    def create(self, missing):
        return []

    def _name(self, ours):
        short = ours.removeprefix("Expense: ")  # the user only sees and types the short name
        return tidy(self.names.get(ours) or self.names.get(short) or short)

    def _party(self, ours):
        name = self._name(ours)
        if name.casefold() in self.reserved:
            raise Refused(TAKEN.format("Marg", name))
        return name

    def _rows(self, v):
        """(sheet, its columns, the rows of one entry)"""
        if is_opening(v):
            raise Refused(OPENING.format("Marg"))
        d, old = v["details"], v["original"] or {}
        if v["type"] not in SHEETS:
            if len(v["entries"]) != 2:
                raise Refused("This entry has more than two sides, and the file for Marg holds only two. Type it in Marg yourself.")
            # Two sides, the one that is not cash or bank first. Between cash and bank, or when neither is, the debit comes first.
            sides = sorted(v["entries"], key=lambda e: (e["account"] in self.money, e["amount"] < 0))
            first, other = (self._party(e["party"]) if e["party"] else self._name(e["account"]) for e in sides)
            row = [v["number"], v["date"], money_kind(v, self.money), first, "Dr" if sides[0]["amount"] > 0 else "Cr", abs(sides[0]["amount"]), other,
                   tidy(d.get("reason") or d.get("note") or ""), v["ref"]]
            return "Receipts and payments", MONEY, [row]
        off = v["total"] - abs(sum(ln[k] for ln in v["lines"] for k in ("taxable", "cgst", "sgst", "igst")))
        party, rows = self._party(next(e["party"] for e in v["entries"] if e["party"])), []
        flag, bill = {"sale": "S", "purchase": "P"}.get(v["type"], ""), v["bill_no"] if v["type"] == "purchase" else v["number"]
        for ln in v["lines"]:
            taxable, cgst, sgst, igst = (abs(ln[k]) for k in ("taxable", "cgst", "sgst", "igst"))
            rows.append([flag, bill, v["date"], party, v["party"]["gstin"], v["party"]["state_code"],
                         self._name(ln["name"]), ln["hsn"], self._name(ln["unit"]), ln["qty"], Decimal(price(ln)),
                         taxable, Decimal(ln["rate"]), cgst, sgst, igst, taxable + cgst + sgst + igst, off, v["total"],
                         old.get("bill_no") or old.get("number", ""), old.get("date", ""), v["number"], v["ref"]])
        return SHEETS[v["type"]], BILLS, rows

    def prepare(self, v):
        """The rows that go into the file, as text."""
        sheet, columns, rows = self._rows(v)
        show = {"money": rupees, "qty": plain}
        return "\n\n".join([f"Sheet: {sheet}"] + ["\n".join(f"{label}: {show.get(kind, str)(x)}" for (label, kind), x in zip(columns, row) if x != "") for row in rows])

    def file(self, vs):
        if not vs:
            raise Refused("Choose at least one entry")
        sheets = {}
        for v in vs:
            try:
                sheet, columns, rows = self._rows(v)
            except Refused as e:
                raise Refused(f"{v['number']}: {e}") from None
            sheets.setdefault(sheet, {"title": "", "columns": columns, "rows": [], "total": None})["rows"] += rows
        page = {"subtitle": "", "banner": "", "notes": []}
        out = io.BytesIO()
        order = ("Sales", "Purchases", "Receipts and payments", "Sales returns", "Purchase returns")
        xlsx.write(out, [{**page, "name": n, "title": n, "sections": [sheets[n]]} for n in order if n in sheets]
                   + [{**page, "name": "How to import", "title": "How to bring this into Marg", "sections": [], "notes": HELP}])
        days = sorted(v["date"] for v in vs)
        return f"marg {days[0]} to {days[-1]}.xlsx", out.getvalue()
