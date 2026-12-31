"""What the code makes of the AI model's answer. The answers below are what the real model gave for these messages."""
import datetime as dt
import json
import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import nlu  # noqa: E402

with open(os.path.join(ROOT, "config.json"), encoding="utf-8") as f:
    CFG = json.load(f)


class Reading(unittest.TestCase):
    def read(self, message, party="", items=(), **more):
        answer = {"intent": "sale", "party": party, "items": [dict(zip(("name", "qty", "unit", "price"), i)) for i in items], "amount": "", "category": "", **more}
        with mock.patch.object(nlu, "ask_model", return_value=answer):
            return nlu.understand(message, CFG, dt.date(2026, 12, 26))

    def line(self, f, n=0):
        i = f["items"][n]
        return i["name"], i["qty"], i["unit"], i["price"]

    def test_a_total_is_not_the_price_of_one(self):
        f = self.read("sold 500 g kishmish to Rashid total 210", "Rashid", [("kishmish", "500", "g", "210")])
        self.assertEqual(self.line(f), ("kishmish", "500", "g", ""))
        f = self.read("bought 2 ton sariya from Bajrang Iron Store bill no 3096 total 1.16 lakh", "Bajrang Iron Store", [("sariya", "2", "ton", "116000")])
        self.assertEqual((self.line(f), f["bill_no"]), (("sariya", "2", "tonne", ""), "3096"))
        f = self.read("sold total 5 bags cement @ 400 to Rashid", "Rashid", [("cement", "5", "bags", "400")])
        self.assertEqual(self.line(f), ("cement", "5", "bag", "400"))

    def test_bill_numbers_are_read_whole(self):
        for text, number in (("invoice HP/26/0419 rs 72 per bottle", "HP/26/0419"), ("bill no 884", "884"), ("invoice 12/26-27 rs 5000", "12/26-27"), ("bill 45 kg", ""), ("invoice 11 nos", ""), ("bill number 5502", "5502")):
            self.assertEqual((nlu.roles(text)["bill_no"] or [""])[0], number, text)
        f = self.read("purchased 60 bottles cough syrup from Himgiri Pharma invoice HP/26/0419 rs 72 per bottle", "Himgiri Pharma", [("cough syrup", "60", "bottles", "72")])
        self.assertEqual(self.line(f), ("cough syrup", "60", "bottle", "72"))

    def test_prices_written_in_two_ways(self):
        f = self.read("3 pcs pashmina shawl @8500, 2 pcs stole 1800 each sold to Farooq", "Farooq", [("pashmina shawl", "3", "pcs", "8500"), ("stole", "2", "pcs", "1800")])
        self.assertEqual([self.line(f, n)[3] for n in (0, 1)], ["8500", "1800"])
        self.assertEqual((nlu.roles("185 ka ltr")["price"], nlu.roles("185 ka ltr")["price_unit"], nlu.roles("18 per cent gst")["price"]), (["185"], "litre", []))

    def test_the_town_after_a_name_is_the_address(self):
        for message, party, want in (("Nadeem Hardware Baramulla ko 25 pcs pipe becha 620 per pc", "Nadeem Hardware Baramulla", ("Nadeem Hardware", "Baramulla")),
                                     ("Bilal Traders Sopore ko 40 bags cement diya 430 ka ek", "Bilal Traders", ("Bilal Traders", "Sopore")),
                                     ("sold 5 bags cement @ 430 to Delhi Pipes", "Delhi Pipes", ("Delhi Pipes", "")),
                                     ("sold 5 bags cement @ 430 to Hotel Srinagar", "Hotel Srinagar", ("Hotel Srinagar", ""))):
            f = self.read(message, party, [("cement", "5", "bags", "430")])
            self.assertEqual((f["party"], f["address"]), want, message)
        f = self.read("make bill Aarti Boutique, Raghunath Bazar Jammu - 12 ladies suit @ 1450", "Aarti Boutique", [("ladies suit", "12", "", "1450")])
        self.assertEqual((f["address"], self.line(f)), ("Raghunath Bazar Jammu", ("ladies suit", "12", "", "1450")))
        self.assertEqual(self.read("bill to Aarti Boutique, Raghunath Bazar Jammu - 180001, 5 bags cement @ 400", "Aarti Boutique")["address"], "Raghunath Bazar Jammu - 180001")

    def test_a_corrected_spelling_goes_back_to_what_was_typed(self):
        f = self.read("sold 15 mtr coper wire to javid electrician 48 per mtr", "Javid Electrician", [("copper wire", "15", "mtr", "48")])
        self.assertEqual(self.line(f), ("coper wire", "15", "metre", "48"))
        self.assertEqual(self.read("sold 15 mtr wire to javid 48 per mtr", "Mohammed Traders", [("wire", "15", "mtr", "48")])["party"], "")  # invented names still go

    def test_names_the_model_cut_or_missed(self):
        for message, party, want in (("sale - Yasmeen Jan, House No 22 Karan Nagar, 2 tola attar gulab @900", "Yasmeen", ("Yasmeen Jan", "House No 22 Karan Nagar")),
                                     ("maal aaya Novelty Plastics se: 10 dozen balti 1080/dozen", "Maal aaya", ("Novelty Plastics", "")),
                                     ("bought 60 crate apple from Showkat Orchards Shopian, rate 900", "", ("Showkat Orchards", "Shopian")),
                                     ("Kissan Beej Bhandar, R S Pura se 50 kg beej liya 95 rs kg", "Kissan Beej Bhandar, R S Pura", ("Kissan Beej Bhandar", "R S Pura")),
                                     ("Gulzar Ahmad, Tral wale ko 2 quintal khal diya 3400 per quintal", "Gulzar Ahmad", ("Gulzar Ahmad", "Tral")),
                                     ("sold to Rashid from Lal Chowk Srinagar 2 kg kesar @ 900", "Rashid", ("Rashid", "Lal Chowk Srinagar")),
                                     ("counter pe 4 ltr doodh becha 62 rs litre", "Counter", ("", "")), ("Received 5000 UPI se", "", ("", "")), ("Aaj Rashid ne 500 diye", "", ("Rashid", ""))):
            f = self.read(message, party)
            self.assertEqual((f["party"], f["address"]), want, message)

    def test_sizes_stay_in_the_name(self):
        for message, item, want in (("sold 8 pcs pressure cooker 5 ltr to Rashid 1250 each", ("pressure cooker", "8", "pcs", "1250"), "pressure cooker 5 ltr"),
                                    ("sold 10 box floor tiles 2x2 to Rashid @ 700", ("floor tiles", "10", "box", "700"), "floor tiles 2x2"),
                                    ("sold 40 strips paracetamol 500mg to Rashid @ 18", ("paracetamol 500mg", "40", "strips", "18"), "paracetamol 500mg"),
                                    ("sold paracetamol 500mg 40 strips to Rashid @ 18", ("paracetamol 500mg 40 strips", "40", "strips", "18"), "paracetamol 500mg"),
                                    ("sold 2 tola attar gulab to Rashid @ 900", ("tola attar gulab", "2", "tola", "900"), "attar gulab"),
                                    ("sold dahi 20 kg to Rashid @ 75", ("dahi", "20", "kg", "75"), "dahi")):
            self.assertEqual(self.line(self.read(message, "Rashid", [item]))[0], want, message)

    def test_short_and_misspelt_words_say_what_kind_of_entry_it_is(self):
        for text, kind in (("8200 rcvd Peer Kiryana upi", "receipt"), ("purana bakaya 5000 mil gaya Tariq Lone se", "receipt"), ("payed 7500 to Dogra Suppliers", "payment"), ("becha Gulzar Hardware ko 50 pcs pipe @ 180 each bill no 342", "sale"), ("Sunrise School cleared their dues, 48750 cheque", "receipt"), ("Shah Timber Store ka 18750 chuka diya", "payment"), ("Rashid ne udhaar chuka diya 500", "receipt"), ("insurance premium 5600 bhara", "expense"),
                           ("Nusrat bought 1 steel almirah from us 14500", "sale"), ("30 carton pani Shaan Caterers ko gaya @110", "sale"), ("Verma ji le gaye 2 bori chawal, rate 4800 per bori", "sale"), ("Khajuria se 8 than kapda uthaya 3200 per than", "purchase"),
                           ("counter pe 4 ltr doodh bika 62 rs litre", "sale"), ("pymt done to himgiri pharma 4320", "payment"), ("Purchse 15 ltr paint 310 per ltr from Raina Paints", "purchase"), ("sld 15 mtr wire to javid 48 per mtr", "sale"),
                           ("kharida 50 pcs pipe Gupta Steel se 540 ka ek", "purchase"), ("liya 6 coil wire Deepak House se 1850 per coil", "purchase"), ("diya 6 coil wire Deepak House ko 1850 per coil", "sale")):
            self.assertEqual(nlu.cue_intent(text), kind, text)

    def test_who_gave_and_who_took(self):
        for kind, texts in (
            ("payment", ("Dar ne humse 5000 liye",
                 "Dar took 5000 from us",
                 "we cleared his payment 5000",
                 "we have cleared their dues 5000",
                 "just paid 5000 to Rashid",
                 "today paid 5000 to Rashid",
                 "hum ne Rashid ko 5000 diye",
                 "main ne Rashid ko 5000 diye",
                 "maine Rashid ko 5000 diye",
                 "gave Rashid 5000",
                 "we paid 5000 to Rashid",
                 "Rashid received 5000 from us",
                 "Shaam ko Rashid ko 5000 diye")),
            ("sale", ("Dar ne humse 5 bag cement liya",
                 "Rashid ko 5 bag cement mil gaya @400",
                 "30 carton pani Shaan Caterers ko gaya @110",
                 "we gave 50 bags to Rashid @400",
                 "Tariq bhai ne 5 bag cement liya @400",
                 "Hum ne 5 bag cement becha Rashid ko @400",
                 "make invoice to Rashid 5 bags cement @400", "Raj Medicos took 200 strips paracetamol on credit, rate 14.50")),
            ("receipt", ("Rashid cleared his dues 5000",
                 "today Rashid paid 5000",
                 "Rashid has cleared his balance 5000",
                 "Rashid ne hum ko 5000 diye",
                 "Rashid ne mujhe 5000 diye",
                 "Rashid gave me 5000",
                 "Rashid sent us 5000 by upi",
                 "Rashid paid 5000 to us",
                 "Rashid gave 5000",
                 "hume 5000 mile Rashid se",
                 "received 5000 from Rashid")),
            ("", ("shaam ko 50 bag cement aa gaya @400",
                 "raat ko 5 bag cement kharab ho gaya",
                 "5 bag cement toot gaya",
                 "mere bhai ne 5 bag cement liya Dar Cement 400 per bag",
                 "New India Insurance paid 45000",
                 "Shah Maintenance Services paid 12000")),
            ("purchase", ("Khyber Cement gave 50 bags to us @ 400",
                 "Khyber Cement sold us 50 bags cement @400",
                 "Khyber Cement gave us 50 bags @400", "we took 50 bags from Khyber Cement @400",
                 "Khyber Cement ne hume 50 bags diye @400",
                 "main ne 5 bag cement liya @400",
                 "maine 5 bag cement liya Dar Cement se @400",
                 "hum ne 5 bag cement liya Dar se")),
            ("expense", ("rent paid 5000",
                 "Shop rent paid 5000",
                 "Electricity Bill paid 1200",
                 "insurance paid 45000",
                 "paid 300 for tea")),
        ):
            for text in texts:
                self.assertEqual(nlu.cue_intent(nlu.normalise(text)), kind, text)

    def test_two_hundred_messages_are_read_right_or_asked(self):
        """directions.txt: kind|message, no kind where the app should ask. 174 of them were written by someone who had not seen the rules."""
        with open(os.path.join(os.path.dirname(__file__), "directions.txt"), encoding="utf-8") as f:
            rows = [line.rstrip("\n").split("|", 1) for line in f]
        got = [(want, nlu.cue_intent(nlu.normalise(text)), text) for want, text in rows]
        self.assertEqual([g for g in got if g[1] and g[1] != g[0]], [("", "payment", "paid 3000")])  # nobody is named, so the app asks who anyway
        self.assertGreater(sum(want == kind for want, kind, _ in got), 175)

    def test_other_words_do_not_become_part_of_a_name(self):
        for message, party, want in (("Received from Rashid Rs 5000", "Rashid", ("Rashid", "")), ("Paid Dar Traders Rs 12000", "Dar Traders", ("Dar Traders", "")), ("Received 5000 from Rashid Paytm se", "Rashid", ("Rashid", "")),
                                     ("Altaf Sopore ne 5000 diye", "Altaf", ("Altaf", "Sopore")), ("Google Pay se 5000 aaya", "", ("", "")), ("Maine Rashid ko 5000 diye", "", ("Rashid", "")), ("Monday ko 5000 diye", "", ("", "")),
                                     ("J&K Bank se 5000 aaya", "", ("", "")), ("bought 10 pcs shawl from New Delhi @900", "", ("", "New Delhi")), ("bought 10 pcs shawl from Hotel Srinagar @900", "Hotel Srinagar", ("Hotel Srinagar", "")),
                                     ("sold to Shah, Dar and Co 5 bags cement @ 400", "Shah, Dar and Co", ("Shah, Dar and Co", ""))):
            f = self.read(message, party)
            self.assertEqual((f["party"], f["address"]), want, message)
        for party, want in (("Rashid", "Rashid"), ("Rashid Cement", "Rashid Cement")):
            self.assertEqual(self.read("Sold to Rashid Cement 5 bags @400", party, [("cement", "5", "bags", "400")])["party"], want)

    def test_a_weekday_is_the_last_one_that_was(self):  # today is Saturday 26 December 2026
        for text, date in (("Monday ko 5000 diye Rashid ko", "2026-12-21"), ("sold 5 bags to Rashid on Friday", "2026-12-25"), ("received 5000 last Saturday", "2026-12-19"), ("Saturday ko 5000 aaya", "2026-12-26"),
                           ("sold 5 bags to Rashid, will pay on Monday", "None"), ("Rashid ko 5 bag diya, Monday ko paisa dega", "None"), ("sold 5 bags to Monday Mart", "None"),
                           ("sold 5 bags to Rashid @400, delivery on Monday", "None"), ("Rashid ko 5 bag diya @400, baki Monday ko", "None"), ("Rashid ko 5 bag diya, agle Monday ko", "None"), ("received due payment 5000 from Rashid on Friday", "2026-12-25"),
                           ("made payment on Friday to Rashid 5000", "2026-12-25"), ("sold 5 bags to Omega Traders @400 on Friday", "2026-12-25"), ("received 5000 on Friday 18/12 from Rashid", "2026-12-18"), ("pichle Saturday ko 5000 aaya", "2026-12-19")):
            self.assertEqual(str(nlu.take_date(text, dt.date(2026, 12, 26))[0]), date, text)

    def test_unit_words_and_prices_in_item_names(self):
        for message, item, want in (("sold 10 box file to Rashid @ 40", ("box file", "10", "box", "40"), "box file"), ("sold 20 tin sheet to Rashid @ 400", ("tin sheet", "20", "tin", "400"), "tin sheet"),
                                    ("bought 60 crate apple from Rashid @ 900", ("crate apple", "60", "crate", "900"), "apple"), ("sold 5 nos number plate to Rashid @ 90", ("number plate", "5", "nos", "90"), "number plate"), ("sold cement 5x400 to Rashid", ("cement", "5", "", "400"), "cement"),
                                    ("sold 5 pcs shirt medium size to Rashid @ 400", ("shirt medium", "5", "pcs", "400"), "shirt medium"), ("sold 5 pcs shirt size XL to Rashid @ 400", ("shirt", "5", "pcs", "400"), "shirt size XL"),
                                    ("sold 5 pcs pipe size 4 inch to Rashid @ 400", ("pipe", "5", "pcs", "400"), "pipe size 4 inch"), ("sold 5 pcs pressure cooker 5 ltr to Rashid @ 400", ("pressure cooker 5 ltr", "5", "pcs", "400"), "pressure cooker 5 ltr"),
                                    ("sold 5 pcs pressure cooker 5 ltr to Rashid @ 400", ("pressure cooker", "5", "pcs", "400"), "pressure cooker 5 ltr"), ("bought 5 quintal atta 10 bags from Rashid @ 3000", ("atta", "5", "quintal", "3000"), "atta")):
            f = self.read(message, "Rashid", [item])
            self.assertEqual(self.line(f)[:2] + self.line(f)[3:], (want, item[1], item[3]), message)


if __name__ == "__main__":
    unittest.main()
