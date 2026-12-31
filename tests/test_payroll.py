"""Payroll. The expected sums were worked out by hand from the figures in config.json. Made-up names only."""
import json
from decimal import Decimal

from test_app import Local
from test_books import TODAY, Base, fields

import invoice
import pay
import reports
from flow import Refused


class Payroll(Base):
    def setUp(self):
        super().setUp()
        self.ali = self.worker("Bashir Ali", 15000, pf=1, esi=1)
        self.zoya = self.worker("Zoya Jan", 700, per="day")

    def worker(self, name, amount, per="month", joined="2026-04-01", **more):
        pid = self.b.add_party(name, "01")
        self.b.save_staff(pid, {"pay": amount * 100, "per": per, "joined": joined, "left_on": "", "pf": 0, "esi": 0, **more})
        return pid

    def month(self, *rows, month="2026-11"):
        return self.f.card(self.f.start_salary(month, [dict(zip(("id", "days", "extra", "tds"), r)) for r in rows], TODAY))

    def entries(self, posted):
        return {(r["account"], r["party_id"]): r["amount"] / 100 for r in self.b.all("SELECT * FROM entries WHERE voucher_id=?", posted["id"])}

    def test_one_month(self):
        card = self.month((self.ali, "24", "1000", ""), (self.zoya, "20", "", ""))
        self.assertEqual(card["preview"]["blocked"], [])
        self.assertEqual(card["preview"]["people"], [["Bashir Ali", "24 days, extra +1,000.00, PF −1,440.00, ESI −90.00", "11,470.00"], ["Zoya Jan", "20 days", "14,000.00"]])
        done = self.confirm(card)
        self.assertEqual(done["number"], "SAL/26-27/0001")
        self.assertEqual(self.entries(done), {("Expense: Salaries", None): 27000, ("Expense: Employer PF and ESI", None): 2390, ("Staff", self.ali): -11470, ("Staff", self.zoya): -14000,
                                              ("PF payable", None): -3440, ("ESI payable", None): -480})  # PF 1,440 + 1,440 + insurance 60 + the smallest charge 500

    def test_limits_and_rounding(self):
        r = self.b.rules
        w = dict(self.b.staff(self.ali), pay=4000000)
        out = pay.work_out(w, "2026-11", Decimal(30), 0, 0, r)
        self.assertEqual((out["pf"], out["pf_own"]), (300000, 300000))  # on 25,000, not on 40,000
        w["pay"] = 1755000
        self.assertEqual([pay.work_out(w, "2026-11", Decimal(30), 0, 0, r)[k] for k in ("esi", "esi_own")], [13200, 57100])  # 131.63 and 570.38, both rounded up
        w.update(per="day", pay=17600)
        self.assertEqual([pay.work_out(w, "2026-11", Decimal(10), 0, 0, r)[k] for k in ("esi", "esi_own")], [0, 5800])  # 176 a day: only the business pays
        self.assertEqual(pay.work_out(dict(w, pay=100000), "2026-11", Decimal(10), 3000000, 0, r)["pf"], 240000)  # extra of 30,000 on pay of 10,000: half of all pay, 20,000, counts
        self.assertEqual(pay.pf_charges([], r), (0, 0))

    def test_days(self):
        w, r = dict(self.b.staff(self.ali)), self.b.rules
        self.assertEqual(pay.usual_days(w, "2026-11", r), "30")
        self.assertEqual(pay.usual_days(dict(w, joined="2026-11-21"), "2026-11", r), "10")
        self.assertEqual(pay.usual_days(dict(w, left_on="2026-11-10"), "2026-11", r), "10")
        for base, change, want in ((26, {"joined": "2026-11-05"}, "22.53"), (26, {"left_on": "2026-11-26"}, "22.53"), (30, {"joined": "2026-02-15"}, "15"), (26, {}, "26")):
            self.assertEqual(pay.usual_days(dict(w, **change), "2026-02" if base == 30 else "2026-11", dict(r, salary_days_in_month=base)), want)
        self.assertEqual(pay.work_out(w, "2026-02", Decimal(27), 0, 0, dict(r))["earned"], 1446400)  # 15,000 x 27 / 28, to the rupee
        self.assertEqual(pay.work_out(w, "2026-11", Decimal(25), 0, 0, dict(r, salary_days_in_month=26))["earned"], 1442300)
        self.assertFalse(pay.here(dict(w, joined="2026-12-01"), "2026-11"))
        self.assertFalse(pay.here(dict(w, left_on="2026-10-31"), "2026-11"))

    def test_advance_is_set_off(self):
        adv = self.card(fields("payment", "Bashir Ali", amount="2000", account="Cash"))
        self.assertIn(["Advance taken so far", "Rs 0.00"], adv["preview"]["rows"])
        self.confirm(adv)
        self.assertEqual(self.b.balance("Staff", self.ali), 200000)
        self.assertEqual(self.b.balance("Creditors", self.ali), 0)
        self.confirm(self.month((self.ali, "30", "", "")))  # 15,000 less 1,800 and 113
        due = self.card(fields("payment", "Bashir Ali", amount="11087", account="Bank"))
        self.assertIn(["Pay owed now", "Rs 11,087.00"], due["preview"]["rows"])
        self.assertIn(["After this", "Nothing due"], due["preview"]["rows"])
        self.confirm(due)
        self.assertEqual(self.b.balance("Staff", self.ali), 0)
        back = self.card(fields("receipt", "Bashir Ali", amount="500", account="Cash"))
        self.assertEqual(back["preview"]["entries"][-1], ["Staff", "", "500.00"])

    def test_worker_who_is_also_a_customer(self):
        self.buy()
        self.b.update_party(self.ali, address="Lal Chowk, Srinagar")
        self.confirm(self.sell(qty="1", party="Bashir Ali"))
        for kind, choice, account in (("receipt", "trade", "Debtors"), ("receipt", "pay", "Staff"), ("payment", "pay", "Staff"), ("payment", "trade", "Creditors")):
            card = self.card(fields(kind, "Bashir Ali", amount="500", account="Cash"))
            self.assertIn("What is this money for?", card["question"]["text"])
            self.assertEqual(self.say(card, choice=choice)["preview"]["entries"][-1][0], account)
        card = self.card(fields("payment", "Bashir Ali", amount="500", account="Cash", purpose="pay"))  # started from the worker's page
        self.assertEqual(card["preview"]["entries"][-1][0], "Staff")
        self.f.edit(card["draft"], {"purpose": "trade"})
        self.assertEqual(self.f.card(card["draft"])["preview"]["entries"][-1][0], "Creditors")
        self.assertEqual(len(self.b.ledger(self.ali)), 1)

    def test_paid_before_they_were_on_the_staff_list(self):
        self.b.add_party("Hilal Dar", "01")
        self.confirm(self.card(fields("payment", "Hilal Dar", amount="5000", account="Cash")))
        pid = self.b.find("parties", "Hilal Dar")[0]["id"]
        self.b.save_staff(pid, {"pay": 1500000, "per": "month", "joined": "2026-04-01", "left_on": "", "pf": 0, "esi": 0})
        self.assertIn("Rs 5,000.00 paid to Hilal Dar earlier is on their account as a vendor", " ".join(self.month((pid, "30", "", ""))["preview"]["warnings"]))

    def test_a_month_in_two_entries(self):
        hilal = self.worker("Hilal Dar", 12000, pf=1)
        self.b.save_staff(self.ali, {"pay": 1500000, "per": "month", "joined": "2026-04-01", "pf": 1, "esi": 0})
        card = self.month((self.ali, "30", "", ""), (hilal, "30", "", ""))
        self.confirm(card)
        self.assertEqual(self.b.balance("PF payable"), -711500)  # 27,000 x 24% + insurance 75 + 60 + one smallest charge of 500
        self.confirm(self.f.card(self.f.start_reversal(self.b.one("SELECT MAX(id) i FROM vouchers")["i"], "again", TODAY)))
        for who in (self.ali, hilal):
            self.confirm(self.month((who, "30", "", "")))
        self.assertEqual(self.b.balance("PF payable"), -711500)

    def test_smallest_pf_charge_after_an_undo(self):
        hilal = self.worker("Hilal Dar", 12000, pf=1)
        first = self.confirm(self.month((self.ali, "30", "", "")))["id"]
        self.confirm(self.month((hilal, "30", "", "")))
        card = self.f.card(self.f.start_reversal(first, "again", TODAY))
        self.assertIn("will be Rs 500.00 too low", card["preview"]["warnings"][0])
        self.confirm(card)
        self.confirm(self.month((self.zoya, "20", "", "")))  # no PF of their own, but the month needs its charge
        self.assertEqual(self.b.balance("PF payable"), -(144000 * 2 + 6000 + 50000))

    def test_money_owed_as_a_customer(self):
        self.b.add_party("Hilal Dar", "01")
        self.confirm(self.f.card(self.f.start_opening({"money": [], "parties": [{"name": "Hilal Dar", "owes_me": "2000"}], "items": []}, "2026-04-01", TODAY)))
        self.ali = self.b.find("parties", "Hilal Dar")[0]["id"]
        self.b.save_staff(self.ali, {"pay": 1500000, "per": "month", "joined": "2026-04-01", "left_on": "", "pf": 0, "esi": 0})  # on the staff list only afterwards
        self.assertIn("Hilal Dar owes you Rs 2,000.00 on their account as a customer. It isn't taken off this pay.", self.month((self.ali, "30", "", ""))["preview"]["warnings"])

    def test_left_out_in_the_preview(self):
        card = self.month((self.ali, "30", "", ""), (self.zoya, "20", "", ""))
        self.f.edit(card["draft"], {"days:1": "0"})
        card = self.f.card(card["draft"])
        self.assertEqual([p[0] for p in card["preview"]["people"]], ["Bashir Ali"])
        self.assertIn("days:1", [x["name"] for x in card["preview"]["edits"]])  # and can be put back
        self.confirm(card)
        card = self.month((self.zoya, "20", "", ""))  # still free
        self.f.edit(card["draft"], {"days:0": "0"})
        self.assertEqual(self.f.card(card["draft"])["preview"]["blocked"], ["Fill in the days for at least one worker."])

    def test_a_closed_month_and_the_log(self):
        self.confirm(self.month((self.ali, "30", "", "")))
        self.b.lock("2026-11-30", "")
        self.assertIn("closed", self.month((self.zoya, "20", "", ""))["preview"]["blocked"][0])
        self.assertTrue(any("SAL/26-27/0001" in r["what"] for r in self.b.all("SELECT what FROM log")))

    def test_no_month_twice(self):
        first = self.confirm(self.month((self.ali, "30", "", "")))
        again = self.month((self.ali, "30", "", ""), (self.zoya, "5", "", ""))
        self.assertIn("already entered as SAL/26-27/0001", again["preview"]["blocked"][0])
        with self.assertRaises(Refused):
            self.confirm(again)
        self.confirm(self.month((self.zoya, "5", "", "")))  # the other worker can still be added
        self.confirm(self.f.card(self.f.start_reversal(first["id"], "wrong days", TODAY)))
        self.assertEqual(self.b.balance("Staff", self.ali), 0)
        self.assertEqual(self.b.balance("PF payable"), 0)
        self.confirm(self.month((self.ali, "28", "", "")))  # and after an undo the month is free again

    def test_refused_input(self):
        for rows, month, words in (([(self.ali, "31", "", "")], "2026-11", "counts 30 days"), ([(self.ali, "x", "", "")], "2026-11", "not a number"), ([(self.ali, "", "", "")], "2026-11", "at least one"),
                                   ([(self.near, "5", "", "")], "2026-11", "wasn't with you"), ([(self.ali, "5", "", "")], "2027-01", "hasn't started"), ([(self.ali, "5", "", "")], "2026-13", "choose a month")):
            with self.assertRaises(ValueError) as e:
                self.month(*rows, month=month)
            self.assertIn(words, str(e.exception))

    def test_edit_and_warnings(self):
        card = self.month((self.ali, "30", "", ""), month="2026-12")
        self.assertIn("December 2026 isn't over yet.", card["preview"]["warnings"])
        self.f.edit(card["draft"], {"days:0": "26", "tds:0": "9000"})
        p = self.f.card(card["draft"])["preview"]
        self.assertTrue(any("more than 50% of the pay is kept back" in w for w in p["warnings"]))
        self.assertIn("26 days", p["people"][0][1])
        daily = self.worker("Daily Jan", 1000, per="day", esi=1)
        self.assertTrue(any("above the ESI limit" in w for w in self.month((daily, "26", "", ""))["preview"]["warnings"]))
        rich = self.worker("Director Jan", 200000)
        self.assertTrue(any("income tax (TDS)" in w for w in self.month((rich, "30", "", ""))["preview"]["warnings"]))
        self.assertFalse(any("income tax (TDS)" in w for w in self.month((rich, "30", "", "9000"))["preview"]["warnings"]))

    def test_pf_is_paid_from_what_is_owed(self):
        self.confirm(self.month((self.ali, "30", "", "")))
        self.confirm(self.card(fields("journal", amount="4100", debit="PF payable", credit="Bank")))  # 1,800 + 1,800 + the smallest charge 500 = 4,100, and insurance 75
        self.assertEqual(self.b.balance("PF payable"), -7500)

    def test_reports_agree(self):
        self.confirm(self.card(fields("payment", "Zoya Jan", amount="1000", account="Cash")))
        done = self.confirm(self.month((self.ali, "24", "1000", "200")))
        reg = reports.run(self.b, "salary_register", "2026-11-01", "2026-11-30")["sections"]
        self.assertEqual(reg[0]["total"][-1], 1127000)
        self.assertEqual(reg[1]["rows"][0][1:], [144000, 200000, 9000, 39000, 20000, 412000])
        sheet = reports.run(self.b, "balance_sheet", "2026-04-01", "2026-12-26")["sections"]
        self.assertIn(["Advances to staff", 100000], sheet[0]["rows"])
        self.assertIn(["Pay owed to staff", 1127000], sheet[1]["rows"])
        self.assertEqual(sheet[3]["total"][1], 0)
        trial = reports.run(self.b, "trial_balance", "", "2026-12-26")["sections"][0]["total"]
        self.assertEqual(trial[2], trial[3])
        self.assertIn(["Salaries", Decimal(1), 1300000], reports.run(self.b, "expenses", "2026-11-01", "2026-11-30")["sections"][0]["rows"])
        self.confirm(self.f.card(self.f.start_reversal(done["id"], "wrong", TODAY)))
        self.assertEqual(reports.run(self.b, "salary_register", "2026-11-01", "2026-12-26")["sections"][0]["total"][-1], 0)

    def test_slip_keeps_its_own_copy(self):
        done = self.confirm(self.month((self.ali, "24", "1000", "200")))
        self.b.save_staff(self.ali, {"pay": 9900000, "per": "month", "joined": "2026-04-01", "job": "<b>Manager</b>"})
        v = self.b.one("SELECT * FROM vouchers WHERE id=?", done["id"])
        page = invoice.slips(v, json.loads(v["details"])["people"])
        for words in ("Wage slip", "November 2026", "₹ 15,000.00 a month", "24 of 30 days", "₹ 11,270.00", "Income tax (TDS)", "Eleven Thousand Two Hundred"):
            self.assertIn(words.lower(), page.lower())
        self.assertNotIn("Manager", page)


class Pages(Local):
    def test_from_first_worker_to_slip(self):
        w = {"name": "Bashir Ali", "pay": "15000", "per": "month", "joined": "2026-04-01", "left_on": "", "pf": True, "esi": False, "job": "Helper"}
        self.assertIn("name and the pay", self.api("staff", {"staff": {**w, "pay": ""}}, ok=False))
        pid = self.api("staff", {"staff": w})["id"]
        self.assertIn("already on your staff list", self.api("staff", {"staff": w}, ok=False))
        self.app.books.add_party("Dar Traders", "01")
        self.assertEqual(self.api("staff", {"staff": {**w, "name": "dar traders"}}), {"same": "Dar Traders"})
        self.api("staff", {"staff": {**w, "name": "dar traders"}, "same": True})
        self.assertEqual([r["name"] for r in self.api("parties")["rows"]], [])  # workers are on their own page until they buy or sell something
        self.api("staff", {"id": pid, "staff": {**w, "name": "Bashir A", "pay": "16000"}})
        self.assertEqual(self.api(f"worker?id={pid}")["worker"]["pay"], 1600000)
        form = self.api("payroll?month=2026-06")
        self.assertEqual([(r["name"], r["days"]) for r in form["rows"]], [("Bashir A", "30"), ("Dar Traders", "30")])
        card = self.api("salary", {"month": "2026-06", "rows": [{"id": pid, "days": "30", "extra": "", "tds": ""}]})["card"]
        done = self.api("confirm", {"draft": card["draft"], "hash": card["preview"]["hash"]})["card"]["posted"]
        self.assertEqual([r["done"] for r in self.api("payroll?month=2026-06")["rows"]], ["SAL/26-27/0001", ""])
        for path, code in ((f"/slips/{done['id']}", 200), (f"/slips/{done['id']}/{pid}", 200), (f"/slips/{done['id']}/999", 404), ("/slips/999", 404)):
            self.assertEqual(self.ask(path)[0], code)
        home = self.api("staff")
        self.assertEqual(home["rows"][0]["owed"], 1408000)
        self.assertEqual(home["dues"][0][:2], ["PF payable", 192000 * 2 + 8000 + 50000])
        self.assertEqual(self.api(f"entry?id={done['id']}")["title"], "Salaries")

    def test_away_all_month_and_left_long_ago(self):
        ids = [self.api("staff", {"staff": {"name": n, "pay": "15000", "per": "month", "joined": "2026-04-01"}})["id"] for n in ("Bashir Ali", "Zoya Jan")]
        last = self.api("staff")["month"]
        card = self.api("salary", {"month": last, "rows": [{"id": ids[0], "days": "30"}, {"id": ids[1], "days": "0"}]})["card"]
        done = self.api("confirm", {"draft": card["draft"], "hash": card["preview"]["hash"]})["card"]["posted"]
        self.assertGreater(self.api("staff")["month"], last)  # nobody is waiting for that month any more
        self.assertEqual(self.api(f"payroll?month={last}")["rows"][1]["done"], "")  # and can still be entered
        self.assertIn(b"Slip made on", self.ask(f"/slips/{done['id']}")[1])
        db = self.app.books.db
        for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name='vouchers'").fetchall():
            db.execute(f"DROP TRIGGER {name}")
        db.execute("UPDATE vouchers SET details=json_remove(details,'$.none') WHERE type='salary'")
        self.assertEqual(self.api("staff")["month"], last)  # an entry without the list of who was away still opens
        self.reading = {**fields("expense", amount="500", category="Wages", account="Cash"), "notes": []}
        for left, kind in (("2026-06-20", "expense"), (self.api("state")["today"], "payment")):
            self.api("staff", {"id": ids[1], "staff": {"name": "Zoya Jan", "pay": "15000", "per": "month", "joined": "2026-04-01", "left_on": left}})
            card = self.api("chat", {"message": "paid wages 500 to Zoya Jan cash"})["card"]
            self.assertEqual(card["kind"], kind)
            self.api("cancel", {"draft": card["draft"]})

    def test_messages_about_pay(self):
        self.api("staff", {"staff": {"name": "Bashir Ali", "pay": "15000", "per": "month", "joined": "2026-04-01"}})
        self.reading = {**fields("expense", amount="15000", category="salary", account="Cash"), "notes": []}
        card = self.api("chat", {"message": "Bashir Ali ki salary 15000 cash di"})["card"]
        self.assertEqual((card["kind"], card["preview"]["entries"][-1]), ("payment", ["Staff", "15,000.00", ""]))
        self.assertEqual(self.api("chat", {"message": "paid salary 15000 cash"})["card"]["question"]["ask"], "party")
        self.assertEqual(self.api("chat", {"message": "salary kitni baaki hai"})["report"]["go"], "staff")
