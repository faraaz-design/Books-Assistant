"""Printable pages: tax invoice, bill of supply, credit note, customer statement and wage slip. Everything on an invoice comes from the copy saved with it."""
import datetime as dt
import json
from decimal import Decimal
from html import escape as e

import gst

CSS = """@page{size:A4;margin:14mm}*{box-sizing:border-box}body{font:13px/1.5 -apple-system,"Segoe UI",Inter,"Noto Sans",sans-serif;color:#1d1d1f;max-width:820px;margin:32px auto;padding:0 24px}
h1{font-size:26px;font-weight:500;letter-spacing:-.01em;margin:0}h2{font-size:12px;font-weight:500;color:#6e6e73;margin:0 0 4px}p{margin:0}
.top,.two{display:flex;justify-content:space-between;gap:32px}.two>div{flex:1}.two{margin:24px 0;padding:16px 0;border:solid #d2d2d7;border-width:1px 0}
.co{font-size:16px;font-weight:500}.meta td{padding:0 0 2px 16px;border:0}.meta td:first-child{color:#6e6e73;padding-left:0}
table{border-collapse:collapse;width:100%}th{font-weight:500;color:#6e6e73;font-size:12px}th,td{padding:8px 10px;text-align:left;vertical-align:top;border-bottom:1px solid #e8e8ed}th:first-child,td:first-child{padding-left:0}th:last-child,td:last-child{padding-right:0}
.n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}small{color:#6e6e73}.end{display:flex;justify-content:space-between;gap:40px;margin-top:16px;break-inside:avoid}.end>div:first-child{flex:1}
.sum{width:290px}.sum td{border:0;padding:3px 0}.sum tr:last-child td{border-top:1px solid #1d1d1f;padding-top:8px;font-size:16px;font-weight:500}
.sign{margin-top:64px;text-align:right;break-inside:avoid}.note{margin-top:20px;color:#6e6e73;white-space:pre-line}button{font:inherit;padding:8px 16px;border:0;border-radius:8px;background:#0071e3;color:#fff;cursor:pointer}
.bar{display:flex;gap:12px;align-items:center;margin-bottom:24px}.bar select{font:inherit;padding:7px 10px;border:1px solid #d2d2d7;border-radius:8px;background:#fff}.copy{color:#6e6e73;text-align:right;font-size:12px;margin-bottom:8px}main+main{break-before:page;margin-top:64px}
@media print{.bar{display:none}main+main{margin-top:0}body{margin:0;padding:0;max-width:none}thead{display:table-header-group}tr{break-inside:avoid}}"""


def page(title, body, copies=()):
    pick = f"<label>Copy <select id=copy>{''.join(f'<option>{c}</option>' for c in copies)}<option value=''>All {len(copies)} copies</option></select></label>" if copies else ""
    mark = f"<p class=copy>{copies[0]}</p>" if copies else ""
    return f"<!doctype html><html lang=en><meta charset=utf-8><title>{e(title)}</title><style>{CSS}</style><div class=bar><button id=print>Print or save as PDF</button>{pick}</div><main>{mark}{body}</main><script src=/print.js></script></html>"


def day(s):
    return dt.date.fromisoformat(s).strftime("%d-%m-%Y")


def plain(d):
    return format(Decimal(d).normalize(), "f")


def invoice(v, lines):
    d = json.loads(v["details"])
    co, p, pos = d["company"], d["party"], d["place_of_supply"]
    credit, exempt = v["type"] == "credit_note", d.get("exempt")
    heads = [] if exempt else ["igst"] if pos != co["state_code"] else ["cgst", "sgst"]
    off = any(Decimal(ln["discount"]) for ln in lines)
    goods = any(not ln["hsn"].startswith("99") for ln in lines)
    copies = [] if credit or exempt else ["Original for recipient"] + (["Duplicate for transporter", "Triplicate for supplier"] if goods else ["Duplicate for supplier"])  # CGST Rule 48
    title = "Credit note" if credit else "Bill of supply" if exempt else "Tax invoice"
    cols = ["Description", "HSN", "Quantity", "Price" + (", GST included" if d["gst_mode"] == "included" and not exempt else "")] + (["Discount"] if off else []) + (["Value"] if exempt else ["Taxable value"]) + [h.upper() for h in heads]
    left = {0, 1}

    def row(ln):
        cells = [e(ln["name"]), e(ln["hsn"]), f"{plain(abs(Decimal(ln['moved'])) / 1000)} {e(ln['unit'])}", gst.price(ln["price"])] + ([plain(ln["discount"]) + "%"] if off else []) + [gst.show(abs(ln["taxable"]))]
        cells += [f"{gst.show(abs(ln[h]))}<br><small>{plain(Decimal(ln['rate']) / len(heads))}%</small>" for h in heads]
        return "<tr>" + "".join(f"<td{'' if i in left else ' class=n'}>{c}</td>" for i, c in enumerate(cells)) + "</tr>"
    sums = {k: abs(sum(ln[k] for ln in lines)) for k in ("taxable", "cgst", "sgst", "igst")}
    totals = [("Value" if exempt else "Taxable value", sums["taxable"])] + [(h.upper(), sums[h]) for h in heads] + ([("Round off", d["round_off"])] if d["round_off"] else []) + [("Total", v["total"])]
    meta = [("Number", e(v["number"])), ("Date", day(v["date"])), ("Place of supply", f"{pos} {e(gst.STATES[pos])}"), ("Reverse charge", "No")] + ([("Due by", day(d["due"]))] if d.get("due") and not credit else [])
    contact = " · ".join(e(co[k]) for k in ("phone", "email") if co.get(k))
    ship = f"<div><h2>Deliver to</h2>{e(d['ship_to'])}</div>" if d.get("ship_to") else ""
    against = f"<p>Against {e(d['against']['number'])} dated {day(d['against']['date'])}. Reason: {e(d['reason'])}</p>" if "against" in d else ""
    return page(v["number"], f"""
<div class=top><div><div class=co>{e(co['name'])}</div>{e(co['address'])}<br>GSTIN {e(co['gstin'])}{'<br>' + contact if contact else ''}</div>
<div><h1>{title}</h1><table class=meta>{''.join(f'<tr><td>{k}<td>{x}</tr>' for k, x in meta)}</table></div></div>
<div class=two><div><h2>Bill to</h2><b style="font-weight:500">{e(p['name'])}</b><br>{e(p['address'])}<br>{p['state_code']} {e(gst.STATES[p['state_code']])}<br>{'GSTIN ' + e(p['gstin']) if p['gstin'] else 'Not registered under GST'}</div>{ship}</div>{against}
<table><thead><tr>{''.join(f'<th{"" if i in left else " class=n"}>{c}</th>' for i, c in enumerate(cols))}</tr></thead>{''.join(map(row, lines))}</table>
<div class=end><div><h2>Amount in words</h2>{gst.words(v['total'])}{'<div class=note><h2>Bank details</h2>' + e(co['bank']) + '</div>' if co.get('bank') and not credit else ''}</div>
<table class=sum>{''.join(f'<tr><td>{k}<td class=n>{"₹ " if k == "Total" else ""}{gst.show(n)}</tr>' for k, n in totals)}</table></div>
<p class=sign>For {e(co['name'])}<br><br><br>Authorised signature</p>{'<p class=note>' + e(co['footer']) + '</p>' if co.get('footer') else ''}""", copies)


def statement(co, party, start, end, opening, rows):
    """rows: Books.ledger rows inside the period."""
    total, body = opening, f"<tr><td>{day(start)}<td>Opening balance<td><td class=n><td class=n><td class=n>{owed(opening)}</tr>"
    for r in rows:
        total += r["amount"]
        up, down = (gst.show(r["amount"]), "") if r["amount"] > 0 else ("", gst.show(-r["amount"]))
        body += f"<tr><td>{day(r['date'])}<td>{e(r['title'])}<td>{e(r['bill_no'] or r['number'])}<td class=n>{up}<td class=n>{down}<td class=n>{owed(total)}</tr>"
    who = "to us" if total > 0 else "to you"
    return page(f"Statement {party['name']}", f"""<div class=top><div><div class=co>{e(co['name'])}</div>{e(co['address'])}<br>GSTIN {e(co['gstin'])}</div><div><h1>Statement</h1>{day(start)} to {day(end)}</div></div>
<div class=two><div><h2>For</h2>{e(party['name'])}<br>{e(party['address'])}{'<br>GSTIN ' + e(party['gstin']) if party['gstin'] else ''}</div><div><h2>Balance on {day(end)}</h2><span class=co>₹ {gst.show(abs(total))}</span><br>{'Payable ' + who if total else 'Nothing due'}</div></div>
<table><thead><tr><th>Date<th>Entry<th>Number<th class=n>Billed<th class=n>Paid or returned<th class=n>Balance</tr></thead>{body}</table>""")


def slips(v, people):
    """A wage slip for each worker, with what Form V under the Code on Wages asks for. Everything comes from the copy saved with the entry."""
    d = json.loads(v["details"])
    co = d["company"]

    def slip(p):
        per, days = ("day", f"{plain(p['days'])} days") if p["per"] == "day" else ("month", f"{plain(p['days'])} of {d['full_days']} days")
        who = [("Name", p["name"]), ("Father, mother or spouse", p["relative"]), ("Work", p["job"]), ("UAN", p["uan"]), ("ESI number", p["esi_no"]), ("Bank account", p["bank"])]
        more = [("Rate of pay", f"₹ {gst.show(p['rate'])} a {per}"), ("Days paid", days), ("Slip made on", day(v["created_at"][:10])), ("Entry", v["number"])]
        came, kept = [("Pay", p["earned"]), ("Overtime or other extra pay", p["extra"])], [("PF", p["pf"]), ("ESI", p["esi"]), ("Income tax (TDS)", p["tds"])]

        def rows(xs): return "".join(f"<tr><td>{k}<td class=n>{gst.show(n)}</tr>" for k, n in xs if n)
        def pairs(xs): return "".join(f"<tr><td>{k}<td>{e(str(x))}</tr>" for k, x in xs if x)
        return f"""<div class=top><div><div class=co>{e(co['name'])}</div>{e(co['address'])}</div><div><h1>Wage slip</h1>{gst.month(d['month'])}</div></div>
<div class=two><div><table class=meta>{pairs(who)}</table></div><div><table class=meta>{pairs(more)}</table></div></div>
<table><thead><tr><th>Earned<th class=n>Amount</tr></thead>{rows(came)}<tr><td>Total earned<td class=n>{gst.show(p['gross'])}</tr></table>
{f'<table style="margin-top:16px"><thead><tr><th>Kept back<th class=n>Amount</tr></thead>{rows(kept)}<tr><td>Total kept back<td class=n>{gst.show(p["gross"] - p["net"])}</tr></table>' if p["gross"] != p["net"] else ""}
<div class=end><div><h2>Amount in words</h2>{gst.words(p['net'])}</div><table class=sum><tr><td>Net pay<td class=n>₹ {gst.show(p['net'])}</tr></table></div>
<div class=two style="border:0;margin-top:48px"><div>Worker's signature</div><div class=n>For {e(co['name'])}</div></div><p class=note>Advances already taken are set off in the worker's account.</p>"""
    return page(f"Wage slips {gst.month(d['month'])}", "</main><main>".join(slip(p) for p in people))


def owed(n):
    return gst.show(abs(n)) + (" Dr" if n > 0 else " Cr" if n < 0 else "")
