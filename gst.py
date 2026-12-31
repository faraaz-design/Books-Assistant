"""GST arithmetic and format checks. Decimal only."""
import datetime as dt
import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

STATES = {"01": "Jammu and Kashmir", "02": "Himachal Pradesh", "03": "Punjab", "04": "Chandigarh", "05": "Uttarakhand", "06": "Haryana",
          "07": "Delhi", "08": "Rajasthan", "09": "Uttar Pradesh", "10": "Bihar", "11": "Sikkim", "12": "Arunachal Pradesh", "13": "Nagaland",
          "14": "Manipur", "15": "Mizoram", "16": "Tripura", "17": "Meghalaya", "18": "Assam", "19": "West Bengal", "20": "Jharkhand",
          "21": "Odisha", "22": "Chhattisgarh", "23": "Madhya Pradesh", "24": "Gujarat", "26": "Dadra and Nagar Haveli and Daman and Diu",
          "27": "Maharashtra", "29": "Karnataka", "30": "Goa", "31": "Lakshadweep", "32": "Kerala", "33": "Tamil Nadu", "34": "Puducherry",
          "35": "Andaman and Nicobar Islands", "36": "Telangana", "37": "Andhra Pradesh", "38": "Ladakh"}
_C = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def dec(v, places=None):
    """A non-negative Decimal, or ValueError. Refuses floats, NaN and too many decimals."""
    if isinstance(v, float):
        raise ValueError("floats are not allowed for money")
    try:
        d = Decimal(str(v).replace(",", "").strip())
    except InvalidOperation:
        raise ValueError(f"'{v}' is not a number")
    if not d.is_finite() or d < 0 or d > Decimal("1e11"):
        raise ValueError(f"'{v}' is not a usable number")
    if places is not None and d != d.quantize(Decimal(1).scaleb(-places)):
        raise ValueError(f"'{v}' has more than {places} decimal places")
    return d


def paise(d):
    return int((d * 100).quantize(Decimal(1), ROUND_HALF_UP))


def rupees(p):
    return Decimal(p) / 100


def show(p):
    """Paise to Indian grouping: 12345678 -> 1,23,456.78"""
    sign, p = ("-" if p < 0 else ""), abs(p)
    whole, last = str(p // 100), f"{p % 100:02d}"
    head, tail = whole[:-3], whole[-3:]
    return sign + (re.sub(r"(?<=\d)(?=(\d\d)+$)", ",", head) + "," if head else "") + tail + "." + last


def price(text):
    """The price of one, as typed, with commas: 125000.5 -> 1,25,000.50"""
    whole, dot, part = str(text).partition(".")
    return show(int(whole or 0) * 100)[:-3] + dot + (part and part.ljust(2, "0"))


def gstin_error(g):
    """'' when the GSTIN is well formed and its check digit is right."""
    if not re.fullmatch(r"\d{2}[A-Z]{5}\d{4}[A-Z][0-9A-Z]Z[0-9A-Z]", g):
        return "GSTIN must be 15 characters in the usual pattern"
    if g[:2] not in STATES:
        return "GSTIN starts with an unknown state code"
    total = 0
    for i, ch in enumerate(g[:14]):
        n = _C.index(ch) * (2 if i % 2 else 1)
        total += n // 36 + n % 36
    return "" if _C[(36 - total % 36) % 36] == g[14] else "GSTIN check digit does not match, so a character is probably mistyped"


def hsn_error(h):
    return "" if re.fullmatch(r"\d{4}|\d{6}|\d{8}", h) else "HSN must have 4, 6 or 8 digits"


def fy(date):
    y = date.year - (date.month < 4)
    return f"{y % 100:02d}-{(y + 1) % 100:02d}"


def line(qty, price, rate, mode, interstate, discount=Decimal(0)):
    """Tax for one line, in paise. mode: extra, included or none. discount is a percentage taken off the price first."""
    gross = Decimal(paise(qty * price * (100 - discount) / 100))
    rate = Decimal(0) if mode == "none" else rate
    taxable = gross if mode != "included" else gross * 100 / (100 + rate)
    taxable = int(taxable.quantize(Decimal(1), ROUND_HALF_UP))

    def tax(r):
        return int((taxable * r / 100).quantize(Decimal(1), ROUND_HALF_UP))
    c, i = (0, tax(rate)) if interstate else (tax(rate / 2), 0)
    if mode == "included":
        taxable = int(gross) - 2 * c - i  # so the parts add up to the agreed price exactly
    return {"taxable": taxable, "cgst": c, "sgst": c, "igst": i}


def round_off(total, to_rupee):
    """Paise to add so the total is a whole rupee."""
    if not to_rupee:
        return 0
    return int((Decimal(total) / 100).quantize(Decimal(1), ROUND_HALF_UP)) * 100 - total


def month(ym):
    """2026-11 as November 2026"""
    return f"{dt.date.fromisoformat(ym + '-01'):%B %Y}"


def due_dates(today, d1, d3):
    """Next GSTR-1 and GSTR-3B dates, each with the month it covers."""
    out = []
    for name, day in (("GSTR-1", d1), ("GSTR-3B", d3)):
        due = today.replace(day=day)
        if due < today:
            due = (today.replace(day=1) + dt.timedelta(days=32)).replace(day=day)
        covers = due.replace(day=1) - dt.timedelta(days=1)
        out.append((name, due, covers.strftime("%B %Y")))
    return out


# name: (GST unit code, spellings, what it measures, size in the smallest unit of that measure)
UNITS = {
    "kg": ("KGS", "kgs?|kilos?|kilograms?", "weight", 1000), "g": ("GMS", "g|gms?|grams?", "weight", 1),
    "quintal": ("QTL", "quintals?|qtls?", "weight", 100000), "tonne": ("MTS", "tonnes?|tons?|mt", "weight", 1000000), "tola": ("OTH", "tolas?", "tola", 1),
    "nos": ("NOS", "nos?|numbers?|units?|nag", "count", 1), "pcs": ("PCS", "pcs?|pieces?", "count", 1), "dozen": ("DOZ", "dozens?|doz|darjan", "count", 12),
    "pair": ("PRS", "pairs?|jodi|jode", "count", 2), "set": ("SET", "sets?", "set", 1), "bag": ("BAG", "bags?|sacks?|bor[ia]|boriyan|katt[ae]", "bag", 1),
    "box": ("BOX", "box(?:es)?|peti|petiyan", "box", 1), "carton": ("CTN", "cartons?|ctns?", "carton", 1), "crate": ("OTH", "crates?|trays?", "crate", 1),
    "packet": ("PAC", "packets?|pkts?|packs?", "packet", 1), "strip": ("OTH", "strips?", "strip", 1), "bottle": ("BTL", "bottles?|btls?", "bottle", 1),
    "jar": ("OTH", "jars?", "jar", 1), "tin": ("CAN", "tins?|cans?", "tin", 1), "drum": ("DRM", "drums?", "drum", 1),
    "litre": ("LTR", "l|lit(?:re|er)s?|ltrs?", "volume", 1000), "ml": ("MLT", "ml|mls", "volume", 1),
    "metre": ("MTR", "m|met(?:re|er)s?|mtrs?", "length", 100), "cm": ("CMS", "cms?", "length", 1), "foot": ("OTH", "ft|feet|foot", "foot", 1),
    "sq ft": ("SQF", "sq\\.?\\s?ft|sqft|square (?:feet|foot)", "area ft", 1), "sq m": ("SQM", "sq\\.?\\s?m|sqm|square met(?:re|er)s?", "area m", 1),
    "roll": ("ROL", "rolls?", "roll", 1), "coil": ("OTH", "coils?", "coil", 1), "bundle": ("BDL", "bundles?|bdls?", "bundle", 1), "than": ("OTH", "thans?|thaan", "than", 1),
    "ream": ("OTH", "reams?", "ream", 1), "sheet": ("OTH", "sheets?", "sheet", 1), "length": ("OTH", "lengths?", "piece length", 1), "hour": ("OTH", "hours?|hrs?", "time", 1), "job": ("OTH", "jobs?", "job", 1),
}


def unit(text):
    """'Kgs' -> 'kg'. Returns "" for a word that is not a unit."""
    t = text.strip(" .").lower()
    return next((name for name, (_, spellings, _, _) in UNITS.items() if t == name or re.fullmatch(spellings, t)), "")


def unit_factor(have, want):
    """How many `want` make one `have`: ('dozen', 'nos') -> 12. None when they measure different things."""
    a, b = UNITS.get(have), UNITS.get(want)
    return Decimal(a[3]) / b[3] if a and b and a[2] == b[2] else Decimal(1) if have == want else None


# Used only to fill in the state box, which the user can change.
PLACES = {"01": "srinagar jammu anantnag baramulla sopore pulwama shopian budgam kupwara ganderbal kulgam bandipora pampore kathua udhampur samba rajouri poonch doda "
                "bijbehara bhaderwah ramban reasi katra akhnoor handwara tral awantipora uri gulmarg pahalgam kishtwar nagrota gurez tangmarg kakapora beerwah chadoora mendhar surankote sunderbani billawar ghagwal arnia banihal pattan magam qazigund narwal bishnah vijaypur hiranagar basohli nowshera",
          "02": "shimla solan manali dharamshala mandi kullu", "03": "amritsar ludhiana jalandhar patiala mohali bathinda pathankot hoshiarpur", "04": "chandigarh",
          "05": "dehradun haridwar rishikesh haldwani", "06": "gurgaon gurugram faridabad panipat ambala karnal rohtak hisar sonipat", "07": "delhi",
          "08": "jaipur jodhpur udaipur kota ajmer bikaner", "09": "lucknow kanpur noida ghaziabad agra varanasi meerut prayagraj bareilly moradabad aligarh", "10": "patna gaya",
          "18": "guwahati", "19": "kolkata howrah siliguri durgapur", "20": "ranchi jamshedpur dhanbad", "21": "bhubaneswar cuttack", "22": "raipur bhilai",
          "23": "bhopal indore gwalior jabalpur", "24": "ahmedabad surat vadodara rajkot", "27": "mumbai pune nagpur thane nashik", "29": "bengaluru bangalore mysuru mysore hubli mangaluru",
          "30": "panaji margao", "32": "kochi thiruvananthapuram kozhikode thrissur", "33": "chennai coimbatore madurai salem tiruppur", "36": "hyderabad secunderabad warangal",
          "37": "vijayawada visakhapatnam guntur tirupati", "38": "leh kargil"}
CITIES = {city: code for code, cities in PLACES.items() for city in cities.split()}


def place_state(text):
    """State code for the last state or city named in an address, or ""."""
    t = " " + re.sub(r"[^a-z]+", " ", text.lower().replace("&", " and ")) + " "
    named = {**CITIES, **{re.sub(r"[^a-z]+", " ", n.lower()).strip(): c for c, n in STATES.items()}, "j k": "01", "j and k": "01", "kashmir": "01"}
    hits = [(t.rfind(f" {name} "), len(name), code) for name, code in named.items() if f" {name} " in t]
    return max(hits)[2] if hits else ""


def words(p):
    """Paise in words, Indian style: 89250000 -> Rupees eight lakh ninety two thousand five hundred only."""
    ones = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
    tens = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()

    def say(n):
        if n < 20:
            return ones[n]
        for size, name in ((10000000, "crore"), (100000, "lakh"), (1000, "thousand"), (100, "hundred")):
            if n >= size:
                return f"{say(n // size)} {name}" + (" " + say(n % size) if n % size else "")
        return tens[n // 10] + (" " + ones[n % 10] if n % 10 else "")
    p = abs(p)
    return f"Rupees {say(p // 100)}" + (f" and {say(p % 100)} paise" if p % 100 else "") + " only"


def day(iso):
    """2026-12-05 as 5 Dec 2026, so that day and month can't be mixed up. A time, if there is one, follows."""
    d = dt.date.fromisoformat(iso[:10])
    return f"{d.day} {d:%b %Y}" + (f", {iso[11:16]}" if len(iso) > 10 else "")
