"""Local web page and API. Run: python app.py   Then open http://127.0.0.1:8010"""
import calendar
import contextlib
import copy
import csv
import datetime as dt
import hashlib
import io
import json
import os
import re
import sqlite3
import sys
import tempfile
import threading
import traceback
import uuid
import webbrowser
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import bank
import bill
import gst
import invoice
import nlu
import pack
import pay
import rates
import reports
import scan
import statement
import xlsx
from books import NOT_REVERSED, PAYROLL, Books, norm, picture_kind
from flow import TITLES, Flow, Refused, title
from gst import day
from settings import Settings
from transfers import NAMES, Transfers
from web import Web

ROOT = os.path.dirname(os.path.abspath(__file__))
KINDS = {"sale": "I'm selling (invoice)", "purchase": "I'm buying (vendor's bill)", "receipt": "I received money", "payment": "I paid someone", "expense": "An expense", "journal": "Moving my own money"}
HELP = ("I didn't understand that. Try “Invoice to Galaxy Traders for 5 bags cement @ 400 plus GST”, “Received 10000 from Galaxy Traders”, "
        "“Spent 300 on tea, cash” or “Show stock”.")
MIME = {"jpg": "image/jpeg", "png": "image/png", "pdf": "application/pdf"}  # the only kinds of bill that are kept
STATIC = {"/page.css": "text/css", "/icons.svg": "image/svg+xml", "/mark.svg": "image/svg+xml", "/inter.woff2": "font/woff2", "/inter-ext.woff2": "font/woff2",
          **{f"/{n}.js": "text/javascript" for n in ("page", "ui", "desk", "pages", "office", "bank", "scan", "staff", "print")}}


def period(text, today):
    t = text.lower()
    if re.search(r"\b(today|aaj)\b", t):
        return today, today, "today"
    if re.search(r"\b(yesterday|kal)\b", t):
        return today - dt.timedelta(days=1), today - dt.timedelta(days=1), "yesterday"
    year = dt.date(today.year - (today.month < 4), 4, 1)
    if re.search(r"\b(last year|pichhl?e saal)\b", t):
        return year.replace(year=year.year - 1), year - dt.timedelta(days=1), "last financial year"
    if re.search(r"\b(this year|is saal|year|saal)\b", t):
        return year, today, "this financial year"
    first = today.replace(day=1)
    if re.search(r"\b(last month|pichhl?e mahin\w*)\b", t):
        first = (first - dt.timedelta(days=1)).replace(day=1)
    m = re.search(rf"\b{nlu._MONTH}\b", t)
    if m:
        month = nlu._MONTHS.index(m.group(1)[:3]) + 1
        first = dt.date(today.year - (month > today.month), month, 1)
    return first, first.replace(day=calendar.monthrange(first.year, first.month)[1]), first.strftime("%B %Y")


def cell(kind, v):
    """One report value as text."""
    if v is None or v == "":
        return ""
    if kind == "money":
        return gst.show(v)
    if kind == "qty":
        return format(Decimal(v).normalize(), "f")
    if kind == "date":
        return day(v)
    return str(v)


def table(report):
    """A report with every value as text, ready for the page."""
    def text(cols, row):
        return [cell(k, v) for (_, k), v in zip(cols, row)]
    return {**report, "sections": [{**s, "rows": [text(s["columns"], r) for r in s["rows"]], "total": text(s["columns"], s["total"]) if s["total"] else None} for s in report["sections"]]}


class App:
    def __init__(self, cfg=None, root=ROOT, ask=nlu.understand, settings=None):
        self.root, self.ask, self.settings, self.lock, self.sending = root, ask, settings, threading.Lock(), 0
        self.no_backup, self.files = "", {}  # the last bill and the last statement from the page
        self.open(cfg or settings.cfg())

    def open(self, cfg):
        books = Books(cfg, self.root)
        if hasattr(self, "books") and not self.sending:  # a transfer that is still running finishes in the books it started in
            self.books.db.close()
        self.cfg, self.books, self.flow = cfg, books, Flow(books)
        self.transfers = Transfers(books, cfg.get("transfers", {}), self.lock)
        self.web = Web(cfg.get("web", {"on": True}), self.root)

    def same(self, company):
        """Stops a request from a tab that still shows another company. The caller holds the lock."""
        if company and self.settings and company != self.settings.data["current"]:
            raise Refused("Another company is open now, so nothing was done. Reload this page and try again.")

    @contextlib.contextmanager
    def program(self, target, company=""):
        """The open company's transfers. They keep their books, even if the user opens another company before they are done."""
        if target not in NAMES:
            raise Refused("No such program")
        with self.lock:
            self.same(company)
            t, self.sending = self.transfers, self.sending + 1
        try:
            yield t
        finally:
            with self.lock:
                self.sending -= 1

    # ---- chat
    def report(self, f, message, today):
        """Answers to questions. All figures come from the books, never from the model."""
        b, kind = self.books, f["intent"]
        start, end, label = period(message, today)

        def rs(n): return "Rs " + gst.show(n)
        if kind == "stock":
            want = [b.find("items", i["name"]) for i in f["items"]]
            ids = {r["id"] for exact, near in want for r in ([exact] if exact else near)}
            rows = [[r["name"], f"{b.stock(r['id']).normalize():f} {r['unit']}"] for r in b.all("SELECT * FROM items ORDER BY name") if not ids or r["id"] in ids]
            note = "" if ids or not f["items"] else f" I have no item called “{f['items'][0]['name']}”, so here is everything."
            return {"text": ("Stock now." if rows else "No items saved yet.") + note, "rows": rows, "go": "items"}
        if kind in ("receivables", "payables"):
            rows = b.party_balances("Debtors", 1) if kind == "receivables" else b.party_balances("Creditors", -1)
            due, adv = [r for r in rows if r[1] > 0], [r for r in rows if r[1] < 0]
            text = f"{'Owed to you' if kind == 'receivables' else 'You owe'}: {rs(sum(r[1] for r in due))}"
            return {"text": text, "rows": [[n, rs(p)] for n, p in due] + [[f"{n} (advance)", rs(-p)] for n, p in adv], "go": f"reports/{kind}"}
        if kind == "sales_report":
            n, net, tax = b.sales(start, end)
            return {"text": f"Sales, {label}: {n} invoice{'s' * (n != 1)}", "rows": [["Before GST, less returns", rs(net)], ["GST charged", rs(tax)]], "go": "reports/sales_register"}
        if kind == "balances":
            return {"text": "Cash and bank now", "rows": [[a, rs(b.balance(a))] for a in b.money_accounts()], "go": "reports/cash_book"}
        if kind == "ledger":
            text = f" {norm(message)} "
            hit = max((r for r in b.all("SELECT * FROM parties") if f" {r['norm']} " in text), key=lambda r: len(r["norm"]), default=None)
            if not hit:
                left = re.sub(r"\b(show|statement|ledger|hisaab|hisab|khata|account|of|for|ka|ki|ke|dikhao|batao|me|the)\b", " ", norm(message))
                near = b.find("parties", left)[1] if left.strip() else []
                return {"text": "Whose statement? Open one of these, or type the full name." if near else "Type the full name, such as “statement of Galaxy Traders”.", "rows": [[r["name"], ""] for r in near], "go": "parties"}
            where = ("Staff",) if b.staff(hit["id"]) and b.balance("Staff", hit["id"]) else ("Debtors", "Creditors")
            total = sum(b.balance(a, hit["id"]) for a in where)
            who = "owes you" if total > 0 else "is owed by you" if total < 0 else "has nothing due"
            return {"text": f"{hit['name']} {who}" + (f": {rs(abs(total))}" if total else ""), "rows": [[f"{day(r['date'])} {TITLES[r['type']]}", rs(r["amount"])] for r in b.ledger(hit["id"], where)[-6:]], "go": f"{'staff' if where[0] == 'Staff' else 'parties'}/{hit['id']}"}
        if kind in ("profit", "expense_report", "gst_report"):
            key = {"profit": "profit_loss", "expense_report": "expenses", "gst_report": "gst_summary"}[kind]
            r = reports.run(b, key, str(start), str(end))
            s = r["sections"][0]
            rows = [[x for x in (cell(k, v) for (_, k), v in zip(s["columns"], row)) if x] for row in s["rows"] + ([s["total"]] if s["total"] else [])]
            return {"text": f"{r['title']}, {label}", "rows": [[x[0], x[-1]] for x in rows if len(x) > 1], "go": f"reports/{key}"}
        if kind == "due_dates":
            r = b.rules
            rows = [[f"{n} for {m}", day(str(d))] for n, d, m in gst.due_dates(today, r["gstr1_due_day"], r["gstr3b_due_day"])]
            return {"text": "These dates are from your settings.", "rows": rows}
        if kind == "hsn_lookup":
            saved = [(r, b.tax_of(r["id"], today)) for i in f["items"] for e, near in [b.find("items", i["name"])] for r in ([e] if e else near)]
            rows = [[r["name"], f"HSN {t['hsn']}, {t['rate']}%, {t['ca_note'] or 'CA to confirm'}"] for r, t in saved if t]
            words = f["items"][0]["name"] if f["items"] else ""
            return {"text": "Saved in your books." if rows else "Nothing is saved for this yet.", "rows": rows, "lookup": words}
        return {"text": HELP, "rows": []}

    def chat(self, message, today, kind="", company=""):
        message = message.strip()[:500]
        if not message:
            raise Refused("Type a message first")
        if kind and kind not in KINDS:
            raise Refused("Please pick one of the choices")
        with self.lock:
            self.same(company)
            books = self.books.path
            workers = self.books.all("SELECT p.id, p.name, s.left_on FROM staff s JOIN parties p ON p.id=s.party_id ORDER BY p.name")
            last = str(today.replace(day=1) - dt.timedelta(days=1))[:7]
            workers = [w for w in workers if not w["left_on"] or w["left_on"][:7] >= last or self.books.balance("Staff", w["id"])]  # who left long ago and is owed nothing is a stranger again
            staff, cfg = {r["name"]: -self.books.balance("Staff", r["id"]) for r in workers}, self.cfg  # with those who left: their last pay often comes after that
            pay_words = bool(staff) and re.search(r"\b(salar(?:y|ies)|payroll|tankh?w?ah?|pagaa?r)\b", message.lower())
            if pay_words and not re.search(r"\d", message):
                return {"report": {"text": "Pay owed to your staff now. Each month's pay is entered on the Staff page.", "rows": [[n, "Rs " + gst.show(p)] if p >= 0 else [f"{n} (advance)", "Rs " + gst.show(-p)] for n, p in staff.items() if p or n in [w["name"] for w in workers if not w["left_on"]]], "go": "staff"}}
            card = None if kind else self.waiting()
            if card and not nlu.cue_intent(nlu.normalise(message)):
                q = card["question"]
                if message.lower() in ("cancel", "stop", "rehne do"):
                    self.flow.cancel(card["draft"])
                    return {"card": self.flow.card(card["draft"])}
                hit = [c[0] for c in q["choices"] if message.lower() in (c[0].lower(), c[1].lower())]
                if hit:
                    self.flow.answer(card["draft"], q["ask"], {"choice": hit[0]})
                elif len(q["fields"]) == 1:
                    self.flow.answer(card["draft"], q["ask"], {"fields": {q["fields"][0]["name"]: message}})
                else:
                    raise Refused("Please use the boxes or buttons in the question above, or type “cancel”.")
                return {"card": self.flow.card(card["draft"])}
            if staff:
                cfg = {**cfg, "other_accounts": {**cfg["other_accounts"], **dict.fromkeys(PAYROLL, "liability")}}
        try:
            f = self.ask(message, cfg, today, kind)
        except nlu.ModelError as e:
            raise Refused(str(e))
        except (ValueError, KeyError, TypeError, AttributeError):
            raise Refused("The AI model gave an unusable reply. Please try again or reword it.")
        if f["intent"] == "unsure":
            return {"choose": {"message": message, "text": "I'm not sure what kind of entry this is. Which one?", "choices": [[k, t] for k, t in KINDS.items()]}}
        with self.lock:
            if self.books.path != books:
                raise Refused("Another company was opened while your message was being read, so nothing was entered. Please send it again.")
            if f["intent"] == "expense" and not kind and (pay_words or self.known_party(message) in staff and re.search(r"\b(wages|mazdoori|advance)\b", message.lower())):
                f = {**f, "intent": "payment", "party": f.get("party") if f.get("party") in staff else ""}  # pay is not booked as an expense again: that was done with the month's salaries
            if f["intent"] in KINDS:
                known, read = self.known_party(message), f.get("party", "")
                f["party"] = read if f" {norm(known)} " in f" {norm(read)} " else known or read  # "Ali Mohammad" is not the saved "Ali": the usual question about names decides
                return {"card": self.flow.card(self.flow.start(message, f, today))}
            if f["intent"] in ("stock", "receivables", "payables", "unknown") and self.known_party(message) and not any(self.books.find("items", i["name"])[0] for i in f["items"]):
                f["intent"] = "ledger"  # "Noor Stores ka kitna baaki hai"
            return {"report": self.report(f, message, today)}

    def known_party(self, message):
        """A saved name that appears in the message beats the model's reading of it."""
        text = f" {norm(message)} "
        hits = [r["name"] for r in self.books.all("SELECT name, norm FROM parties") if f" {r['norm']} " in text]
        return max(hits, key=len, default="")

    def waiting(self):
        """The newest open entry, if it is waiting for an answer."""
        r = self.books.one("SELECT id FROM drafts WHERE status='open' ORDER BY id DESC LIMIT 1")
        card = self.flow.card(r["id"]) if r else None
        return card if card and "question" in card else None

    # ---- actions
    def api(self, path, body, today, company=""):
        """company: the one the page shows. The page sends it with everything, because another tab may have opened a different one."""
        if not isinstance(body, dict):
            raise Refused("Unknown request")
        if path == "/api/chat":
            return self.chat(str(body.get("message", "")), today, str(body.get("kind", "")), company)
        if path == "/api/transfer":
            return self.transfer(body, company)
        if path == "/api/notices":
            return self.notices()
        if path == "/api/statement":  # the same file again, with a password or with the columns the user pointed out
            return self.read_statement(body, today)
        if path == "/api/bill_again":  # the same bill, with its password
            return self.read_bill(body, today)
        with self.lock:
            self.same("" if path == "/api/company" else company)
            return getattr(self, "do_" + path.removeprefix("/api/"), self.unknown)(body, today)

    def unknown(self, body, today):
        raise Refused("Unknown request")

    def draft(self, body):
        return {"card": self.flow.card(int(body["draft"]))}

    def do_answer(self, body, today):
        self.flow.answer(int(body["draft"]), body["ask"], body)
        return self.draft(body)

    def do_edit(self, body, today):
        self.flow.edit(int(body["draft"]), body["changes"])
        return self.draft(body)

    def do_confirm(self, body, today):
        try:
            self.flow.confirm(int(body["draft"]), body["hash"])
        except Refused as e:  # the books changed meanwhile: show the new preview, or Confirm would fail for ever
            out = self.draft(body)
            if "question" in out["card"]:  # such as: the stock is gone now, sell anyway?
                return out
            if "preview" not in out["card"]:
                raise
            if not out["card"]["preview"]["blocked"]:  # a block already says why
                out["card"]["preview"]["warnings"].insert(0, str(e))
            return out
        return self.draft(body)

    def do_cancel(self, body, today):
        self.flow.cancel(int(body["draft"]))
        return self.draft(body)

    def do_remember(self, body, today):
        self.flow.accept_offer(int(body["draft"]), int(body["index"]))
        return self.draft(body)

    def do_reverse(self, body, today):
        return {"card": self.flow.card(self.flow.start_reversal(int(body["voucher"]), str(body.get("reason", "")), today))}

    def do_new(self, body, today):
        """An entry typed into the form. It goes through the same questions, checks and preview as a message."""
        f = {**body["fields"], "picture": self.kept(body["fields"].get("file"))}
        return {"card": self.flow.card(self.flow.start("Typed: " + KINDS.get(f.get("intent"), "entry"), f, today, typed=True))}

    def do_staff(self, body, today):
        """Saves a worker's name and pay."""
        f, pid = {k: str(v).strip() if not isinstance(v, bool) else v for k, v in body["staff"].items()}, body.get("id")
        b, amount = self.books, gst.paise(gst.dec(f["pay"] or "0", 2))
        if not norm(f["name"]) or not 0 < amount <= 10 ** 9 or f["per"] not in ("month", "day"):
            raise Refused("Please fill in the name and the pay")
        dates = {k: f.get(k) and str(dt.date.fromisoformat(f[k])) for k in ("joined", "left_on")}
        if not dates["joined"]:
            raise Refused("Please fill in the date they joined")
        if dates["left_on"] and dates["left_on"] < dates["joined"]:
            raise Refused("The last day is before the day they joined")
        same = b.find("parties", f["name"])[0]
        if same and same["id"] != pid:
            if b.staff(same["id"]):
                raise Refused(f"“{same['name']}” is already on your staff list")
            if pid or not body.get("same"):
                if pid:
                    raise Refused(f"“{same['name']}” is already saved")
                return {"same": same["name"]}
        b.db.execute("BEGIN IMMEDIATE")
        try:
            if pid:
                if not b.staff(int(pid)):
                    raise Refused("No such worker")
                self.flow.edit_party(int(pid), {"name": f["name"]})
            else:
                pid = same["id"] if same else b.add_party(f["name"], self.cfg["company"]["state_code"])
            b.save_staff(int(pid), {"pay": amount, "per": f["per"], **{k: f.get(k, "")[:120] for k in ("job", "uan", "esi_no", "relative", "bank")}, "joined": dates["joined"], "left_on": dates["left_on"] or "", "pf": int(f.get("pf") is True), "esi": int(f.get("esi") is True)})
            b.db.execute("COMMIT")
        except BaseException:
            b.db.execute("ROLLBACK")
            raise
        return {"id": int(pid)}

    def do_salary(self, body, today):
        return {"card": self.flow.card(self.flow.start_salary(str(body["month"]), body["rows"], today))}

    # ---- bank matching
    def upload(self, what, name, data, password, company, today):
        """A file from the page. It is kept in memory until the user has looked at what was read from it."""
        with self.lock:
            self.same(company)
            self.files[what] = {"books": self.books.path, "id": uuid.uuid4().hex, "name": os.path.basename(name.replace("\\", "/"))[:120] or "file", "data": data, "password": password}
        return (self.read_bill if what == "bill" else self.read_statement)({"file": self.files[what]["id"]}, today)

    def held(self, what, file):
        """The uploaded file the page speaks of. A bill read for one company never goes into the books of another."""
        f = self.files.get(what)
        if not f or f["id"] != file or f["books"] != self.books.path:
            raise Refused("Please choose the file again")
        return f

    def read_bill(self, body, today):
        """Reads a vendor's bill. Nothing is saved: the page shows what was read beside the picture, and the user corrects it."""
        f = self.held("bill", body.get("file"))
        kind = picture_kind(f["data"])
        if not kind:
            raise Refused("Please choose a photo (JPG or PNG) or a PDF")
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "bill." + kind)
            with open(path, "wb") as out:
                out.write(f["data"])
            got = scan.run(path, folder, 10, str(body.get("password") or f["password"]))
            if got.get("password"):
                return {"file": f["id"], "name": f["name"], "text": got["error"], "locked": True}
            if "error" in got and kind == "pdf":
                raise Refused(got["error"])
            pages = got.get("pages") or [{"width": 0, "height": 0, "words": [], "picture": ""}]  # it can still be typed in beside the photo
            f["pages"] = [("png", open(os.path.join(folder, p["picture"]), "rb").read()) if p["picture"] else (kind, f["data"]) for p in pages]
        read = bill.read(pages, self.cfg["company"]["gstin"])
        with self.lock:
            known = read["vendor_gstin"] and self.books.one("SELECT name FROM parties WHERE gstin=?", read["vendor_gstin"])
            seen = self.books.one(f"SELECT id, number FROM vouchers v WHERE instr(details, ?) AND {NOT_REVERSED}", hashlib.sha256(f["data"]).hexdigest())
        for i in read["items"]:
            i["unit"] = gst.unit(i["unit"])
        return {"file": f["id"], "name": f["name"], "photo": kind != "pdf", "pages": [[p["width"], p["height"]] for p in pages], "bill": {**read, "vendor": known["name"] if known else read["vendor"], "problems": ([got["error"]] if "error" in got else []) + read["problems"][:12]},
                "known": bool(known), "seen": seen and dict(seen)}

    def picture(self, file, n):
        """A page of the bill now being checked."""
        f = self.files.get("bill")
        return f and f["id"] == file and f.get("pages") and n < len(f["pages"]) and (MIME[f["pages"][n][0]], f["pages"][n][1])

    def saved_picture(self, voucher):
        with self.lock:
            r = self.books.one("SELECT details FROM vouchers WHERE id=?", voucher)
            name = r and json.loads(r["details"]).get("picture")
            path = name and os.path.join(self.books.pictures, name)
        if not name or not os.path.isfile(path):
            return None if not name else (404, {"error": f"The picture isn't in the folder {os.path.dirname(path)}. Copy it back from your backup folder."})
        with open(path, "rb") as f:
            return 200, f.read(), MIME[name.rsplit(".", 1)[1]]

    def kept(self, file):
        """Saves the uploaded bill beside the books, once its entry is started."""
        if not file:
            return ""
        f = self.held("bill", file)
        if not f.get("pages"):
            raise Refused("Please choose the file again")
        return self.books.keep_picture(f["data"])

    def do_bill(self, body, today):
        f = {**body["fields"], "picture": self.kept(body["file"])}
        return {"card": self.flow.card(self.flow.start_bill(f, self.files["bill"]["name"], today))}

    def read_statement(self, body, today):
        f = self.held("statement", body.get("file"))
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "file")
            with open(path, "wb") as out:
                out.write(f["data"])
            try:
                f["read"] = statement.read(path, body.get("password") or f["password"], body.get("columns"))
            except statement.Unknown as e:
                return {"file": f["id"], "name": f["name"], "text": str(e), "table": e.table}
            except statement.Problem as e:
                if getattr(e, "password_needed", False):
                    return {"file": f["id"], "name": f["name"], "text": str(e), "locked": True}
                raise Refused(str(e))
        r = f["read"]
        if not r["rows"]:
            raise Refused("There are no payments in this statement")
        with self.lock:
            b, accounts = self.books, self.cfg["bank_accounts"]
            known = r["account"] and b.one("SELECT account FROM bank_rows WHERE number=?", r["account"])
            return {"file": f["id"], "name": f["name"], "number": r["account"], "rows": len(r["rows"]), "from": r["rows"][0]["date"], "to": r["rows"][-1]["date"], "in": sum(max(x["amount"], 0) for x in r["rows"]), "out": -sum(min(x["amount"], 0) for x in r["rows"]),
                    "closing": r["rows"][-1]["balance"], "checked": r["checked"], "problems": r["problems"][:20], "sample": r["rows"][:3] + r["rows"][3:][-3:], "account": known["account"] if known else accounts[0] if len(accounts) == 1 else "",
                    "new": {a: len(bank.fresh(b, a, r["rows"])) for a in accounts}, "other": {a: x["number"] for a in accounts for x in [b.one("SELECT number FROM bank_rows WHERE account=? AND number<>'' AND number<>?", a, r["account"])] if x and r["account"]}}

    def do_bank_add(self, body, today):
        f = self.held("statement", body.get("file"))
        if not f.get("read"):
            raise Refused("Please choose the file again")
        n = self.together(lambda: bank.add(self.books, str(body["account"]), f["read"], f["name"]))
        del self.files["statement"]
        return {"text": f"{n} new row{'s' * (n != 1)} added" if n else "Nothing new in this file"}

    def together(self, work):
        """Everything or nothing."""
        self.books.db.execute("BEGIN IMMEDIATE")
        try:
            out = work()
            self.books.db.execute("COMMIT")
            return out
        except BaseException:
            self.books.db.execute("ROLLBACK")
            raise

    def do_bank_match(self, body, today):
        """pairs: [[row, [entries]], ...], just as the page showed them"""
        seen = {}
        self.together(lambda: [bank.match(self.books, int(row), entries, seen) for row, entries in body["pairs"]])
        return {"text": f"{len(body['pairs'])} matched"}

    def do_bank_unmatch(self, body, today):
        self.together(lambda: bank.unmatch(self.books, int(body["row"])))
        return {}

    def do_bank_aside(self, body, today):
        if body.get("before"):
            self.together(lambda: bank.aside_before(self.books, str(body["account"]), str(dt.date.fromisoformat(body["before"]))))
            return {}
        self.together(lambda: bank.aside(self.books, [int(i) for i in body["rows"]], str(body.get("reason", "")).strip()[:120]))
        return {}

    def do_bank_remove(self, body, today):
        self.together(lambda: bank.remove(self.books, str(body["account"]), str(body["name"]), str(body["added"])))
        return {}

    def see_bank(self, q, today):
        b, accounts = self.books, self.cfg["bank_accounts"]
        a = q.get("account") if q.get("account") in accounts else next((x for x in accounts if b.one("SELECT 1 FROM bank_rows WHERE account=?", x)), accounts[0] if accounts else "")
        files = [dict(r) for r in b.all("SELECT file name, number, MIN(date) start, MAX(date) end, COUNT(*) rows, SUM(EXISTS(SELECT 1 FROM bank_matches m WHERE m.row_id=r.id)) matched, added FROM bank_rows r WHERE account=? GROUP BY file, added ORDER BY MAX(date) DESC, added DESC", a)]
        out = {"accounts": accounts, "account": a, "files": files}
        if not files:
            return out
        end = b.one("SELECT MAX(date) d FROM bank_rows WHERE account=?", a)["d"]
        r, found, first, most = bank.reconcile(b, a, end), bank.suggest(b, a), bank.first_day(b, a), 100000 if q.get("all") else 100
        n = b.one("SELECT SUM(aside<>'') aside, SUM(EXISTS(SELECT 1 FROM bank_matches m WHERE m.row_id=r.id)) matched FROM bank_rows r WHERE account=?", a)

        def row(x): return {k: x[k] for k in ("id", "date", "text", "ref", "amount", "balance")}
        out |= {"to": end, "first": first, "old": b.one("SELECT COUNT(*) n FROM bank_rows WHERE account=? AND date<?", a, first)["n"], "books": r["books"] - r.get("undone", 0), "bank": r["bank"], "gaps": bank.gaps(r["rows"])[:5],
                **{k: r.get(k) for k in ("start", "gap", "from")}, "waiting": r.get("waiting", [])[::-1][:most], "waiting_count": len(r.get("waiting", [])), "aside_count": n["aside"], "matched_count": n["matched"], "count": len(found), "sure": [[x["id"], [fits[0]["id"]]] for x, fits, sure in found if sure],
                "rows": [{**row(x), "fits": fits[:5], "sure": sure} for x, fits, sure in found[::-1][:most]],
                "aside": [{**row(x), "reason": x["aside"]} for x in b.all("SELECT * FROM bank_rows WHERE account=? AND aside<>'' ORDER BY date DESC, id DESC LIMIT ?", a, most)],
                "matched": [{**row(x), "numbers": x["numbers"], "entry": x["entry"]} for x in b.all("""SELECT r.*, GROUP_CONCAT(v.number, ', ') numbers, MIN(v.id) entry FROM bank_rows r JOIN bank_matches m ON m.row_id=r.id JOIN vouchers v ON v.id=m.voucher_id
                            WHERE r.account=? GROUP BY r.id ORDER BY r.date DESC, r.id DESC LIMIT ?""", a, most)]}
        return out

    def see_bank_guess(self, q, today):
        """The start of an entry for one row."""
        r = self.books.one("SELECT * FROM bank_rows WHERE id=?", int(q["row"]))
        return r and bank.guess(self.books, r)

    def see_bank_entries(self, q, today):
        """Open entries of an account around a day, to pick by hand."""
        day_ = dt.date.fromisoformat(q["date"])
        near = [e for e in bank.open_entries(self.books, q["account"]) if abs((dt.date.fromisoformat(e["date"]) - day_).days) <= bank.CHEQUE]
        return {"rows": sorted(near, key=lambda e: abs((dt.date.fromisoformat(e["date"]) - day_).days))[:200]}

    def do_opening(self, body, today):
        return {"card": self.flow.card(self.flow.start_opening(body["rows"], str(body["date"]), today))}

    def do_party(self, body, today):
        self.flow.edit_party(int(body["id"]), body["changes"])
        return {}

    def do_terms(self, body, today):
        """Days a customer has to pay. Used for the due date on later invoices."""
        days = str(body["days"]).strip()
        if days and not (days.isdigit() and int(days) <= 365):
            raise Refused("Days to pay must be from 0 to 365")
        rule = self.books.one("SELECT id FROM rules WHERE kind='terms' AND key=?", str(int(body["id"])))
        if days:
            self.books.save_rule("terms", str(int(body["id"])), int(days))
        elif rule:
            self.books.set_rule(rule["id"], "remove")
        return {}

    def do_tax(self, body, today):
        self.flow._set_tax(int(body["item"]), str(body["hsn"]).strip(), str(body["rate"]).strip(), str(dt.date.fromisoformat(body["from"])))
        return {}

    def do_ca_ok(self, body, today):
        self.books.ca_approve(int(body["item"]), str(body.get("note", "")))
        return {}

    def do_month(self, body, today):
        until = body["until"] and str(dt.date.fromisoformat(body["until"]))
        if until and until >= str(today):
            raise Refused("Only a month that has ended can be closed")
        self.books.lock(until, str(body.get("reason", "")))
        return {}

    def do_layout(self, body, today):
        layout = [{"key": str(s["key"]), "name": str(s["name"])[:31], "on": bool(s["on"])} for s in body["layout"]]
        pack.preview(self.books, str(today)[:7], layout)  # refuses anything unusable
        self.books.save_rule("pack", "layout", layout)
        return {}

    def do_rule(self, body, today):
        self.books.set_rule(int(body["id"]), str(body["action"]))
        return {}

    def do_check(self, body, today):
        c = {k: str(body.get(k, "")).strip()[:200] for k in ("entry", "when", "value", "text")}
        if c["entry"] not in ("any", *TITLES) or c["when"] not in CHECKS or not c["text"]:
            raise Refused("Please fill in when it applies and what to remind you of")
        if c["when"] == "above":
            c["value"] = format(gst.dec(c["value"], 2), "f")
        elif c["when"] not in ("always", "unregistered") and not c["value"]:
            raise Refused("Please fill in the name to look for")
        self.books.save_rule("check", norm(c["text"])[:80], c)
        return {}

    def do_settings(self, body, today):
        self.change(lambda: self.settings.save(body["changes"], self.books))
        return {}

    def do_company(self, body, today):
        self.change(lambda: self.settings.use(str(body["use"])) if "use" in body else self.settings.add_company(body["company"]))
        self.daily()
        return {}

    def change(self, how):
        """Settings that can't be opened are taken back, because the app would not start with them the next time."""
        old = copy.deepcopy(self.settings.data)
        try:
            how()
        except Exception:
            self.settings.data = old
            raise
        try:
            self.open(self.settings.cfg())
        except (Exception, SystemExit) as e:
            self.settings.data = old
            self.settings.write()
            raise Refused("Nothing was changed, because the books can't be opened with this. " + (str(e) if isinstance(e, SystemExit) else "A file is damaged or the disk is full."))

    def daily(self):
        """The day's copy. A backup folder that is missing or full must never keep the books closed, so the home page says it instead."""
        self.no_backup = ""
        try:
            self.books.backup()
        except (OSError, sqlite3.Error) as e:
            self.no_backup = f"No backup was made today. Check the folder {self.books.backup_dir}"
            print(f"{self.no_backup} ({e})")

    def do_backup(self, body, today):
        try:
            return {"text": f"Saved a copy: {self.books.backup(fresh=True)}"}
        except (OSError, sqlite3.Error):
            raise Refused(f"No copy was made. The folder {self.books.backup_dir} is missing, full or can't be written to.")

    def notices(self):
        """New GST notifications on the official site. Only a date is ever sent. The books stay usable while it looks."""
        found = self.web.news(str(dt.date.today() - dt.timedelta(days=120)))
        with self.lock:
            self.books.log("web lookup", "New GST notifications, taxinformation.cbic.gov.in", None, f"{len(found)} found")
        return {"rows": found}

    def transfer(self, body, company=""):
        target, do, ids = str(body["target"]), body["do"], [int(i) for i in body.get("ids", [])]
        few = ids[:50]  # what one press sends
        with self.program(target, company) as t:
            if do == "test":
                return {"text": t.test(target)}
            if do == "preview":
                return {"rows": t.dry_run(target, few)}
            if do == "missing":
                return {"rows": t.missing(target, few)}
            if do == "create":
                return {"rows": t.create_names(target, few)}
            if do == "send":
                return {"rows": t.send(target, few)}
            if do == "settle":
                return t.settle(target, ids[0], bool(body["there"])) or {}
            if do == "filed":
                return t.mark_file(target, ids) or {}
        raise Refused("Unknown request")

    # ---- what the page shows
    def get(self, path, q, today, company=""):
        with self.lock:
            self.same("" if path == "/api/state" else company)
            handler = getattr(self, "see_" + path.removeprefix("/api/"), None)
            return handler(q, today) if handler else None

    def see_state(self, q, today):
        b = self.books
        cards = []
        for r in b.all("SELECT id FROM drafts WHERE status='open' ORDER BY id DESC LIMIT 5")[::-1]:
            try:
                cards.append(self.flow.card(r["id"]))
            except Exception:  # an open entry that can't be shown must not keep the whole app from opening
                traceback.print_exc()
        return {"company": self.cfg["company"], "companies": self.settings.companies() if self.settings else [], "today": str(today), "fy_start": str(gst.dt.date(today.year - (today.month < 4), 4, 1)), "open": cards, "recent": [self.entry_row(r) for r in b.all(f"SELECT v.*, ({NOT_REVERSED}) AS live FROM vouchers v ORDER BY v.id DESC LIMIT 4")],
                "empty": not b.one("SELECT 1 FROM vouchers LIMIT 1"), "locked_until": b.locked_until(), "parties": [r["name"] for r in b.all("SELECT name FROM parties ORDER BY name")],
                "items": [r["name"] for r in b.all("SELECT name FROM items ORDER BY name")], "units": list(gst.UNITS), "states": [[c, f"{c} {n}"] for c, n in gst.STATES.items()], "money": b.money_accounts(),
                "other": list(dict.fromkeys([*self.cfg["other_accounts"], *(PAYROLL if b.one("SELECT 1 FROM staff") else ())])), "categories": self.cfg["expense_categories"], "reports": reports.LIST, "model": self.cfg["model"], "programs": NAMES}

    def see_home(self, q, today):
        return {**reports.dashboard(self.books, today), "locked_until": self.books.locked_until(), "no_backup": self.no_backup}

    def see_entries(self, q, today):
        where, args = ["1=1"], []
        if q.get("type") in TITLES:
            where.append("v.type=?")
            args.append(q["type"])
        for key, sql in (("from", "v.date>=?"), ("to", "v.date<=?"), ("party", "v.id IN (SELECT voucher_id FROM entries WHERE party_id=?)"), ("item", "v.id IN (SELECT voucher_id FROM lines WHERE item_id=?)")):
            if q.get(key):
                where.append(sql)
                args.append(q[key])
        if q.get("before"):  # the last row already on the page
            date, _, vid = q["before"].partition(" ")
            where.append("(v.date, v.id) < (?, ?)")
            args += [date, int(vid)]
        if q.get("q"):
            word = "%" + re.sub(r"([\\%_])", r"\\\1", q["q"].strip()) + "%"
            amount = re.fullmatch(r"\d{1,11}(\.\d{1,2})?", q["q"].strip().replace(",", ""))
            where.append(r"(v.number LIKE ? ESCAPE '\' OR v.bill_no LIKE ? ESCAPE '\' OR json_extract(v.details,'$.party.name') LIKE ? ESCAPE '\' OR json_extract(v.details,'$.note') LIKE ? ESCAPE '\' "
                         r"OR json_extract(v.details,'$.category') LIKE ? ESCAPE '\' OR v.id IN (SELECT l.voucher_id FROM lines l JOIN items i ON i.id=l.item_id WHERE i.name LIKE ? ESCAPE '\') "
                         r"OR v.id IN (SELECT e.voucher_id FROM entries e JOIN parties p ON p.id=e.party_id WHERE p.name LIKE ? ESCAPE '\') OR v.total=?)")
            args += [word] * 7 + [gst.paise(gst.dec(amount[0], 2)) if amount else -1]
        rows = self.books.all(f"SELECT v.*, ({NOT_REVERSED}) AS live FROM vouchers v WHERE {' AND '.join(where)} ORDER BY v.date DESC, v.id DESC LIMIT 101", *args)
        return {"rows": [self.entry_row(r) for r in rows[:100]], "more": len(rows) > 100}

    def entry_row(self, r):
        d = json.loads(r["details"])
        about = (d.get("party") or {}).get("name") or d.get("category") or d.get("month") and gst.month(d["month"]) or (f"{d['credit']} to {d['debit']}" if d.get("debit") else "")
        return {"id": r["id"], "date": r["date"], "number": r["number"], "type": r["type"], "title": title(r, d), "name": about, "total": gst.show(r["total"]), "printable": r["type"] in ("sale", "credit_note"), "picture": bool(d.get("picture")), "slips": r["type"] == "salary" and bool(r["live"]),
                "undone": not r["live"] and not r["reverses"], "can_reverse": bool(r["live"]) and not r["against"]}

    def see_entry(self, q, today):
        b = self.books
        r = b.one(f"SELECT v.*, ({NOT_REVERSED}) AS live FROM vouchers v WHERE v.id=?", int(q["id"]))
        if not r:
            return None
        d = json.loads(r["details"])
        lines = b.all("SELECT l.*, i.name FROM lines l JOIN items i ON i.id=l.item_id WHERE voucher_id=? ORDER BY l.id", r["id"])
        party = d.get("party") or {}
        rows = [["Date", day(r["date"])], ["Name", party.get("name")], ["GSTIN", party.get("gstin")], ["Address", party.get("address")], ["Deliver to", d.get("ship_to")],
                ["Place of supply", gst.STATES.get(d.get("place_of_supply"))], ["Vendor's bill", r["bill_no"]], ["Account", d.get("account")], ["To", d.get("debit")], ["From", d.get("credit")], ["Category", d.get("category")],
                ["Note", d.get("note")], ["Due by", day(d["due"]) if d.get("due") else ""], ["Corrects", d.get("against", {}).get("number")], ["Reason", d.get("reason")], ["Entered", day(r["created_at"])]]
        linked = b.all("SELECT id, number, type, date, total FROM vouchers WHERE reverses=? OR against=? OR id=? OR id=?", r["id"], r["id"], r["reverses"] or 0, r["against"] or 0)
        return {**self.entry_row(r), "rows": [x for x in rows if x[1]], "lines": [[ln["name"], ln["hsn"], f"{cell('qty', abs(Decimal(ln['moved'])) / 1000)} {ln['unit']}", gst.price(ln["price"]), ln["rate"] + "%",
                gst.show(abs(ln["taxable"]))] for ln in lines], "entries": [[x["account"] + (f" ({x['name']})" if x["name"] else ""), gst.show(x["amount"]) if x["amount"] > 0 else "", gst.show(-x["amount"]) if x["amount"] < 0 else ""]
                for x in b.all("SELECT e.*, p.name FROM entries e LEFT JOIN parties p ON p.id=e.party_id WHERE voucher_id=? ORDER BY e.id", r["id"])], "linked": [{**dict(x), "title": TITLES[x["type"]], "total": gst.show(x["total"])} for x in linked],
                "sent": [[NAMES[s["target"]], s["status"], s["detail"]] for s in b.all("SELECT * FROM sync WHERE voucher_id=?", r["id"])]}

    def see_parties(self, q, today):
        rows = self.books.all("""SELECT p.*, COALESCE(SUM(CASE WHEN e.account='Debtors' THEN e.amount END),0) owes, COALESCE(SUM(CASE WHEN e.account='Creditors' THEN -e.amount END),0) owed,
            MAX(v.date) last FROM parties p LEFT JOIN entries e ON e.party_id=p.id AND e.account<>'Staff' LEFT JOIN vouchers v ON v.id=e.voucher_id
            GROUP BY p.id HAVING last IS NOT NULL OR p.id NOT IN (SELECT party_id FROM staff) ORDER BY p.name""")
        return {"rows": [{"id": r["id"], "name": r["name"], "gstin": r["gstin"], "state": gst.STATES[r["state_code"]], "owes": r["owes"], "owed": r["owed"], "last": r["last"] or ""} for r in rows]}

    def see_party(self, q, today):
        b = self.books
        p = b.one("SELECT * FROM parties WHERE id=?", int(q["id"]))
        if not p:
            return None
        return {"party": dict(p), "state": gst.STATES[p["state_code"]], "terms": b.rule("terms", str(p["id"])), "owes": b.balance("Debtors", p["id"]), "owed": -b.balance("Creditors", p["id"]),
                "open": [[kind, n, d, a, (today - dt.date.fromisoformat(d)).days] for kind in ("sale", "purchase") for n, d, a in b.open_bills(kind, p["id"])],
                "ledger": [{**r, "title": TITLES[r["type"]]} for r in b.ledger(p["id"])][::-1][:200]}

    def see_staff(self, q, today):
        b = self.books
        rows = [{**dict(w), "owed": -b.balance("Staff", w["party_id"])} for w in b.all("SELECT p.name, s.* FROM staff s JOIN parties p ON p.id=s.party_id ORDER BY s.left_on<>'', p.name")]
        due, r = {"PF payable": "pf_esi_due_day", "ESI payable": "pf_esi_due_day", "TDS payable": "tds_due_day"}, b.rules
        now, last = str(today)[:7], str(today.replace(day=1) - dt.timedelta(days=1))[:7]
        paid = {i for v in self.flow.salaries(last) for d in [json.loads(v["details"])] for i in [*d.get("none", []), *(p["party_id"] for p in d["people"])]}
        ask = last if any(pay.here(w, last) and w["party_id"] not in paid for w in rows) else now
        return {"rows": rows, "dues": [[a, -b.balance(a), r[due[a]]] for a in PAYROLL if b.balance(a)], "pay_by": r["salary_pay_by_day"], "month": ask,
                "months": [{"id": v["id"], "number": v["number"], "date": v["date"], "month": d["month"], "people": len(d["people"]), "net": sum(p["net"] for p in d["people"])}
                           for v in b.all(f"SELECT * FROM vouchers v WHERE type='salary' AND {NOT_REVERSED} ORDER BY json_extract(details,'$.month') DESC, id DESC LIMIT 24") for d in [json.loads(v["details"])]]}

    def see_worker(self, q, today):
        b, w = self.books, self.books.staff(int(q["id"]))
        if not w:
            return None
        slips = [[v["id"], d["month"], p["net"]] for v in b.all(f"SELECT * FROM vouchers v WHERE type='salary' AND {NOT_REVERSED} ORDER BY date DESC, id DESC") for d in [json.loads(v["details"])] for p in d["people"] if p["party_id"] == w["party_id"]]
        return {"worker": dict(w), "owed": -b.balance("Staff", w["party_id"]), "vendor": b.balance("Creditors", w["party_id"]), "customer": b.balance("Debtors", w["party_id"]), "slips": slips, "ledger": [{**r, "title": TITLES[r["type"]]} for r in b.ledger(w["party_id"], ("Staff",))][::-1][:200]}

    def see_payroll(self, q, today):
        """The pay form of one month, filled in with full pay."""
        b, month = self.books, q["month"]
        done = {p["party_id"]: v["number"] for v in self.flow.salaries(month) for p in json.loads(v["details"])["people"]}
        rows = [{"id": w["party_id"], "name": w["name"], "job": w["job"], "per": w["per"], "pay": w["pay"], "days": pay.usual_days(w, month, b.rules), "done": done.get(w["party_id"], "")}
                for w in b.all("SELECT p.name, s.* FROM staff s JOIN parties p ON p.id=s.party_id ORDER BY p.name") if pay.here(w, month)]
        return {"month": month, "full": pay.full_days(month, b.rules), "length": pay.month_length(month), "rows": rows}

    def see_items(self, q, today):
        b, values = self.books, self.books.stock_values()
        out = []
        for i in b.all("SELECT i.*, (SELECT COALESCE(SUM(moved),0) FROM lines WHERE item_id=i.id) moved FROM items i ORDER BY name"):
            t = b.tax_of(i["id"], "9999-12-31")
            out.append({"id": i["id"], "name": i["name"], "unit": i["unit"], "stock": cell("qty", Decimal(i["moved"]) / 1000), "low": i["moved"] <= 0 and bool(t) and not t["hsn"].startswith("99"), "service": bool(t) and t["hsn"].startswith("99"),
                        "value": values.get(i["id"], (0, 0))[1], "hsn": t["hsn"] if t else "", "rate": t["rate"] if t else "", "ca": t["ca_note"] if t else ""})
        return {"rows": out}

    def see_item(self, q, today):
        b = self.books
        i = b.one("SELECT * FROM items WHERE id=?", int(q["id"]))
        if not i:
            return None
        moves = b.all("SELECT v.id, v.date, v.number, v.type, l.moved, l.price, json_extract(v.details,'$.party.name') name FROM lines l JOIN vouchers v ON v.id=l.voucher_id WHERE l.item_id=? ORDER BY v.date DESC, v.id DESC LIMIT 200", i["id"])
        qty, value = b.stock_values().get(i["id"], (0, 0))
        return {"item": dict(i), "stock": cell("qty", b.stock(i["id"])), "value": value, "cost": int(Decimal(value) * 1000 / qty) if qty > 0 else None,
                "tax": [dict(t) for t in b.all("SELECT * FROM item_tax WHERE item_id=? ORDER BY from_date DESC, id DESC", i["id"])],
                "moves": [{"id": m["id"], "date": m["date"], "number": m["number"], "title": TITLES[m["type"]], "name": m["name"] or "", "qty": cell("qty", Decimal(m["moved"]) / 1000), "price": gst.price(m["price"])} for m in moves]}

    def run(self, q, today):
        more = {k: int(q[k]) for k in ("party", "item") if q.get(k)}
        end = str(dt.date.fromisoformat(q.get("to") or str(today)))
        start = str(dt.date.fromisoformat(q.get("from") or end[:8] + "01"))
        if start > end:
            raise Refused("The first date is after the last date")
        if q.get("key") not in [r["key"] for r in reports.LIST]:
            raise Refused("No such report")
        return reports.run(self.books, q["key"], start, end, **more)

    def see_report(self, q, today):
        return table(self.run(q, today))

    def layout(self):
        return self.books.rule("pack", "layout")

    def see_month(self, q, today):
        month = q.get("month") or str(today.replace(day=1) - dt.timedelta(days=1))[:7]
        last = calendar.monthrange(int(month[:4]), int(month[5:]))[1]
        return {**pack.preview(self.books, month, self.layout(), self.transfers.for_pack()), "last_day": f"{month}-{last:02d}", "locked_until": self.books.locked_until(), "ended": f"{month}-{last:02d}" < str(today),
                "due": [[n, day(str(d)), m] for n, d, m in gst.due_dates(today, self.books.rules["gstr1_due_day"], self.books.rules["gstr3b_due_day"])]}

    def see_rules(self, q, today):
        b, out = self.books, []
        people, goods = ({str(r["id"]): r["name"] for r in b.all(f"SELECT id, name FROM {t}")} for t in ("parties", "items"))
        for r in b.all("SELECT * FROM rules ORDER BY kind, id"):
            v, k = json.loads(r["value"]), r["key"]
            if r["kind"] == "price":
                kind, party, item = k.split(":")
                text = f"Usual {'selling' if kind == 'sale' else 'buying'} price of {goods.get(item)} for {people.get(party)}: Rs {v}"
            else:
                text = {"name": lambda: f"“{k.partition(':')[2]}” means {(people if v['table'] == 'parties' else goods).get(str(v['id']))}", "category": lambda: f"“{k}” goes under {v}", "bank": lambda: f"When the bank says “{k}”, it is {people.get(str(v.get('party'))) or v.get('category') or v.get('other')}", "terms": lambda: f"{people.get(k)} pays within {v} days",
                        "gst_mode": lambda: f"{'Sales' if k == 'sale' else 'Purchases'}: GST is {'added on top' if v == 'extra' else 'already in the price'} unless I say otherwise", "pack": lambda: "The CA pack's sheets, their names and order",
                        "check": lambda: v["text"]}[r["kind"]]()
            out.append({"id": r["id"], "kind": r["kind"], "text": text, "active": bool(r["active"]), "when": describe(v) if r["kind"] == "check" else "", "since": r["created_at"][:10]})
        return {"rows": out, "checks": [[k, t] for k, t in CHECKS.items()], "kinds": [["any", "Any entry"]] + [[k, TITLES[k]] for k in ("sale", "purchase", "receipt", "payment", "expense", "journal")],
                "samples": [dict(r) for r in b.all("SELECT id, at, message FROM samples ORDER BY id DESC LIMIT 100")]}

    def see_rates(self, q, today):
        return rates.search(str(q.get("q", ""))[:100], 8)

    def see_transfers(self, q, today):
        t = self.transfers
        out = {"programs": [{"key": k, "name": n, "options": t.options[k], **t.counts(k)} for k, n in NAMES.items()]}
        if q.get("target") in NAMES:
            rows = t.rows(q["target"], status=q.get("status", "new"))
            out["rows"] = [{**r, "title": TITLES[r["type"]], "total": gst.show(r["total"])} for r in rows]
        return out

    def see_settings(self, q, today):
        c = self.cfg
        return {**{k: c.get(k, "") for k in ("company", "invoice_prefix", "first_invoice_number", "round_invoice_to_rupee", "cash_accounts", "bank_accounts", "expense_categories", "invoice_footer", "backup_folder", "model")},
                "web": c.get("web", {"on": True}), "rules": c["rules_for_ca_to_review"], "started": bool(self.books.one("SELECT 1 FROM vouchers WHERE type='sale'")), "backups": self.books.backups()}

    def see_log(self, q, today):
        rows = self.books.all("SELECT * FROM log WHERE id<? ORDER BY id DESC LIMIT 101", int(q.get("before") or 10**15))
        return {"rows": [{"id": r["id"], "at": day(r["at"]), "action": r["action"], "what": r["what"], "before": r["before"], "after": r["after"]} for r in rows[:100]], "more": len(rows) > 100}

    # ---- pages and files to keep
    def invoice_html(self, vid):
        """A printable invoice or credit note. Everything comes from the saved copy, so later edits never change it."""
        with self.lock:
            v = self.books.one("SELECT * FROM vouchers WHERE id=? AND type IN ('sale','credit_note')", vid)
            lines = self.books.all("SELECT l.*, i.name FROM lines l JOIN items i ON i.id=l.item_id WHERE voucher_id=? ORDER BY l.id", vid)
        return invoice.invoice(v, lines) if v else None

    def slips_html(self, vid, party_id=0):
        """Wage slips of one salary entry: all of them, or one worker's."""
        with self.lock:
            v = self.books.one(f"SELECT * FROM vouchers v WHERE id=? AND type='salary' AND {NOT_REVERSED}", vid)
        people = [p for p in json.loads(v["details"])["people"] if party_id in (0, p["party_id"])] if v else []
        return invoice.slips(v, people) if people else None

    def statement_html(self, party_id, q, today):
        with self.lock:
            p = self.books.one("SELECT * FROM parties WHERE id=?", party_id)
            rows, company = self.books.ledger(party_id), self.cfg["company"]
        start, end = (str(dt.date.fromisoformat(q.get(k) or d)) for k, d in (("from", f"{today.year - (today.month < 4)}-04-01"), ("to", str(today))))
        return invoice.statement(company, p, start, end, sum(r["amount"] for r in rows if r["date"] < start), [{**r, "title": TITLES[r["type"]]} for r in rows if start <= r["date"] <= end]) if p else None

    def download(self, name, q, today):
        """(file name, type, bytes) or None"""
        excel = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        if name == "transfer":
            ids = [int(i) for i in q.get("ids", "").split(",") if i][:2000]
            with self.program(q["target"], q.get("company", "")) as t:
                file, data = t.file(q["target"], ids)
            return file, "application/octet-stream", data
        with self.lock:
            if name == "report.csv":
                r, out = self.run(q, today), io.StringIO()
                w = csv.writer(out)
                for s in r["sections"]:
                    w.writerows([[flat("text", s["title"])], [c for c, _ in s["columns"]]] + [[flat(k, v) for (_, k), v in zip(s["columns"], row)] for row in s["rows"] + ([s["total"]] if s["total"] else [])] + [[]])
                return f"{q['key']}.csv", "text/csv", out.getvalue().encode("utf-8-sig")  # Excel needs the mark to read ₹ and Hindi
            if name not in ("report.xlsx", "pack.xlsx"):
                return None
            with tempfile.TemporaryDirectory() as folder:
                path = os.path.join(folder, "out.xlsx")
                if name == "pack.xlsx":
                    month = dt.date.fromisoformat(q["month"] + "-01")
                    pack.build(self.books, q["month"], path, self.layout(), self.transfers.for_pack())
                    self.books.log("CA pack made", q["month"])
                    file = f"CA pack {month:%Y-%m}.xlsx"
                else:
                    r = self.run(q, today)
                    xlsx.write(path, [{"name": r["title"][:31], "title": f"{self.cfg['company']['name']}: {r['title']}", "subtitle": r["period"], "banner": "", "sections": r["sections"], "notes": r["notes"]}])
                    file = f"{q['key']}.xlsx"
                with open(path, "rb") as f:
                    return file, excel, f.read()


CHECKS = {"above": "The total is above", "name": "The name is", "item": "It has the item", "category": "The category is", "unregistered": "The name has no GSTIN", "always": "Always"}


def describe(c):
    entry = "Any entry" if c["entry"] == "any" else TITLES[c["entry"]]
    return entry + ("" if c["when"] == "always" else f": {CHECKS[c['when']][0].lower() + CHECKS[c['when']][1:]} {c['value']}".rstrip())


def flat(kind, v):
    """One value for a CSV file: plain numbers, and text that a spreadsheet can't mistake for a formula."""
    if kind == "money" and v not in (None, ""):
        return f"{'-' if v < 0 else ''}{abs(v) // 100}.{abs(v) % 100:02d}"
    s = str(v) if kind == "date" and v else cell(kind, v)
    return "'" + s if kind == "text" and s[:1] in ("=", "+", "-", "@", "\t") else s


PYTHON = re.compile(r"isoformat|invalid literal|month number|must be in |out of range|unpack|embedded null|integer string")  # Python's own words for a bad number or date


def plain(e):
    """What went wrong, as a sentence for the user."""
    text = str(e)
    if isinstance(e, UnicodeError) or " codec can't " in text:
        return "That text has a broken character in it. Please type it again."
    if isinstance(e, json.JSONDecodeError):
        return "Bad request"
    if isinstance(e, ValueError):  # Refused is one
        return "That number or date can't be read" if PYTHON.search(text) else text
    if isinstance(e, (KeyError, TypeError)):
        return "Bad request"
    traceback.print_exception(e)
    if isinstance(e, (OSError, sqlite3.OperationalError)):
        return "A file or folder can't be used, so this was not finished. Is the disk full? Look at your latest entries before you try again."
    return "Something went wrong in the app, so this was not finished. Look at your latest entries before you try again."


def handler(app, port):
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    class H(BaseHTTPRequestHandler):
        def reply(self, code, body, kind="application/json", name=""):
            data = body if isinstance(body, bytes) else body.encode() if isinstance(body, str) else json.dumps(body, ensure_ascii=False, default=str).encode("utf-8", "replace")
            self.send_response(code)
            for k, v in (("Content-Type", kind + ("; charset=utf-8" if kind.startswith(("text", "application/json")) else "")), ("Content-Length", str(len(data))), ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
                         ("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'"), ("Referrer-Policy", "no-referrer")):
                self.send_header(k, v)
            if name:
                self.send_header("Content-Disposition", 'attachment; filename="%s"' % re.sub(r"[^A-Za-z0-9._ -]", "_", name))
            self.end_headers()
            self.wfile.write(data)

        def answer(self, make):
            """make() gives what reply() takes, or None. Whatever goes wrong, the page gets a plain sentence."""
            try:
                out = make() or (404, {"error": "Not found"})
            except Exception as e:
                out = 400, {"error": plain(e)}
            if out[0] >= 400 and not self.path.startswith("/api/"):  # opened as a page of its own
                out = out[0], out[1]["error"], "text/plain"
            try:
                self.reply(*out)
            except ConnectionError:
                pass  # the page was closed or opened again before its answer was ready

        def do_GET(self):
            if self.headers.get("Host") not in hosts:  # stops another website reaching the books through DNS tricks
                return self.reply(403, {"error": "Open this page at http://127.0.0.1"})
            self.answer(self.page)

        def page(self):
            url, today = urlsplit(self.path), dt.date.today()
            q = {k: v[0] for k, v in parse_qs(url.query).items()}
            if url.path == "/" or url.path in STATIC:
                with open(os.path.join(ROOT, "web", url.path.strip("/") or "page.html"), "rb") as f:
                    return 200, f.read(), STATIC.get(url.path, "text/html")
            if self.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site"):  # another website can't read an answer, but it could make the app work
                return 403, {"error": "Not allowed"}
            if url.path.startswith("/api/"):
                out = app.get(url.path, q, today, self.headers.get("X-Company", ""))
                return None if out is None else (200, out)
            with app.lock:
                app.same(q.get("company", ""))  # a link can't send a header
            if url.path.startswith("/download/"):
                out = app.download(url.path.removeprefix("/download/"), q, today)
                return out and (200, out[2], out[1], out[0])
            m = re.fullmatch(r"/(invoice|statement)/(\d{1,9})", url.path)
            page = re.fullmatch(r"/scan/([0-9a-f]{32})/(\d{1,2})", url.path)
            if page:
                out = app.picture(page[1], int(page[2]))
                return out and (200, out[1], out[0])
            if re.fullmatch(r"/bill/\d{1,9}", url.path):
                return app.saved_picture(int(url.path[6:]))
            slip = re.fullmatch(r"/slips/(\d{1,9})(?:/(\d{1,9}))?", url.path)
            if slip:
                page = app.slips_html(int(slip[1]), int(slip[2] or 0))
                return page and (200, page, "text/html")
            page = m and (app.invoice_html(int(m[2])) if m[1] == "invoice" else app.statement_html(int(m[2]), q, today))
            return page and (200, page, "text/html")

        def do_POST(self):
            # Another site cannot send the X-Books header without permission, which this server never gives.
            if self.headers.get("Host") not in hosts or self.headers.get("X-Books") != "1":
                return self.reply(403, {"error": "Not allowed"})
            self.answer(self.act)

        def act(self):
            size, url = int(self.headers.get("Content-Length") or 0), urlsplit(self.path)
            if url.path.startswith("/api/upload/"):  # the file itself, not JSON
                if not 0 < size <= 25_000_000:
                    raise Refused("Files can be up to 25 MB")
                q = {k: v[0] for k, v in parse_qs(url.query).items()}
                return 200, app.upload(url.path.removeprefix("/api/upload/"), q.get("name", ""), self.rfile.read(size), "", self.headers.get("X-Company", ""), dt.date.today())
            if not 0 <= size <= 2_000_000:
                raise Refused("Too long")
            return 200, app.api(url.path, json.loads(self.rfile.read(size)), dt.date.today(), self.headers.get("X-Company", ""))

        def log_message(self, *a):
            pass
    return H


class Server(ThreadingHTTPServer):
    allow_reuse_address = os.name != "nt"  # on Windows it would let two copies share one port
    request_queue_size = 128  # the page asks for about 9 files at once; Windows refuses what doesn't fit in the usual 5, and the page stays blank


def main():
    app = App(settings=Settings(ROOT))
    port = app.cfg["port"]
    try:
        server = Server(("127.0.0.1", port), handler(app, port))
    except OSError:
        print(f"The books are already open, or another program uses port {port}. Look at http://127.0.0.1:{port}")
        if "--open" in sys.argv:
            webbrowser.open(f"http://127.0.0.1:{port}")
        return

    def daily():
        with app.lock:
            app.daily()
        t = threading.Timer(3600, daily)
        t.daemon = True
        t.start()
    daily()
    if "--open" in sys.argv:
        webbrowser.open(f"http://127.0.0.1:{port}")
    print(f"{app.cfg['company']['name']} books: open http://127.0.0.1:{port}   (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
