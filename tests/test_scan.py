"""Scanned bills, from the file to the entry. What bill.py makes of the words has its own test. Made-up names only."""
import hashlib
import os
import tempfile
import unittest
from unittest import mock

from test_app import Local
from test_books import TODAY, Base, fields

import app
import scan
from flow import Refused

JPG = b"\xff\xd8\xff" + b"made-up picture"
GSTIN = "07AAAAA0000A1Z4"
READ = {"vendor": "Delhi Pipes", "vendor_gstin": GSTIN, "vendor_address": "Karol Bagh, Delhi", "vendor_phone": "", "bill_no": "DP/9", "date": "2026-12-05", "charges": [], "discount": "", "taxable": "1000.00", "cgst": "", "sgst": "", "igst": "180.00",
        "round_off": "", "total": "1180.00", "inclusive": False, "where": {}, "adds_up": True, "problems": [], "items": [{"name": "PVC pipe", "hsn": "3917", "qty": "10", "unit": "Nos", "price": "100", "rate": "18", "amount": "1000.00"}]}


def pdf(*lines, password=b""):
    """A small PDF with real text."""
    text = b"BT /F1 12 Tf 40 760 Td 16 TL " + b"".join(b"(%s) Tj T* " % line.encode() for line in lines) + b"ET"
    parts = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>", b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
             b"<</Length %d>>stream\n%s\nendstream" % (len(text), text), b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    out, at = b"%PDF-1.4\n", []
    for i, p in enumerate(parts, 1):
        at.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (i, p)
    return out + b"xref\n0 6\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % a for a in at) + b"trailer<</Size 6/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % len(out)


class Reading(unittest.TestCase):
    def test_a_pdf_with_text(self):
        """Also proves on this computer that the PDF reader works."""
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "a.pdf")
            with open(path, "wb") as f:
                f.write(pdf("Tax Invoice DP/9", "Delhi Pipes, Karol Bagh", "Total 1180.00"))
            page, = scan.run(path, folder)["pages"]
            self.assertEqual([w[0] for w in page["words"]], "Tax Invoice DP/9 Delhi Pipes, Karol Bagh Total 1180.00".split())
            self.assertEqual((page["width"], page["how"]), (scan.WIDE, "text"))
            first, last = page["words"][0], page["words"][-1]
            self.assertTrue(first[2] < last[2] < page["height"] and 0 < first[1] < 300, page["words"])
            with open(os.path.join(folder, page["picture"]), "rb") as f:
                self.assertEqual(f.read(8), b"\x89PNG\r\n\x1a\n")

    def test_hyphen_at_the_end_of_a_line(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "a.pdf")
            with open(path, "wb") as f:
                f.write(pdf("a long line of words here-", "and more words here"))
            self.assertIn("here-", [w[0] for w in scan.run(path, folder)["pages"][0]["words"]])

    def test_files_that_are_not_bills(self):
        with tempfile.TemporaryDirectory() as folder:
            for data in (b"", b"hello", b"%PDF-1.4 broken", b"\xff\xd8\xff broken"):
                path = os.path.join(folder, "x")
                with open(path, "wb") as f:
                    f.write(data)
                self.assertRegex(scan.run(path)["error"], "damaged|choose a photo|can't be read|text reader|couldn't read|could not read")


class Draft(Base):
    """What the user checked beside the picture becomes a purchase."""

    def bill(self, *items, **more):
        rows = [dict(zip(("name", "hsn", "qty", "unit", "rate", "amount"), i)) for i in items]
        return self.f.card(self.f.start_bill({"party": "Hill Hardware", "gstin": "01BBBBB1111B1Z1", "address": "Lal Chowk, Srinagar", "bill_no": "H-1", "date": "2026-12-05", "gst_mode": "extra", "items": rows, **more}, "bill.jpg", TODAY))

    def test_nothing_is_asked_twice(self):
        card = self.bill(("Wire red", "8544", "12", "coil", "18", "20220"), ("Wire black", "8544", "8", "coil", "18", "21920"), ("Freight", "9965", "1", "nos", "18", "500"), discount="1168.88", bill_total="48936", tax={"cgst": "3732.40", "sgst": "3732.40"})
        p = card["preview"]
        self.assertEqual((p["blocked"], p["total"]), ([], "48,936.00"))
        self.assertFalse([w for w in p["warnings"] if "prints" in w], p["warnings"])
        done = self.confirm(card)
        lines = self.b.all("SELECT * FROM lines WHERE voucher_id=?", done["id"])
        self.assertEqual(sum(ln["taxable"] for ln in lines), 4264000 - 116888)
        self.assertEqual([ln["moved"] for ln in lines], [12000, 8000, 1000])
        self.assertEqual(self.b.stock_now(self.b.find("items", "Freight")[0]["id"]) if hasattr(self.b, "stock_now") else 0, 0)
        party = self.b.find("parties", "Hill Hardware")[0]
        self.assertEqual((party["gstin"], party["state_code"], party["address"]), ("01BBBBB1111B1Z1", "01", "Lal Chowk, Srinagar"))

    def test_what_is_missing_is_asked(self):
        card = self.bill(("Wire red", "", "12", "coil", "18", "20220"))
        self.assertIn("The bill says 18%", card["question"]["text"])
        self.assertEqual([x["value"] for x in card["question"]["fields"]], ["Wire red", "coil", "", "18"])
        card = self.bill(("PVC pipe", "3917", "10", "nos", "12", "1000"), gstin="", party="Hill Two", bill_no="H-2", gst_mode="none")
        self.assertIn("is new", card["question"]["text"])  # no GSTIN, so the state is not certain

    def test_bill_against_the_books(self):
        card = self.bill(("PVC pipe", "3917", "10", "nos", "12", "1000"))
        self.assertIn("The bill says 12% GST, but PVC pipe (HSN 3917) is saved at 18%", card["question"]["text"])
        card = self.bill(("PVC pipe", "8544", "10", "nos", "18", "1000"), bill_no="H-3", bill_total="1300", tax={"cgst": "", "sgst": "", "igst": "180"})
        p = card["preview"]
        self.assertIn("more than the calculated", p["blocked"][0])
        self.assertTrue([w for w in p["warnings"] if "The bill says HSN 8544" in w] and [w for w in p["warnings"] if "prints IGST Rs 180.00, but this works out to Rs 0.00" in w], p["warnings"])
        with self.assertRaisesRegex(Refused, "discount"):
            self.bill(("PVC pipe", "3917", "10", "nos", "18", "1000"), discount="1000")

    def test_rate_from_the_bill_changes_the_item(self):
        card = self.bill(("PVC pipe", "3917", "10", "nos", "12", "1000"))
        self.f.answer(card["draft"], card["question"]["ask"], {"choice": "typed"})
        self.assertEqual(self.f.card(card["draft"])["preview"]["total"], "1,120.00")
        self.assertEqual(self.b.tax_of(self.b.find("items", "PVC pipe")[0]["id"], "2026-12-05")["rate"], "12")

    def test_wrong_hsn_can_be_put_right(self):
        card = self.bill(("Gate valve", "84819", "2", "nos", "18", "900"))
        self.assertIsNone(self.b.find("items", "Gate valve")[0])  # not half saved
        f = {x["name"]: x["value"] for x in card["question"]["fields"]}
        self.f.answer(card["draft"], card["question"]["ask"], {"fields": {**f, "hsn": "8481"}})
        self.assertEqual(self.f.card(card["draft"])["preview"]["total"], "1,062.00")

    def test_boxes_that_are_empty_or_wrong(self):
        pipe = ("PVC pipe", "3917", "10", "nos", "18", "20000")
        self.assertEqual(self.bill(pipe, discount="1,168.88")["preview"]["blocked"], [])
        count = self.b.one("SELECT COUNT(*) n FROM drafts")["n"]
        for item, more, says in ((pipe, {"date": ""}, "bill date"), (pipe[:4] + ("abc", "20000"), {}, "PVC pipe: .*abc"), (pipe[:4] + ("180", "20000"), {}, "PVC pipe: .*100%"), (pipe[:5] + ("",), {}, "PVC pipe: fill in the amount"), (pipe[:2] + ("",) + pipe[3:], {}, "PVC pipe: ")):
            with self.assertRaisesRegex(Refused, says):
                self.bill(item, **more)
        self.assertEqual(self.b.one("SELECT COUNT(*) n FROM drafts")["n"], count)  # nothing is left open

    def test_vendor_known_by_gstin(self):
        self.confirm(self.bill(("PVC pipe", "3917", "10", "nos", "18", "1000")))
        card = self.bill(("PVC pipe", "3917", "10", "nos", "18", "2000"), party="Karol Bagh Store", bill_no="H-9")
        self.assertIn("Hill Hardware", str(card["preview"]))

    def test_price_that_does_not_divide(self):
        for qty, amount, off in (("3", "100", "0.01"), ("7", "99.99", "33.33"), ("4999", "123456.78", "1"), ("0.375", "10.01", "0")):
            card = self.bill(("PVC pipe", "3917", qty, "nos", "18", amount), bill_no=f"Q{qty}", discount=off)
            v = self.confirm(card)
            self.assertEqual(self.b.one("SELECT taxable FROM lines WHERE voucher_id=?", v["id"])["taxable"], round(float(amount) * 100) - round(float(off) * 100))


class Pages(Local):
    def upload(self, data=JPG, read=READ, pages=None, name="b.jpg", code=200):
        got = pages or {"pages": [{"width": 1000, "height": 1400, "words": [["x", 1, 1, 1, 1]], "picture": ""}]}
        with mock.patch.object(app.scan, "run", return_value=got), mock.patch.object(app.bill, "read", return_value={**READ, **read}):
            status, out, _ = self.ask_raw(f"/api/upload/bill?name={name}", data)
        self.assertEqual(status, code, out)
        return out

    def test_from_picture_to_entry(self):
        r = self.upload()
        self.assertEqual((r["pages"], r["photo"], r["known"], r["seen"], r["bill"]["items"][0]["unit"]), ([[1000, 1400]], True, False, None, "nos"))
        code, data, head = self.ask(f"/scan/{r['file']}/0")
        self.assertEqual((code, data, head["Content-Type"]), (200, JPG, "image/jpeg"))
        self.assertEqual([self.ask(p)[0] for p in (f"/scan/{r['file']}/1", f"/scan/{'0' * 32}/0")], [404, 404])
        books = self.app.books
        self.assertFalse(os.path.exists(books.pictures))  # nothing is kept until there is an entry
        b = r["bill"]
        card = self.api("bill", {"file": r["file"], "fields": {"party": b["vendor"], "gstin": GSTIN, "address": b["vendor_address"], "bill_no": b["bill_no"], "date": b["date"], "gst_mode": "extra", "bill_total": b["total"], "discount": "", "tax": {"igst": "180.00"}, "items": b["items"]}})["card"]
        self.assertEqual((card["preview"]["blocked"], card["preview"]["total"]), ([], "1,180.00"))
        done = self.api("confirm", {"draft": card["draft"], "hash": card["preview"]["hash"]})["card"]["posted"]
        self.assertTrue(self.api(f"entry?id={done['id']}")["picture"])
        self.assertEqual(self.ask(f"/bill/{done['id']}")[1], JPG)
        name = hashlib.sha256(JPG).hexdigest() + ".jpg"
        self.assertEqual(os.listdir(books.pictures), [name])
        for _ in range(2):
            books.backup(fresh=True)
        kept = os.path.join(books.backup_dir, os.path.basename(books.pictures))
        self.assertEqual(os.listdir(kept), [name])
        again = self.upload(read={"vendor": "DELHI PIPES PVT"})
        self.assertEqual((again["seen"], again["known"], again["bill"]["vendor"]), ({"id": done["id"], "number": done["number"]}, True, "Delhi Pipes"))
        os.remove(os.path.join(books.pictures, name))
        code, data, _ = self.ask(f"/bill/{done['id']}")
        self.assertIn(b"backup folder", data)
        self.assertEqual(code, 404)

    def test_what_can_go_wrong(self):
        self.assertIn("JPG or PNG", self.upload(b"<html>", code=400)["error"])
        self.assertIn("damaged", self.upload(b"%PDF-1", pages={"error": "This PDF is damaged and can't be read."}, code=400)["error"])
        r = self.upload(pages={"error": "No words could be read."})  # the photo is still there to type from
        self.assertEqual(r["bill"]["problems"], ["No words could be read."])
        locked = self.upload(b"%PDF-1", pages={"error": "This PDF is locked. Type its password.", "password": True})
        self.assertTrue(locked["locked"])
        self.assertIn("choose the file again", self.api("bill", {"file": locked["file"], "fields": {}}, ok=False))  # never read, so there is nothing to keep
        self.assertIn("choose the file again", self.api("bill_again", {"file": "0" * 32, "password": "x"}, ok=False))
        self.assertEqual(self.ask("/bill/1")[0], 404)

    def test_same_file_as_expense_and_purchase(self):
        r = self.upload()
        done = self.post({**fields("expense", amount="1180", category="Rent", account="Cash", date="2026-12-05"), "file": r["file"]})
        b = r["bill"]
        send = {"file": r["file"], "fields": {"party": b["vendor"], "gstin": GSTIN, "address": b["vendor_address"], "bill_no": b["bill_no"], "date": b["date"], "gst_mode": "extra", "bill_total": b["total"], "items": b["items"], "tax": {}}}
        self.assertIn(f"This same file is already on {done['number']}. Is this a repeat?", self.api("bill", send)["card"]["preview"]["warnings"])
        self.api("company", {"company": {"name": "Second", "address": "Karol Bagh, Delhi", "gstin": "07BBBBB1111B1ZP", "invoice_prefix": "S/"}})
        self.assertIn("choose the file again", self.api("bill", send, ok=False))  # it belongs to the company before

    def test_a_bill_waits_while_something_else_is_open(self):
        first, r = self.api("state")["companies"][0]["key"], self.upload()
        send = {"file": r["file"], "fields": {"party": "Delhi Pipes", "gstin": GSTIN, "address": "Delhi", "bill_no": "DP/9", "date": "2026-12-05", "gst_mode": "extra", "bill_total": "1180", "items": r["bill"]["items"], "tax": {}}}
        self.ask_raw("/api/upload/statement?name=a.csv", b"Date,Details\n")  # a statement doesn't push the bill out
        self.api("company", {"company": {"name": "Second", "address": "Karol Bagh, Delhi", "gstin": "07BBBBB1111B1ZP", "invoice_prefix": "S/"}})
        self.assertIn("choose the file again", self.api("bill", send, ok=False))
        self.api("company", {"use": first})
        self.assertEqual(self.api("bill", send)["card"]["preview"]["total"], "1,180.00")

    def test_expense_with_its_bill(self):
        r = self.upload()
        done = self.post({**fields("expense", amount="118", category="Rent", account="Cash", date="2026-12-05"), "file": r["file"], "picture": "../../secret"})
        self.assertEqual(self.ask(f"/bill/{done['id']}")[1], JPG)
        plain = self.post({**fields("expense", amount="119", category="Rent", account="Cash", date="2026-12-05"), "picture": "../config.json"})  # only the app itself names a picture
        self.assertEqual(self.ask(f"/bill/{plain['id']}")[0], 404)


if __name__ == "__main__":
    unittest.main()
