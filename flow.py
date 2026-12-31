"""One entry from message to books: ask for what is missing, show a preview, post only what was confirmed."""
import datetime as dt
import hashlib
import json
import re
from decimal import ROUND_HALF_UP, Decimal

import bank
import gst
import pay
import statement
from books import NOT_REVERSED, PAYROLL, norm, now

TITLES = {"sale": "Tax invoice", "purchase": "Purchase bill", "receipt": "Money received", "payment": "Money paid", "expense": "Expense",
          "credit_note": "Credit note", "debit_note": "Debit note", "reversal": "Reversal", "journal": "Transfer", "opening": "Opening balances", "salary": "Salaries"}
PURPOSES = [["pay", "Pay, or an advance on pay"], ["trade", "Goods, or their account as a customer or vendor"]]
GST_MODES = {"extra": "GST is extra, added on top", "included": "GST is already in the price", "none": "No GST on this bill"}
ENTRIES = ("sale", "purchase", "receipt", "payment", "expense", "journal")
LATER = "Saved for later entries too"
MOST = 10 ** 15  # paise. A total above this is a typing mistake, and SQLite can't hold much more.


class Refused(ValueError):
    """The answer cannot be used. The text is shown to the user."""


def question(key, text, choices=None, fields=None):
    return {"ask": key, "text": text, "choices": choices or [], "fields": fields or []}


def field(name, label, value="", required=True, options=None, group="", suggest=""):
    return {"name": name, "label": label, "value": value, "required": required, "options": options, "group": group, "suggest": suggest}


def gst_modes(kind):
    return [[k, t] for k, t in GST_MODES.items() if k != "none" or kind == "purchase"]


def state_options():
    return [[c, f"{c} {n}"] for c, n in gst.STATES.items()]


def unit_options(now_=""):
    return ([] if now_ in gst.UNITS else [[now_, now_ or "Choose"]]) + [[u, u] for u in gst.UNITS]


def names(accounts):
    return [[a, a] for a in accounts]


def pay_line(p):
    """One worker's pay in a few words."""
    days, kept = f"{Decimal(p['days']).normalize():f}", [("extra", p["extra"]), ("PF", -p["pf"]), ("ESI", -p["esi"]), ("TDS", -p["tds"])]
    return ", ".join([f"{days} day{'s' * (days != '1')}", *(f"{k} {'+' if n > 0 else '−'}{gst.show(abs(n))}" for k, n in kept if n)])


def title(v, details):
    return "Bill of supply" if v["type"] == "sale" and details.get("exempt") else TITLES[v["type"]]


class Flow:
    def __init__(self, books):
        self.b = books

    # ---- starting
    def start(self, message, f, today, typed=False, more=None):
        """f is what nlu.check returned, or the same fields typed into the form. Returns the draft id."""
        if f["intent"] not in ENTRIES:
            raise Refused("Unknown kind of entry")

        def said(k): return str(f.get(k) or "").strip()
        d = {"kind": f["intent"], "party_text": said("party"), "party_id": None, "date": said("date") or str(today), "bill_no": said("bill_no"), "bill_total": said("bill_total"), "picture": said("picture"), "supply_state": "",
             "gst_mode": said("gst_mode"), "typed_rate": said("gst_rate"), "discount": said("discount"), "amount": said("amount"), "account": said("account"), "category": "", "note": said("category") or said("note"),
             "address": said("address"), "ship_to": said("ship_to"), "gstin": said("gstin"), "debit": said("debit"), "credit": said("credit"),
             "items": [dict(text=str(i.get("name") or "").strip(), item_id=None, unit=gst.unit(str(i.get("unit") or "")), price_unit=gst.unit(str(i.get("price_unit") or "")),
                            qty=str(i.get("qty") or "").strip(), price=str(i.get("price") or "").strip(), total=str(i.get("total") or ""), hsn=str(i.get("hsn") or "").strip(), rate=str(i.get("rate") or "").strip(" %")) for i in f.get("items") or []],
             "notes": list(f.get("notes") or []), "bank_row": int(f.get("bank_row") or 0), "purpose": "pay" if f.get("purpose") == "pay" else "", "offers": [], "accepted": [], "today": str(today), **(more or {})}
        if typed:  # the form, not the model: the same checks as in the preview's boxes
            for it in d["items"]:
                it["qty"], it["price"] = (it[k] and self._positive(it[k], n) for k, n in (("qty", 3), ("price", 6)))
            d["bill_total"] = d["bill_total"] and self._positive(d["bill_total"], 2)
            d["amount"] = d["amount"] and self._positive(d["amount"], 2)
            d["discount"] = d["discount"] and self._discount(d["discount"])
            dt.date.fromisoformat(d["date"])
            if d["gst_mode"] and d["gst_mode"] not in GST_MODES or d["category"] and d["category"] not in self.b.cfg["expense_categories"]:
                raise Refused("Please pick one of the choices")
            d["category"] = said("category") if said("category") in self.b.cfg["expense_categories"] else ""
            d["note"] = said("note")
            d["accepted"] += ["account"] if d["account"] in self.b.money_accounts() else []
        else:
            d["read"] = {k: f.get(k) for k in ("intent", "party", "amount", "gst_rate", "gst_mode", "bill_no")} | {"items": [{k: i[k] for k in ("name", "qty", "price")} for i in f.get("items") or []]}
        if d["kind"] in ("sale", "purchase") and not d["items"]:
            d["items"] = [dict(text="", item_id=None, unit="", price_unit="", qty="", price="")]
        return self._new(message, d)

    def start_bill(self, f, name, today):
        """A vendor's bill read from a picture, after the user checked it on the page. Prices are worked out from the line amounts, so discounts are already in them."""
        if not str(f.get("date") or "").strip():
            raise Refused("Please fill in the bill date")
        items, off = [], gst.dec(f.get("discount") or "0", 2)
        for n, i in enumerate(f["items"], 1):
            try:
                if not i.get("amount") and not i.get("price"):
                    raise Refused("fill in the amount")
                qty, amount = Decimal(self._positive(i["qty"], 3)), i.get("amount") and Decimal(self._positive(i["amount"], 2))
                items.append({**i, "qty": format(qty, "f"), "amount": amount or (qty * Decimal(self._positive(i["price"], 6))).quantize(Decimal("0.01"), ROUND_HALF_UP), "rate": self._rate(i["rate"]) if i.get("rate") else ""})
            except ValueError as e:
                raise Refused(f"{i.get('name') or f'Item {n}'}: {e}")
        whole = sum(i["amount"] for i in items)
        if not 0 <= off < (whole or 1):
            raise Refused("The discount is more than the goods")
        spread = Decimal(0)
        for n, i in enumerate(items):  # the last line takes the odd paise
            part = off - spread if n == len(items) - 1 else (off * i["amount"] / whole).quantize(Decimal("0.01"), ROUND_HALF_UP)
            spread += part
            i["price"] = format(((i.pop("amount") - part) / Decimal(i["qty"])).quantize(Decimal("0.000001"), ROUND_HALF_UP).normalize(), "f")
            i["price_unit"] = i.get("unit")
        tax = {k: (f.get("tax") or {}).get(k) and self._positive(f["tax"][k], 2) for k in ("cgst", "sgst", "igst")}
        return self.start(f"Bill read from {name}", {**f, "intent": "purchase", "discount": "", "items": items}, today, typed=True, more={"bill_tax": tax, "checked": True})

    def start_reversal(self, voucher_id, reason, today):
        v = self.b.one("SELECT * FROM vouchers WHERE id=?", voucher_id)
        if not v:
            raise Refused("No such entry")
        if not reason.strip():
            raise Refused("Please give a reason")
        d = {"kind": "reverse", "voucher_id": voucher_id, "reason": reason.strip(), "date": str(today), "today": str(today), "accepted": [], "offers": [], "qty": {}}
        if v["type"] in ("sale", "purchase"):
            d["qty"] = {str(k): format(q.normalize(), "f") for k, (_, q) in self._can_return(v).items()}
        return self._new(f"Reverse {v['number']}", d)

    def start_opening(self, rows, date, today):
        """rows: {'money': [...], 'parties': [...], 'items': [...]}, straight from the form. Blank rows are skipped."""
        b, out = self.b, {"money": [], "parties": [], "items": []}
        dt.date.fromisoformat(date)

        def amount(v, what):
            try:
                return format(gst.dec(v or "0", 2), "f")
            except ValueError as e:
                raise Refused(f"{what}: {e}")
        b.db.execute("BEGIN IMMEDIATE")
        try:
            for r in rows.get("money", []):
                typed = str(r.get("amount") or "").strip()
                minus = "-" if typed[:1] in ("-", "−") and r.get("account") in b.cfg["bank_accounts"] else ""  # an overdrawn bank account
                if Decimal(amount(typed[len(minus):], r.get("account", ""))):
                    self._account(r["account"])
                    out["money"].append({"account": r["account"], "amount": minus + amount(typed[len(minus):], r["account"])})
            for r in rows.get("parties", []):
                name = str(r.get("name") or "").strip()
                owes, owed = amount(r.get("owes_me"), name), amount(r.get("i_owe"), name)
                if not name and not Decimal(owes) + Decimal(owed):
                    continue
                if not name or not Decimal(owes) + Decimal(owed):
                    raise Refused(f"{name or 'A row'}: fill in both the name and an amount")
                known = b.find("parties", name)[0]
                if not known:
                    address, g = str(r.get("address") or "").strip(), str(r.get("gstin") or "").strip()
                    state = g[:2] if g else gst.place_state(address) or b.cfg["company"]["state_code"]
                    try:
                        g = self._gstin(g, state)
                    except Refused as e:
                        raise Refused(f"{name}: {e}")
                    known = {"id": b.add_party(name, state, address, g), "name": name}
                out["parties"].append({"party_id": known["id"], "name": known["name"], "owes_me": owes, "i_owe": owed})
            for r in rows.get("items", []):
                name = str(r.get("name") or "").strip()
                if not name and not str(r.get("qty") or "").strip():
                    continue
                try:
                    qty, cost, unit = self._positive(str(r.get("qty") or ""), 3), self._positive(str(r.get("cost") or ""), 4), gst.unit(str(r.get("unit") or ""))
                    if not name or not unit:
                        raise Refused("fill in the item name and unit")
                    known = b.find("items", name)[0]
                    if known and gst.unit(known["unit"]) != unit:
                        raise Refused(f"it is already kept in {known['unit']}, so enter the quantity in {known['unit']}")
                    item_id = known["id"] if known else b.add_item(name, unit)
                    hsn, rate = str(r.get("hsn") or "").strip(), str(r.get("rate") or "").strip()
                    saved = b.tax_of(item_id, date)
                    if (hsn or rate) and not saved:
                        self._set_tax(item_id, hsn, rate, min("2017-07-01", date))
                except ValueError as e:
                    raise Refused(f"{name or 'A row'}: {e}")
                out["items"].append({"item_id": item_id, "name": known["name"] if known else name, "unit": known["unit"] if known else unit, "qty": qty, "cost": cost,
                                     "unused": bool(saved and (hsn and hsn != saved["hsn"] or rate and gst.dec(rate.rstrip("% ")) != Decimal(saved["rate"])))})
            if not any(out.values()):
                raise Refused("Fill in at least one row")
            draft = self._new("Opening balances", {"kind": "opening", "rows": out, "date": date, "today": str(today), "accepted": [], "offers": []})
            b.db.execute("COMMIT")
            return draft
        except Exception as e:
            b.db.execute("ROLLBACK")
            raise Refused(str(e)) if isinstance(e, ValueError) else e

    def start_salary(self, month, rows, today):
        """rows: [{'id', 'days', 'extra', 'tds'}], one for each worker, straight from the form."""
        out, none, last = [], [], f"{month}-{pay.month_length(month):02d}"
        if month > str(today)[:7]:
            raise Refused("That month hasn't started yet")
        for r in rows:
            w = self.b.staff(int(r["id"]))
            if not w or not pay.here(w, month):
                raise Refused(f"{w['name'] if w else 'This worker'} wasn't with you in that month")
            row = {"id": w["party_id"], **{k: self._pay_box(w, month, k, r.get(k)) for k in ("days", "extra", "tds")}}
            if Decimal(row["days"]) or Decimal(row["extra"]):
                out.append(row)
            elif str(r.get("days") or "").strip():
                none.append(w["party_id"])  # typed as 0: away the whole month
        if not out:
            raise Refused("Fill in the days for at least one worker")
        return self._new(f"Salaries for {gst.month(month)}", {"kind": "salary", "month": month, "rows": out, "none": none, "date": min(last, str(today)), "today": str(today), "accepted": [], "offers": []})

    def _pay_box(self, w, month, k, v):
        """One checked box of the pay form."""
        most = pay.full_days(month, self.b.rules) if w["per"] == "month" else pay.month_length(month)
        try:
            n = gst.dec(str(v or "0"), 2)
        except ValueError as e:
            raise Refused(f"{w['name']}: {e}")
        if k == "days" and n > most:
            raise Refused(f"{w['name']}: {gst.month(month)} counts {most} days for pay. Put overtime under extra pay")
        return format(n, "f")

    def _new(self, message, d):
        return self.b.db.execute("INSERT INTO drafts(created_at,message,status,data) VALUES(?,?,'open',?)", (now(), message, json.dumps(d, ensure_ascii=False))).lastrowid

    def load(self, draft_id):
        r = self.b.one("SELECT * FROM drafts WHERE id=?", draft_id)
        if not r:
            raise Refused("This entry does not exist")
        return r, json.loads(r["data"])

    def save(self, draft_id, d):
        self.b.db.execute("UPDATE drafts SET data=? WHERE id=?", (json.dumps(d, ensure_ascii=False), draft_id))

    def card(self, draft_id):
        """The next question, or the preview."""
        r, d = self.load(draft_id)
        out = {"draft": draft_id, "message": r["message"], "status": r["status"], "kind": d["kind"]}
        if r["status"] == "posted":
            v = self.b.one("SELECT id,type,number,total,details FROM vouchers WHERE draft_id=?", draft_id)
            return {**out, "posted": {"id": v["id"], "number": v["number"], "title": title(v, json.loads(v["details"])), "total": gst.show(v["total"]), "is_invoice": v["type"] in ("sale", "credit_note")},
                    "offers": [[i, o["text"]] for i, o in enumerate(d["offers"]) if not o.get("done") and self.b.rule(o["kind"], o["key"]) != o["value"]]}
        if r["status"] == "cancelled":
            return out
        q = self.next_question(d)
        self.save(draft_id, d)
        return {**out, "question": q} if q else {**out, "preview": self.preview(d)}

    # ---- questions, in a fixed order
    def next_question(self, d):
        kind, goods = d["kind"], d["kind"] in ("sale", "purchase")
        if kind in ("reverse", "opening", "salary"):
            return None
        if kind == "journal":
            for key, text in (("debit", "Where did the money go to?"), ("credit", "Where did it come from?")):
                d[key] = self._only(d[key])
                if d[key] not in dict(names(self._accounts())):
                    return question(key, text, names({"Cash": self.b.cfg["cash_accounts"], "Bank": self.b.cfg["bank_accounts"]}.get(d[key]) or self._accounts()))
            if d["debit"] == d["credit"]:
                d["credit"] = ""
                return question("credit", f"The money can't go from {d['debit']} to itself. Where did it come from?", names(a for a in self._accounts() if a != d["debit"]))
            return None if d["amount"] else question("amount", "How much?", fields=[field("amount", "Amount in rupees")])
        if kind != "expense":
            q = self._ask_party(d) or self._ask_said(d)
            if q:
                return q
            if self._two_accounts(d) and not d.get("purpose"):
                return question("purpose", f"{self._party(d)['name']} is on your staff list and also has an account as a customer or vendor. What is this money for?", PURPOSES)
        for i, it in enumerate(d["items"] if goods else []):
            q = self._ask_item(d, i, it)
            if q:
                return q
        if goods:
            party = self._party(d)
            if kind == "purchase" and not party["gstin"] and d["gst_mode"] != "none":
                return question("vendor_gst", f"{party['name']} has no GSTIN saved. Only a GST-registered vendor can charge GST. What is right?",
                                [["none", "No GST on this bill"]], [field("gstin", "Or enter the vendor's GSTIN", d["gstin"])])
            if not d["gst_mode"]:
                d["gst_mode"] = self.b.rule("gst_mode", kind) or ""
            if not d["gst_mode"]:
                return question("gst_mode", "Is GST extra, or already in the price?", gst_modes(kind))
            if kind == "sale" and d["gst_mode"] == "none":
                return question("gst_mode", "You said no GST, but as a regular taxpayer your invoice charges the item's saved rate. Is the price before GST, or does it include GST?",
                                gst_modes(kind))
            for i, it in enumerate(d["items"]):
                q = self._ask_tax(d, i, it)
                if q:
                    return q
            if kind == "purchase" and not d["bill_no"]:
                return question("bill_no", "What is the vendor's bill number?", fields=[field("bill_no", "Bill number")])
            if kind == "sale":
                return self._ask_stock(d)
            return None
        if not d["amount"]:
            return question("amount", "How much?", fields=[field("amount", "Amount in rupees")])
        if kind == "expense" and not d["category"] and d["note"]:
            learned = self.b.rule("category", norm(d["note"]))
            d["category"] = learned if learned in self.b.cfg["expense_categories"] else ""
        if kind == "expense" and not d["category"]:
            about = f" for “{d['note']}”" if d["note"] else ""
            return question("category", f"Which expense category{about}?", names(self.b.cfg["expense_categories"]))
        d["account"] = self._only(d["account"])
        if d["account"] not in self.b.money_accounts() or len(self._same_kind(d["account"])) > 1 and "account" not in d["accepted"]:
            into = "Which account did it go into?" if kind == "receipt" else "Which account was it paid from?"
            return question("account", into, names(self._same_kind(d["account"]) or self.b.money_accounts()))
        return None

    def _two_accounts(self, d):
        """Whether money to or from this name could be for pay or for goods: a worker with something due as a customer or vendor."""
        return d["kind"] in ("receipt", "payment") and self.b.staff(d["party_id"]) and any(self.b.balance(a, d["party_id"]) for a in ("Debtors", "Creditors"))

    def _same_kind(self, said):
        """The accounts that 'Cash' or 'Bank' in a message could mean."""
        return {"Cash": self.b.cfg["cash_accounts"], "Bank": self.b.cfg["bank_accounts"]}.get(said, [])

    def _only(self, said):
        """'Bank' becomes the bank account's own name when there is just one."""
        options = self._same_kind(said)
        return options[0] if len(options) == 1 else said

    def _accounts(self):
        return self.b.money_accounts() + list(dict.fromkeys([*self.b.cfg["other_accounts"], *PAYROLL]))

    def _account(self, name):
        if name not in self._accounts() + ["Input CGST", "Input SGST", "Input IGST"]:
            raise Refused(f"There is no account called “{name}”")

    def _party(self, d):
        return self.b.one("SELECT * FROM parties WHERE id=?", d["party_id"])

    def _learned(self, table, text):
        """The saved name behind a shortcut the user taught, such as 'dar' for Dar Dry Fruits."""
        rule = self.b.rule("name", f"{table}:{norm(text)}")
        return self.b.one(f"SELECT * FROM {table} WHERE id=?", rule["id"]) if rule else None

    def _ask_party(self, d):
        if d["party_id"]:
            return None
        who = {"sale": "Who is this invoice for?", "purchase": "Which vendor is this from?", "receipt": "Who did you receive this from?", "payment": "Who did you pay?"}[d["kind"]]
        if not d["party_text"]:
            return question("party", who, fields=[field("name", "Name", suggest="parties")])
        exact, near = self.b.find("parties", d["party_text"])
        exact = exact or self._learned("parties", d["party_text"])
        if not exact and d["address"]:  # saved as "Nadeem Hardware Baramulla", read as a name and a town
            exact = self.b.find("parties", f"{d['party_text']} {d['address']}")[0]
            d["address"] = "" if exact else d["address"]
        if exact:
            d["party_id"] = exact["id"]
            return None
        same = "bill_tax" in d and d["gstin"] and self.b.one("SELECT id FROM parties WHERE gstin=?", d["gstin"].upper().replace(" ", ""))
        if same:  # the GSTIN on a bill says who it is, whatever name is printed
            d["party_id"] = same["id"]
            return None
        if near and "new_party" not in d["accepted"]:
            return question("party_match", f"I don't have “{d['party_text']}” exactly. Did you mean one of these?",
                            [[str(r["id"]), f"{r['name']} ({gst.STATES[r['state_code']]})"] for r in near] + [["new", f"No, add “{d['party_text']}” as new"]])
        if d.get("checked") and d["gstin"]:  # the name, GSTIN and address were checked beside the picture. The GSTIN gives the state
            d["checked"] = False
            try:
                self._a_party_new(d, "", "", {"name": d["party_text"], "gstin": d["gstin"], "state_code": d["gstin"][:2], "address": d["address"]})
                return None
            except ValueError:
                pass
        state = d["gstin"][:2] if d["gstin"][:2] in gst.STATES else gst.place_state(d["address"]) or self.b.cfg["company"]["state_code"]
        return question("party_new", f"“{d['party_text']}” is new. Check the details to save it.", fields=[
            field("name", "Name", d["party_text"]), field("gstin", "GSTIN", d["gstin"], required=False),
            field("state_code", "State", state, options=state_options()), field("address", "Address", d["address"], required=d["kind"] == "sale")])

    def _ask_said(self, d):
        """An address or GSTIN in the message that is not what is saved for this name."""
        p = self._party(d)
        if p["address"] and f" {norm(p['name'])}".endswith(f" {norm(d['address'])}"):  # the town is part of the name: "Kashmir Traders Srinagar"
            d["address"] = ""
        if d["address"] and p["address"] and norm(d["address"]) != norm(p["address"]):
            return question("said_address", f"You typed “{d['address']}”. The address saved for {p['name']} is “{p['address']}”. What should I do?",
                            [["save", "Use the new address from now on"]] + ([["ship", "Deliver there, bill to the saved address"]] if d["kind"] == "sale" else []) + [["keep", "Keep the saved address"]])
        if d["gstin"] and d["gstin"] != p["gstin"]:
            return question("said_gstin", f"You typed GSTIN {d['gstin']}. {p['name']} is saved " + (f"with {p['gstin']}." if p["gstin"] else "without a GSTIN.") + " Which is right?",
                            [["save", "Save the one I typed"], ["keep", "Keep what is saved"]])
        if d["kind"] == "sale" and not p["address"] and not d["address"]:
            return question("party_address", f"An invoice needs the buyer's address. What is the address of {p['name']}?", fields=[field("address", "Address")])
        return None

    def _ask_item(self, d, i, it):
        if not it["item_id"]:
            if not it["text"]:
                more = [["none", "There is no other item"]] if i else []
                return question(f"item:{i}", "Your message seems to have another item. Which one?" if i else "Which item?", more, fields=[field("name", "Item name with size", suggest="items")])
            exact, near = self.b.find("items", it["text"])
            exact = exact or self._learned("items", it["text"])
            if "bill_tax" in d:  # a printed bill lists different goods on different lines
                near = [r for r in near if r["id"] not in [x["item_id"] for x in d["items"]]]
            if exact:
                it["item_id"] = exact["id"]
            elif near and f"new_item:{i}" not in d["accepted"]:
                return question(f"item_match:{i}", f"I don't have “{it['text']}” exactly. Did you mean one of these?",
                                [[str(r["id"]), f"{r['name']} (per {r['unit']})"] for r in near] + [["new", f"No, add “{it['text']}” as new"]])
            else:
                unit, rate = it["price_unit"] or it["unit"], it.get("rate") or d["typed_rate"]
                if it.get("hsn") and it.get("rate") and unit in gst.UNITS and not it.get("asked"):  # read from the bill, and checked by the user on the page
                    it["asked"] = True
                    try:
                        self._a_item_new(d, i, "", {"name": it["text"], "unit": unit, "hsn": it["hsn"], "rate": it["rate"]})
                        return self._ask_item(d, i, it)
                    except ValueError:
                        it["item_id"] = None  # something in it can't be right: ask
                said = f" {'The bill says' if it.get('rate') else 'Your message said'} {rate}%, so that is filled in below." if rate else ""
                return question(f"item_new:{i}", f"“{it['text']}” is a new item. I never guess an HSN or GST rate, so please give both.{said}",
                                fields=[field("name", "Item name", it["text"]), field("unit", "Sold by", unit, options=unit_options(unit)),
                                        field("hsn", "HSN, 4, 6 or 8 digits", it.get("hsn") or ""), field("rate", "GST rate %", rate)])
        item = self.b.one("SELECT * FROM items WHERE id=?", it["item_id"])
        self._fit_unit(d, it, item)
        if it.get("mismatch"):
            return question(f"unit:{i}", f"{item['name']} is kept in {item['unit']}, but you typed {it['mismatch']}. How much is that in {item['unit']}?",
                            fields=[field("qty", f"Quantity in {item['unit']}"), field("price", f"Price of one {item['unit']}", it["price"])])
        if not it["qty"]:
            return question(f"qty:{i}", f"How many {item['unit']} of {item['name']}?", fields=[field("qty", f"Quantity in {item['unit']}")])
        if not it["price"]:
            each = it.get("total") and not d["discount"] and Decimal(it["total"]) / Decimal(it["qty"])
            if each and each == round(each, 4):  # "500 g kesar, total 210"
                return question(f"price:{i}", f"You typed a total of Rs {it['total']} for {it['qty']} {item['unit']}. Is this the price of one {item['unit']} of {item['name']}?",
                                fields=[field("price", "Price in rupees", format(each.normalize(), "f"))])
            usual = self.b.rule("price", f"{d['kind']}:{d['party_id']}:{it['item_id']}")
            return question(f"price:{i}", f"What is the price of one {item['unit']} of {item['name']}?" + (f" Your usual price for {self._party(d)['name']} is filled in." if usual else ""),
                            fields=[field("price", "Price in rupees", usual or "")])
        return None

    def _fit_unit(self, d, it, item):
        """Turns what was typed into the unit the item is kept in: 5 dozen of an item kept in nos is 60 nos. Different measures are asked about."""
        want, have, per = gst.unit(item["unit"]) or item["unit"], it["unit"], it["price_unit"] or it["unit"]
        if (have or want) == want and (per or want) == want or it.get("mismatch"):
            return
        q, p = gst.unit_factor(have or want, want), gst.unit_factor(per or want, want)
        typed = f"{it['qty']} {have}".strip() + (f" at a price per {per}" if per != have else "")
        try:
            qty = it["qty"] and self._positive(format((Decimal(it["qty"]) * q).normalize(), "f"), 3) if q else ""
            price = it["price"] and format((Decimal(it["price"]) / p).quantize(Decimal("0.000001"), ROUND_HALF_UP).normalize(), "f") if p else ""
        except ValueError:
            q = None
        if not q or not p:
            it.update(mismatch=typed, qty="", price=it["price"] if per == want else "")
            return
        if q != 1 and qty or p != 1 and price:
            d["notes"].append(f"You typed {typed}. {item['name']} is kept in {item['unit']}, so this is {qty or 'a quantity to fill in'} {item['unit'] if qty else ''}".strip() + (f" at Rs {price} each." if price else "."))
        it.update(qty=qty, price=price, unit=want, price_unit=want)

    def _ask_tax(self, d, i, it):
        item = self.b.one("SELECT * FROM items WHERE id=?", it["item_id"])
        saved, typed = self.b.tax_of(it["item_id"], d["date"]), it.get("rate") or d["typed_rate"]
        says, you = ("The bill says", "The bill says") if it.get("rate") else ("Your message said", "You typed")
        if not saved:
            said = f" {says} {typed}%, so that is filled in below. Please check it." if typed else ""
            return question(f"tax:{i}", f"{item['name']} has no HSN and GST rate saved for {d['date']}. The entry waits until you give both.{said}",
                            fields=[field("hsn", "HSN, 4, 6 or 8 digits", it.get("hsn") or ""), field("rate", "GST rate %", typed)])
        if d["gst_mode"] != "none" and typed and Decimal(typed) != Decimal(saved["rate"]) and f"rate:{i}" not in d["accepted"]:
            return question(f"rate:{i}", f"{you} {typed}% GST, but {item['name']} (HSN {saved['hsn']}) is saved at {saved['rate']}%. Which is right?",
                            [["saved", f"Use the saved {saved['rate']}%"], ["typed", f"Change the item to {typed}% from {d['date']}"]])
        return None

    def _ask_stock(self, d):
        need = {}
        for it in d["items"]:
            need[it["item_id"]] = need.get(it["item_id"], 0) + Decimal(it["qty"])
        for item_id, qty in need.items():
            tax, have = self.b.tax_of(item_id, d["date"]), self.b.stock(item_id)
            if not tax["hsn"].startswith("99") and qty > have and f"stock:{item_id}:{qty}" not in d["accepted"]:  # 99 = services
                item = self.b.one("SELECT * FROM items WHERE id=?", item_id)
                return question(f"stock:{item_id}:{qty}", f"Stock of {item['name']} is {have.normalize():f} {item['unit']}, but this invoice sells {qty.normalize():f}. Go ahead?",
                                [["yes", "Yes, sell anyway"], ["cancel", "Cancel this invoice"]])
        return None

    # ---- answers
    def answer(self, draft_id, ask, given):
        """given: {'choice': value} or {'fields': {...}}. `ask` must be the question now on screen."""
        r, d = self.load(draft_id)
        if r["status"] != "open":
            raise Refused("This entry is already closed")
        q = self.next_question(d)
        if not q or q["ask"] != ask:
            raise Refused("That question has changed. Please look at the latest one.")
        choice = given.get("choice")
        f = {k: str(v).strip() for k, v in (given.get("fields") or {}).items()}
        if choice is not None and choice not in [c[0] for c in q["choices"]]:
            raise Refused("Please pick one of the choices")
        if choice is None:
            missing = [x["label"] for x in q["fields"] if x["required"] and not f.get(x["name"])]
            if missing or not q["fields"]:
                raise Refused("Please fill in: " + ", ".join(missing) if missing else "Please pick one of the choices")
        if choice == "cancel":
            return self.cancel(draft_id)
        key, _, arg = ask.partition(":")
        self.b.db.execute("BEGIN IMMEDIATE")
        try:
            getattr(self, "_a_" + key)(d, arg, choice, f)
            self.save(draft_id, d)
            self.b.db.execute("COMMIT")
        except Exception as e:
            self.b.db.execute("ROLLBACK")
            raise Refused(str(e)) if isinstance(e, ValueError) else e

    def _offer(self, d, kind, key, value, text):
        """A rule the user may want. It is only saved if they say yes after the entry is posted."""
        if self.b.rule(kind, key) != value:
            d["offers"] = [o for o in d["offers"] if (o["kind"], o["key"]) != (kind, key)] + [{"kind": kind, "key": key, "value": value, "text": text}]

    def accept_offer(self, draft_id, index):
        r, d = self.load(draft_id)
        if r["status"] != "posted" or not 0 <= index < len(d["offers"]):
            raise Refused("There is nothing to remember here")
        o = d["offers"][index]
        self.b.save_rule(o["kind"], o["key"], o["value"])
        o["done"] = True
        self.save(draft_id, d)

    def _a_party(self, d, arg, choice, f):
        d["party_text"] = f["name"]

    def _a_party_match(self, d, arg, choice, f):
        if choice == "new":
            d["accepted"].append("new_party")
            return
        d["party_id"] = int(choice)
        self._offer(d, "name", f"parties:{norm(d['party_text'])}", {"table": "parties", "id": int(choice)}, f"When I type “{d['party_text']}”, use {self._party(d)['name']}")

    def _a_party_new(self, d, arg, choice, f):
        g = self._gstin(f.get("gstin", ""), f["state_code"])
        if self.b.find("parties", f["name"])[0]:
            raise Refused(f"“{f['name']}” is already saved")
        d["party_id"] = self.b.add_party(f["name"], f["state_code"], f.get("address", ""), g)
        d["address"] = d["gstin"] = ""  # used

    def _gstin(self, g, state, party_id=0):
        if state not in gst.STATES:
            raise Refused("Please choose a state")
        g = g.upper().replace(" ", "")
        if not g:
            return ""
        problem = gst.gstin_error(g)
        if problem:
            raise Refused(problem)
        if g == self.b.cfg["company"]["gstin"]:
            raise Refused("That is your own GSTIN")
        used = self.b.one("SELECT name FROM parties WHERE gstin=? AND id<>?", g, party_id)
        if used:
            raise Refused(f"That GSTIN is already saved for {used['name']}")
        if g[:2] != state:
            raise Refused(f"That GSTIN is from {gst.STATES[g[:2]]}, but the state is {gst.STATES[state]}")
        return g

    def edit_party(self, party_id, new):
        """Changes saved details of one name. Entries already posted keep the details they were made with."""
        old = self.b.one("SELECT * FROM parties WHERE id=?", party_id)
        if not old:
            raise Refused("No such name")
        both = {**dict(old), **{k: str(v).strip() for k, v in new.items() if k in ("name", "gstin", "state_code", "address")}}
        both["gstin"] = self._gstin(both["gstin"], both["state_code"], party_id)
        same = self.b.find("parties", both["name"])[0]
        if not norm(both["name"]) or same and same["id"] != party_id:
            raise Refused(f"“{both['name']}” is already saved" if same else "Please fill in the name")
        changed = {k: both[k] for k in ("name", "gstin", "state_code", "address") if both[k] != old[k]}
        if changed:
            self.b.update_party(party_id, **changed)

    def _a_said_address(self, d, arg, choice, f):
        if choice == "save":
            self.b.update_party(d["party_id"], address=d["address"])
            d["supply_state"] = ""
        elif choice == "ship":
            d["ship_to"] = d["address"]
        d["address"] = ""

    def _a_said_gstin(self, d, arg, choice, f):
        if choice == "save":
            self.edit_party(d["party_id"], {"gstin": d["gstin"], "state_code": d["gstin"][:2]})
        d["gstin"] = ""

    def _a_party_address(self, d, arg, choice, f):
        self.b.update_party(d["party_id"], address=f["address"])

    def _a_item(self, d, arg, choice, f):
        if choice == "none":
            del d["items"][int(arg)]
            return
        d["items"][int(arg)]["text"] = f["name"]

    def _a_item_match(self, d, arg, choice, f):
        it = d["items"][int(arg)]
        if choice == "new":
            d["accepted"].append(f"new_item:{arg}")
            return
        it["item_id"] = int(choice)
        name = self.b.one("SELECT name FROM items WHERE id=?", it["item_id"])["name"]
        self._offer(d, "name", f"items:{norm(it['text'])}", {"table": "items", "id": int(choice)}, f"When I type “{it['text']}”, use {name}")

    def _a_item_new(self, d, arg, choice, f):
        if self.b.find("items", f["name"])[0]:
            raise Refused(f"“{f['name']}” is already saved")
        if f["unit"] not in gst.UNITS:
            raise Refused("Please choose what it is sold by")
        self._hsn(f["hsn"])
        self._rate(f["rate"])  # both before the item is saved
        d["items"][int(arg)]["item_id"] = self.b.add_item(f["name"], f["unit"])
        self._a_tax(d, arg, choice, f)

    def _a_unit(self, d, arg, choice, f):
        it = d["items"][int(arg)]
        it.update(qty=self._positive(f["qty"], 3), price=self._positive(f["price"], 4), unit="", price_unit="", mismatch="")

    def _a_qty(self, d, arg, choice, f):
        d["items"][int(arg)]["qty"] = self._positive(f["qty"], 3)

    def _a_price(self, d, arg, choice, f):
        it = d["items"][int(arg)]
        it["price"] = self._positive(f["price"], 4)
        item = self.b.one("SELECT * FROM items WHERE id=?", it["item_id"])
        self._offer(d, "price", f"{d['kind']}:{d['party_id']}:{it['item_id']}", it["price"], f"Usual price of {item['name']} for {self._party(d)['name']}: Rs {it['price']} per {item['unit']}")

    def _positive(self, v, places):
        n = gst.dec(v, places)
        if n == 0:
            raise Refused("It must be more than zero")
        return format(n, "f")

    def _discount(self, v):
        n = gst.dec(v.rstrip("% ") or "0", 2)
        if n >= 100:
            raise Refused("The discount must be below 100%")
        return format(n.normalize(), "f") if n else ""

    def _a_vendor_gst(self, d, arg, choice, f):
        if choice == "none":
            d["gst_mode"] = "none"
        else:
            g = f["gstin"].upper().replace(" ", "")
            self.edit_party(d["party_id"], {"gstin": g, **({"state_code": g[:2]} if g[:2] in gst.STATES else {})})
            d["gstin"] = ""

    def _a_gst_mode(self, d, arg, choice, f):
        d["gst_mode"] = choice
        if choice != "none":
            self._offer(d, "gst_mode", d["kind"], choice, f"For {'sales' if d['kind'] == 'sale' else 'purchases'}, when I don't say: {GST_MODES[choice][0].lower() + GST_MODES[choice][1:]}".replace("gST", "GST"))

    def _a_tax(self, d, arg, choice, f):
        self._set_tax(d["items"][int(arg)]["item_id"], f["hsn"], f["rate"], min("2017-07-01", d["date"]))
        d["accepted"].append(f"rate:{arg}")  # the rate was just confirmed in the form

    @staticmethod
    def _hsn(hsn):
        problem = gst.hsn_error(hsn)
        if problem:
            raise Refused(problem)

    @staticmethod
    def _rate(rate):
        rate = gst.dec(str(rate).strip(" %"), 2)
        if rate > 100:
            raise Refused("GST rate cannot be above 100%")
        return format(rate.normalize(), "f")

    def _set_tax(self, item_id, hsn, rate, from_date):
        self._hsn(hsn)
        rate, saved = self._rate(rate), self.b.tax_of(item_id, from_date)
        if not saved or (saved["hsn"], Decimal(saved["rate"])) != (hsn, Decimal(rate)):  # the same again would lose the CA's yes
            self.b.set_tax(item_id, hsn, rate, from_date)

    def _a_rate(self, d, arg, choice, f):
        it = d["items"][int(arg)]
        if choice == "typed":
            self._set_tax(it["item_id"], self.b.tax_of(it["item_id"], d["date"])["hsn"], it.get("rate") or d["typed_rate"], d["date"])
        d["accepted"].append(f"rate:{arg}")

    def _a_stock(self, d, arg, choice, f):
        d["accepted"].append(f"stock:{arg}")

    def _a_bill_no(self, d, arg, choice, f):
        d["bill_no"] = f["bill_no"]

    def _a_amount(self, d, arg, choice, f):
        d["amount"] = self._positive(f["amount"], 2)

    def _a_category(self, d, arg, choice, f):
        d["category"] = choice
        if d["note"]:
            self._offer(d, "category", norm(d["note"]), choice, f"Put “{d['note']}” under {choice}")

    def _a_purpose(self, d, arg, choice, f):
        d["purpose"] = choice

    def _a_account(self, d, arg, choice, f):
        d["account"] = choice
        d["accepted"].append("account")

    def _a_debit(self, d, arg, choice, f):
        d["debit"] = choice

    def _a_credit(self, d, arg, choice, f):
        d["credit"] = choice

    def edit(self, draft_id, changes):
        """Changes made in the preview's own boxes. Name and HSN details are saved for later entries too."""
        r, d = self.load(draft_id)
        if r["status"] != "open" or self.next_question(d):
            raise Refused("This entry is already closed" if r["status"] != "open" else "Please answer the question first")
        boxes = {x["name"]: x for x in self.preview(d)["edits"]}
        shown = {name: x["value"] for name, x in boxes.items()}
        for name, value in changes.items():
            if name not in boxes:
                raise Refused(f"{name} cannot be changed here")
            if boxes[name]["options"] and value not in [o[0] for o in boxes[name]["options"]]:
                raise Refused("Please pick one of the choices")
            if boxes[name]["required"] and not str(value).strip():
                raise Refused(f"Please fill in: {boxes[name]['label']}")
        new = {k: str(v).strip() for k, v in changes.items() if str(v).strip() != shown[k]}  # the form sends every box, changed or not
        self.b.db.execute("BEGIN IMMEDIATE")
        try:
            for name, value in new.items():
                key, _, arg = name.partition(":")
                if key == "date":
                    if dt.date.fromisoformat(value) > dt.date.fromisoformat(d["today"]):
                        raise Refused("The date is in the future")
                    d["date"] = value
                elif key == "back":
                    d["qty"][arg] = format(gst.dec(value or "0", 3).normalize(), "f")
                elif key in ("days", "extra", "tds"):
                    row = d["rows"][int(arg)]
                    row[key] = self._pay_box(self.b.staff(row["id"]), d["month"], key, value)
                elif key in ("qty", "price"):
                    d["items"][int(arg)][key] = self._positive(value, 3 if key == "qty" else 6)
                elif key == "amount":
                    d["amount"] = self._positive(value, 2)
                elif key == "discount":
                    d["discount"] = self._discount(value)
                elif key == "bill_total":
                    d["bill_total"] = self._positive(value, 2) if value else ""
                elif key == "account":
                    self._a_account(d, "", value, {})
                elif key == "purpose":
                    self._a_purpose(d, "", value, {})
                elif key in ("supply_state", "gst_mode", "bill_no", "ship_to", "note", "category", "debit", "credit"):
                    d[key] = value
                    if key == "ship_to" and "supply_state" not in new:
                        d["supply_state"] = ""
            for i, it in enumerate(d.get("items", [])):
                if f"hsn:{i}" in new or f"rate:{i}" in new:
                    if f"item:{i}" in new:
                        raise Refused("Change the item first, and its HSN or GST rate after that")
                    self._set_tax(it["item_id"], new.get(f"hsn:{i}", shown[f"hsn:{i}"]), new.get(f"rate:{i}", shown[f"rate:{i}"]), d["date"])
                    d["accepted"].append(f"rate:{i}")
            who = {k: new[k] for k in ("gstin", "state_code", "address") if k in new}
            if who and "party" not in new:
                self.edit_party(d["party_id"], who)
            for i, it in enumerate(d.get("items", [])):  # another item: its own unit, rate and stock are then checked again
                if f"item:{i}" in new:
                    it.update(text=new[f"item:{i}"], item_id=None, unit="", price_unit="")
                    d["accepted"] = [a for a in d["accepted"] if a not in (f"new_item:{i}", f"rate:{i}")]
            if "party" in new:
                d.update(party_text=new["party"], party_id=None, purpose="", supply_state="", address=who.get("address", d["address"]), gstin=who.get("gstin", d["gstin"]).upper().replace(" ", ""))  # these belong to the new name
                d["accepted"] = [a for a in d["accepted"] if a != "new_party"]
            self.save(draft_id, d)
            self.b.db.execute("COMMIT")
        except Exception as e:
            self.b.db.execute("ROLLBACK")
            raise Refused(str(e)) if isinstance(e, ValueError) else e

    def cancel(self, draft_id):
        self.b.db.execute("UPDATE drafts SET status='cancelled' WHERE id=? AND status='open'", (draft_id,))
        self.b.log("cancel before posting", f"draft {draft_id}")

    # ---- preview and posting
    def build(self, d):
        """The exact voucher that would be posted, plus warnings and anything that blocks it."""
        v, warn, block = {"reverse": self._build_reversal, "opening": self._build_opening, "salary": self._build_salary}.get(d["kind"], self._build_entry)(d)
        if not "2017-07-01" <= d["date"] <= d["today"]:
            block.append("The date is before GST started on 1 July 2017." if d["date"] < d["today"] else "The date is in the future.")
        if d.get("bank_row"):
            self._from_bank(d, v, warn, block)
        if v["total"] > MOST:
            block.append("The total is too large to be right. Check the quantity and the price.")
        if d["date"] <= self.b.locked_until():
            block.append(f"Entries up to {gst.day(self.b.locked_until())} are closed. Use a later date, or open the month again under Month-end.")
        return v, warn, block

    def _from_bank(self, d, v, warn, block):
        """An entry made from a row of the bank statement: say if the two no longer agree, and offer to remember the bank's name for it."""
        r = self.b.one("SELECT * FROM bank_rows r WHERE id=? AND aside='' AND NOT EXISTS(SELECT 1 FROM bank_matches m WHERE m.row_id=r.id)", d["bank_row"])
        if not r:
            block.append("That row of the bank statement is already matched, or it was left out or removed. Cancel this entry.")
            return
        if sum(n for a, _, n in v["entries"] if a == r["account"]) != r["amount"]:
            warn.append(f"The bank says Rs {gst.show(abs(r['amount']))} {'into' if r['amount'] > 0 else 'out of'} {r['account']}. This entry is different, so it won't be matched with that row.")
        said, party = statement.party(r["text"]), d["party_id"] and self._party(d)["name"]
        other = next((d[k] for k, own in (("credit", "debit"), ("debit", "credit")) if d[own] == r["account"]), "")
        what = {"party": d["party_id"]} if party else {"category": d["category"]} if d["category"] else {"other": other} if other else None
        if said and what and not (party and bank.named(party, r["text"])):
            self._offer(d, "bank", norm(said), what, f"When the bank says “{said}”, it is {party or d['category'] or other}")

    def _build_entry(self, d):
        b, warn, block = self.b, list(d["notes"]), []
        date = dt.date.fromisoformat(d["date"])
        v = {"type": d["kind"], "date": d["date"], "party_id": d["party_id"], "bill_no": "", "lines": [], "entries": []}
        party = self._party(d) if d["party_id"] else None
        details = {"party": {k: party[k] for k in ("name", "gstin", "state_code", "address")} if party else None}
        if party and d["address"] and not party["address"]:
            details["party"]["address"] = d["address"]  # saved with the name when this is confirmed
        if d["kind"] in ("sale", "purchase"):
            sale = d["kind"] == "sale"
            own = b.cfg["company"]["state_code"]
            supply = (d["supply_state"] or d["ship_to"] and gst.place_state(d["ship_to"]) or party["state_code"]) if sale else own
            interstate = supply != own if sale else party["state_code"] != own
            sums = dict.fromkeys(("taxable", "cgst", "sgst", "igst"), 0)
            off_pct, unsure = Decimal(d["discount"] or 0), []
            for it in d["items"]:
                item, tax = b.one("SELECT * FROM items WHERE id=?", it["item_id"]), b.tax_of(it["item_id"], d["date"])
                rate = tax["rate"] if tax and d["gst_mode"] != "none" else "0"
                t = gst.line(Decimal(it["qty"]), Decimal(it["price"]), Decimal(rate), d["gst_mode"], interstate, off_pct)
                for k in sums:
                    sums[k] += t[k]
                v["lines"].append({"item_id": item["id"], "name": item["name"], "unit": item["unit"], "hsn": tax["hsn"] if tax else "", "price": it["price"], "rate": rate, "discount": d["discount"] or "0",
                                   "qty": it["qty"], "moved": int(Decimal(it["qty"]) * 1000) * (-1 if sale else 1), **t})
                if tax and it.get("hsn") and not (tax["hsn"].startswith(it["hsn"]) or it["hsn"].startswith(tax["hsn"])):
                    warn.append(f"The bill says HSN {it['hsn']} for {item['name']}, but it is saved with HSN {tax['hsn']}. Ask your CA which is right.")
                if tax and not tax["ca_note"] and d["gst_mode"] != "none" and [item["name"], tax["hsn"], rate] not in unsure:
                    unsure.append([item["name"], tax["hsn"], rate])
                if Decimal(rate) not in [Decimal(x) for x in b.rules["usual_gst_rates"]]:
                    warn.append(f"{rate}% is an unusual GST rate. Check it with your CA.")
            if unsure:
                warn.append(" and ".join(", ".join(f"HSN {hsn} at {rate}% for {name}" for name, hsn, rate in unsure).rsplit(", ", 1)) + f" {'is' if len(unsure) == 1 else 'are'} marked “CA to confirm”.")
            exact = sum(sums.values())
            off = gst.round_off(exact, b.cfg["round_invoice_to_rupee"])
            if not sale and d["bill_total"]:
                off = gst.paise(Decimal(d["bill_total"])) - exact
                if abs(off) > b.rules["purchase_round_off_limit"] * 100:
                    block.append(f"The bill total you entered is Rs {gst.show(abs(off))} {'more' if off > 0 else 'less'} than the calculated Rs {gst.show(exact)}. Check the quantity, price and GST.")
            v["total"] = exact + off
            sign, side, book, who = (1, "Output", "Sales", "Debtors") if sale else (-1, "Input", "Purchases", "Creditors")
            v["entries"] = [[who, d["party_id"], sign * v["total"]], [book, None, -sign * sums["taxable"]]]
            v["entries"] += [[f"{side} {k.upper()}", None, -sign * sums[k]] for k in ("cgst", "sgst", "igst") if sums[k]]
            v["entries"] += [["Round off", None, -sign * off]] if off else []
            exempt = sale and all(Decimal(ln["rate"]) == 0 for ln in v["lines"])
            days = b.rule("terms", str(d["party_id"]))
            details.update(sums=sums, round_off=off, place_of_supply=supply, gst_mode=d["gst_mode"], company={**b.cfg["company"], "footer": b.cfg.get("invoice_footer", "")} if sale else None, exempt=exempt,
                           ship_to=d["ship_to"], due=str(date + dt.timedelta(days=int(days))) if days else "")
            goods = any(not ln["hsn"].startswith("99") for ln in v["lines"])
            limit = b.rules["eway_bill_between_states_above" if interstate else "eway_bill_within_state_above"]
            taxed = v["total"] - sum(ln["taxable"] for ln in v["lines"] if Decimal(ln["rate"]) == 0)  # Rule 138 leaves exempt goods out of the value
            if goods and taxed > limit * 100:
                extra = "" if interstate or own != "01" else " Movement within J&K may be exempt."
                warn.append(f"An e-way bill may be needed: the value is above Rs {gst.show(limit * 100)}.{extra} Check with your CA.")
            if exempt:
                warn.append("Everything here is at 0% GST, so this will print as a bill of supply, not a tax invoice. Check with your CA.")
            if sale and not exempt and party["gstin"] and any(Decimal(ln["rate"]) == 0 for ln in v["lines"]):
                warn.append("This mixes 0% goods with taxed goods for a registered buyer. Rule 46A allows one combined invoice only for buyers without a GSTIN, so two separate bills may be needed. Check with your CA.")
            if sale:
                block += self._rule_46(v, details["party"])
                if supply != party["state_code"]:
                    warn.append("Place of supply is not the buyer's state. Check with your CA that this is right.")
                turnover = b.turnover(gst.fy(date)) + sums["taxable"]
                if turnover >= b.rules["turnover_warning"] * 100:
                    warn.append(f"Turnover for 20{gst.fy(date)} reaches Rs {gst.show(turnover)}. E-invoicing rules start at Rs 5 crore.")
                last = b.one("SELECT MAX(date) m FROM vouchers WHERE type='sale'")["m"]
                if last and d["date"] < last:
                    warn.append(f"The date is earlier than your last invoice ({gst.day(last)}), so numbers and dates will be out of order.")
            else:
                v["bill_no"] = d["bill_no"]
                for k, printed in (d.get("bill_tax") or {}).items():
                    if printed and abs(gst.paise(Decimal(printed)) - sums[k]) > 100:
                        warn.append(f"The bill prints {k.upper()} Rs {gst.show(gst.paise(Decimal(printed)))}, but this works out to Rs {gst.show(sums[k])}. Check the rates, the amounts and the vendor's state.")
                self._bill_duplicates(d, gst.fy(date), warn, block)
        elif d["kind"] == "journal":
            v["total"] = gst.paise(Decimal(d["amount"]))
            v["entries"] = [[d["debit"], None, v["total"]], [d["credit"], None, -v["total"]]]
            details.update(note=d["note"], debit=d["debit"], credit=d["credit"])
        else:
            v["total"] = gst.paise(Decimal(d["amount"]))
            other = {"receipt": "Debtors", "payment": "Creditors", "expense": f"Expense: {d['category']}"}[d["kind"]]
            sign = -1 if d["kind"] == "receipt" else 1
            back = {"receipt": "Creditors", "payment": "Debtors"}.get(d["kind"])
            if back and b.staff(d["party_id"]) and (d.get("purpose") == "pay" or not self._two_accounts(d)):
                other = "Staff"  # pay or an advance
            elif back and sign * b.balance(back, d["party_id"]) < 0 <= sign * b.balance(other, d["party_id"]):
                other = back  # money given back after a return or an advance, not an advance on the other side
            v["entries"] = [[d["account"], None, -sign * v["total"]], [other, d["party_id"], sign * v["total"]]]
            details.update(account=d["account"], category=d["category"], note=d["note"])
        spent = d["credit"] if d["kind"] == "journal" else d["account"] if d["kind"] in ("payment", "expense") else ""
        if spent in b.cfg["cash_accounts"] and b.balance(spent) < v["total"]:
            warn.append(f"{spent} has only Rs {gst.show(b.balance(spent))} in the books, so this would take it below zero.")
        same = v["total"] <= MOST and b.one(f"SELECT number FROM vouchers v WHERE type=? AND party_id IS ? AND total=? AND date=? AND {NOT_REVERSED}", v["type"], d["party_id"], v["total"], d["date"])
        if same:
            warn.append(f"{same['number']} has the same {'name, ' if party else ''}date and amount. Is this a repeat?")
        v["details"] = {**details, "picture": d["picture"]} if d.get("picture") else details
        seen = d.get("picture") and b.one(f"SELECT number FROM vouchers v WHERE instr(details, ?) AND {NOT_REVERSED}", d["picture"])
        if seen:
            warn.append(f"This same file is already on {seen['number']}. Is this a repeat?")
        warn += self._checks(v, d)
        return v, warn, block

    def _checks(self, v, d):
        """Reminders the user or their CA added. They only ever add a warning."""
        out = []
        for r in self.b.all("SELECT value FROM rules WHERE kind='check' AND active=1 ORDER BY id"):
            c = json.loads(r["value"])
            if c["entry"] not in ("any", v["type"]):
                continue
            party = v["details"].get("party") or {}
            hit = {"always": lambda: True, "above": lambda: v["total"] > gst.paise(Decimal(c["value"])),
                   "name": lambda: norm(c["value"]) == norm(party.get("name", "")), "unregistered": lambda: bool(party) and not party["gstin"],
                   "item": lambda: norm(c["value"]) in [norm(ln["name"]) for ln in v["lines"]], "category": lambda: norm(c["value"]) == norm(d.get("category") or "")}[c["when"]]()
            if hit:
                out.append("Your check: " + c["text"])
        return out

    def _bill_duplicates(self, d, year, warn, block):
        def tidy(x): return re.sub(r"\s+", "", x).upper()
        def loose(x): return re.sub(r"[^A-Z0-9]", "", tidy(x)).lstrip("0")
        for r in self.b.all(f"SELECT bill_no, number FROM vouchers v WHERE type='purchase' AND party_id=? AND fy=? AND {NOT_REVERSED}", d["party_id"], year):
            if tidy(r["bill_no"]) == tidy(d["bill_no"]):
                block.append(f"Bill {r['bill_no']} from this vendor is already entered as {r['number']}.")
            elif loose(r["bill_no"]) == loose(d["bill_no"]):
                warn.append(f"Bill {r['bill_no']} ({r['number']}) from this vendor looks like the same bill number.")

    def _rule_46(self, v, party):
        """Particulars CGST Rule 46 asks for that could still be missing at this point."""
        co, out = self.b.cfg["company"], []
        number = self.b.next_number("sale", dt.date.fromisoformat(v["date"]))[2]
        if not co["name"] or not co["address"]:
            out.append("Your company name and address are missing. Fill them in under Settings.")
        if len(number) > self.b.rules["invoice_number_max_length"] or not re.fullmatch(r"[A-Za-z0-9/-]+", number):
            out.append(f"Invoice number {number} breaks the rule: at most 16 letters, digits, - or /. Change the invoice prefix under Settings.")
        if not party["address"]:
            out.append("The buyer's address is missing.")
        for ln in v["lines"]:
            if gst.hsn_error(ln["hsn"]) or len(ln["hsn"]) < self.b.rules["hsn_minimum_digits"]:
                out.append(f"{ln['name']} needs a valid HSN.")
        return out

    def _build_opening(self, d):
        b, warn = self.b, []
        entries, lines = [], []
        for r in d["rows"]["money"]:
            amount = gst.paise(Decimal(r["amount"]))
            entries.append([r["account"], None, amount if b.kind_of(r["account"]) in ("asset", "expense") else -amount])
        for r in d["rows"]["parties"]:
            owes, owed = ("Staff", "Staff") if b.staff(r["party_id"]) else ("Debtors", "Creditors")  # a worker's advance, or pay still due
            entries += [[owes, r["party_id"], gst.paise(Decimal(r["owes_me"]))]] if Decimal(r["owes_me"]) else []
            entries += [[owed, r["party_id"], -gst.paise(Decimal(r["i_owe"]))]] if Decimal(r["i_owe"]) else []
        for r in d["rows"]["items"]:
            tax, value = b.tax_of(r["item_id"], d["date"]), gst.paise(Decimal(r["qty"]) * Decimal(r["cost"]))
            if r.get("unused"):
                warn.append(f"{r['name']} keeps its saved HSN {tax['hsn']} at {tax['rate']}% GST. The HSN or rate typed here is not used.")
            lines.append({"item_id": r["item_id"], "name": r["name"], "unit": r["unit"], "hsn": tax["hsn"] if tax else "", "price": r["cost"], "rate": "0", "discount": "0", "qty": r["qty"],
                          "moved": int(Decimal(r["qty"]) * 1000), "taxable": value, "cgst": 0, "sgst": 0, "igst": 0})
        stock = sum(ln["taxable"] for ln in lines)
        entries += [["Stock", None, stock]] if stock else []
        net = sum(e[2] for e in entries)
        entries += [["Opening balance", None, -net]] if net else []
        for r in b.all(f"SELECT number, date FROM vouchers v WHERE type='opening' AND {NOT_REVERSED}"):
            warn.append(f"Opening balances were already entered as {r['number']} on {gst.day(r['date'])}. This adds to them.")
        first = b.one("SELECT MIN(date) m FROM vouchers WHERE type NOT IN ('opening','reversal')")["m"]
        if first and first <= d["date"]:
            warn.append(f"You already have entries from {gst.day(first)}. Opening balances should be dated before your first entry.")
        total = sum(e[2] for e in entries if e[2] > 0)
        return {"type": "opening", "date": d["date"], "party_id": None, "bill_no": "", "lines": lines, "entries": entries, "total": total, "details": {"party": None}}, warn, [] if entries else ["There is nothing to save."]

    def _build_salary(self, d):
        """Pay earned in a month. What is owed goes to each worker's own account, so advances already taken are set off there."""
        b, r, warn, block, rows, none = self.b, self.b.rules, [], [], [], list(d.get("none") or [])
        earlier = [json.loads(v["details"]) for v in self.salaries(d["month"])]
        for x in d["rows"]:
            w = b.staff(x["id"])
            if not Decimal(x["days"]) and not Decimal(x["extra"]):
                none.append(x["id"])
                continue  # set to nothing in the preview: left out, and can still be entered later
            days, extra, tds = Decimal(x["days"]), gst.paise(Decimal(x["extra"])), gst.paise(Decimal(x["tds"]))
            f = pay.work_out(w, d["month"], days, extra, tds, r)
            rows.append({**{k: w[k] for k in ("party_id", "name", "job", "uan", "esi_no", "relative", "bank", "per")}, "rate": w["pay"], "days": x["days"], **f})
            kept = f["pf"] + f["esi"] + tds
            if f["net"] < 0:
                block.append(f"{w['name']}: more is kept back than was earned.")
            elif kept * 100 > f["gross"] * r["salary_deductions_up_to_percent"]:
                warn.append(f"{w['name']}: more than {r['salary_deductions_up_to_percent']}% of the pay is kept back. The law allows no more than that.")
            if not tds and f["gross"] * 12 > r["salary_tds_above_yearly"] * 100:
                warn.append(f"{w['name']}: at this pay, a year comes to more than Rs {gst.show(r['salary_tds_above_yearly'] * 100)}, so income tax (TDS) may have to be kept back. Ask your CA for the amount and type it under Edit.")
            if w["esi"] and (w["pay"] if w["per"] == "month" else f["earned"]) > r["esi_wage_limit"] * 100:
                warn.append(f"{w['name']}: the pay is above the ESI limit of Rs {gst.show(r['esi_wage_limit'] * 100)}. ESI goes on until 31 March or 30 September, whichever comes first, and then stops.")
            other = b.balance("Creditors", w["party_id"])
            if other > 0:
                warn.append(f"Rs {gst.show(other)} paid to {w['name']} earlier is on their account as a vendor, so it isn't taken off this pay. If it was an advance on pay, undo that payment and enter it again.")
            owes = b.balance("Debtors", w["party_id"])
            if owes > 0:
                warn.append(f"{w['name']} owes you Rs {gst.show(owes)} on their account as a customer. It isn't taken off this pay.")
            for old in self.salaries(d["month"]):
                if w["party_id"] in [p["party_id"] for p in json.loads(old["details"])["people"]]:
                    block.append(f"{w['name']}'s pay for {gst.month(d['month'])} is already entered as {old['number']}.")
        if not rows:
            block.append("Fill in the days for at least one worker.")
        if d["month"] == d["today"][:7] and d["date"] < f"{d['month']}-{pay.month_length(d['month'])}":
            warn.append(f"{gst.month(d['month'])} isn't over yet.")
        if d["month"] < "2026-10" and any(x["pf"] for x in rows):
            warn.append(f"PF is worked out with today's limit of Rs {gst.show(r['pf_wage_limit'] * 100)}. The limit was lower before 17 September 2026, so check this month with your CA.")
        count = b.one("SELECT COUNT(*) n, SUM(pf) pf, SUM(esi) esi FROM staff WHERE left_on=''")
        for k, name in (("pf", "PF"), ("esi", "ESI")):
            if count["n"] >= r[k + "_from_workers"] and not count[k]:
                warn.append(f"You have {count['n']} workers. {name} usually applies from {r[k + '_from_workers']}, but it isn't switched on for anyone. Ask your CA.")
        edli, admin = pay.pf_charges(rows, r)
        if earlier:  # EPFO's smallest charge is for the whole month, however many entries it takes
            admin = max(0, pay.pf_charges([p for e in earlier for p in e["people"]] + rows, r)[1] - sum(e["pf_admin"] for e in earlier))
        add = {k: sum(x[k] for x in rows) for k in ("gross", "pf", "pf_own", "esi", "esi_own", "tds", "net")}
        own = add["pf_own"] + edli + admin + add["esi_own"]
        entries = [["Expense: Salaries", None, add["gross"]], ["Expense: Employer PF and ESI", None, own]] + [["Staff", x["party_id"], -x["net"]] for x in rows]
        entries += [["PF payable", None, -(add["pf"] + add["pf_own"] + edli + admin)], ["ESI payable", None, -(add["esi"] + add["esi_own"])], ["TDS payable", None, -add["tds"]]]
        co = b.cfg["company"]
        details = {"party": None, "note": f"Salaries for {gst.month(d['month'])}", "month": d["month"], "full_days": pay.full_days(d["month"], r), "people": rows, "pf_charges": edli + admin, "pf_admin": admin, "none": none, "company": {k: co[k] for k in ("name", "address")}}
        return {"type": "salary", "date": d["date"], "party_id": None, "bill_no": "", "lines": [], "entries": [e for e in entries if e[2]], "total": add["gross"] + own, "details": details}, warn, block

    def salaries(self, month):
        """Salary entries of a month that still count."""
        return self.b.all(f"SELECT * FROM vouchers v WHERE type='salary' AND json_extract(details,'$.month')=? AND {NOT_REVERSED} ORDER BY id", month)

    def _can_return(self, old):
        """{line id: (line, quantity not yet returned)} for one invoice or bill."""
        back = {}
        for r in self.b.all("SELECT details FROM vouchers WHERE against=?", old["id"]):
            for k, q in json.loads(r["details"])["returned"].items():
                back[k] = back.get(k, 0) + Decimal(q)
        return {r["id"]: (r, Decimal(abs(r["moved"])) / 1000 - back.get(str(r["id"]), 0)) for r in self.b.all("SELECT * FROM lines WHERE voucher_id=? ORDER BY id", old["id"])}

    def _build_reversal(self, d):
        """Undoes a whole entry, or for an invoice or bill takes back part of the goods."""
        old = self.b.one("SELECT * FROM vouchers WHERE id=?", d["voucher_id"])
        kind = {"sale": "credit_note", "purchase": "debit_note"}.get(old["type"], "reversal")
        block, warn, was = [], [], json.loads(old["details"])
        if old["reverses"] or old["against"]:
            block.append("This entry is itself a correction. Make a fresh entry instead.")
        if kind == "reversal" and self.b.one("SELECT 1 FROM bank_matches WHERE voucher_id=?", old["id"]):
            warn.append("This entry is matched with the bank statement. Its row there will be open again.")
        rest = [json.loads(v["details"]) for v in self.salaries(was["month"]) if v["id"] != old["id"]] if old["type"] == "salary" else []
        short = pay.pf_charges([p for e in rest for p in e["people"]], self.b.rules)[1] - sum(e["pf_admin"] for e in rest)
        if short > 0:
            warn.append(f"The PF charge for {gst.month(was['month'])} will be Rs {gst.show(short)} too low for the workers who stay. It is put right when you next enter pay for that month.")
        if self.b.one("SELECT 1 FROM vouchers WHERE reverses=?", old["id"]):
            block.append(f"{old['number']} is already reversed.")
        if d["date"] < old["date"]:
            block.append(f"{old['number']} is dated {gst.day(old['date'])}. This can't be dated before it.")
        item_names = {r["id"]: r["name"] for r in self.b.all("SELECT id,name FROM items")}
        rows, left = self.b.all("SELECT * FROM lines WHERE voucher_id=? ORDER BY id", old["id"]), self._can_return(old)
        some = d.get("qty") or {}
        whole = not some or all(Decimal(some[str(r["id"])]) * 1000 == abs(r["moved"]) for r in rows)
        details = {**was, "reason": d["reason"], "against": {"number": old["number"], "date": old["date"]}}
        lines, entries, after = [], [], 0
        for r in rows:
            full = Decimal(abs(r["moved"])) / 1000
            qty = Decimal(some.get(str(r["id"]), full))

            def part(k, q): return int((r[k] * q / full).quantize(Decimal(1), ROUND_HALF_UP))
            before = full - left[r["id"]][1]  # rounded on the running total, so that many part returns add up to the original exactly
            after += sum(part(k, before + qty) for k in ("taxable", "cgst", "sgst", "igst"))
            if qty > left[r["id"]][1]:
                block.append(f"Only {left[r['id']][1].normalize():f} {r['unit']} of {item_names[r['item_id']]} can still be returned.")
            if qty:
                share = {k: part(k, before) - part(k, before + qty) for k in ("taxable", "cgst", "sgst", "igst")}
                lines.append({**{k: r[k] for k in ("item_id", "hsn", "unit", "price", "rate", "discount")}, "name": item_names[r["item_id"]], "qty": format(qty, "f"),
                              "moved": int(qty * 1000) * (-1 if r["moved"] > 0 else 1), **share})
        if whole:
            total = old["total"]
            entries = [[r["account"], r["party_id"], -r["amount"]] for r in self.b.all("SELECT * FROM entries WHERE voucher_id=? ORDER BY id", old["id"])]
        else:
            sums = {k: -sum(ln[k] for ln in lines) for k in ("taxable", "cgst", "sgst", "igst")}
            exact = sum(sums.values())
            earlier = self.b.one("SELECT COALESCE(SUM(total),0) s FROM vouchers WHERE against=?", old["id"])["s"]
            everything = all(Decimal(some[str(k)]) == q for k, (_, q) in left.items())
            upto = old["total"] if everything else min(old["total"], after + gst.round_off(after, self.b.cfg["round_invoice_to_rupee"]))
            total, sign = max(upto - earlier, 0), 1 if kind == "credit_note" else -1
            off = total - exact
            side, book, who = ("Output", "Sales", "Debtors") if kind == "credit_note" else ("Input", "Purchases", "Creditors")
            entries = [[who, old["party_id"], -sign * total], [book, None, sign * sums["taxable"]]] + [[f"{side} {k.upper()}", None, sign * sums[k]] for k in ("cgst", "sgst", "igst") if sums[k]]
            entries += [["Round off", None, sign * off]] if off else []
            details.update(sums=sums, round_off=off, returned={k: q for k, q in some.items() if Decimal(q)})
            if not lines:
                block.append("Enter how much came back.")
        year, months = int(old["date"][:4]) - (old["date"][5:7] < "04"), 3 + self.b.rules["credit_note_months"]
        ends = dt.date(year + 1 + months // 12, months % 12 + 1, 1)
        if kind == "credit_note" and any(r["cgst"] + r["sgst"] + r["igst"] for r in rows) and d["date"] >= str(ends):
            warn.append(f"The last day to lower the GST of this invoice was {gst.day(str(ends - dt.timedelta(days=1)))}. Ask your CA before you confirm.")
        if kind == "debit_note":
            back = {}
            for r in rows:
                if not r["hsn"].startswith("99"):
                    back[r["item_id"]] = back.get(r["item_id"], 0) + Decimal(some.get(str(r["id"]), abs(r["moved"]) / Decimal(1000)))
            warn += [f"This leaves less than zero {item_names[i]} in stock, because some of it is already sold." for i, q in back.items() if q and self.b.stock(i) < q]
        v = {"type": kind, "date": d["date"], "party_id": old["party_id"], "bill_no": old["bill_no"], "reverses": old["id"] if whole else None, "against": None if whole else old["id"],
             "total": total, "lines": lines, "entries": entries, "details": details}
        return v, warn, block

    def preview(self, d):
        v, warn, block = self.build(d)
        seen = self._hash([v, warn])
        party, det = v["details"]["party"], v["details"]
        name = title(v, det)
        rows = [["Type", name], ["Date", gst.day(v["date"])]]
        if party:
            rows.append(["Name", party["name"] + (f" · GSTIN {party['gstin']}" if party["gstin"] else " · not registered")])
        if party and party["address"] and v["type"] in ("sale", "purchase"):
            rows.append(["Address", party["address"]])
        if d["kind"] == "sale":
            rows += [["Deliver to", det["ship_to"]]] if det["ship_to"] else []
            rows.append(["Place of supply", f"{det['place_of_supply']} {gst.STATES[det['place_of_supply']]}"])
        if d["kind"] == "purchase":
            rows.append(["Vendor's bill", d["bill_no"]])
        if det.get("gst_mode"):
            rows.append(["Prices", GST_MODES[det["gst_mode"]]])
        if d["kind"] == "reverse":
            rows += [["Reverses", f"{det['against']['number']} of {gst.day(det['against']['date'])}"], ["Reason", det["reason"]]]
        if det.get("account"):
            rows.append(["Into" if v["type"] == "receipt" else "Account", det["account"]])
        if d["kind"] == "journal":
            rows += [["To", d["debit"]], ["From", d["credit"]]]
        if det.get("category"):
            rows.append(["Category", det["category"]])
        if det.get("note"):
            rows.append(["Note", det["note"]])
        if "sums" in det:
            rows += [["Discount", f"{d['discount']}%"]] if d.get("discount") else []
            rows += [["Taxable value", "Rs " + gst.show(det["sums"]["taxable"])]]
            rows += [[k.upper(), "Rs " + gst.show(det["sums"][k])] for k in ("cgst", "sgst", "igst") if det["sums"][k]]
            rows += [["Round off", "Rs " + gst.show(det["round_off"])]] if det["round_off"] else []
        if det.get("due") and d["kind"] != "reverse":
            rows.append(["Due by", gst.day(det["due"])])
        if d["kind"] == "salary":
            both = {k: sum(p[k] + p.get(k + "_own", 0) for p in det["people"]) for k in ("net", "pf", "esi", "tds")}
            rows += [["To pay your staff", "Rs " + gst.show(both["net"])]] + [[k, "Rs " + gst.show(n)] for k, n in (("PF, both shares and charges", both["pf"] + det["pf_charges"]), ("ESI, both shares", both["esi"]), ("TDS", both["tds"])) if n]
        elif d["kind"] in ("receipt", "payment") and v["entries"][-1][0] == "Staff":
            due, paid = -self.b.balance("Staff", d["party_id"]), v["entries"][-1][2]
            rows.append(["Pay owed now", "Rs " + gst.show(due)] if due > 0 else ["Advance taken so far", "Rs " + gst.show(-due)])
            rows.append(["After this", (f"Rs {gst.show(due - paid)} still to pay" if due > paid else f"Rs {gst.show(paid - due)} taken as an advance" if paid > due else "Nothing due")])
        elif [d["kind"], v["entries"][-1][0]] in (["receipt", "Creditors"], ["payment", "Debtors"]):
            account = v["entries"][-1][0]
            rows.append(["Money back", f"{'They owe you' if account == 'Creditors' else 'You owe them'} Rs {gst.show(abs(self.b.balance(account, d['party_id'])))} from a return or an advance"])
        elif d["kind"] in ("receipt", "payment"):
            left = v["total"]
            for number, _, due in self.b.open_bills("sale" if d["kind"] == "receipt" else "purchase", d["party_id"]):
                if left <= 0:
                    break
                rows.append([f"Settles {number}", f"Rs {gst.show(min(left, due))} of Rs {gst.show(due)}"])
                left -= due
            if left > 0:
                rows.append(["Left over, kept as advance", "Rs " + gst.show(left)])
        if d["kind"] == "opening":
            people = {r["party_id"]: r["name"] for r in d["rows"]["parties"]}
            rows += [[people.get(p, a) if p else a, f"Rs {gst.show(abs(n))}" + ({"Debtors": " owed to you", "Creditors": " you owe", "Staff": " taken as an advance" if n > 0 else " pay due"}.get(a, " overdrawn" if n < 0 and a in self.b.cfg["bank_accounts"] else ""))] for a, p, n in v["entries"] if a not in ("Stock", "Opening balance")]
        if d["kind"] == "purchase" and not d["bill_total"]:
            warn.append("Compare the total with the paper bill, or type the printed total to check it.")
        lines = [[ln["name"], ln["hsn"], f"{Decimal(ln['qty']).normalize():f} {ln['unit']}", gst.price(ln["price"]), ln["rate"] + "%", gst.show(abs(ln["taxable"]))] for ln in v["lines"]]
        people = [[p["name"], pay_line(p), gst.show(p["net"])] for p in det.get("people", [])] if d["kind"] == "salary" else []
        return {"title": name, "total": gst.show(v["total"]), "rows": rows, "lines": lines, "people": people, "edits": self._edits(d, v), "warnings": list(dict.fromkeys(warn)), "blocked": block,
                "entries": [[a, gst.show(n) if n > 0 else "", gst.show(-n) if n < 0 else ""] for a, _, n in v["entries"]], "hash": seen}

    def _edits(self, d, v):
        kind = d["kind"]
        out = [field("date", "Bill date" if kind == "purchase" else "Date", d["date"])]
        if kind == "reverse":
            names_ = {r["id"]: r["name"] for r in self.b.all("SELECT id,name FROM items")}
            lines = {str(r["id"]): r for r in self.b.all("SELECT * FROM lines WHERE voucher_id=?", d["voucher_id"])}
            return out + [field(f"back:{k}", f"{names_[lines[k]['item_id']]} coming back, {lines[k]['unit']}", q) for k, q in (d.get("qty") or {}).items()]
        if kind == "opening":
            return out
        if kind == "salary":
            for i, x in enumerate(d["rows"]):
                out += [field(f"{k}:{i}", label, x[k], group=self.b.staff(x["id"])["name"]) for k, label in (("days", "Days paid"), ("extra", "Extra pay"), ("tds", "TDS kept back"))]
            return out
        if d["party_id"]:
            out.append(field("party", "Name", self._party(d)["name"], suggest="parties"))
        if kind == "journal":
            return out + [field("debit", "To", d["debit"], options=names(self._accounts())), field("credit", "From", d["credit"], options=names(self._accounts())),
                          field("amount", "Amount", d["amount"]), field("note", "Note", d["note"], required=False)]
        if kind not in ("sale", "purchase"):
            out += [field("purpose", "What it is for", d["purpose"], options=PURPOSES)] if self._two_accounts(d) else []
            out += [field("amount", "Amount", d["amount"]), field("account", "Account", d["account"], options=names(self.b.money_accounts()))]
            return out + ([field("category", "Category", d["category"], options=names(self.b.cfg["expense_categories"]))] if kind == "expense" else []) + [field("note", "Note", d["note"], required=False)]
        saved = self._party(d)
        for i, it in enumerate(d["items"]):
            name, unit = v["lines"][i]["name"], v["lines"][i]["unit"]
            out += [field(f"item:{i}", "Item", name, suggest="items"), field(f"qty:{i}", f"Quantity, {unit}", it["qty"]), field(f"price:{i}", f"Price per {unit}", it["price"])]
        out += [field("discount", "Discount %", d["discount"], required=False), field("gst_mode", "GST in the price", d["gst_mode"], options=gst_modes(kind))]
        if kind == "sale":
            out += [field("ship_to", "Deliver to, if different", d["ship_to"], required=False), field("supply_state", "Place of supply", v["details"]["place_of_supply"], options=state_options())]
        else:
            out += [field("bill_no", "Bill number", d["bill_no"]), field("bill_total", "Total printed on the bill", d["bill_total"], required=False)]
        out += [field("gstin", "GSTIN", saved["gstin"], required=False, group=LATER), field("state_code", "State", saved["state_code"], options=state_options(), group=LATER),
                field("address", "Address", saved["address"] or d["address"], required=kind == "sale", group=LATER)]
        for i, it in enumerate(d["items"]):
            tax, more = self.b.tax_of(it["item_id"], d["date"]), f", {v['lines'][i]['name']}" if len(d["items"]) > 1 else ""
            out += [field(f"hsn:{i}", f"HSN{more}", tax["hsn"], group=LATER), field(f"rate:{i}", f"GST %{more}", tax["rate"], group=LATER)]
        return out

    @staticmethod
    def _hash(v):
        return hashlib.sha256(json.dumps(v, sort_keys=True, ensure_ascii=False).encode()).hexdigest()

    def confirm(self, draft_id, seen_hash):
        """Posts exactly what was on screen, once. A second confirm changes nothing."""
        self.b.db.execute("BEGIN IMMEDIATE")
        try:
            r, d = self.load(draft_id)
            if r["status"] == "cancelled":
                raise Refused("This entry was cancelled")
            if r["status"] == "open":
                if self.next_question(d):
                    raise Refused("Something still needs an answer")
                v, warn, block = self.build(d)
                if block:
                    raise Refused(" ".join(block))
                if self._hash([v, warn]) != seen_hash:
                    raise Refused("The entry changed since you looked. Please check the new preview.")
                if d.get("address") and d["party_id"] and not self._party(d)["address"]:
                    self.b.update_party(d["party_id"], address=d["address"])
                vid = self.b.post(draft_id, v)
                if d.get("bank_row"):
                    bank.settle(self.b, d["bank_row"], vid)
                self._keep_sample(r["message"], d)
                self.save(draft_id, d)
                self.b.db.execute("UPDATE drafts SET status='posted' WHERE id=?", (draft_id,))
            self.b.db.execute("COMMIT")
        except BaseException:
            self.b.db.execute("ROLLBACK")
            raise

    def _keep_sample(self, message, d):
        """A message the model read wrongly becomes a test: python modelcheck/run.py mine"""
        read = d.get("read")
        if not read:
            return
        text = f" {norm(message)} "
        right = dict(read)
        if d["party_id"] and f" {norm(self._party(d)['name'])} " in text:
            right["party"] = self._party(d)["name"]
        if d["kind"] in ("receipt", "payment", "expense"):
            right["amount"] = d["amount"]
        elif not d["notes"]:  # with a converted unit the numbers are no longer the ones in the message
            right["items"] = [{"name": i["text"] if f" {norm(i['text'])} " in text else "", "qty": i["qty"], "price": i["price"]} for i in d["items"]]
        said = set(re.findall(r"\d+(?:\.\d+)?", message.replace(",", "")))
        if right != read and all(x in said or not x for i in right["items"] for x in (i["qty"], i["price"])) and (not right["amount"] or right["amount"] in said):
            self.b.db.execute("INSERT INTO samples(at,message,fields) VALUES(?,?,?) ON CONFLICT(message) DO UPDATE SET fields=excluded.fields", (now(), message, json.dumps(right, ensure_ascii=False)))
