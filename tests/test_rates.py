"""The table of GST rates and the search in it. Numbers were read from the CBIC PDFs on 2026-12-26."""
import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tools")]
import make_rates  # noqa: E402
import rates  # noqa: E402

ROWS = {(r["s"], r["n"]): r for r in rates.TABLE["rows"]}


def found(text, limit=12):
    return [(r["serial"], r["rate"]) for r in rates.search(text, limit)["rows"]]


class Table(unittest.TestCase):
    def test_every_serial_number_is_there_once(self):
        last = {"I": (516, ["272A"]), "II": (640, ["4A"]), "III": (19, []), "IV": (15, []), "V": (3, []), "VI": (2, []), "Nil": (172, ["87A"]), "Bricks": (4, []), "Handicrafts": (39, [])}
        want = {(s, n) for s, (top, more) in last.items() for n in [str(i + 1) for i in range(top)] + more}
        self.assertEqual(set(ROWS), want)
        self.assertEqual(len(rates.TABLE["rows"]), len(want))
        self.assertEqual(len(want), 1413)

    def test_each_schedule_has_its_rate(self):
        self.assertEqual({(r["s"], r["rate"]) for r in ROWS.values()}, {("I", "5"), ("II", "18"), ("III", "40"), ("IV", "3"), ("V", "0.25"), ("VI", "1.5"), ("Nil", "0"), ("Bricks", "12"),
                                                                        ("Handicrafts", "5"), ("Handicrafts", "3")})
        self.assertEqual({n for (s, n), r in ROWS.items() if r["rate"] == "3" and s == "Handicrafts"}, {"26", "27"})  # silver filigree, imitation jewellery

    def test_later_notifications_are_applied(self):
        for key, hsn, start, words in ((("I", "150"), "2202 99 21, 2202 99 29", "2026-05-01", "Fruit pulp"), (("I", "237"), "3101", "2026-11-01", "sea-weed extract"),
                                       (("I", "272A"), "4012", "2026-11-01", "Retreaded tractor tyres"), (("II", "138"), "4012", "2026-11-01", "other than retreaded tractor tyres"),
                                       (("II", "4A"), "2403 19 21, 2403 19 29", "2026-02-01", "Biris"), (("III", "14"), "2106 90 20", "2026-02-01", "Pan masala"),
                                       (("Nil", "87A"), "1211 90 13", "2026-11-01", "Psyllium seeds"), (("I", "48"), "1006", "2025-09-22", "Rice, pre-packaged and labelled")):
            row = ROWS[key]
            self.assertEqual((row["hsn"], row["from"], rates.TABLE["sources"][row["src"]]["from"]), (hsn, start, start))
            self.assertIn(words, row["text"])
        self.assertIn("namely: — a. Cement Bonded Particle Board; b. Jute", ROWS["I", "292"]["text"])  # the corrigendum of 18 September 2025

    def test_every_row_is_complete(self):
        for r in ROWS.values():
            self.assertTrue(r["hsn"] and r["text"] and 0 <= r["src"] < len(rates.TABLE["sources"]), r)
            self.assertNotRegex(r["text"], r"&\w+;|\s\s|Schedule [IVX]+ ?–|S\. No\.\s+Chapter")


class Search(unittest.TestCase):
    def test_everyday_words(self):
        for text, first in (("badam", ("Schedule I, S. No. 23", "5")), ("akhrot", ("Schedule I, S. No. 23", "5")), ("Kesar", ("Schedule I, S. No. 42", "5")),
                            ("chawal", ("Schedule I, S. No. 48", "5")), ("cement", ("Schedule II, S. No. 9", "18")), ("walnuts", ("Schedule I, S. No. 23", "5")),
                            ("cricket bat", ("Schedule I, S. No. 499", "5")), ("tooth paste", ("Schedule I, S. No. 246", "5"))):
            self.assertEqual(found(text)[0], first, text)
        self.assertEqual({r["rate"] for r in rates.search("sariya")["rows"]}, {"18"})
        self.assertIn("fabrics", rates.search("kapda")["rows"][0]["text"])

    def test_both_sides_are_shown_and_said(self):
        for text, words in (("rice", "packed and labelled against loose"), ("akhrot", "fresh against dried"), ("shirt", "sale price")):
            a = rates.search(text)
            self.assertGreater(len({r["rate"] for r in a["rows"]}), 1, text)
            self.assertIn(words, a["note"])
            self.assertIn("ask your CA", a["note"])
        self.assertEqual(rates.search("kesar")["note"], "")
        self.assertIn("23 entries", rates.search("kapda", 3)["note"])  # also counts what the limit hides

    def test_the_right_heading_is_among_the_first(self):
        for text, hsn in (("pvc pipe", "3917"), ("bijli ka taar", "8544"), ("mobile phone", "8517"), ("garam masala", "2103"), ("pesticide", "3808"), ("inverter battery", "8507"),
                          ("khubani", "0813"), ("chicken", "0203, 0204, 0205, 0206, 0207, 0208, 0209"), ("cold drink", "2202"), ("mirch powder", "0904"), ("cotton tshirt", "61"),
                          ("wooden chair", "9401 [other than 9401 10 00]"), ("pashmina shawl", "6117, 6214"), ("eent", "6904 10 00"), ("sariya", "7213 to 7215"), ("kambal", "63 [other than 6309]")):
            self.assertIn(hsn, [r["hsn"] for r in rates.search(text, 4)["rows"]], text)
        self.assertEqual(found("khubani")[0][1], "0")  # fresh apricots are exempt and dried ones are not
        self.assertIn("fresh against dried", rates.search("khubani")["note"])
        self.assertIn("handicrafts against other goods", rates.search("pashmina shawl")["note"])
        self.assertFalse([r["text"] for text in ("chai", "atta", "copper samovar") for r in rates.search(text)["rows"] if re.search(r"(?i)\bchain|\battach", r["text"])])
        for word, ways in rates.WORDS.items():
            self.assertTrue(rates.search(word)["rows"], word)
            for way in ways.split("|"):
                self.assertTrue(rates._by_code(way) if way.isdigit() else rates.search(way)["rows"], (word, way))

    def test_the_part_that_matched_is_named(self):
        part = {text: [r["part"] for r in rates.search(text)["rows"]] for text in ("akhrot", "ghee", "cement", "geyser", "0802")}
        self.assertEqual(part["akhrot"], ["Other nuts, dried, whether or not shelled or peeled, such … Walnuts", "Other nuts, fresh such as Almonds, Hazelnuts or filberts … walnuts"])
        self.assertEqual(part["ghee"][0], "Butter and other fats and oils derived from milk, including ghee")
        self.assertEqual((part["cement"][0], set(part["0802"])), ("", {""}))  # the entry begins with it; a code names no words
        self.assertNotIn("18", [rate for _, rate in found("petromax")])  # II 614 leaves it out in a bracket that the notification does not close

    def test_an_answer_carries_its_source(self):
        a = rates.search("biri")
        self.assertEqual(set(a), {"rows", "note", "made"})
        self.assertEqual(a["made"], rates.TABLE["made"])
        self.assertEqual(a["rows"], [{"rate": "18", "hsn": "2403 19 21, 2403 19 29", "text": "Biris", "part": "", "serial": "Schedule II, S. No. 4A", "notification": "Notification No. 19/2025-Central Tax (Rate)",
                                      "date": "2025-12-31", "from": "2026-02-01", "link": "https://taxinformation.cbic.gov.in/view-pdf/1010534/ENG/Notifications"}])

    def test_codes(self):
        self.assertEqual(found("0802 32 00"), [("Schedule I, S. No. 23", "5"), ("Schedule I, S. No. 24", "5"), ("S. No. 45", "0"), ("Schedule I, S. No. 25", "5"), ("S. No. 42", "0")])
        self.assertEqual(found("HSN 5005"), [("Schedule I, S. No. 325", "5"), ("S. No. 145", "0")])  # 5004 to 5006, then 50 to 55
        self.assertEqual(found("24031921"), [("Schedule II, S. No. 4A", "18")])  # 2403 leaves this one out
        self.assertEqual(found("2202")[0], ("Schedule III, S. No. 4", "40"))  # the heading itself, then its parts
        self.assertEqual(found("73239410")[0], ("Schedule II, S. No. 302", "18"))  # printed as 7323 9410
        self.assertEqual(found("2711 13 00")[:2], [("Schedule I, S. No. 208", "5"), ("Schedule I, S. No. 209", "5")])  # a comma is missing in the second
        for text in ("12", "802", "99999", "999999", "123456789"):
            self.assertEqual(rates.search(text)["rows"], [], text)

    def test_an_entry_is_not_found_by_what_it_leaves_out(self):
        self.assertEqual(found("paneer"), [("S. No. 17", "0")])  # not "Cheese, other than chena or paneer"
        self.assertEqual(found("shampoo"), [("Schedule I, S. No. 245", "5")])

    def test_catch_all_entries_are_never_offered_for_words(self):
        catch_all = {("II", n) for n in ("425", "464", "515", "520", "582", "638", "639")} | {("I", "145"), ("I", "193")}
        words = {w for key in catch_all for w in ROWS[key]["text"].replace(",", " ").split()}
        serials = {f"Schedule {s}, S. No. {n}" for s, n in catch_all}
        for text in [*words, *(ROWS[key]["text"] for key in catch_all), "goods not specified elsewhere"]:
            self.assertFalse(serials & {s for s, _ in found(text, 2000)}, text)

    def test_odd_input(self):
        for text in ("", "   ", "???", "the other goods", "<b>", "ਚਾਵਲ", "(" * 300, None):
            self.assertEqual(rates.search(text)["rows"], [], text)
        self.assertEqual(found("tea")[0], ("Schedule I, S. No. 34", "5"))
        self.assertFalse(any("teak" in r["text"].lower() for r in rates.search("tea", 100)["rows"]))


class Reading(unittest.TestCase):
    def test_a_table_is_read_by_the_place_of_the_words(self):
        def ln(top, *cells):
            return [(1, top, left + i, w) for left, text in cells for i, w in enumerate(text.split())]
        page = [w for part in (ln(10, (200, "Schedule I – 2.5%")), ln(20, (94, "(1)"), (150, "(2)"), (270, "(3)")), ln(30, (110, "1."), (146, "0101 21 00,"), (266, "Live pre-")),
                               ln(40, (146, "0101 29"), (266, "packed horses")), ln(50, (110, "2."), (146, "0202"), (266, "All goods")), ln(60, (72, "Explanation.— For the purposes of this notification,")),
                               ln(70, (150, "not a row"))) for w in part]
        self.assertEqual(make_rates.tables(page), {"I": ("2.5", [["1", "0101 21 00, 0101 29", "Live pre-packed horses"], ["2", "0202", "All goods"]])})

    def test_words_that_are_not_in_the_pdf_stop_it(self):
        page = [(1, 10, 100 + i, w) for i, w in enumerate("after 272 insert 4012 Retreaded tractor tyres".split())]
        make_rates.check(5, page, "4012", "Retreaded tractor tyres")
        with self.assertRaises(SystemExit):
            make_rates.check(5, page, "4012", "Retreaded tyres")


if __name__ == "__main__":
    unittest.main()
