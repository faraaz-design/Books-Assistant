"""The monthly pack for the CA: one Excel file made only from the books. It is a draft to check, never a return."""
import calendar
import datetime as dt
import json
import re
from decimal import Decimal

import gst
import reports
import xlsx
from flow import TITLES, title
from reports import HEADS, day, section

BANNER = "Draft for CA review"
# key, name, and whether it is a core sheet that is always included
SHEETS = [("summary", "Summary", True), ("sales_register", "Sales register", True), ("purchase_register", "Purchase register", True),
          ("credit_debit_notes", "Credit and debit notes", True), ("gst", "GST", True), ("gstr1", "GSTR-1 working", False), ("gstr3b", "GSTR-3B working", False),
          ("hsn_summary", "HSN summary", True), ("expenses", "Expenses", False), ("salaries", "Salaries", False), ("bank_match", "Bank reconciliation", False),
          ("stock", "Stock", False), ("party_ledgers", "Party ledgers", False), ("cash_bank", "Cash and bank", False), ("trial_balance", "Trial balance", True),
          ("profit_loss", "Profit and loss", False), ("transfers", "Transfers", False), ("exceptions", "Exceptions", True)]
REPORT = {"gst": "gst_summary", "stock": "stock_summary", "cash_bank": "cash_book", "salaries": "salary_register", "bank_match": "bank_reconciliation"}


def arrange(layout):
    """The user's order and names. Core sheets are always there and always on; sheets the layout does not know come last, switched off."""
    known, out = {k: (name, core) for k, name, core in SHEETS}, {}
    for x in (layout or [{"key": k, "on": True} for k in known]):
        k = x.get("key")
        if k in known and k not in out:
            out[k] = {"key": k, "name": str(x.get("name") or "").strip() or known[k][0], "core": known[k][1], "on": known[k][1] or bool(x.get("on", True))}
    return list(out.values()) + [{"key": k, "name": name, "core": core, "on": core} for k, (name, core) in known.items() if k not in out]


def month_days(month):
    if not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", str(month)):
        raise ValueError("Please choose a month")
    return month + "-01", f"{month}-{calendar.monthrange(int(month[:4]), int(month[5:]))[1]}"


# ---- the sheets that are not plain reports
def _figures(b, start, end):
    p, out, inp = reports.trading(b, start, end), reports.tax_totals(b, reports.SALES, start, end), reports.tax_totals(b, reports.BUYS, start, end)
    did = {r["type"]: r["n"] for r in b.all("SELECT type, COUNT(*) n FROM vouchers WHERE date BETWEEN ? AND ? GROUP BY type", start, end)}
    at_end = reports.balances(b, "", end)
    money = [("Sales before GST, less returns", p["sales"] + p["sales back"]), ("Purchases before GST, less returns", -p["purchases"] - p["purchases back"]),
             ("Gross profit", p["gross"]), ("Expenses", sum(p["expenses"].values())), ("Net profit before year-end adjustments", p["net"])]
    tax = [(f"Output {k.upper()}", out[k]) for k in HEADS] + [(f"Input {k.upper()} (subject to GSTR-2B check by CA)", inp[k]) for k in HEADS]
    left = [(f"{a} balance", at_end.get(a, 0)) for a in b.money_accounts()] + [
        ("Customers owe, less advances", at_end.get("Debtors", 0)), ("Owed to vendors, less advances", -at_end.get("Creditors", 0)), ("Pay owed to staff, less advances", -at_end.get("Staff", 0)), ("Stock at average cost", p["closing"])]
    return money, tax, left, [(name, did.get(t, 0)) for t, name in TITLES.items()]


def _summary(b, start, end):
    last = reports.before(start)
    out = []
    for heading, now, then in zip(("The month", "GST", "At the end of the month", "Number of entries"), _figures(b, start, end), _figures(b, last[:8] + "01", last)):
        count = heading == "Number of entries"
        kind = "qty" if count else "money"
        rows = [[k, *(map(Decimal, (x, y, x - y)) if count else (x, y, x - y)), reports.percent(x - y, abs(y))] for (k, x), (_, y) in zip(now, then) if x or y or not count]
        out.append(section(heading, f"Particulars, This month:{kind}, Last month:{kind}, Change:{kind}, Change %:pct", rows, None))
    return out, [f"Last month is {day(last[:8] + '01')} to {day(last)}.", reports.AVERAGE]


def _notes(b, start, end):
    out = []
    for heading, types, who in (("Credit notes given to customers", reports.SALES, "Customer"), ("Debit notes sent to vendors", reports.BUYS, "Vendor")):
        rows = []
        for r in reports.docs(b, (types[1], types[1]), start, end):
            d, tax = r["d"], [-x for x in reports.tax_of(r)]
            rows.append([r["date"], r["number"], d["party"]["name"], d["party"]["gstin"], d["against"]["number"], d["against"]["date"], d["reason"],
                         *tax, r["total"] - sum(tax), r["total"]])
        out.append(section(heading, f"Date:date, Number, {who}, GSTIN, Against, Dated:date, Reason, {reports.TAX}, Round off:money, Total:money", rows))
    return out, []


def _party_ledgers(b, start, end):
    rows = []
    for name, opening, moves, _ in reports.ledgers(b, start, end):
        rows += [[name, None, "", "Opening balance", "", None, None, opening]] + [[name, *r] for r in moves]
    return [section("", "Name, Date:date, Number, Type, Details, Debit:money, Credit:money, Balance:money", rows, None)], [
        "A plus balance means they owe the business. A minus balance means the business owes them."]


def _transfers(b, start, end, transfers):
    books = {r["id"]: r for r in b.all("SELECT * FROM vouchers WHERE date BETWEEN ? AND ? ORDER BY date, id", start, end)}
    by, counts, problems = {}, [], []
    for t in transfers or []:
        if t["voucher_id"] in books:
            by.setdefault(t["target"], {})[t["voucher_id"]] = t
    for target, there in by.items():
        sent = [i for i, t in there.items() if t["status"] in ("sent", "file")]
        counts.append([target, Decimal(len(books)), sum(r["total"] for r in books.values()), Decimal(len(sent)), sum(books[i]["total"] for i in sent),
                       Decimal(len(books) - len(sent))])
        for i, r in books.items():
            t = there.get(i, {})
            status, other = t.get("status"), t.get("remote_total")
            if status in ("sent", "file"):
                why = "" if other in (None, r["total"]) else "Different amount"
            else:
                why = {"refused": "Refused", "unsure": "Not sure if it arrived", "sending": "Not sure if it arrived"}.get(status, "Not sent")
            if why:
                d = json.loads(r["details"])
                problems.append([target, r["date"], r["number"], title(r, d), (d.get("party") or {}).get("name", ""), r["total"], other, why])
    return [section("Sent to other programs", "Program, Entries in the books:qty, Their total:money, Sent:qty, Total sent:money, Not sent:qty", counts, None),
            section("Not sent, or a different amount there", "Program, Date:date, Number, Type, Name, Amount in the books:money, Amount there:money, Problem", problems, None)], [
        "“Sent” includes entries exported as a file and marked as imported.", "Amount there is empty when the other program did not give a total to compare."]


# ---- things to check
def _loose(bill_no):
    return re.sub(r"[^A-Z0-9]", "", bill_no.upper()).lstrip("0")


def exceptions(b, start, end):
    """[what to check, date, number, name, details] for everything that needs a second look, most serious first."""
    out, unusual, unconfirmed, goods, exempt = [], [], {}, set(), {}
    live = "v.reverses IS NULL AND NOT EXISTS(SELECT 1 FROM vouchers r WHERE r.reverses=v.id AND r.date<=?)"
    usual = [Decimal(x) for x in b.rules["usual_gst_rates"]]
    rows = [(r, json.loads(r["details"])) for r in b.all(f"""SELECT * FROM vouchers v WHERE v.type IN ('sale','purchase') AND v.date BETWEEN ? AND ? AND {live}
                                                             ORDER BY v.date, v.id""", start, end, end)]

    def add(what, r, name, text): out.append([what, r["date"], r["number"], name, text])
    for r, d in rows:
        if r["type"] == "purchase" and not d["party"]["gstin"] and any(d["sums"][k] for k in HEADS):
            add("Vendor charged GST but has no GSTIN", r, d["party"]["name"], f"Input tax of Rs {gst.show(sum(d['sums'][k] for k in HEADS))} needs the vendor's GSTIN")
    for r, d in rows:
        if r["type"] == "sale" and not d["party"]["address"]:
            add("Invoice without the buyer's address", r, d["party"]["name"], f"Total Rs {gst.show(r['total'])}")

    # Balances at the end of each day, so the order of entries within a day does not matter.
    stock = b.all("""SELECT i.name AS what, i.unit, v.date, v.number, SUM(l.moved) OVER (PARTITION BY l.item_id ORDER BY v.date) left_
                     FROM lines l JOIN vouchers v ON v.id=l.voucher_id JOIN items i ON i.id=l.item_id WHERE v.date<=? AND l.hsn NOT LIKE '99%' ORDER BY v.date, l.moved""", end)
    cash = b.all(f"""SELECT e.account AS what, v.date, v.number, SUM(e.amount) OVER (PARTITION BY e.account ORDER BY v.date) left_
                     FROM entries e JOIN vouchers v ON v.id=e.voucher_id WHERE v.date<=? AND e.account IN ({','.join('?' * len(b.cfg['cash_accounts']))})
                     ORDER BY v.date, e.amount""", end, *b.cfg["cash_accounts"])
    for heading, moves in (("Stock below zero", stock), ("Cash below zero", cash)):
        low = {}
        for r in moves:  # the lowest point in the month, starting from what the month began with
            if r["date"] < start and r["left_"] >= 0:
                low.pop(r["what"], None)
            elif r["left_"] < 0 and (r["date"] < start or r["what"] not in low or r["left_"] < low[r["what"]]["left_"]):
                low[r["what"]] = r
        for r in low.values():
            add(heading, r, r["what"], f"Fell to {reports.quantity(r['left_']):f} {r['unit']}" if moves is stock else f"Fell to Rs {gst.show(r['left_'])}")

    for r in b.all("""SELECT * FROM (SELECT v.*, LAG(seq) OVER (PARTITION BY type, fy ORDER BY seq) last FROM vouchers v WHERE type IN ('sale','credit_note'))
                      WHERE date BETWEEN ? AND ? AND seq>last+1 ORDER BY type DESC, seq""", start, end):
        add("Gap in the numbers", r, "", f"Numbers missing just before this one: {r['seq'] - r['last'] - 1}")

    seen = {}
    year = gst.fy(dt.date.fromisoformat(end))
    for r in b.all(f"""SELECT v.*, p.name FROM vouchers v JOIN parties p ON p.id=v.party_id WHERE v.type='purchase' AND v.fy=? AND v.date<=? AND {live}
                       ORDER BY v.id""", year, end, end):
        for key, why in ((("bill", r["party_id"], _loose(r["bill_no"])), "almost the same bill number"),
                         (("same", r["party_id"], r["date"], r["total"]), "the same vendor, date and total")):
            old = seen.setdefault(key, r)
            if old is not r and max(old["date"], r["date"]) >= start:
                add("Bill looks repeated", r, r["name"], f"Bill {r['bill_no']} has {why} as bill {old['bill_no']}, entry {old['number']}")
                break

    for r in b.all(f"""SELECT v.id, v.date, v.number, v.type, json_extract(v.details,'$.party.name') party, i.name, l.item_id, l.hsn, l.rate, l.taxable,
                              EXISTS(SELECT 1 FROM item_tax t WHERE t.item_id=l.item_id AND t.hsn=l.hsn AND t.rate=l.rate AND t.ca_note<>'') ok,
                              json_extract(v.details,'$.gst_mode') mode
                       FROM lines l JOIN vouchers v ON v.id=l.voucher_id JOIN items i ON i.id=l.item_id
                       WHERE v.type IN ('sale','purchase') AND v.date BETWEEN ? AND ? AND {live} ORDER BY v.date, v.id""", start, end, end):
        if not r["hsn"].startswith("99"):
            goods.add(r["id"])
        if not Decimal(r["rate"]):
            exempt[r["id"]] = exempt.get(r["id"], 0) + r["taxable"]
        if Decimal(r["rate"]) not in usual:
            unusual.append(["Unusual GST rate", r["date"], r["number"], r["party"], f"{r['name']} at {r['rate']}%"])
        if not r["ok"] and r["mode"] != "none":
            unconfirmed.setdefault((r["item_id"], r["hsn"], r["rate"]), []).append(r)
    out += unusual
    for used in unconfirmed.values():
        r, count = used[0], len({x["id"] for x in used})
        add("HSN and GST rate: CA to confirm", r, r["name"], f"HSN {r['hsn'] or 'missing'} at {r['rate']}%, used in {count} entr{'ies' if count > 1 else 'y'} this month")

    own = b.cfg["company"]["state_code"]
    for r, d in rows:
        away = (d["place_of_supply"] if r["type"] == "sale" else d["party"]["state_code"]) != own
        # Rule 138 leaves exempt goods out of the value, as the preview does
        if r["total"] - exempt.get(r["id"], 0) > b.rules["eway_bill_between_states_above" if away else "eway_bill_within_state_above"] * 100 and r["id"] in goods:
            add("E-way bill size", r, d["party"]["name"], f"Rs {gst.show(r['total'])}, {'between states' if away else 'within the state'}")
    for r in b.all("SELECT * FROM vouchers WHERE date BETWEEN ? AND ? AND substr(created_at,1,10)>? ORDER BY date, id", start, end, end):
        add("Entered after the month ended", r, (json.loads(r["details"]).get("party") or {}).get("name", ""), f"Entered on {day(r['created_at'][:10])}")
    for r, d in rows:
        if r["type"] == "purchase" and d["round_off"]:
            add("Bill total was rounded", r, d["party"]["name"], f"Round off of Rs {gst.show(d['round_off'])}")
    return out


# ---- the file
def _collect(b, month, layout, transfers):
    """(every sheet in the user's order with its contents, the exceptions)"""
    start, end = month_days(month)
    odd, co, out = exceptions(b, start, end), b.cfg["company"], []
    reminders = [section("", "What to check, Date:date, Number, Name, Details", odd, None)], ["These are reminders found by simple rules. They may have missed something."]
    own = {"summary": lambda: _summary(b, start, end), "credit_debit_notes": lambda: _notes(b, start, end), "party_ledgers": lambda: _party_ledgers(b, start, end),
           "transfers": lambda: _transfers(b, start, end, transfers), "exceptions": lambda: reminders}
    for s in arrange(layout):
        if s["key"] in own:
            sections, notes = own[s["key"]]()
        else:
            r = reports.run(b, REPORT.get(s["key"], s["key"]), start, end)
            sections, notes = r["sections"], r["notes"]
        when = f"As at {day(end)}" if s["key"] in ("trial_balance", "bank_match") else f"{day(start)} to {day(end)}"
        out.append({**s, "title": s["name"], "subtitle": f"{co['name']} · GSTIN {co['gstin']} · {when}", "banner": BANNER, "sections": sections, "notes": notes,
                    "rows": sum(len(x["rows"]) for x in sections)})
    return out, odd


def preview(b, month, layout=None, transfers=None):
    """What the pack would hold, without writing a file."""
    sheets, odd = _collect(b, month, layout, transfers)
    return {"month": month, "sheets": [{k: s[k] for k in ("key", "name", "core", "on", "rows")} for s in sheets],
            "exceptions": [dict(zip(("check", "date", "number", "name", "text"), r)) for r in odd]}


def build(b, month, path, layout=None, transfers=None):
    """Writes the Excel file and returns its path."""
    xlsx.write(path, [s for s in _collect(b, month, layout, transfers)[0] if s["on"]])
    return path
