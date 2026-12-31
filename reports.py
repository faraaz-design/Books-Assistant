"""Reports from the books. They only read. Every report has the same shape, so the page, CSV and Excel can all draw it.

Cells hold raw values: money is whole paise, qty a Decimal, date "YYYY-MM-DD", text and pct a string. None is an empty cell."""
import datetime as dt
import json
from decimal import Decimal
from itertools import groupby

import bank
import gst
from flow import TITLES, title

SALES, BUYS = ("sale", "credit_note"), ("purchase", "debit_note")
HEADS = ("cgst", "sgst", "igst")
TAX = "Taxable value:money, CGST:money, SGST:money, IGST:money"
AGES = "0 to 30 days or not due:money, 31 to 60 days:money, 61 to 90 days:money, Over 90 days:money"
ADDED = "SUM(l.taxable) taxable, SUM(l.cgst) cgst, SUM(l.sgst) sgst, SUM(l.igst) igst"
CHECK_2B = "Input tax is subject to GSTR-2B check by CA."
AVERAGE = "Stock is valued at its moving average cost before GST. Services hold no stock."


# ---- small helpers
def section(heading, columns, rows, total=True):
    """columns: "Label:kind, Label" where text needs no kind. total: True adds up the money, a list is used as it is."""
    cols = [[label, kind or "text"] for label, _, kind in (c.partition(":") for c in columns.split(", "))]
    if total is True:
        total = [sum(r[i] or 0 for r in rows) if k == "money" else None for i, (_, k) in enumerate(cols)]
        total[[k for _, k in cols].index("text")] = "Total"
    return {"title": heading, "columns": cols, "rows": [list(r) for r in rows], "total": total if rows and total else None}


def day(iso):
    d = dt.date.fromisoformat(iso)
    return f"{d.day} {d:%b %Y}"


def before(iso):
    return str(dt.date.fromisoformat(iso) - dt.timedelta(days=1))


def year_start(iso):
    return f"{int(iso[:4]) - (iso[5:7] < '04'):04d}-04-01"


def _place(code):
    return f"{code} {gst.STATES.get(code, '')}".strip()


def quantity(thousandths):
    return Decimal(thousandths) / 1000


def percent(part, whole):
    return f"{Decimal(part) * 100 / whole:.1f}%" if whole else ""


def _about(r, d):
    """What an entry was for, in a few words."""
    old = d.get("against")
    return ", ".join(x for x in (d.get("category"), f"{d['debit']} from {d['credit']}" if d.get("debit") else "", d.get("note"),
                                 f"Bill {r['bill_no']}" if r["bill_no"] else "", f"against {old['number']}: {d.get('reason', '')}" if old else "") if x)


def docs(b, types, start, end, by=""):
    """Invoices, bills or notes with their lines added up, returns as minus. by=", l.rate" gives one row for each GST rate."""
    rows = b.all(f"""SELECT v.*, o.total AS old_total, l.rate, {ADDED} FROM vouchers v JOIN lines l ON l.voucher_id=v.id
                     LEFT JOIN vouchers o ON o.id=COALESCE(v.reverses, v.against) WHERE v.type IN (?,?) AND v.date BETWEEN ? AND ?
                     GROUP BY v.id{by} ORDER BY v.date, v.id{by}""", *types, start, end)
    return [{**dict(r), "d": json.loads(r["details"])} for r in rows]


def tax_of(r):
    return [r[k] for k in ("taxable", *HEADS)]


def _costs(b):
    """SQL and values that pick the expense accounts, not counting goods bought and rounding."""
    names = [k for k, v in b.cfg["other_accounts"].items() if v == "expense"]
    return f"(e.account LIKE 'Expense: %' OR e.account IN ({','.join('?' * len(names))}))", names


def balances(b, start, end):
    """What each account moved by in a period, plus = debit."""
    return {r["account"]: r["s"] for r in b.all("""SELECT e.account, SUM(e.amount) s FROM entries e JOIN vouchers v ON v.id=e.voucher_id
                                                   WHERE v.date BETWEEN ? AND ? GROUP BY 1""", start, end)}


def stock_total(b, date):
    return sum(value for _, value in b.stock_values(date).values())


def _kind(b, account):
    try:
        return b.kind_of(account)
    except KeyError:
        raise ValueError(f"“{account}” has entries but is no longer in your accounts. Add it back under other_accounts in config.json.")


# ---- money
def trading(b, start, end):
    """The parts of the profit for a period. Expenses are plus, everything else is plus when it adds to profit."""
    p = {"sales": 0, "sales back": 0, "purchases": 0, "purchases back": 0, "round off": 0, "income": {}, "expenses": {}}
    stock = 0
    for r in b.all("""SELECT e.account, v.type IN ('credit_note','debit_note') back, -SUM(e.amount) s FROM entries e JOIN vouchers v ON v.id=e.voucher_id
                      WHERE v.date BETWEEN ? AND ? GROUP BY 1, 2""", start, end):
        a, s = r["account"], r["s"]
        if a in ("Sales", "Purchases"):
            p[a.lower() + " back" * r["back"]] += s
        elif a == "Round off":
            p["round off"] += s
        elif a == "Stock":
            stock -= s
        elif _kind(b, a) == "income":
            p["income"][a] = p["income"].get(a, 0) + s
        elif _kind(b, a) == "expense":
            p["expenses"][a] = p["expenses"].get(a, 0) - s
    p["opening"], p["closing"] = stock_total(b, before(start)) + stock, stock_total(b, end)
    p["gross"] = p["sales"] + p["sales back"] + p["purchases"] + p["purchases back"] + p["closing"] - p["opening"]
    p["net"] = p["gross"] + p["round off"] + sum(p["income"].values()) - sum(p["expenses"].values())
    return p


def profit_loss(b, start, end):
    p, cols = trading(b, start, end), "Particulars, Amount:money"
    goods = [["Sales", p["sales"]], ["Less sales returns", p["sales back"]], ["Less opening stock", -p["opening"]], ["Less purchases", p["purchases"]],
             ["Add purchase returns", p["purchases back"]], ["Add closing stock", p["closing"]]]
    other = [[k, v] for k, v in sorted(p["income"].items()) if v] + ([["Round off", p["round off"]]] if p["round off"] else [])
    spent = [[k.removeprefix("Expense: "), v] for k, v in sorted(p["expenses"].items()) if v]
    result = [["Gross profit", p["gross"]], ["Add other income", sum(r[1] for r in other)], ["Less expenses", -sum(r[1] for r in spent)]]
    return [section("Goods", cols, goods, ["Gross profit", p["gross"]]), *([section("Other income", cols, other)] if other else []), section("Expenses", cols, spent),
            section("Result", cols, result, ["Net profit", p["net"]])], [AVERAGE, "Depreciation, income tax and year-end adjustments are not included."]


def balance_sheet(b, start, end):
    year = year_start(end)
    both = b.all("""SELECT e.account, e.party_id, SUM(e.amount) s FROM entries e JOIN vouchers v ON v.id=e.voucher_id
                    WHERE v.date<=? AND e.account IN ('Debtors','Creditors','Staff') GROUP BY 1, 2""", end)

    def side(account, plus): return abs(sum(r["s"] for r in both if r["account"] == account and (r["s"] > 0) == plus))
    have = [["Stock at average cost", stock_total(b, end)], ["Customers owe you (Debtors)", side("Debtors", True)], ["Advances paid to vendors", side("Creditors", True)], ["Advances to staff", side("Staff", True)]]
    owe = [["You owe vendors (Creditors)", side("Creditors", False)], ["Advances from customers", side("Debtors", False)], ["Pay owed to staff", side("Staff", False)]]
    own, spent, opening_stock = [], 0, 0
    for a, s in sorted(balances(b, "", end).items()):
        kind = _kind(b, a)
        if a == "Stock":
            opening_stock = s
        elif kind in ("income", "expense"):
            spent += s
        elif a not in ("Debtors", "Creditors", "Staff"):
            (have if kind == "asset" else owe if kind == "liability" else own).append([a, s if kind == "asset" else -s])
    now, ever = trading(b, year, end)["net"], have[0][1] - opening_stock - spent
    own += [["Profit from earlier years", ever - now], [f"Profit this year, 20{gst.fy(dt.date.fromisoformat(end))}", now]]
    have, owe, own = ([r for r in rows if r[1] or r[0].startswith("Profit this")] for rows in (have, owe, own))
    cols, left, right = "Particulars, Amount:money", sum(r[1] for r in have), sum(r[1] for r in owe + own)
    return [section("What the business has (assets)", cols, have), section("What it owes (liabilities)", cols, owe), section("Owner's money (equity)", cols, own),
            section("Check", cols, [["Assets", left], ["Liabilities and owner's money", right]], ["Difference (must be zero)", left - right])], [
        AVERAGE, CHECK_2B, "Depreciation, income tax and year-end adjustments are not included."]


def trial_balance(b, start, end):
    year, order = year_start(end), ("asset", "liability", "equity", "income", "expense")
    rows, earlier, stock = [], 0, 0
    for r in b.all("""SELECT e.account, SUM(e.amount) s, SUM(CASE WHEN v.date>=? THEN e.amount ELSE 0 END) y FROM entries e JOIN vouchers v ON v.id=e.voucher_id
                      WHERE v.date<=? GROUP BY 1""", year, end):
        a, kind = r["account"], _kind(b, r["account"])
        if a == "Stock":
            stock, earlier = r["y"], earlier + r["s"] - r["y"]
        elif kind in ("income", "expense"):
            rows.append((kind, a, r["y"]))
            earlier += r["s"] - r["y"]
        else:
            rows.append((kind, a, r["s"]))
    last = stock_total(b, before(year))
    rows += [("asset", "Opening stock", last + stock), ("equity", "Profit from earlier years", earlier - last)]
    rows = [[a, kind.capitalize(), max(s, 0) or None, max(-s, 0) or None] for kind, a, s in sorted(rows, key=lambda x: (order.index(x[0]), x[1])) if s]
    return [section("", "Account, Kind, Debit:money, Credit:money", rows)], [
        f"Sales, purchases and expenses are counted from {day(year)}, the start of the financial year.",
        f"Stock at the end, at average cost, is Rs {gst.show(stock_total(b, end))}. As usual it is not part of the trial balance.",
        CHECK_2B]


def day_book(b, start, end):
    rows = [[r["date"], r["number"], title(r, d), (d.get("party") or {}).get("name", ""), _about(r, d), r["total"]]
            for r in b.all("SELECT * FROM vouchers WHERE date BETWEEN ? AND ? ORDER BY date, id", start, end) for d in [json.loads(r["details"])]]
    return [section("", "Date:date, Number, Type, Name, Details, Amount:money", rows, None)], [f"{len(rows)} entries."]


def _register(b, types, start, end):
    rows = []
    for r in docs(b, types, start, end):
        party, tax, total = r["d"]["party"], tax_of(r), r["total"] * (1 if r["type"] == types[0] else -1)
        rows.append([r["date"], r["number"], title(r, r["d"]), party["name"], party["gstin"], _place(r["d"]["place_of_supply"]) if types is SALES else r["bill_no"],
                     *tax, total - sum(tax), total])
    who = "Customer, GSTIN, Place of supply" if types is SALES else "Vendor, GSTIN, Bill number"
    return [section("", f"Date:date, Number, Type, {who}, {TAX}, Round off:money, Total:money", rows)]


def sales_register(b, start, end):
    return _register(b, SALES, start, end), ["Credit notes are shown as minus, so the totals are net sales."]


def purchase_register(b, start, end):
    return _register(b, BUYS, start, end), ["Debit notes are shown as minus, so the totals are net purchases.", CHECK_2B]


def expenses(b, start, end):
    pick, names = _costs(b)
    by, rows = {}, []
    for r in b.all(f"""SELECT v.*, e.account, e.amount FROM entries e JOIN vouchers v ON v.id=e.voucher_id WHERE {pick}
                       AND v.date BETWEEN ? AND ? ORDER BY v.date, v.id""", *names, start, end):
        d = json.loads(r["details"])
        rows.append([r["date"], r["account"].removeprefix("Expense: "), r["number"], d.get("account") or d.get("debit" if d.get("credit") == r["account"] else "credit") or "",
                     _about(r, {**d, "category": "", "debit": ""}), r["amount"]])
    for r in rows:
        n, s = by.get(r[1], (0, 0))
        by[r[1]] = (n + 1, s + r[5])
    return [section("By category", "Category, Entries:qty, Amount:money", [[k, Decimal(n), s] for k, (n, s) in sorted(by.items(), key=lambda x: -x[1][1])]),
            section("Every expense", "Date:date, Category, Number, Paid from, Details, Amount:money", rows)], ["An undone expense is shown as minus."]


def open_items(b, kind, end):
    """{party id: (name, [(number, date, due date, amount left)], advance)} as at a day.
    Same rule as Books.open_bills, money settles the oldest bill first, but for any day and in one pass over the books."""
    account, sign = {"sale": ("Debtors", 1), "purchase": ("Creditors", -1)}[kind]
    people = {}
    for r in b.all("""SELECT e.party_id, p.name, v.id, v.type, v.number, v.bill_no, v.date, COALESCE(v.reverses, v.against) old, json_extract(v.details,'$.due') due,
                      SUM(e.amount)*? AS amount FROM entries e JOIN vouchers v ON v.id=e.voucher_id JOIN parties p ON p.id=e.party_id
                      WHERE e.account=? AND v.date<=? GROUP BY v.id, e.party_id ORDER BY v.id""", sign, account, end):
        _, bills, paid = people.setdefault(r["party_id"], (r["name"], {}, [0]))
        if r["old"] in bills:
            bills[r["old"]][-1] += r["amount"]
        elif r["old"] or r["amount"] < 0:
            paid[0] -= r["amount"]
        else:
            opening = r["type"] == "opening"
            name = "Opening balance" if opening else r["bill_no"] or r["number"]
            bills[r["id"]] = [(r["date"], not opening, r["id"]), name, r["due"] or "", r["amount"]]
    out = {}
    for pid, (name, bills, (paid,)) in people.items():
        left = []
        for (date, *_), number, due, amount in sorted(bills.values()):
            used = min(paid, amount)
            paid -= used
            if amount > used:
                left.append((number, date, due, amount - used))
        if left or paid:
            out[pid] = (name, left, paid)
    return out


def _late(date, due, end):
    return (dt.date.fromisoformat(end) - dt.date.fromisoformat(due or date)).days


def _ageing(b, kind, end):
    rows, bills = [], []
    for name, left, advance in sorted(open_items(b, kind, end).values(), key=lambda x: x[0].lower()):
        ages = [0, 0, 0, 0]
        for number, date, due, amount in left:
            late = _late(date, due, end)
            ages[0 if late <= 30 else 1 if late <= 60 else 2 if late <= 90 else 3] += amount
            bills.append([name, number, date, due or None, Decimal(max(late, 0)), amount])
        rows.append([name, *(x or None for x in ages), sum(ages) or None, advance or None])
    who, what = ("Customer", "Owes you") if kind == "sale" else ("Vendor", "You owe")
    return [section(f"By {who.lower()}", f"{who}, {AGES}, {what}:money, Advance:money", rows),
            section("Open bills", f"{who}, Number, Date:date, Due by:date, Days:qty, Left:money", bills)], [
        "Days count from the due date where one is saved, and from the bill date where not.",
        "Money received or paid settles the oldest bill first. What is left over is an advance."]


def receivables(b, start, end):
    return _ageing(b, "sale", end)


def payables(b, start, end):
    return _ageing(b, "purchase", end)


def cash_book(b, start, end):
    out = []
    for a in b.money_accounts():
        balance = b.one("SELECT COALESCE(SUM(e.amount),0) s FROM entries e JOIN vouchers v ON v.id=e.voucher_id WHERE e.account=? AND v.date<?", a, start)["s"]
        rows = [[None, "", "Opening balance", "", "", None, None, balance]]
        for r in b.all("""SELECT v.*, SUM(e.amount) amount FROM entries e JOIN vouchers v ON v.id=e.voucher_id WHERE e.account=? AND v.date BETWEEN ? AND ?
                          GROUP BY v.id ORDER BY v.date, v.id""", a, start, end):
            d, n = json.loads(r["details"]), r["amount"]
            balance += n
            rows.append([r["date"], r["number"], TITLES[r["type"]], (d.get("party") or {}).get("name", ""), _about(r, d), max(n, 0) or None, max(-n, 0) or None, balance])
        foot = [None, "", "Closing balance", "", "", sum(r[5] or 0 for r in rows), sum(r[6] or 0 for r in rows), balance]
        out.append(section(a, "Date:date, Number, Type, Name, Details, In:money, Out:money, Balance:money", rows, foot))
    return out, []


def ledgers(b, start, end, party=None):
    """[(name, opening, rows, closing)] for one name, or for every name with a balance or an entry. Plus means they owe you."""
    out, one = [], [party] if party else []
    found = b.all(f"""SELECT p.name, v.*, SUM(e.amount) amount FROM entries e JOIN vouchers v ON v.id=e.voucher_id JOIN parties p ON p.id=e.party_id
                      WHERE e.account IN ('Debtors','Creditors','Staff') AND v.date<=? {'AND p.id=?' * len(one)} GROUP BY p.id, v.id ORDER BY p.norm, v.date, v.id""", end, *one)
    for name, group in groupby(found, key=lambda r: r["name"]):
        opening, rows, balance = 0, [], 0
        for r in group:
            balance += r["amount"]
            if r["date"] < start:
                opening = balance
            else:
                rows.append([r["date"], r["number"], TITLES[r["type"]], _about(r, json.loads(r["details"])), max(r["amount"], 0) or None, max(-r["amount"], 0) or None, balance])
        if opening or rows:
            out.append((name, opening, rows, balance))
    return out


def party_ledger(b, start, end, party):
    who = b.one("SELECT name FROM parties WHERE id=?", party)
    if not who:
        raise ValueError("Please choose a name")
    name, opening, rows, closing = next(iter(ledgers(b, start, end, party)), (who["name"], 0, [], 0))
    rows = [[None, "", "Opening balance", "", None, None, opening]] + rows
    foot = [None, "", "Closing balance", "", sum(r[4] or 0 for r in rows), sum(r[5] or 0 for r in rows), closing]
    return [section(name, "Date:date, Number, Type, Details, Debit:money, Credit:money, Balance:money", rows, foot)], [
        "A plus balance means they owe you. A minus balance means you owe them."]


def salary_register(b, start, end):
    """Pay entered in the period, less entries that were undone."""
    rows, owed = [], {}
    for r in b.all("""SELECT v.date, v.number, v.reverses, v.details FROM vouchers v WHERE v.date BETWEEN ? AND ?
                      AND (v.type='salary' OR EXISTS(SELECT 1 FROM vouchers o WHERE o.id=v.reverses AND o.type='salary')) ORDER BY v.date, v.id""", start, end):
        d, sign = json.loads(r["details"]), -1 if r["reverses"] else 1
        for p in d["people"]:
            rows.append([gst.month(d["month"]), p["name"], r["number"], sign * Decimal(p["days"]), *(sign * p[k] or None for k in ("earned", "extra", "pf", "esi", "tds")), sign * p["net"]])
        own = owed.setdefault(d["month"], [0] * 5)
        for i, n in enumerate((sum(p["pf"] for p in d["people"]), sum(p["pf_own"] for p in d["people"]) + d["pf_charges"], sum(p["esi"] for p in d["people"]), sum(p["esi_own"] for p in d["people"]), sum(p["tds"] for p in d["people"]))):
            own[i] += sign * n
    out = section("Pay", "Month, Name, Entry, Days:qty, Pay:money, Extra:money, PF:money, ESI:money, TDS:money, To pay:money", rows)
    dues = [[gst.month(m), a, b_, c, d_, e, a + b_ + c + d_ + e] for m, (a, b_, c, d_, e) in sorted(owed.items()) if any((a, b_, c, d_, e))]
    return [out] + ([section("Owed to the government", "Month, PF from pay:money, PF from the business:money, ESI from pay:money, ESI from the business:money, TDS:money, Total:money", dues)] if dues else []), [
        "Working figures for your CA. PF from the business includes insurance and administration charges.", "Extra pay counts for PF and ESI only where it is more than half of all pay."]


# ---- GST
def tax_totals(b, types, start, end, where=""):
    """Taxable value and tax of sales or purchases less returns. Read from the lines, so opening balances of input tax stay out."""
    return b.one(f"""SELECT COALESCE(SUM(l.taxable),0) taxable, COALESCE(SUM(l.cgst),0) cgst, COALESCE(SUM(l.sgst),0) sgst, COALESCE(SUM(l.igst),0) igst
                     FROM lines l JOIN vouchers v ON v.id=l.voucher_id WHERE v.type IN (?,?) AND v.date BETWEEN ? AND ? {where}""", *types, start, end)


def gst_summary(b, start, end):
    out, inp = tax_totals(b, SALES, start, end), tax_totals(b, BUYS, start, end)
    kinds = (("sale", "Sales"), ("credit_note", "Credit notes (sales returns)"), ("purchase", "Purchases"), ("debit_note", "Debit notes (purchase returns)"))
    kinds = [[t, *tax_of(tax_totals(b, (k, k), start, end))] for k, t in kinds]
    return [section("Tax by head", "Tax, Output tax:money, Input tax (subject to GSTR-2B check by CA):money, Difference:money",
                    [[k.upper(), out[k], inp[k], out[k] - inp[k]] for k in HEADS]),
            section("Where it comes from", f"Entries, {TAX}", kinds, None)], [
        CHECK_2B, "The difference is plain subtraction, not the amount to pay. Credit of one tax is not used against another here, and credit brought forward is not included. "
        "Your CA works that out."]


def _hsn(b, heading, types, start, end, registered=None):
    """Quantities and tax by HSN, unit and rate, less returns."""
    pick = "" if registered is None else f"AND (json_extract(v.details,'$.party.gstin')<>'')={int(registered)}"
    sign = -1 if types is SALES else 1
    rows = [[r["hsn"], gst.UNITS.get(r["unit"], ("OTH",))[0], quantity(sign * r["moved"]), r["rate"] + "%", *tax_of(r), sum(tax_of(r))]
            for r in b.all(f"""SELECT l.hsn, l.unit, l.rate, SUM(l.moved) moved, {ADDED} FROM lines l JOIN vouchers v ON v.id=l.voucher_id
                               WHERE v.type IN (?,?) AND v.date BETWEEN ? AND ? {pick} GROUP BY 1, 2, 3 ORDER BY 1, CAST(l.rate AS REAL), 2""", *types, start, end)]
    return section(heading, f"HSN, Unit code, Quantity:qty, GST rate:pct, {TAX}, Value with GST:money", rows)


def hsn_summary(b, start, end):
    return [_hsn(b, "Sales less returns", SALES, start, end), _hsn(b, "Purchases less returns", BUYS, start, end)], []


def _issued(b, types, start, end):
    """Number ranges used. A number that is nowhere in the books counts as cancelled."""
    series = {}
    for r in b.all("SELECT type, fy, seq, number FROM vouchers WHERE type IN (?,?) AND date BETWEEN ? AND ? ORDER BY type DESC, seq", *types, start, end):
        series.setdefault((r["type"], r["fy"], r["number"].rsplit("/", 1)[0]), []).append((r["seq"], r["number"]))
    rows = []
    for (kind, year, _), used in series.items():
        (first, a), (last, z) = used[0], used[-1]
        known = b.one("SELECT COUNT(*) n FROM vouchers WHERE type=? AND fy=? AND seq BETWEEN ? AND ?", kind, year, first, last)["n"]
        rows.append([{"sale": "Invoices", "credit_note": "Credit notes"}[kind], a, z, Decimal(len(used)), Decimal(last - first + 1 - known)])
    return rows


def _outward(b, start, end):
    """Sales and credit notes split the way GSTR-1 asks for them."""
    own, limit = b.cfg["company"]["state_code"], b.rules.get("b2cl_above", 100000) * 100
    s = {"b2b": [], "b2cl": [], "cdnr": [], "cdnur": [], "b2cs": {}, "nil": {(away, known): 0 for away in (True, False) for known in (True, False)}}
    for r in docs(b, SALES, start, end, ", l.rate"):
        party, place, note, tax = r["d"]["party"], r["d"]["place_of_supply"], r["type"] == "credit_note", tax_of(r)
        away, known, rate = place != own, bool(party["gstin"]), Decimal(r["rate"])
        if not rate:
            s["nil"][away, known] += r["taxable"]
        elif known or away and (r["old_total"] if note else r["total"]) > limit:
            tail = [r["total"], _place(place), r["rate"] + "%", *(-x if note else x for x in tax)]
            old = [r["d"]["against"]["number"], r["d"]["against"]["date"]] if note else []
            part = ("cdnr" if note else "b2b") if known else ("cdnur" if note else "b2cl")
            s[part].append([party["name"], *([party["gstin"]] if known else []), r["number"], r["date"], *old, *tail])
        else:
            was = s["b2cs"].get((place, rate), [0] * 4)
            s["b2cs"][place, rate] = [x + y for x, y in zip(was, tax)]
    return s


def gstr1(b, start, end):
    s, limit = _outward(b, start, end), b.rules.get("b2cl_above", 100000)

    def bills(heading, columns, rows):
        out = section(heading, columns, rows)
        if rows:  # an invoice with two rates has two rows, so its value is counted once
            value, number = (next(i for i, (label, _) in enumerate(out["columns"]) if label.endswith(x)) for x in (" value", " number"))
            out["total"][value] = sum({r[number]: r[value] for r in rows}.values())
        return out
    sale = f"Invoice number, Date:date, Invoice value:money, Place of supply, GST rate:pct, {TAX}"
    note = f"Note number, Date:date, Against, Invoice date:date, Note value:money, Place of supply, GST rate:pct, {TAX}"
    others = [[_place(p), f"{rate.normalize():f}%", *t] for (p, rate), t in sorted(s["b2cs"].items())]
    nil = [[f"{'To another state' if away else 'Within the state'}, {'with' if known else 'without'} GSTIN", n] for (away, known), n in s["nil"].items() if n]
    return [bills("B2B: invoices to buyers with a GSTIN", "Customer, GSTIN, " + sale, s["b2b"]),
            bills(f"B2C large: to another state, no GSTIN, invoice above Rs {gst.show(limit * 100)[:-3]}", "Customer, " + sale, s["b2cl"]),
            section("B2C others: totals by place of supply and rate, less returns", f"Place of supply, GST rate:pct, {TAX}", others),
            bills("Credit notes to buyers with a GSTIN (these reduce sales)", "Customer, GSTIN, " + note, s["cdnr"]),
            bills("Credit notes to buyers without a GSTIN, for large invoices (these reduce sales)", "Customer, " + note, s["cdnur"]),
            section("Nil rated or exempt, less returns", "Sale, Amount:money", nil),
            _hsn(b, "HSN summary, B2B", SALES, start, end, True), _hsn(b, "HSN summary, B2C", SALES, start, end, False),
            section("Documents issued", "Document, From, To, Count:qty, Cancelled:qty", _issued(b, SALES, start, end), None)], [
        "Working figures for your CA.", "Credit notes for small invoices to buyers without a GSTIN are already taken off in “B2C others”, as the return asks.",
        "An invoice that was undone has its own credit note, so it counts as issued, not cancelled.", "Exports, supplies to SEZ, reverse charge and advances are not covered."]


def gstr3b(b, start, end):
    taxed, nil = (tax_totals(b, SALES, start, end, f"AND CAST(l.rate AS REAL){x}0") for x in ">=")
    inp = tax_totals(b, BUYS, start, end)
    away = b.all("""SELECT json_extract(v.details,'$.place_of_supply') place, SUM(l.taxable) taxable, SUM(l.igst) igst FROM lines l JOIN vouchers v ON v.id=l.voucher_id
                    WHERE v.type IN ('sale','credit_note') AND v.date BETWEEN ? AND ? AND CAST(l.rate AS REAL)>0 AND json_extract(v.details,'$.party.gstin')='' AND place<>?
                    GROUP BY 1 ORDER BY 1""", start, end, b.cfg["company"]["state_code"])
    sales = [["(a) Taxable, other than nil rated or exempt", *tax_of(taxed)], ["(c) Nil rated or exempt", nil["taxable"], None, None, None]]
    return [section("3.1 Sales less returns", f"Row, {TAX}", sales, None),
            section("3.2 Of these, to other states and buyers without a GSTIN", "Place of supply, Taxable value:money, IGST:money",
                    [[_place(r["place"]), r["taxable"], r["igst"]] for r in away]),
            section("4 Input tax", "Row, CGST:money, SGST:money, IGST:money",
                    [["(A)(5) All other input tax (subject to GSTR-2B check by CA)", *(inp[k] for k in HEADS)]], None)], [
        "Working figures for your CA.", CHECK_2B, "Blocked credit, reversals, reverse charge, interest and late fee are not covered."]


# ---- stock
def stock_summary(b, start, end):
    values, rows = b.stock_values(end), []
    for r in b.all("""SELECT id, name, unit, SUM(moved * early) opening, SUM(CASE WHEN moved>0 AND NOT early THEN moved ELSE 0 END) came,
                             SUM(CASE WHEN moved<0 AND NOT early THEN -moved ELSE 0 END) went
                      FROM (SELECT i.id, i.name, i.unit, l.moved, (v.date<? OR v.type IN ('opening','reversal')) early
                            FROM lines l JOIN vouchers v ON v.id=l.voucher_id JOIN items i ON i.id=l.item_id
                            WHERE v.date<=? AND l.hsn NOT LIKE '99%') GROUP BY id ORDER BY name COLLATE NOCASE""", start, end):
        qty, value = values[r["id"]]
        if r["opening"] or r["came"] or r["went"]:
            rows.append([r["name"], r["unit"], *(quantity(x) for x in (r["opening"], r["came"], r["went"], qty)), round(Decimal(value) * 1000 / qty) if qty > 0 else None, value])
    low = sum(r[5] < 0 for r in rows)
    foot = ["Total", "", None, None, None, None, None, sum(r[7] for r in rows)]
    return [section("", "Item, Unit, Opening:qty, In:qty, Out:qty, Closing:qty, Average cost:money, Value:money", rows, foot)], [
        AVERAGE, "Goods that came back count under In, and goods sent back to a vendor under Out."] + ([f"Items below zero, which carry no value: {low}."] if low else [])


def stock_moves(b, start, end, item):
    it = b.one("SELECT * FROM items WHERE id=?", item)
    if not it:
        raise ValueError("Please choose an item")
    balance = b.one("SELECT COALESCE(SUM(l.moved),0) s FROM lines l JOIN vouchers v ON v.id=l.voucher_id WHERE l.item_id=? AND v.date<?", item, start)["s"]
    rows = [[None, "", "Opening quantity", "", None, None, quantity(balance), None]]
    for r in b.all("""SELECT v.date, v.number, v.type, v.details, l.moved, l.taxable FROM lines l JOIN vouchers v ON v.id=l.voucher_id
                      WHERE l.item_id=? AND v.date BETWEEN ? AND ? ORDER BY v.date, v.id, l.id""", item, start, end):
        balance, n, who = balance + r["moved"], quantity(r["moved"]), (json.loads(r["details"]).get("party") or {}).get("name", "")
        rows.append([r["date"], r["number"], TITLES[r["type"]], who, n if n > 0 else None, -n if n < 0 else None, quantity(balance), abs(r["taxable"])])
    done = [sum((r[i] or 0 for r in rows), Decimal(0)) for i in (4, 5)]
    foot = [None, "", "Closing quantity", "", *done, quantity(balance), None]
    return [section(f"{it['name']}, in {it['unit']}", "Date:date, Number, Type, Name, In:qty, Out:qty, Balance:qty, Value before GST:money", rows, foot)], [
        "Value is what the goods were bought or sold for, not their average cost."]


def item_profit(b, start, end):
    """Cost of goods sold = stock value before + bought - stock value after, for each item. So the total is always the gross profit in Profit and loss."""
    first, last, rows = b.stock_values(before(start)), b.stock_values(end), []
    for r in b.all("""SELECT id, name, unit, SUM(-moved * out) sold, SUM(taxable * out) sales, SUM(taxable * (1 - out)) bought
                      FROM (SELECT i.id, i.name, i.unit, l.moved, l.taxable, v.type IN ('sale','credit_note') out
                            FROM lines l JOIN vouchers v ON v.id=l.voucher_id JOIN items i ON i.id=l.item_id
                            WHERE v.date BETWEEN ? AND ?) GROUP BY id""", start, end):
        cost = first.get(r["id"], (0, 0))[1] + r["bought"] - last.get(r["id"], (0, 0))[1]
        if r["sold"] or r["sales"] or cost:
            rows.append([r["name"], r["unit"], quantity(r["sold"]), r["sales"], cost, r["sales"] - cost, percent(r["sales"] - cost, r["sales"])])
    rows.sort(key=lambda r: -r[5])
    out = section("", "Item, Unit, Sold:qty, Sales:money, Cost:money, Profit:money, Profit on sales:pct", rows)
    if rows:
        out["total"][6] = percent(out["total"][5], out["total"][3])
    return [out], ["Sales are before GST and less returns. Cost is the moving average cost of what was sold. Other expenses are not taken off."]


# ---- the list
ALL = (
    ("profit_loss", "Profit and loss", "Money", "range", "", profit_loss, "Sales less the cost of goods and expenses"),
    ("balance_sheet", "Balance sheet", "Money", "date", "", balance_sheet, "What the business has and owes on a day"),
    ("trial_balance", "Trial balance", "Money", "date", "", trial_balance, "The balance of every account"),
    ("day_book", "Day book", "Money", "range", "", day_book, "Every entry, by date"),
    ("sales_register", "Sales register", "Money", "range", "", sales_register, "Every invoice and credit note with GST"),
    ("purchase_register", "Purchase register", "Money", "range", "", purchase_register, "Every bill and debit note with GST"),
    ("expenses", "Expenses", "Money", "range", "", expenses, "Spending by category, and each entry"),
    ("receivables", "Money owed to you", "Money", "date", "", receivables, "Unpaid invoices by age (receivables)"),
    ("payables", "Money you owe", "Money", "date", "", payables, "Unpaid bills by age (payables)"),
    ("cash_book", "Cash and bank book", "Money", "range", "", cash_book, "Money in and out of each account"),
    ("bank_reconciliation", "Bank reconciliation", "Money", "date", "", bank.report, "Why the bank and the books differ"),
    ("salary_register", "Salary register", "Money", "range", "", salary_register, "Pay, PF, ESI and TDS for each worker"),
    ("party_ledger", "Account of one name", "Money", "range", "party", party_ledger, "All dealings with one customer, vendor or worker (ledger)"),
    ("gst_summary", "GST summary", "GST", "range", "", gst_summary, "Tax on sales and purchases"),
    ("gstr1", "GSTR-1 working", "GST", "range", "", gstr1, "Sales, arranged the way GSTR-1 asks"),
    ("gstr3b", "GSTR-3B working", "GST", "range", "", gstr3b, "Totals for the GSTR-3B tables"),
    ("hsn_summary", "HSN summary", "GST", "range", "", hsn_summary, "Quantity and tax by HSN code"),
    ("stock_summary", "Stock summary", "Stock", "range", "", stock_summary, "Quantity, average cost and value of each item"),
    ("stock_moves", "Movements of one item", "Stock", "range", "item", stock_moves, "Every time an item came in or went out"),
    ("item_profit", "Profit by item", "Stock", "range", "", item_profit, "Sales less average cost, for each item"),
)
LIST = [dict(zip(("key", "title", "group", "needs", "pick", "about"), (*r[:5], r[6]))) for r in ALL]  # pick: what else to choose, "party", "item" or ""


def run(b, key, start, end, **more):
    """One report. start and end are "YYYY-MM-DD". more: party=<id> for party_ledger, item=<id> for stock_moves."""
    found = [r for r in ALL if r[0] == key]
    if not found:
        raise ValueError("No such report")
    _, name, _, needs, pick, make, _ = found[0]
    try:
        end = str(dt.date.fromisoformat(str(end)))
        start = end if needs == "date" else str(dt.date.fromisoformat(str(start)))
        extra = [int(more[pick])] if pick else []
    except (KeyError, TypeError, ValueError):
        raise ValueError(f"Please choose {'the dates' if not pick else 'the dates and ' + ('a name' if pick == 'party' else 'an item')}")
    if start > end:
        raise ValueError("The first date is after the last date")
    sections, notes = make(b, start, end, *extra)
    period = f"As at {day(end)}" if needs == "date" else f"{day(start)} to {day(end)}"
    return {"key": key, "title": name, "period": period, "sections": sections, "notes": notes}


def dashboard(b, today):
    """Figures for the home page. Money in paise, quantities as text."""
    pick, names = _costs(b)
    end, first = str(today), str(today.replace(day=1))
    year = year_start(end)

    def three(start, stop, by="''"):
        out = {}
        for r in b.all(f"""SELECT {by} month, CASE e.account WHEN 'Sales' THEN 'sales' WHEN 'Purchases' THEN 'purchases' ELSE 'expenses' END what, SUM(e.amount) s
                           FROM entries e JOIN vouchers v ON v.id=e.voucher_id WHERE v.date BETWEEN ? AND ?
                           AND (e.account IN ('Sales','Purchases') OR {pick}) GROUP BY 1, 2""", start, stop, *names):
            out.setdefault(r["month"], {"sales": 0, "purchases": 0, "expenses": 0})[r["what"]] = -r["s"] if r["what"] == "sales" else r["s"]
        return out
    empty = {"sales": 0, "purchases": 0, "expenses": 0}
    old = dt.date.fromisoformat(before(first))
    keys = [f"{n // 12}-{n % 12 + 1:02d}" for i in range(11, -1, -1) for n in [today.year * 12 + today.month - 1 - i]]
    months = three(keys[0] + "-01", end, "substr(v.date,1,7)")
    last = three(str(old.replace(day=1)), str(old.replace(day=min(today.day, old.day))))
    owed = {k: [(amount, _late(date, due, end)) for _, left, _ in open_items(b, k, end).values() for _, date, due, amount in left] for k in ("sale", "purchase")}
    dues = {k: {"total": sum(a for a, _ in rows), "over_30": sum(a for a, late in rows if late > 30)} for k, rows in owed.items()}
    out, inp = (sum(tax_of(tax_totals(b, t, first, end))[1:]) for t in (SALES, BUYS))
    best = b.all("""SELECT p.name, -SUM(e.amount) sales FROM entries e JOIN vouchers v ON v.id=e.voucher_id JOIN parties p ON p.id=v.party_id
                    WHERE e.account='Sales' AND v.date BETWEEN ? AND ? GROUP BY p.id HAVING sales>0 ORDER BY sales DESC LIMIT 5""", year, end)
    low = b.all("""SELECT i.name, i.unit, SUM(l.moved) moved FROM lines l JOIN items i ON i.id=l.item_id WHERE l.hsn NOT LIKE '99%'
                   GROUP BY i.id HAVING SUM(l.moved)<=0 ORDER BY SUM(l.moved), i.name""")
    latest = {r["item_id"]: r["ca_note"] for r in b.all("SELECT item_id, ca_note FROM item_tax ORDER BY from_date, id")}
    return {"month": months.get(end[:7], empty), "last_month": last.get("", empty), "months": [{"month": k, **months.get(k, empty)} for k in keys],
            "money": [{"account": a, "balance": b.balance(a)} for a in b.money_accounts()], "receivables": dues["sale"], "payables": dues["purchase"],
            "gst": {"output": out, "input": inp, "net": out - inp}, "fy": "20" + gst.fy(today), "turnover": b.turnover(gst.fy(today)), "top_customers": [dict(r) for r in best],
            "low_stock": [{"name": r["name"], "unit": r["unit"], "stock": f"{quantity(r['moved']):f}"} for r in low],
            "due_dates": [{"name": n, "date": str(d), "covers": m} for n, d, m in gst.due_dates(today, b.rules["gstr1_due_day"], b.rules["gstr3b_due_day"])],
            "ca_to_confirm": sum(not note for note in latest.values())}
