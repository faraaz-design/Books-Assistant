"""Bank matching: adding rows, finding the entry, making one, and the reconciliation. Made-up names only."""
import datetime as dt
import random
import time
from unittest import mock

from test_app import Local
from test_books import TODAY, Base, fields

import bank
import reports
import statement


def rows(*lines, start=5000000):
    """(date, text, rupees) lines as statement.read() gives them, with a running balance"""
    out, total = [], start
    for date, text, amount, *ref in lines:
        total += round(amount * 100)
        out.append({"date": date, "text": text, "ref": ref[0] if ref else "", "amount": round(amount * 100), "balance": total})
    return {"rows": out, "account": "4321", "opening": start, "closing": total, "checked": True, "problems": []}


class Matching(Base):
    def setUp(self):
        super().setUp()
        self.confirm(self.f.card(self.f.start_opening({"money": [{"account": "Bank", "amount": "50000"}], "parties": [], "items": []}, "2026-12-01", TODAY)))
        self.b.add_party("Noor Stores", "01")

    def paid(self, kind, party, amount, date, account="Bank", **more):
        return self.confirm(self.card(fields(kind, party, amount=str(amount), account=account, date=date, **more)))["id"]

    def add(self, *lines, name="dec.csv", **more):
        return bank.add(self.b, "Bank", rows(*lines, **more), name)

    def found(self):
        return [([e["number"] for e in fits], sure) for _, fits, sure in bank.suggest(self.b, "Bank")]

    def state(self, end="2026-12-26"):
        r = bank.reconcile(self.b, "Bank", end)
        return {k: r[k] / 100 for k in ("books", "bank", "start", "gap", "waiting_sum", "missing_sum", "aside_sum")}

    def test_sure_and_unsure(self):
        self.paid("receipt", "Noor Stores", 5000, "2026-12-05")
        self.paid("receipt", "Galaxy Traders", 700, "2026-12-05")
        self.paid("receipt", "Noor Stores", 700, "2026-12-05")
        self.paid("payment", "Delhi Pipes", 900, "2026-12-05")
        self.add(("2026-12-05", "UPI/CR/512345678901/NOOR STOR/JAKA", 5000), ("2026-12-06", "UPI/CR/512345678902/GALAXY TR/SBIN", 700), ("2026-12-06", "UPI/DR/512345678903/SOMEONE ELSE/SBIN", -900), ("2026-12-07", "CASH DEP", 123))
        self.assertEqual(self.found(), [(["RCT/26-27/0001"], True), (["RCT/26-27/0002", "RCT/26-27/0003"], True), (["PAY/26-27/0001"], False), ([], False)])

    def test_two_equal_rows_and_one_entry(self):
        self.paid("payment", "Delhi Pipes", 900, "2026-12-05")
        self.add(("2026-12-05", "TRANSFER", -900), ("2026-12-05", "TRANSFER", -900))
        self.assertEqual([sure for _, sure in self.found()], [False, False])

    def test_match_needs_the_same_amount(self):
        a, b_ = self.paid("receipt", "Noor Stores", 300, "2026-12-05"), self.paid("receipt", "Galaxy Traders", 200, "2026-12-05")
        self.add(("2026-12-06", "CASH DEPOSIT", 500), ("2026-12-06", "CASH DEPOSIT", 300))
        one, two = [r["id"] for r in bank.open_rows(self.b, "Bank")]
        with self.assertRaisesRegex(ValueError, "come to Rs 300.00, but the bank says Rs 500.00"):
            bank.match(self.b, one, [a])
        bank.match(self.b, one, [a, b_])  # one deposit for two receipts
        for row, ids in ((two, [a]), (one, [a]), (999, [a])):
            with self.assertRaises(ValueError):
                bank.match(self.b, row, ids)
        self.assertEqual(self.state()["missing_sum"], 300)
        bank.unmatch(self.b, one)
        self.assertEqual(len(bank.open_rows(self.b, "Bank")), 2)

    def test_same_file_twice_and_overlap(self):
        lines = [("2026-12-02", "A", 10), ("2026-12-02", "A", 10), ("2026-12-03", "B", -5)]
        self.assertEqual(self.add(*lines), 3)
        self.assertEqual(self.add(*lines, name="again.csv"), 0)
        self.assertEqual(self.add(*lines, ("2026-12-03", "B", -5), name="longer.csv"), 1)
        for r in (plain := rows(*lines))["rows"]:
            r["balance"] = None  # the same rows from a file without a balance column
        self.assertEqual(bank.add(self.b, "Bank", plain, "plain.csv"), 0)
        self.assertEqual(bank.gaps(bank.open_rows(self.b, "Bank")), [])

    def test_books_and_bank_explained(self):
        cheque = self.paid("payment", "Delhi Pipes", 4000, "2026-12-01")
        self.paid("receipt", "Noor Stores", 5000, "2026-12-05")
        self.paid("payment", "Delhi Pipes", 1500, "2026-12-10")
        self.add(("2026-12-03", "SMS CHRG", -17.70), ("2026-12-05", "UPI/CR/512345678901/NOOR STORES/JAKA", 5000), ("2026-12-09", "CHQ PAID", -4000), ("2026-12-11", "RTN", 80), ("2026-12-11", "RTN", -80))
        self.assertEqual(self.state(), {"books": 49500, "bank": 50982.3, "start": 4000, "gap": 0, "waiting_sum": 3500, "missing_sum": 982.3, "aside_sum": 0})
        ids = {r["text"]: r["id"] for r in bank.open_rows(self.b, "Bank")}
        bank.match(self.b, ids["CHQ PAID"], [cheque])  # written before the statement begins, passed within it
        bank.match(self.b, ids["UPI/CR/512345678901/NOOR STORES/JAKA"], [bank.open_entries(self.b, "Bank")[0]["id"]])
        bank.aside(self.b, [r["id"] for r in bank.open_rows(self.b, "Bank") if r["text"] == "RTN"], "cheque came back")
        self.assertEqual(self.state(), {"books": 49500, "bank": 50982.3, "start": 0, "gap": 0, "waiting_sum": -1500, "missing_sum": -17.7, "aside_sum": 0})
        out = reports.run(self.b, "bank_reconciliation", "", "2026-12-26")
        self.assertEqual(out["sections"][0]["rows"], [["Balance in the books", 4950000], ["Money paid out in the books, not yet out of the bank", 150000], ["In the statement, not in the books", -1770]])
        self.assertEqual(out["sections"][0]["total"][1], 5098230)

    def test_undo_opens_the_row_again(self):
        v = self.paid("receipt", "Noor Stores", 5000, "2026-12-05")
        self.add(("2026-12-05", "X", 5000))
        bank.match(self.b, bank.open_rows(self.b, "Bank")[0]["id"], [v])
        card = self.f.card(self.f.start_reversal(v, "wrong name", TODAY))
        self.assertIn("matched with the bank statement", card["preview"]["warnings"][0])
        self.confirm(card)
        self.assertEqual((len(bank.open_rows(self.b, "Bank")), len(bank.open_entries(self.b, "Bank"))), (1, 0))

    def test_undoing_one_of_two_entries_opens_the_row(self):
        a, b_ = self.paid("receipt", "Noor Stores", 300, "2026-12-05"), self.paid("receipt", "Galaxy Traders", 200, "2026-12-05")
        self.add(("2026-12-06", "CASH DEPOSIT", 500))
        bank.match(self.b, bank.open_rows(self.b, "Bank")[0]["id"], [a, b_])
        self.confirm(self.f.card(self.f.start_reversal(b_, "wrong name", TODAY)))
        self.assertEqual((len(bank.open_rows(self.b, "Bank")), [e["id"] for e in bank.open_entries(self.b, "Bank")]), (1, [a]))

    def test_names_that_begin_alike(self):
        self.b.add_party("Bashir", "01")
        self.paid("receipt", "Bashir", 700, "2026-12-05")
        self.add(("2026-12-05", "UPI/CR/512345678902/BASHIR AHMA/SBIN", 700))
        self.assertEqual(self.found()[0][1], True)
        self.b.add_party("Bashir Ahmad Dar", "01")  # now the bank's words can mean either
        self.assertEqual(self.found(), [(["RCT/26-27/0001"], False)])

    def test_reference_inside_a_longer_number(self):
        self.paid("payment", "Delhi Pipes", 900, "2026-12-05", note="Cheque 9000123")
        self.add(("2026-12-05", "CHQ PAID", -900, "000123"))
        self.assertEqual(self.found()[0][1], False)
        self.paid("payment", "Delhi Pipes", 800, "2026-12-05", note="Cheque 000123")
        self.add(("2026-12-06", "CHQ PAID", -800, "123"), name="b.csv", start=4910000)
        self.assertEqual(self.found()[1][1], True)

    def test_small_cheque_numbers(self):
        for ref, note, want in (("000005", "Rent for 5 months", False), ("000012", "12 bags of cement", False), ("000045", "bill 45 dated 5/12", False), ("000026", "Paid on 05.12.26", False), ("000005", "Cheque for 5 months", False),
                                ("000005", "cheque no. 5", True), ("5", "Chq 000005", True), ("000005", "by 000005", True), ("612345678901", "UPI 612345678901", True), ("612345678901", "UPI 9612345678901", False), ("", "Cheque 5", False), ("000", "Cheque 000", False)):
            self.assertEqual(bank._numbered(ref, note), want, (ref, note))

    def test_customer_renamed_since(self):
        self.paid("receipt", "Noor Stores", 700, "2026-12-05")
        self.f.edit_party(self.b.find("parties", "Noor Stores")[0]["id"], {"name": "Noor Stores Srinagar"})
        self.add(("2026-12-05", "UPI/CR/512345678902/NOOR STOR/SBIN", 700))
        self.assertTrue(self.found()[0][1])

    def test_many_names_stay_fast(self):
        for i in range(600):
            self.b.add_party(f"Customer {i}", "01")
        self.b.add_party("Bashir Ahmad Dar", "01")
        self.paid("receipt", "Bashir Ahmad Dar", 700, "2026-12-05")
        self.add(*[("2026-12-05", f"UPI/CR/5123456{i:05d}/BASHIR AHM/SBIN", 700) for i in range(250)])
        start = time.perf_counter()
        self.found()
        self.assertLess(time.perf_counter() - start, 2)

    def test_entry_undone_after_the_statement_ends(self):
        self.confirm(self.f.card(self.f.start_reversal(self.paid("payment", "Delhi Pipes", 900, "2026-12-05"), "twice", "2026-12-20")))
        self.add(("2026-12-10", "SMS CHRG", -10))
        self.assertEqual(self.state("2026-12-10"), {"books": 49100, "bank": 49990, "start": 0, "gap": 0, "waiting_sum": 0, "missing_sum": -10, "aside_sum": 0})
        self.assertEqual(bank.reconcile(self.b, "Bank", "2026-12-10")["undone"], -90000)

    def test_entry_from_a_row(self):
        self.add(("2026-12-05", "UPI/CR/512345678901/NOOR STORES/JAKA", 5000, "512345678901"), ("2026-12-06", "UPI/CR/512345678902/N S AND CO/SBIN", 800), ("2026-12-07", "SMS CHRG", -17.7), ("2026-12-08", "ATM CASH", -2000), ("2026-12-09", "UPI/CR/512345678999/N S AND CO/SBIN", 900))
        g = [bank.guess(self.b, r) for r in bank.open_rows(self.b, "Bank")]
        self.assertEqual([(x["kind"], x["amount"], x.get("party"), x.get("debit"), x.get("credit")) for x in g],
                         [("receipt", "5000.00", "Noor Stores", None, None), ("receipt", "800.00", "N S And Co", None, None), ("journal", "17.70", None, "Interest and bank charges", "Bank"), ("journal", "2000.00", None, "Cash", "Bank"), ("receipt", "900.00", "N S And Co", None, None)])
        made = [self.card(fields(x["kind"], "Noor Stores" if x["kind"] == "receipt" else "", **{k: v for k, v in x.items() if k not in ("kind", "party")})) for x in g[:4]]
        done = [self.confirm(c) for c in made]
        self.assertEqual([r["amount"] for r in bank.open_rows(self.b, "Bank")], [90000])
        card = self.f.card(made[1]["draft"])
        self.assertEqual([t for _, t in card["offers"]], ["When the bank says “N S And Co”, it is Noor Stores"])
        self.assertEqual(self.f.card(made[0]["draft"])["offers"], [])  # the bank's name is the saved one already
        self.f.accept_offer(made[1]["draft"], 0)
        self.assertEqual(bank.guess(self.b, bank.open_rows(self.b, "Bank")[0])["party"], "Noor Stores")
        self.assertEqual(len(done), 4)

    def test_changed_amount_is_not_matched(self):
        self.add(("2026-12-05", "UPI/CR/512345678901/NOOR STORES/JAKA", 5000))
        g = bank.guess(self.b, bank.open_rows(self.b, "Bank")[0])
        card = self.card(fields("receipt", "Noor Stores", amount="4900", account="Bank", date="2026-12-05", bank_row=g["bank_row"]))
        self.assertIn("it won't be matched with that row", card["preview"]["warnings"][0])
        self.confirm(card)
        self.assertEqual(len(bank.open_rows(self.b, "Bank")), 1)

    def test_before_the_books_and_missing_rows(self):
        self.add(("2026-11-20", "OLD", 100), ("2026-12-02", "A", 10))
        self.add(("2026-12-10", "C", 10), name="later.csv", start=9000000)
        self.assertEqual([r["text"] for r in bank.open_rows(self.b, "Bank")], ["A", "C"])
        self.assertEqual(bank.gaps(bank.open_rows(self.b, "Bank")), ["2026-12-10"])
        self.assertEqual(self.state()["gap"], 90010 - 50120)
        with self.assertRaises(ValueError):
            bank.add(self.b, "Cash", rows(), "x")
        bank.remove(self.b, "Bank", "later.csv", self.b.one("SELECT added FROM bank_rows WHERE file='later.csv'")["added"])
        self.assertEqual(self.state()["gap"], 0)

    def test_books_without_an_opening_balance(self):
        self.b.cfg["bank_accounts"].append("Second")
        bank.add(self.b, "Second", rows(("2026-10-01", "OLD", 40), ("2026-12-02", "NEW", 10), start=1000), "x.csv")
        self.assertEqual(len(bank.open_rows(self.b, "Second")), 2)
        bank.aside_before(self.b, "Second", "2026-12-01")
        r = bank.reconcile(self.b, "Second", "2026-12-26")
        self.assertEqual((r["from"], r["start"], r["missing_sum"], r["aside_sum"], r["bank"]), ("2026-12-02", 5000, 1000, 0, 6000))

    def test_names(self):
        for name, text, want in (("Galaxy Traders", "UPI/CR/512345678902/GALAXY TR/SBIN", True), ("M/S Galaxy Traders", "NEFT-SBIN0001234-GALAXY TRADERS SRINAGAR-", True), ("Noor Stores", "UPI/CR/512345678901/NOORSTORES/JAKA", True), ("Mir", "UPI/CR/512345678901/MIR/JAKA", True),
                                 ("R S Traders", "UPI/CR/512345678901/R S TRADERS/JAKA", True), ("Galaxy Traders", "BY CASH GALAXY TRADERS LAL CHOWK", True), ("R S Traders", "UPI/CR/512345678902/GALAXY TRADERS/SBIN", False), ("A K Traders", "UPI/CR/512345678902/GALAXY TRADERS/JAKA", False),
                                 ("Mir Traders", "UPI/CR/512345678902/KASHMIR CARPETS/SBIN", False), ("Ali", "UPI/CR/512345678902/KHALID WANI/SBIN", False), ("Dar", "UPI/CR/512345678902/SARDAR SINGH/SBIN", False), ("Noor Stores", "UPI/CR/512345678902/NOOR MOHAMMAD/SBIN", False),
                                 ("Noor Stores", "BY CASH DEPOSIT LAL CHOWK", False), ("", "UPI/CR/512345678902/GALAXY TRADERS/SBIN", False)):
            self.assertEqual(bank.named(name, text), want, (name, text))

    def test_sure_needs_a_name_a_reference_or_the_same_kind(self):
        self.b.add_party("R S Traders", "01")
        self.paid("receipt", "R S Traders", 700, "2026-12-05")
        self.paid("receipt", "Noor Stores", 5000, "2026-12-05")
        self.paid("receipt", "Noor Stores", 44, "2026-12-05", note="Bank reference 633512345601")
        self.confirm(self.card(fields("journal", amount="900", debit="Cash", credit="Bank", date="2026-12-05")))
        self.add(("2026-12-04", "BY CASH DEPOSIT LAL CHOWK", 5000), ("2026-12-05", "ATM WDL SRINAGAR", -900), ("2026-12-06", "UPI/CR/512345678902/GALAXY TRADERS/SBIN", 700), ("2026-12-06", "TRANSFER", 44, "633512345601"))
        self.assertEqual([(len(fits), sure) for fits, sure in self.found()], [(1, False), (1, True), (1, False), (1, True)])

    def test_statement_removed_while_an_entry_is_open(self):
        self.add(("2026-12-05", "UPI/CR/512345678901/NOOR STORES/JAKA", 5000))
        row = bank.open_rows(self.b, "Bank")[0]
        card = self.card(fields("receipt", "Noor Stores", amount="5000", account="Bank", date="2026-12-05", bank_row=row["id"]))
        with self.assertRaisesRegex(ValueError, "still open. Confirm or cancel it first"):
            bank.remove(self.b, "Bank", "dec.csv", row["added"])
        bank.aside(self.b, [row["id"]], "not ours")
        self.assertIn("already matched, or it was left out", self.f.card(card["draft"])["preview"]["blocked"][0])
        self.f.cancel(card["draft"])
        bank.remove(self.b, "Bank", "dec.csv", row["added"])
        self.add(("2026-10-02", "GALAXY TRADERS", 5000))
        self.assertNotEqual(self.b.one("SELECT id FROM bank_rows")["id"], row["id"])  # a number is never used again

    def test_opening_balance_put_right(self):
        old = self.b.one("SELECT id FROM vouchers WHERE type='opening'")["id"]
        self.confirm(self.f.card(self.f.start_reversal(old, "wrong balance", TODAY)))
        self.confirm(self.f.card(self.f.start_opening({"money": [{"account": "Bank", "amount": "45000"}], "parties": [], "items": []}, "2026-12-10", TODAY)))
        self.assertEqual(bank.first_day(self.b, "Bank"), "2026-12-10")
        self.add(("2026-12-05", "OLD", 100), ("2026-12-12", "SMS CHRG", -10), ("2026-12-26", "SMS CHRG", -10), start=4490000)
        self.assertEqual(self.state(), {"books": 45000, "bank": 44980, "start": 0, "gap": 0, "waiting_sum": 0, "missing_sum": -20, "aside_sum": 0})

    def test_a_rule_never_turns_the_money_round(self):
        self.add(("2026-12-05", "UPI/CR/512345678902/N S AND CO/SBIN", 800), ("2026-12-06", "UPI/CR/512345678903/MOHD OWNER/SBIN", 9000), ("2026-12-07", "UPI/DR/512345678904/N S AND CO/SBIN", -300), ("2026-12-08", "UPI/DR/512345678905/MOHD OWNER/SBIN", -9000))
        r = bank.open_rows(self.b, "Bank")
        for f in (fields("receipt", "Noor Stores", amount="800", account="Bank", bank_row=r[0]["id"]), fields("journal", amount="9000", debit="Bank", credit="Owner's capital", bank_row=r[1]["id"])):
            card = self.card(f)
            self.confirm(card)
            self.f.accept_offer(card["draft"], 0)
        self.b.cfg["bank_accounts"].append("Second")
        self.assertEqual([bank.guess(self.b, x)["kind"] for x in r], ["receipt", "journal", "payment", "journal"])
        self.assertEqual(bank.guess(self.b, r[2])["party"], "Noor Stores")
        self.assertEqual([(g["debit"], g["credit"]) for g in (bank.guess(self.b, r[3]), bank.guess(self.b, {**dict(r[1]), "account": "Second"}))], [("Owner's capital", "Bank"), ("Second", "Owner's capital")])
        self.assertEqual(self.b.balance("Bank"), 5000000 + 80000 + 900000)

    def test_a_day_from_two_files(self):
        day = [("2026-12-09", "A", 100), ("2026-12-10", "B", 200), ("2026-12-10", "C", 300), ("2026-12-10", "D", 400)]
        whole = rows(*day)
        bank.add(self.b, "Bank", {**whole, "rows": whole["rows"][2:]}, "last.csv")
        bank.add(self.b, "Bank", whole, "all.csv")
        r = bank.reconcile(self.b, "Bank", "2026-12-26")
        self.assertEqual(([x["text"] for x in r["rows"]], r["bank"], r["gap"], bank.gaps(r["rows"])), (["A", "B", "C", "D"], 5100000, 0, []))

    def test_order_within_a_day(self):
        R = random.Random(3)
        for n in range(200):
            real = rows(*[("2026-12-10", str(i), R.choice((100, -100, 200, -50))) for i in range(R.randint(2, 12))])["rows"]
            mixed = R.sample(real, len(real))
            got = bank.in_order([{"date": "2026-12-09", "amount": 0, "balance": 5000000}, *mixed])[1:]
            self.assertEqual((bank.gaps(got), got[-1]["balance"], len(got)), ([], real[-1]["balance"], len(real)), n)

    def test_files_with_the_same_name(self):
        with mock.patch.object(bank, "now", side_effect=["2026-12-01T10:00:00", "x", "2026-12-02T10:00:00"] + ["x"] * 9):
            self.add(("2026-11-20", "NOV", 100), name="statement.csv")
        self.b.db.execute("UPDATE bank_rows SET added='2026-12-01T10:00:00'")
        self.add(("2026-12-20", "DEC", 100), name="statement.csv")
        bank.remove(self.b, "Bank", "statement.csv", "2026-12-01T10:00:00")
        self.assertEqual([r["text"] for r in self.b.all("SELECT text FROM bank_rows")], ["DEC"])

    def test_random_books_always_add_up(self):
        """Whatever is matched, left out or undone, the lines explain the whole difference (reconcile() checks the sum itself)."""
        R = random.Random(7)
        for _ in range(25):
            date = str(dt.date(2026, 12, 1) + dt.timedelta(days=R.randint(0, 20)))
            self.paid(R.choice(("receipt", "payment")), "Noor Stores", R.choice((100, 200, 350)), date)
        days = sorted(str(dt.date(2026, 12, 1) + dt.timedelta(days=R.randint(0, 25))) for _ in range(30))
        self.add(*[(d, "X", R.choice((100, 200, 350, -100, -200, -350))) for d in days])
        for n in range(40):
            open_, entries = bank.open_rows(self.b, "Bank"), bank.open_entries(self.b, "Bank")
            r = R.choice(open_)
            same = [e["id"] for e in entries if e["amount"] == r["amount"]]
            if same and R.random() < 0.7:
                bank.match(self.b, r["id"], [R.choice(same)])
            elif R.random() < 0.3:
                bank.aside(self.b, [r["id"]], "test")
            if n % 9 == 0 and entries:
                self.confirm(self.f.card(self.f.start_reversal(R.choice(entries)["id"], "test", TODAY)))
            for end in ("2026-12-08", "2026-12-15", "2026-12-26"):
                bank.reconcile(self.b, "Bank", end)


class Pages(Local):
    def upload(self, data=b"Date,Details", name="dec.csv", ok=True):
        code, out, _ = self.ask_raw(f"/api/upload/statement?name={name}", data)
        self.assertEqual(code == 200, ok, out)
        return out

    def test_file_to_match(self):
        read = rows(("2026-12-05", "UPI/CR/512345678901/NOOR STORES/JAKA", 5000), ("2026-12-07", "SMS CHRG", -17.7))
        with mock.patch.object(statement, "read", return_value=read):
            seen = self.upload()
        self.assertEqual((seen["rows"], seen["new"], seen["account"], seen["closing"]), (2, {"Bank": 2}, "Bank", 5498230))
        self.assertEqual(self.api("bank")["files"], [])  # nothing is kept before the user says so
        self.assertEqual(self.api("bank_add", {"file": seen["file"], "account": "Bank"})["text"], "2 new rows added")
        self.api("bank_add", {"file": seen["file"], "account": "Bank"}, ok=False)
        page = self.api("bank")
        make = [self.api(f"bank_guess?row={r['id']}") for r in page["rows"]]
        self.assertEqual([m["kind"] for m in make], ["journal", "receipt"])
        card = self.api("new", {"fields": {**fields("journal", **{k: v for k, v in make[0].items() if k != "kind"})}})["card"]
        self.api("confirm", {"draft": card["draft"], "hash": card["preview"]["hash"]})
        page = self.api("bank")
        self.assertEqual((page["count"], len(page["matched"])), (1, 1))
        self.api("bank_aside", {"rows": [page["rows"][0]["id"]], "reason": "not ours"})
        self.api("bank_unmatch", {"row": page["matched"][0]["id"]})
        self.assertEqual([r["sure"] for r in self.api("bank")["rows"]], [True])
        self.api("bank_match", {"pairs": self.api("bank")["sure"]})
        self.assertEqual((self.api("bank")["count"], len(self.api("bank")["aside"])), (0, 1))
        self.assertIn("already matched" , self.api("bank_match", {"pairs": [[1, [1]]]}, ok=False).lower().replace("is no longer open", "already matched"))
        self.assertIn("matched", self.api("bank_remove", {"account": "Bank", "name": "dec.csv", "added": page["files"][0]["added"]}, ok=False))

    def test_older_rows_can_be_reached(self):
        b = self.app.books
        bank.add(b, "Bank", rows(*[(f"2026-{m:02d}-{d:02d}", "X", 1) for m in range(4, 9) for d in range(1, 29)]), "old.csv")
        bank.aside_before(b, "Bank", "2026-08-20")
        page, whole = self.api("bank"), self.api("bank?all=all")
        self.assertEqual((len(page["aside"]), page["aside_count"], len(whole["aside"]), page["count"]), (100, 131, 131, 9))

    def test_unknown_columns_and_locked_file(self):
        class Odd(statement.Unknown):
            table = [["a", "b"]]
        with mock.patch.object(statement, "read", side_effect=Odd("Which column is which?")) as read:
            seen = self.upload()
            self.assertEqual(seen["table"], [["a", "b"]])
            self.api("statement", {"file": seen["file"], "columns": {"start": 0, "date": 0, "text": 1, "out": 2, "in": 3}})
            self.assertEqual(read.call_args[0][2]["text"], 1)
        locked = statement.Problem("This file is locked. Type its password.")
        locked.password_needed = True
        with mock.patch.object(statement, "read", side_effect=locked):
            self.assertTrue(self.upload()["locked"])
        self.assertIn("up to 25 MB", self.upload(b"", ok=False)["error"])
