"""Finds goods in rates.json, the official GST rate lists. Only suggestions: the full wording decides, and a CA confirms."""
import json
import re
import textwrap
import unicodedata
from collections import Counter
from decimal import Decimal
from pathlib import Path

TABLE = json.loads((Path(__file__).resolve().parent / "rates.json").read_text(encoding="utf-8"))  # made by tools/make_rates.py

# Everyday word: words the notifications use, or a heading for entries that say only "All goods"; | parts other ways to find it. Only helps to find entries, never decides a rate.
WORDS = {
    "badam": "almond", "akhrot": "walnut", "kaju": "cashew", "pista": "pistachio", "kishmish": "raisin", "munakka": "raisin", "khajur": "date", "chuara": "date",
    "anjeer": "fig", "khubani": "apricot|fruit dried mixture", "apricot": "fruit dried mixture", "apple": "fruit dried mixture", "cherry": "fruit dried mixture",
    "plum": "fruit dried mixture", "groundnut": "ground nut", "peanut": "ground nut", "moongfali": "ground nut", "nariyal": "coconut", "seb": "apple|fruit dried mixture",
    "angoor": "grape", "kela": "banana", "aam": "mango", "phal": "fruit", "sabzi": "0709|vegetable", "vegetable": "0709", "aloo": "potato", "pyaz": "onion", "tamatar": "tomato",
    "lahsun": "garlic", "kesar": "saffron", "zafran": "saffron", "elaichi": "cardamom", "laung": "clove", "dalchini": "cinnamon", "mirch": "capsicum|0709",
    "mirchi": "capsicum|0709", "chilli": "capsicum|0709", "haldi": "turmeric", "adrak": "ginger", "jeera": "cumin", "dhania": "coriander", "saunf": "fennel",
    "hing": "asafoetida", "masala": "2103|spice", "namak": "salt", "cheeni": "1701|sugar", "chini": "1701|sugar", "sugar": "1701", "gud": "jaggery", "shahad": "honey",
    "chai": "tea", "kahwa": "tea", "kehwa": "tea", "doodh": "milk", "dahi": "curd", "makkhan": "butter", "anda": "egg", "ande": "egg", "machli": "fish|0304",
    "trout": "fish|0304", "fish": "0304", "gosht": "meat|0204", "meat": "0204", "mutton": "meat|0204", "chicken": "fowl|0207", "tel": "1507|1512|1514|oil",
    "oil": "1507|1512|1514", "sarson": "mustard", "chawal": "rice", "gehu": "wheat", "gehun": "wheat", "atta": "wheat flour", "maida": "wheat flour", "sooji": "1103",
    "suji": "1103", "soyabean": "soya bean", "soybean": "soya bean", "besan": "flour leguminous", "dal": "0713|leguminous", "daal": "0713|leguminous",
    "rajma": "0713|leguminous", "rajmash": "0713|leguminous", "razma": "0713|leguminous", "chana": "0713|leguminous", "pulse": "0713|leguminous", "makki": "maize",
    "jau": "barley", "mithai": "sweetmeat", "sweets": "sweetmeat", "papad": "pappad", "pani": "water", "juice": "2009|fruit juice", "colddrink": "2202", "softdrink": "2202",
    "coke": "2202", "pepsi": "2202", "soda": "2202", "pickle": "2001", "achar": "2001", "ketchup": "2103", "toffee": "1704", "maggi": "1902", "sevai": "seviyan",
    "kapda": "fabric", "kapde": "fabric", "cloth": "fabric", "clothes": "apparel", "garment": "apparel", "shirt": "apparel crocheted", "kurta": "apparel crocheted",
    "jacket": "apparel", "pheran": "apparel crocheted", "phiran": "apparel crocheted", "sweater": "apparel crocheted", "jeans": "apparel crocheted",
    "trouser": "apparel crocheted", "sock": "apparel crocheted", "tshirt": "apparel crocheted", "saree": "fabric", "shawl": "clothing crocheted", "stole": "clothing crocheted",
    "scarf": "clothing crocheted", "muffler": "clothing crocheted", "pashmina": "shawl|clothing crocheted", "loi": "shawl|clothing crocheted",
    "blanket": "made up textile article set", "kambal": "made up textile article set", "bedsheet": "made up textile article set", "towel": "made up textile article set",
    "namda": "felt carpet", "gabba": "embroidery", "handbag": "hand bag", "cricket": "sports goods", "bat": "sports goods", "kapas": "cotton", "sooti": "cotton",
    "resham": "silk", "oon": "wool", "dhaga": "thread", "razai": "quilt", "gadda": "mattress", "takiya": "pillow", "kaleen": "carpet", "qaleen": "carpet", "rug": "carpet",
    "dari": "durries", "shoe": "footwear", "joote": "footwear", "chappal": "footwear", "sandal": "footwear", "sariya": "7213|bars rods steel", "saria": "7213|bars rods steel",
    "tmt": "7213|bars rods steel", "loha": "iron", "eent": "brick", "ret": "sand", "bajri": "gravel", "patthar": "stone", "sangmarmar": "marble", "lakdi": "wood",
    "wooden": "wood", "door": "4418", "tile": "6907", "toilet": "lavatory", "tala": "padlock", "keel": "nail", "taar": "wire", "bijli": "electric", "switch": "8536",
    "pvc": "plastic", "kangri": "wickerwork", "nal": "tap", "rang": "paint", "bartan": "utensil", "samovar": "utensil", "tawa": "utensil", "pressurecooker": "utensil",
    "bulb": "8539|9405|lamp", "led": "8539|9405", "ring": "7113|jewellery", "necklace": "7113|jewellery", "chulha": "stove", "pankha": "fan", "kagaz": "paper",
    "kitab": "printed book", "lifafa": "envelope", "sabun": "soap", "manjan": "tooth powder", "mombatti": "candle", "khilona": "toy", "khilone": "toy", "chhata": "umbrella",
    "chhatri": "umbrella", "cycle": "bicycle", "bike": "motorcycle", "scooter": "8711", "scooty": "8711", "helmet": "6506", "sona": "gold|7113", "chandi": "silver|7113",
    "silver": "7113", "gold": "7113", "zevar": "7113|jewellery", "jewelry": "7113|jewellery", "jewellery": "7113", "chudi": "bangle", "choodi": "bangle",
    "dawa": "medicament|drug medicine", "dawai": "medicament|drug medicine", "medicine": "medicament|drug medicine", "khad": "fertiliser", "isabgol": "psyllium",
    "fertilizer": "fertiliser", "urea": "3102", "pesticide": "3808", "beej": "seed", "ghadi": "9102|watch", "watch": "9102", "chashma": "spectacle", "jhadu": "broom",
    "tv": "television", "ac": "air conditioning", "fridge": "refrigerator", "mobile": "8517", "phone": "8517", "telephone": "8517", "smartphone": "8517",
    "charger": "static converter", "ups": "static converter", "inverter": "static converter", "battery": "8507|8506", "geyser": "water heater", "copy": "exercise book",
    "toothbrush": "tooth brush", "detergent": "washing preparation", "mixer": "8509", "grinder": "8509", "ironpress": "smoothing iron", "cylinder": "7311",
    "bucket": "3924|7323", "balti": "3924|7323", "watertank": "3925", "chadar": "flat rolled", "tinsheet": "flat rolled", "sheesha": "glass", "incense": "agarbatti",
    "hammer": "8205", "knife": "knives", "cup": "6911|6912", "crockery": "6911|6912", "thermos": "9617", "ball": "sports goods", "football": "sports goods", "lipstick": "3304",
    "torch": "8513", "koyla": "coal", "rassi": "rope", "tarpaulin": "made up textile article set", "mcb": "8536", "hinge": "8302", "sanitizer": "3808", "matchbox": "3605",
    "cigarette": "2402", "gutkha": "pan masala|2403", "diaper": "9619", "suit": "apparel crocheted", "dupatta": "clothing crocheted", "laptop": "data processing",
    "computer": "data processing", "almirah": "9403|furniture", "furniture": "9403", "kursi": "9401", "chair": "9401", "sofa": "9401", "tire": "tyre"}
# These never find an entry on their own. SOFT words only move the better match up.
STOP = set("the and for with from other goods all not than gst rate hsn tax kind used use including such item items product products article articles per made any which wala wali pre refined of or in to by on chapter schedule heading specified elsewhere included".split())
SOFT = {"packed": "packaged", "packet": "packaged", "packaged": "packaged", "labelled": "labelled", "fresh": "fresh", "dry": "dried", "dried": "dried", "frozen": "frozen", "powder": "powder", "loose": ""}

_CODE = r"(?<!\d)(?:\d{4}(?: ?\d\d){0,2}|\d\d)(?!\d)"
_OUT = r"(?:other than|except|excluding|but not|not containing|not including|whether or not)\b"
_REST = r"[^;]*\bnot (?:elsewhere )?(?:specified|included)\b(?:[^;]*?(?=such as)|[^;]*)"  # a part of an entry that takes what no other entry names


def _codes(text):
    """[(first, last)] headings printed in a piece of text. A single heading is a range of one."""
    return [(a.replace(" ", ""), (b or a).replace(" ", "")) for a, b in re.findall(rf"({_CODE})(?: to ({_CODE}))?", text)]


def _one(word):
    """walnuts -> walnut, boxes -> box, berries -> berry"""
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if word.endswith(("sses", "shes", "ches", "xes", "toes", "goes")):
        return word[:-2]
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def _words(text):
    return [_one(w) for w in re.findall(r"[a-z]+", unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower())]


def _seen(text):
    """The text with goods it leaves out, and goods "not specified elsewhere", made blank: they are not words to find an entry by. Every letter keeps its place."""
    for gone in (rf"\[{_OUT}[^\]]*(?:\]|$)|\({_OUT}(?:[^()]|\([^()]*\))*\)", rf"\b{_OUT}[^,;.\])]*", rf"\band other\b{_REST}", _REST, r"^(?:Goods which are not|Supply of any goods).*"):
        text = re.sub(f"(?i){gone}", lambda m: " " * len(m[0]), text)
    return text


def _index(row):
    """(headings in, headings out, words)"""
    out = " ".join(re.findall(r"(?i)[\[(](?:other than|except)([^\])]*)", row["hsn"]))
    within = re.sub(r"(?i)[\[(](?:other than|except)[^\])]*[\])]|\bexcept.*", " ", row["hsn"])
    codes = _codes(within)
    return codes, [a for a, _ in _codes(out)], _words(_seen(row["text"])) + [a for a, _ in codes if len(a) > 3]


_INDEX = [(row, *_index(row)) for row in TABLE["rows"]]
_KNOWN = {w for *_, words in _INDEX for w in words}
_EVERYDAY = {_one(k): [[way] if way.isdigit() else _words(way) for way in v.split("|")] for k, v in WORDS.items()}
_STOP = {_one(w) for w in STOP}


def _by_code(code):
    found = []
    for i, (row, within, out, _) in enumerate(_INDEX):
        fits = [(-n, len(a) > n) for a, b in within for n in [min(len(a), len(code))] if a[:n] <= code[:n] <= b[:n]]
        if fits and not any(code.startswith(x) for x in out):
            found.append((min(fits), i, row))  # most digits in common first, then the heading itself before its parts
    return [row for *_, row in sorted(found, key=lambda f: f[:2])]


def _place(part, words):
    """(0 for the whole word or 1 for its start, where). The start is enough from 4 letters on, so tea does not find teak. None: not there."""
    if part in words:
        return 0, 0 if part.isdigit() else words.index(part)
    return next(((1, k) for k, w in enumerate(words) if len(part) > 3 and part not in _EVERYDAY and w.startswith(part)), None)  # chai is not the start of chain


def _asked(text):
    """([every way to find it, for each word asked], packed or fresh and so on)"""
    asked = _words(text)
    for a, b in zip(asked, asked[1:]):  # tooth paste is toothpaste
        if a + b in _EVERYDAY or a + b in _KNOWN:
            asked = [w for w in asked if w not in (a, b)] + [a + b]
    asked = dict.fromkeys(asked)
    soft = {SOFT[w] for w in asked if w in SOFT}
    return [[[w]] + _EVERYDAY.get(w, []) for w in asked if w not in _STOP and w not in SOFT and (len(w) > 2 or w in _EVERYDAY)], soft


def _by_words(text):
    asked, soft = _asked(text)
    parts = {part for ways in asked for way in ways for part in way}
    found = []
    for i, (row, _, _, words) in enumerate(_INDEX):
        hits = {}
        for k, ways in enumerate(asked):
            places = [[_place(part, words) for part in way] for way in ways]
            if best := [max(p) for p in places if None not in p]:
                hits[k] = min(best)
        if hits:
            about = sum(w in parts for w in words) / sum(w not in _STOP and w not in SOFT for w in words)  # how much of the entry is about what was asked
            found.append((-len(hits), -len(soft & set(words)), sum(h[0] for h in hits.values()), row["text"].startswith("Other "), min(h[1] for h in hits.values()), -about, i, tuple(hits), row))
    found.sort(key=lambda f: f[:-1])
    seen, turns = Counter(), []
    for *key, which, row in found:
        if key[0] == found[0][0]:
            seen[which] += 1
            turns.append((seen[which], row))  # no entry has both words of "wooden chair": show them in turn, so that neither hides the other
    return [row for _, row in sorted(turns, key=lambda t: t[0])]


def _part(entry, asked):
    """The piece of a joined entry that names what was asked, such as "Other nuts, dried, whether or not … Walnuts". Empty when the entry begins with it."""
    seen = _seen(entry)
    for m in re.finditer(r"[^,;]+", seen):
        if any(all(_place(p, _words(m[0])) for p in way) for ways in asked for way in ways):
            since = seen.rfind(";", 0, m.start()) + 1
            if not since and m.start() < 40:
                return ""
            return " ".join(filter(None, [textwrap.shorten(entry[since:m.start()], 60, placeholder=" …"), textwrap.shorten(entry[m.start():m.end()], 140, placeholder=" …")]))
    return ""


# What often makes the difference: says, wording of one side, wording of the other side
AGAINST = (("packed and labelled against loose", r"(?<!other than )pre-packaged", r"other than pre-packaged"), ("fresh against dried or frozen", r"\bfresh\b", r"\b(?:dried|frozen)\b"),
           ("a lower against a higher sale price", r"value not exceeding", r"value exceeding"), ("for sowing against other use", r"(?<!other than )of seed quality", r"other than of seed quality"))


def _note(rows):
    rates = sorted({r["rate"] for r in rows}, key=Decimal)
    if len(rates) < 2:
        return ""
    sides = [(says, *({r["rate"] for r in rows if re.search(side, r["text"])} for side in pair)) for says, *pair in AGAINST]
    why = [says for says, one, other in sides if one and other and one != other] + ["handicrafts against other goods"] * (0 < sum(r["s"] == "Handicrafts" for r in rows) < len(rows))
    return f"{len(rows)} entries match and their rates differ ({', '.join(r + '%' for r in rates)})" + (f", for example {', '.join(why)}" if why else "") + ", so read the full wording and ask your CA."


def search(text, limit=12):
    """Entries that may fit an HSN code or plain words, best first. Never picks one. {"rows", "note", "made"}. In a row, part is the piece of the full text that matched."""
    text = str(text)[:200]
    code = re.sub(r"(?i)\bhsn\b|[\s.:-]", "", text)
    rows, asked = (_by_code(code) if len(code) in (4, 6, 8) else [], []) if code.isdecimal() else (_by_words(text), _asked(text)[0])
    out = []
    for r in rows[:limit]:
        s = TABLE["sources"][r["src"]]
        out.append({"rate": r["rate"], "hsn": r["hsn"], "text": r["text"], "part": _part(r["text"], asked), "serial": (f"Schedule {r['s']}, " if r["s"].strip("IVX") == "" else "") + f"S. No. {r['n']}",
                    "notification": s["notification"], "date": s["date"], "from": r["from"], "link": s["link"]})
    return {"rows": out, "note": _note(rows), "made": TABLE["made"]}
