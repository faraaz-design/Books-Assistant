"""Sending once and only once, with a pretend program in place of Tally and the others."""
import os
import sys
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_books import Base, fields  # noqa: E402
from transfers import Refused, Transfers, Unsure  # noqa: E402


class Pretend:
    def __init__(self):
        self.there, self.mode, self.can_find = {}, "ok", True

    def check(self):
        return "AI TEST"

    def prepare(self, v):
        return v["ref"]

    def find(self, v):
        return self.there.get(v["ref"], "") if self.can_find else None

    def send(self, v):
        if self.mode == "no":
            raise Refused("Ledger is missing")
        assert v["ref"] not in self.there, "sent twice"
        self.there[v["ref"]] = f"R{len(self.there) + 1}"
        if self.mode == "drops":
            raise Unsure("The connection broke")
        return self.there[v["ref"]]


class Sending(Base):
    def setUp(self):
        super().setUp()
        self.program = Pretend()
        self.buy()
        self.t = self.transfers(live=True)
        self.ids = [r["id"] for r in self.t.waiting("tally")]

    def transfers(self, **options):
        return Transfers(self.b, {"tally": options}, threading.Lock(), lambda key: self.program)

    def test_dry_run_sends_nothing(self):
        t = self.transfers()
        with self.assertRaisesRegex(Refused, "dry run"):
            t.send("tally", self.ids)
        with self.assertRaisesRegex(Refused, "dry run"):
            t.create_names("tally", self.ids)
        self.assertTrue(t.dry_run("tally", self.ids)[0]["text"].startswith("BA-"))
        self.assertEqual(self.program.there, {})

    def test_an_undo_waits_for_its_entry(self):
        paid = self.confirm(self.card(fields("payment", "Delhi Pipes", amount="10", account="Cash")))
        self.confirm(self.f.card(self.f.start_reversal(paid["id"], "typed twice", "2026-12-26")))
        spent, undone = [r["id"] for r in self.t.waiting("tally")][-2:]
        self.assertIn("is not in Tally yet", self.t.dry_run("tally", [undone])[0]["problem"])
        self.assertEqual([r["problem"] for r in self.t.dry_run("tally", [spent, undone])], ["", ""])
        self.assertEqual((self.t.send("tally", [undone])[0]["status"], self.program.there), ("refused", {}))
        self.assertEqual([r["status"] for r in self.t.send("tally", [undone, spent])], ["sent", "sent"])

    def test_a_return_and_a_file_wait_too(self):
        bill = self.b.one("SELECT id FROM vouchers WHERE type='purchase'")["id"]
        self.confirm(self.f.card(self.f.start_reversal(bill, "sent back", "2026-12-26")))
        back = [r["id"] for r in self.t.waiting("tally")][-1]
        self.program.file = lambda rows: len(rows)
        self.assertEqual((self.t.send("tally", [back])[0]["status"], self.program.there), ("refused", {}))
        with self.assertRaisesRegex(Refused, "is not in Tally yet"):
            self.t.file("tally", [back])
        self.assertEqual(self.t.file("tally", [back, bill]), 2)
        self.t.mark_file("tally", [bill])
        self.assertEqual(self.t.file("tally", [back]), 1)

    def test_never_twice(self):
        for _ in range(2):
            self.t.send("tally", self.ids)
        self.assertEqual((len(self.program.there), self.t.counts("tally")), (1, {"waiting": 0, "done": 1, "problems": 0}))

    def test_broken_connection(self):
        self.program.mode = "drops"
        self.assertEqual(self.t.send("tally", self.ids)[0]["status"], "unsure")
        self.program.mode = "ok"
        self.assertEqual(self.t.send("tally", self.ids)[0]["status"], "sent")
        self.assertEqual(len(self.program.there), 1)

    def test_broken_connection_when_it_cannot_be_looked_up(self):
        self.program.mode, self.program.can_find = "drops", False
        self.t.send("tally", self.ids)
        self.program.mode = "ok"
        self.assertEqual(self.t.send("tally", self.ids)[0]["status"], "unsure")  # asks the user instead of sending again
        self.t.settle("tally", self.ids[0], True)
        self.assertEqual(self.t.counts("tally")["done"], 1)

    def test_refused_can_be_sent_again(self):
        self.program.mode = "no"
        self.assertEqual(self.t.send("tally", self.ids)[0], {"id": self.ids[0], "status": "refused", "detail": "Ledger is missing"})
        self.program.mode = "ok"
        self.assertEqual(self.t.send("tally", self.ids)[0]["status"], "sent")

    def test_order_and_start_date(self):
        self.confirm(self.sell("1"))
        self.assertEqual([r["type"] for r in self.t.waiting("tally")], ["purchase", "sale"])
        self.assertEqual(self.transfers(**{"from": "2027-01-01"}).waiting("tally"), [])

    def test_two_sends_at_once(self):
        started, go = threading.Event(), threading.Event()
        send = self.program.send
        self.program.send = lambda v: (started.set(), go.wait(5), send(v))[2]
        first = threading.Thread(target=self.t.send, args=("tally", self.ids))
        first.start()
        started.wait(5)
        for again in (lambda: self.t.send("tally", self.ids), lambda: self.t.create_names("tally", self.ids), lambda: self.t.settle("tally", self.ids[0], False)):
            with self.assertRaisesRegex(Refused, "still being sent"):
                again()
        go.set()
        first.join()
        self.assertEqual((len(self.program.there), self.t.counts("tally")["done"]), (1, 1))

    def test_company_changed_half_way(self):
        self.confirm(self.sell("1"))
        names = iter(["AI TEST"])

        def check():
            try:
                return next(names)
            except StopIteration:
                raise Refused("Another company is open")
        self.program.check = check
        with self.assertRaisesRegex(Refused, "Another company"):
            self.t.send("tally", [r["id"] for r in self.t.waiting("tally")])
        self.assertEqual((len(self.program.there), self.t.counts("tally")), (1, {"waiting": 1, "done": 1, "problems": 0}))

    def test_note_is_kept(self):
        self.program.note = "Left as a draft"
        self.assertEqual(self.t.send("tally", self.ids)[0]["detail"], "Left as a draft")

    def test_no_file_for_an_entry_that_may_be_there(self):
        self.program.file = lambda rows: len(rows)
        self.assertEqual(self.t.file("tally", self.ids * 2), 1)
        self.program.mode, self.program.can_find = "drops", False
        self.t.send("tally", self.ids)
        with self.assertRaisesRegex(Refused, "may already be in"):
            self.t.file("tally", self.ids)


if __name__ == "__main__":
    unittest.main()
