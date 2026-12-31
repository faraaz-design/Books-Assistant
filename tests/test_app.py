"""The page's requests through a real local server, plus settings, companies and backups. Made-up data only."""
import contextlib
import http.client
import io
import json
import os
import shutil
import socket
import sqlite3
import tempfile
import threading
import unittest
import zipfile
from unittest import mock

from test_books import ROOT, fields

import app
from settings import Settings

OTHER = "07AAAAA0000A1Z4"
SECOND = {"company": {"name": "Second", "address": "Karol Bagh, Delhi", "gstin": OTHER, "invoice_prefix": "S/"}}


class Local(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        shutil.copy(os.path.join(ROOT, "config.json"), self.dir.name)
        self.app = app.App(root=self.dir.name, settings=Settings(self.dir.name), ask=lambda m, cfg, today, kind="": self.reading)
        self.server = app.Server(("127.0.0.1", 0), None)
        self.port = self.server.server_address[1]
        self.server.RequestHandlerClass = app.handler(self.app, self.port)
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.app.books.db.close()
        self.dir.cleanup()

    def ask(self, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        if body is None:
            c.request("GET", path, headers=headers or {})
        else:
            c.request("POST", path, json.dumps(body), headers if headers is not None else {"X-Books": "1"})
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, data, r.headers

    def ask_raw(self, path, data):
        """Sends a file, as the page does."""
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        c.request("POST", path, data, {"X-Books": "1"})
        r = c.getresponse()
        out = r.status, json.loads(r.read()), r.headers
        c.close()
        return out

    def api(self, path, body=None, ok=True):
        code, data, _ = self.ask("/api/" + path, body)
        out = json.loads(data)
        self.assertEqual(code == 200, ok, out)
        return out if ok else out["error"]

    def post(self, f, **answers):
        """Answers every question with what the test gives, then confirms."""
        card = self.api("new", {"fields": f})["card"]
        while "question" in card:
            q = card["question"]
            given = {x["name"]: answers.get(x["name"], x.get("value") or "") for x in q["fields"]}
            card = self.api("answer", {"draft": card["draft"], "ask": q["ask"], **({"fields": given} if given else {"choice": q["choices"][0][0]})})["card"]
        self.assertEqual(card["preview"]["blocked"], [])
        return self.api("confirm", {"draft": card["draft"], "hash": card["preview"]["hash"]})["card"]["posted"]

    def sale(self, name="Noor Stores", date="2026-05-10", qty="10"):
        return self.post(fields("sale", name, [("Almonds", qty, "kg", "700")], date=date), address="Lal Chowk, Srinagar", hsn="0802", rate="5", unit="kg")


class Server(Local):
    def test_page_files_and_who_may_ask(self):
        for path in ["/"] + list(app.STATIC):
            code, data, head = self.ask(path)
            self.assertEqual((code, bool(data)), (200, True), path)
            self.assertIn("default-src 'self'", head["Content-Security-Policy"])
        page = self.ask("/")[1].decode()
        self.assertNotIn("http://", page.replace("http://www.w3.org", ""))
        for path in ("/app.py", "/config.json", "/../config.json", "/web/page.js", "/data/ai-test.db", "/api/nothing", "/invoice/99"):
            self.assertEqual(self.ask(path)[0], 404, path)
        self.assertEqual(self.ask("/api/state", headers={"Host": "evil.example"})[0], 403)
        self.assertEqual(self.ask("/api/backup", {}, headers={})[0], 403)
        self.assertEqual(self.ask("/api/backup", {}, headers={"X-Books": "1", "Host": "evil.example"})[0], 403)
        self.assertEqual(self.ask("/api/do_backup", {})[0], 400)

    def test_many_files_asked_for_at_once(self):
        with app.Server(("127.0.0.1", 0), None) as busy:  # it isn't taking connections yet
            for _ in range(40):
                self.addCleanup(socket.create_connection(busy.server_address, 2).close)

    def test_every_screen_answers(self):
        sale = self.sale()
        self.post(fields("expense", amount="300", category="Rent", account="Cash", date="2026-05-11"))
        for path in ("state", "home", "entries", f"entry?id={sale['id']}", "parties", "party?id=1", "items", "item?id=1", "month?month=2026-05", "rules", "transfers?target=tally", "settings", "log", "rates?q=walnut"):
            self.api(path)
        for r in self.api("state")["reports"]:
            q = f"key={r['key']}&from=2026-04-01&to=2026-12-20&party=1&item=1"
            self.assertTrue(self.api("report?" + q)["title"])
            for kind in ("csv", "xlsx"):
                self.assertEqual(self.ask(f"/download/report.{kind}?{q}")[0], 200, r["key"])
        code, data, head = self.ask("/download/pack.xlsx?month=2026-05")
        self.assertEqual((code, zipfile.ZipFile(io.BytesIO(data)).testzip()), (200, None))
        self.assertIn("CA pack 2026-05.xlsx", head["Content-Disposition"])
        for page in (f"/invoice/{sale['id']}", "/statement/1?from=2026-04-01&to=2026-12-20"):
            self.assertIn(b"Noor Stores", self.ask(page)[1])

    def test_entries_search_and_paging(self):
        for i in range(103):
            self.post(fields("expense", amount=str(100 + i), category="Rent", account="Cash", date=f"2026-05-{i % 28 + 1:02d}", note="shop rent"))
        first = self.api("entries")
        last = first["rows"][-1]
        rest = self.api(f"entries?before={last['date']}%20{last['id']}")
        ids = [r["id"] for r in first["rows"] + rest["rows"]]
        self.assertEqual((len(ids), len(set(ids)), first["more"], rest["more"]), (103, 103, True, False))
        self.assertEqual([r["date"] for r in first["rows"] + rest["rows"]], sorted((r["date"] for r in first["rows"] + rest["rows"]), reverse=True))
        self.assertEqual([r["total"] for r in self.api("entries?q=150")["rows"]], ["150.00"])
        self.assertEqual(self.api("entries?q=%25")["rows"], [])  # a percent sign is only a percent sign

    def test_changed_preview_is_shown_again(self):
        expense = {"fields": fields("expense", amount="10", category="Rent", account="Cash")}
        first, second = self.api("new", expense)["card"], self.api("new", expense)["card"]
        self.api("confirm", {"draft": first["draft"], "hash": first["preview"]["hash"]})
        again = self.api("confirm", {"draft": second["draft"], "hash": second["preview"]["hash"]})["card"]
        self.assertIn("changed since you looked", again["preview"]["warnings"][0])
        self.assertTrue(self.api("confirm", {"draft": again["draft"], "hash": again["preview"]["hash"]})["card"]["posted"])

    def test_stock_gone_since_the_preview_is_asked_about(self):
        self.post(fields("purchase", "Dar Traders", [("Almonds", "11", "kg", "500")], bill_no="5", date="2026-05-01"), hsn="0802", rate="5", unit="kg", address="Pampore", gstin="01ABCDE1234F1ZE")
        self.sale(qty="1")
        sell = {"fields": fields("sale", "Noor Stores", [("Almonds", "10", "kg", "700")], date="2026-05-12")}
        first, second = self.api("new", sell)["card"], self.api("new", sell)["card"]
        self.api("confirm", {"draft": first["draft"], "hash": first["preview"]["hash"]})
        again = self.api("confirm", {"draft": second["draft"], "hash": second["preview"]["hash"]})["card"]
        self.assertTrue(again["question"]["ask"].startswith("stock:"))

    def test_a_longer_name_is_not_the_saved_shorter_one(self):
        self.sale("Ali")
        for read, want in (("Ali Mohammad", "question"), ("Ali", "preview"), ("", "preview")):
            self.reading = fields("receipt", read, amount="5000", account="Cash")
            card = self.api("chat", {"message": f"received 5000 cash from {read or 'Ali'}"})["card"]
            self.assertIn(want, card, read)
        self.assertEqual(dict(card["preview"]["rows"])["Name"].split(" ·")[0], "Ali")

    def test_a_price_has_commas(self):
        sale = self.post(fields("sale", "Noor Stores", [("Almonds", "1", "kg", "125000.5")], date="2026-05-10"), address="Lal Chowk, Srinagar", hsn="0802", rate="5", unit="kg")
        self.assertEqual(self.api(f"entry?id={sale['id']}")["lines"][0][3], "1,25,000.50")

    def test_closed_month_takes_no_entries(self):
        self.sale()
        self.assertIn("ended", self.api("month", {"until": "2099-01-31"}, ok=False))
        self.api("month", {"until": "2026-05-31"})
        card = self.api("new", {"fields": fields("expense", amount="10", category="Rent", account="Cash", date="2026-05-31")})["card"]
        self.assertTrue(card["preview"]["blocked"])
        self.assertIn("closed", self.api("confirm", {"draft": card["draft"], "hash": card["preview"]["hash"]})["card"]["preview"]["blocked"][0].lower())  # shown again, not posted
        self.assertIn("why", self.api("month", {"until": ""}, ok=False))
        self.api("month", {"until": "", "reason": "CA asked"})
        self.assertFalse(self.api("answer" if "question" in card else "edit", {"draft": card["draft"], "changes": {"note": "x"}})["card"]["preview"]["blocked"])

    def test_companies_keep_separate_books(self):
        self.sale()
        self.assertIn("GSTIN", self.api("company", {"company": {"name": "Second", "address": "Delhi", "gstin": "07AAAAA0000A1Z5"}}, ok=False))
        self.api("company", {"company": {"name": "Second", "address": "Karol Bagh, Delhi", "gstin": OTHER, "invoice_prefix": "S/", "first_invoice_number": "41"}})
        s = self.api("state")
        self.assertEqual((s["company"]["state_code"], s["parties"], s["empty"]), ("07", [], True))
        self.assertEqual(self.sale()["number"], "S/26-27/0041")
        self.assertIn("already", self.api("company", {"company": {"name": "Again", "address": "Delhi", "gstin": OTHER}}, ok=False))
        self.api("company", {"use": "test"})
        self.assertEqual(self.api("entries")["rows"][0]["number"], "T/26-27/0001")
        again = Settings(self.dir.name)  # remembered after a restart
        self.assertEqual([c["open"] for c in again.companies()], [True, False])

    def test_settings_are_checked_and_logged(self):
        self.post(fields("expense", amount="10", category="Rent", account="Cash", date="2026-05-31"))
        for bad in ({"invoice_prefix": "TOO-LONG-PREFIX"}, {"invoice_prefix": "PUR/"}, {"invoice_prefix": "SAL/"}, {"bank_accounts": ["Staff"]}, {"first_invoice_number": "0"}, {"expense_categories": ["Travel"]}, {"cash_accounts": ["Till"]}, {"bank_accounts": ["Sales"]}, {"bank_accounts": ["Cash"]},
                    {"company": {"name": "", "address": "x"}}, {"rules": {"gstr1_due_day": {"value": "40", "source": "x"}}}, {"rules": {"nonsense": {"value": 1}}}, {"port": 1}):
            self.api("settings", {"changes": bad}, ok=False)
        self.api("settings", {"changes": {"bank_accounts": ["J&K Bank", "HDFC"], "company": {"name": "AI TEST", "address": "New Road, Srinagar", "gstin": OTHER}, "rules": {"gstr1_due_day": {"value": "13", "source": "CA"}}}})
        s = self.api("settings")
        self.assertEqual((s["bank_accounts"], s["company"]["address"], s["company"]["gstin"], s["rules"]["gstr1_due_day"]["value"]), (["J&K Bank", "HDFC"], "New Road, Srinagar", "01AAAAA0000A1ZG", 13))
        self.assertIn("change settings", self.api("log")["rows"][0]["action"])

    def test_backup_now_is_a_fresh_copy(self):
        self.app.books.backup()
        self.sale()
        self.api("backup", {})
        names = self.api("settings")["backups"]
        self.assertEqual(len(names), 2)
        db = sqlite3.connect(os.path.join(self.dir.name, "backups", names[0]))
        self.assertEqual(db.execute("SELECT COUNT(*) FROM vouchers").fetchone()[0], 1)
        db.close()

    def test_checks_layout_and_notices(self):
        self.api("check", {"entry": "sale", "when": "above", "value": "5000", "text": "Ask for transport details"})
        self.sale()
        card = self.api("new", {"fields": fields("sale", "Noor Stores", [("Almonds", "20", "kg", "700")], date="2026-05-12")})["card"]
        while "question" in card:
            self.assertTrue(card["question"]["choices"], card["question"])
            card = self.api("answer", {"draft": card["draft"], "ask": card["question"]["ask"], "choice": card["question"]["choices"][0][0]})["card"]
        self.assertTrue(any("transport details" in w for w in card["preview"]["warnings"]))
        self.assertIn("name", self.api("check", {"entry": "sale", "when": "name", "text": "x"}, ok=False))
        sheets = self.api("month?month=2026-05")["sheets"]
        core = next(s for s in sheets if s["core"])
        core["on"], core["name"] = False, "First sheet"
        self.api("layout", {"layout": [core] + [s for s in sheets if s is not core]})
        now = self.api("month?month=2026-05")["sheets"][0]
        self.assertEqual((now["name"], now["on"]), ("First sheet", True))  # core sheets can't be removed
        with mock.patch.object(self.app.web, "news", return_value=[{"number": "1/2027", "date": "2027-01-01", "title": "x", "link": "y", "due": True}]) as news:
            self.assertEqual(self.api("notices", {})["rows"][0]["number"], "1/2027")
        self.assertRegex(news.call_args.args[0], r"^\d{4}-\d\d-\d\d$")  # a date is all that leaves
        self.api("settings", {"changes": {"web": {"on": False}}})
        self.assertIn("switched off", self.api("notices", {}, ok=False))

    def rent(self, amount="10", **more):
        return fields("expense", amount=amount, category="Rent", account="Cash", date="2026-05-11", **more)

    def test_odd_requests_get_a_plain_sentence(self):
        self.sale()
        with contextlib.redirect_stderr(io.StringIO()):  # the console still gets the details
            for path in ("entry?id=x", "entry?id=" + "9" * 30, "entry?id=" + "9" * 5000, "party?id=1.5", "log?before=x", "entries?before=x", "month?month=2026-13", "report?key=sales_register&from=x", "report?key=sales_register&from=2026-02-30"):
                self.assertNotRegex(self.api(path, ok=False), r"int\(\)|isoformat|Python|range|bad month", path)
            for path, body in (("chat", []), ("cancel", {"draft": 10 ** 30}), ("new", {"fields": None}), ("new", {"fields": self.rent(note="\ud83d")}), ("month", {"until": "2026-13-45"}), ("transfer", {"target": "marg", "do": "settle", "ids": []})):
                self.assertNotRegex(self.api(path, body, ok=False), r"codec|object|index|must be in|Python", path)
            for path in ("/download/transfer?target=nope&ids=1", "/download/transfer?target=__init__&ids=1", "/download/pack.xlsx?month=x", "/statement/1?from=x"):
                code, data, head = self.ask(path)
                self.assertEqual((code, head["Content-Type"]), (400, "text/plain; charset=utf-8"), path)
                self.assertNotRegex(data.decode(), "isoformat|module|{", path)

    def test_an_entry_that_cannot_be_shown_does_not_block_the_page(self):
        self.app.books.db.execute("INSERT INTO drafts(created_at,message,status,data) VALUES('2026-05-01T10:00:00','x','open','{\"kind\":\"sale\"}')")
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(self.api("state")["open"], [])

    def test_another_website_cannot_make_it_work(self):
        for site in ("cross-site", "same-site"):
            head = {"Host": f"127.0.0.1:{self.port}", "Sec-Fetch-Site": site}
            self.assertEqual([self.ask(p, headers=head)[0] for p in ("/", "/api/state", "/download/pack.xlsx?month=2026-05")], [200, 403, 403])
        self.assertIsNone(self.app.books.one("SELECT 1 FROM log WHERE action='CA pack made'"))

    def test_a_tab_that_shows_another_company(self):
        mine = self.api("new", {"fields": self.rent()})["card"]
        self.api("company", SECOND)
        theirs = self.api("new", {"fields": self.rent("20")})["card"]
        self.assertEqual(mine["draft"], theirs["draft"])
        old = {"X-Books": "1", "X-Company": "test"}
        for path, body in (("cancel", {"draft": 1}), ("confirm", {"draft": 1, "hash": theirs["preview"]["hash"]}), ("chat", {"message": "cancel"}), ("transfer", {"target": "marg", "do": "filed", "ids": [1]})):
            code, data, _ = self.ask("/api/" + path, body, old)
            self.assertEqual((code, "Another company" in data.decode()), (400, True), path)
        self.assertEqual(self.ask("/api/entries", headers=old)[0], 400)
        self.assertEqual(self.ask("/download/transfer?target=marg&ids=1&company=test")[0], 400)
        self.assertEqual(self.ask("/api/state", headers=old)[0], 200)  # so the page can catch up
        self.assertEqual(self.api("state")["open"][0]["status"], "open")
        self.assertEqual(self.ask("/api/company", {"use": "test"}, old)[0], 200)
        self.assertEqual(self.ask("/api/cancel", {"draft": 1}, old)[0], 200)

    def test_company_opened_while_the_model_reads(self):
        def slow(*a):
            self.api("company", SECOND)
            return fields("expense", amount="300", category="tea", account="Cash")
        self.app.ask = slow
        self.assertIn("Another company", self.api("chat", {"message": "spent 300 on tea"}, ok=False))
        self.assertIsNone(self.app.books.one("SELECT 1 FROM drafts"))

    def test_transfer_goes_on_in_its_own_books(self):
        for amount in ("1", "2"):
            self.post(self.rent(amount))

        class Program:
            check = prepare = find = lambda *a: ""

            def send(program, v):
                if v["id"] == 1:
                    self.api("company", SECOND)
                return "R1"
        books, t = self.app.books.path, self.app.transfers
        t.options["marg"]["live"], t.make = True, lambda key: Program()
        self.assertEqual([r["status"] for r in self.api("transfer", {"target": "marg", "do": "send", "ids": [1, 2]})["rows"]], ["sent", "sent"])
        self.assertIsNone(self.app.books.one("SELECT 1 FROM sync"))
        t.b.db.close()
        db = sqlite3.connect(books)
        self.assertEqual(db.execute("SELECT voucher_id, status FROM sync").fetchall(), [(1, "sent"), (2, "sent")])
        db.close()

    def test_every_ticked_entry_is_marked_imported(self):
        for i in range(51):
            self.post(self.rent(str(i + 1)))
        self.api("transfer", {"target": "marg", "do": "filed", "ids": list(range(1, 52))})
        self.assertEqual([p["done"] for p in self.api("transfers")["programs"] if p["key"] == "marg"], [51])

    def test_what_cannot_be_opened_is_taken_back(self):
        path = os.path.join(self.dir.name, "data", OTHER + ".db")
        for make in ("rubbish", "another GSTIN"):
            if make == "rubbish":
                with open(path, "wb") as f:
                    f.write(b"rubbish" * 500)
            else:
                os.remove(path)
                shutil.copy(self.app.books.path, path)
            self.assertIn("Nothing was changed", self.api("company", SECOND, ok=False), make)
        self.assertIn("Nothing was changed", self.api("settings", {"changes": {"transfers": {"tally": 5}}}, ok=False))
        self.assertEqual([c["key"] for c in self.api("state")["companies"]], ["test"])
        app.App(root=self.dir.name, settings=Settings(self.dir.name)).books.db.close()  # still starts

    def test_backup_folder_gone(self):
        folder = os.path.join(self.dir.name, "usb")
        self.api("settings", {"changes": {"backup_folder": folder}})
        os.rmdir(folder)
        open(folder, "w").close()  # nothing can be made there now
        with contextlib.redirect_stdout(io.StringIO()):
            self.app.daily()
            self.assertIn(folder, self.api("home")["no_backup"])
            self.assertIn("No copy was made", self.api("backup", {}, ok=False))
            self.api("company", SECOND)
        os.remove(folder)
        self.app.daily()
        self.assertEqual(self.api("home")["no_backup"], "")

    def test_started_twice(self):
        self.app.cfg["port"], out = self.port, io.StringIO()
        with mock.patch.object(app, "App", return_value=self.app), mock.patch.object(app, "Settings"), mock.patch.object(app.sys, "argv", ["app.py", "--open"]), mock.patch.object(app.webbrowser, "open") as browser, contextlib.redirect_stdout(out):
            app.main()
        browser.assert_called_once_with(f"http://127.0.0.1:{self.port}")
        self.assertIn("already open", out.getvalue())

    def test_dates_numbers_and_names_in_other_forms(self):
        self.api("month", {"until": "20260430"})
        self.assertEqual(self.api("state")["locked_until"], "2026-04-30")  # text is compared, so only one form may be kept
        self.sale(name='=HYPERLINK("http://evil.example")')
        self.post(self.rent(note="UPI 612345678901"))
        self.assertEqual(len(self.api("entries?q=612345678901")["rows"]), 1)
        self.assertEqual(self.api("entries?q=,")["rows"], [])
        self.assertIn(b"'=HYPERLINK", self.ask("/download/report.csv?key=party_ledger&party=1&from=2026-04-01&to=2026-12-20")[1].splitlines()[0])

    def test_settings_of_one_company_stay_there(self):
        self.api("settings", {"changes": {"transfers": {"tally": {"live": True, "company": "A Traders"}}}})
        self.api("company", SECOND)
        self.assertFalse(self.app.transfers.options["tally"]["live"])  # or these entries could go into the other company's Tally
        self.api("company", {"use": "test"})
        self.assertEqual(self.app.transfers.options["tally"]["company"], "A Traders")
        self.assertIn("own name", self.api("settings", {"changes": {"bank_accounts": ["Output CGST"]}}, ok=False))
        done = mock.Mock()
        with mock.patch("settings.os.fsync", done.fsync), mock.patch("settings.os.replace", done.replace):
            self.app.settings.write()
        self.assertEqual([c[0] for c in done.method_calls], ["fsync", "replace"])  # a power cut must not leave an empty file


if __name__ == "__main__":
    unittest.main()
