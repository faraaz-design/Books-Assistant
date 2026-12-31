"""Turns one chat message into an intent and fields. The model proposes; code checks every number."""
import datetime as dt
import difflib
import http.client
import json
import re
import urllib.error
import urllib.request
from decimal import Decimal

import gst

INTENTS = ["sale", "purchase", "receipt", "payment", "expense", "stock", "receivables",
           "payables", "sales_report", "hsn_lookup", "due_dates", "unknown"]

# Ollama makes the model write keys in alphabetical order, so the names force the type of entry to be decided first.
KEYS = {"a_type": "intent", "b_party": "party", "c_items": "items", "d_amount": "amount", "e_category": "category"}
ITEM_KEYS = {"a_name": "name", "b_qty": "qty", "c_unit": "unit", "d_price": "price"}
_STR = {"type": "string"}


def _schema(kind):
    """With `kind` given, the model cannot choose another type of entry."""
    props = {k: _STR for k in KEYS}
    props["a_type"] = {"type": "string", "enum": [kind] if kind else INTENTS}
    props["c_items"] = {"type": "array", "maxItems": 10, "items": {"type": "object", "properties": {k: _STR for k in ITEM_KEYS}, "required": list(ITEM_KEYS)}}
    return {"type": "object", "properties": props, "required": list(KEYS)}


SYSTEM = """You read one bookkeeping message in English or Hinglish and fill a JSON form. Copy words and numbers exactly from the message. Use "" for anything the message does not say. Never calculate or invent.
a_type:
sale = I sell or make an invoice/bill for a customer (becha, bill banao)
purchase = I buy goods from a vendor (kharida, liya)
receipt = money comes in from someone (received, mila, aaya, ne diye)
payment = I pay a person or vendor (paid, ko diye)
expense = I spend on something like tea, rent, petrol (kharcha)
stock = how much stock is left
receivables = who owes me (udhaar, kisne dena hai)
payables = whom I owe (kisko dena hai)
sales_report = my sales in a period (bikri)
hsn_lookup = find an HSN code or GST rate
due_dates = GST return due dates
unknown = anything else
b_party = the customer or vendor name. c_items = goods with name (keep the size in the name), qty, unit, price of one. d_amount = money received, paid or spent. e_category = what an expense was for."""


def _ex(intent, party="", items=(), amount="", category=""):
    return json.dumps(dict(zip(KEYS, (intent, party, [dict(zip(ITEM_KEYS, i)) for i in items], amount, category))))


EXAMPLES = [
    ("Invoice Sharma Stores for 20mm steel rod 10 ft, qty 7 pcs @ 450 plus GST", _ex("sale", "Sharma Stores", [("20mm steel rod 10 ft", "7", "pcs", "450")])),
    ("Verma Agency se 30 bag putty liya 600 ke hisaab se, bill no 12", _ex("purchase", "Verma Agency", [("putty", "30", "bag", "600")])),
    ("Mehta ji ne 8000 diye", _ex("receipt", "Mehta ji", amount="8000")),
    ("Verma Agency ko 2500 diye bank se", _ex("payment", "Verma Agency", amount="2500")),
    ("petrol ka kharcha 700 cash", _ex("expense", amount="700", category="petrol")),
    ("received 900", _ex("receipt", amount="900")),
    ("kitna putty bacha hai", _ex("stock", items=[("putty", "", "", "")])),
]

_WORDS = {"ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4, "paanch": 5, "panch": 5, "chhe": 6, "che": 6, "saat": 7, "aath": 8,
          "nau": 9, "das": 10, "bees": 20, "pachas": 50, "dedh": Decimal("1.5"), "dhai": Decimal("2.5"), "one": 1, "two": 2,
          "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}
_SCALE = {"sau": 100, "hundred": 100, "k": 1000, "hazaar": 1000, "hazar": 1000, "hajar": 1000, "thousand": 1000,
          "lakh": 100000, "lakhs": 100000, "lac": 100000, "crore": 10000000, "cr": 10000000}
NUM = r"\d+(?:\.\d+)?"
# A bare g, l, m, ml, cm or ft is left out: in "100 g pouch" or "12 ft pipe" it is the size of the goods, not the quantity.
UNITS = "(?:" + "|".join(spelling for name, (_, spelling, _, _) in gst.UNITS.items() if name not in ("g", "litre", "metre", "ml", "cm", "foot")) + r"|gms?|grams?|lit(?:re|er)s?|ltrs?|met(?:re|er)s?|mtrs?)"
# Numbers that describe the goods, such as 100g, 48 inch or 172 page. They are never a quantity or a price.
SIZE = rf"(?:{NUM}\s*(?:inch|mm|cm|ft|feet|gauge|sqmm|amp|watt|hp|pages?|ply|gsm)\b|{NUM}(?:mg|ml|gm|g|w|ah|v|l|a)\b)"


def _plain(d):
    s = format(Decimal(d), "f")
    return s.rstrip("0").rstrip(".") if "." in s else s


_PLUS = {"sadhe": Decimal("0.5"), "saadhe": Decimal("0.5"), "sawa": Decimal("0.25"), "sava": Decimal("0.25"), "paune": Decimal("-0.25")}


def normalise(text):
    """1,50,000 -> 150000, 1.5 lakh -> 150000, 10k -> 10000, sadhe teen hazaar -> 3500, do sau pachas -> 250."""
    text = re.sub(r"(?<=\d),(?=\d)", "", text)
    scale, words, plus = ("|".join(sorted(d, key=len, reverse=True)) for d in (_SCALE, _WORDS, _PLUS))
    part = rf"(?:(?:{plus})\s+)?(?:{NUM}|{words})\s*(?:{scale})\b"

    def total(m):
        tokens = re.findall(rf"{NUM}|[a-z]+", m.group(0).lower())
        out, n, add = Decimal(0), None, Decimal(0)
        for t in tokens:
            if t in _PLUS:
                add = _PLUS[t]
            elif t in _SCALE:
                out, n, add = out + (n + add) * _SCALE[t], None, Decimal(0)
            else:
                n = Decimal(_WORDS.get(t) or t)
        return _plain(out + (n or 0))
    text = re.sub(r"\b(?:(?i:subah|shaa+m|raat|dopah[ae]r)|(?<![A-Z][a-z] )sham)\s+ko\b", "", text)  # "shaam ko" is not a customer, "Radhe Sham ko" is
    return re.sub(rf"\b{part}(?:\s+{part})*(?:\s+(?:{words})\b(?!\s*{UNITS}\b))?", total, text, flags=re.I)


def roles(text):
    """Numbers whose job is clear from the words around them. `text` must be normalised."""
    t = text.lower()

    def find(*pats):
        for p in pats:
            hits = [m.group(1) for m in re.finditer(p, t)]
            if hits:
                return hits
        return []
    rs = r"(?:rs\.?|₹|inr)?\s*"
    off = rf"({NUM})\s*(?:%|percent)\s*(?:ka\s*)?(?:discount|disc\b|off\b|chh?oot|less\b)|(?:discount|disc\b|less|chh?oot)\s*(?:of|:|@)?\s*({NUM})\s*(?:%|percent)"
    discount = [a or b for a, b in re.findall(off, t)]
    t = re.sub(off, " discount ", t)
    each_price = rf"(?<![/\d])({NUM})\s*(?:/-|rs\.?|rupees|rupa?ye?|rupaya)?\s*(?:/(?=\s*[a-z])|per\b(?!\s*cent)|each\b|ke hisa+b|wal[aei]\b|ke rate|ke bhav|(?:mein|me|ka|ki)?\s*ek\b|(?:an?|ka|ki|ke)\s+(?:{UNITS}|g|l|m)\b)"
    said_price = [rf"@\s*{rs}({NUM})\b(?!\s*(?:%|percent))", rf"(?:rate|price|bhav)\s*(?:is|of|:)?\s*{rs}({NUM})\b(?!\s*(?:%|percent))", each_price]
    out = {
        "discount": discount,
        "total": find(rf"\b(?:total|kul|in all)\s*(?:amount|price|bill|is|of|=|:)*\s*{rs}({NUM})\b(?!\s*(?:%|percent|{UNITS}\b))", rf"({NUM})\s*(?:/-|rs\.?|rupees)?\s*(?:total|in all)\b"),
        "prices": [n for _, n in sorted({(m.start(1), m.group(1)) for p in said_price for m in re.finditer(p, t)})],  # however each of them was written
        "gst_rate": find(rf"({NUM})\s*(?:%|percent)\s*(?:gst)?", rf"gst\s*(?:@|at|rate)?\s*({NUM})\b"),
        "price": find(*said_price, rf"\bat\s*{rs}({NUM})\b(?!\s*(?:%|percent))"),
        "qty": find(rf"(?:qty|quantity)\s*[:=]?\s*({NUM})", rf"(?<![/.\d])\b({NUM})\s*{UNITS}\b"),
        "bill_no": [next(filter(None, m.groups())) for m in re.finditer(r"\b(?:bill|inv(?:oice)?)\s*(?:(?:no\.?|number|num|#|is)\s*[:=]?\s*([a-z0-9/-]*\d[a-z0-9/-]*)|([a-z]+[/-]?\d[\w/-]*|\d+[/-][\w/-]+)|(\d+)(?![\w/-])(?!\s*(?:{0}|rs|rupa))|((?-i:(?!GST|RS|INR|UPI)[A-Z]{1,4}) \d+)(?![\w/-])(?!\s*(?:%|{0}|rs|rupa)))".replace("{0}", UNITS), text, re.I)],
    }
    each = re.search(rf"(?:/|\bper\s+|\ba\s+|\bfi\s+|\bprati\s+|\d\s+k[aie]\s+)({UNITS}|g|l|m)\b", t)
    out["price_unit"] = gst.unit(each.group(1)) if each else ""
    incl = re.search(r"(incl\w*|with|inside|andar|ke saath|samet|milake|mila ke)\s*(?:of\s*)?(?:all\s*)?(?:the\s*)?(?:\d+\s*%\s*)?(?:gst|tax)|(?:gst|tax)\s*(?:\d+\s*%\s*)?(incl\w*|ke saath|samet|shamil|milake|mila ke|(?:ke )?andar)", t)
    extra = re.search(r"(plus|\+|extra|alag se|upar se|excl\w*)\s*(?:of\s*)?(?:\d+\s*%\s*)?(?:gst|tax)|(?:gst|tax)\s*(?:@?\s*\d+\s*%?\s*)?(extra|alag|upar|on top|separate\w*|excl\w*)", t)
    out["gst_mode"] = "" if bool(incl) == bool(extra) else ("included" if incl else "extra")
    if re.search(r"(without|no|bina)\s+(gst|tax)", t):
        out["gst_mode"] = "none"
    cash = re.search(r"\b(cash|nakad|naqad)\b", t)
    bank = re.search(r"\b(bank|upi|gpay|google pay|phonepe|paytm|neft|rtgs|imps|cheque|check|card|online|current account|account mein|khat[ae])\b", t)
    out["account"] = "" if bool(cash) == bool(bank) else ("Cash" if cash else "Bank")
    return out


class ModelError(Exception):
    """The model could not answer. The text tells the user what to do."""


def ask_model(text, cfg, kind=""):
    messages = [{"role": "system", "content": SYSTEM}]
    for user, reply in EXAMPLES:
        messages += [{"role": "user", "content": user}, {"role": "assistant", "content": reply}]
    body = {"model": cfg["model"], "messages": messages + [{"role": "user", "content": text}], "format": _schema(kind), "stream": False,
            "think": False, "keep_alive": "10m", "options": {"temperature": 0, "num_ctx": 2048, "num_predict": 400}}
    req = urllib.request.Request("http://127.0.0.1:11434/api/chat", json.dumps(body).encode(), {"Content-Type": "application/json"})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=180) as r:
            got = json.loads(json.load(r)["message"]["content"])
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise ModelError(f"The AI model isn't downloaded yet. Open Command Prompt, run this once, then try again: ollama pull {cfg['model']}")
        raise ModelError(f"Ollama could not run the model. It said: {e.read(500).decode(errors='replace')}")
    except TimeoutError:
        raise ModelError("The AI model took more than 3 minutes. Close other programs and try again.")
    except (OSError, http.client.HTTPException):
        raise ModelError("Ollama isn't running. Open Ollama from the Start menu and try again.")
    return {new: [{n: i[o] for o, n in ITEM_KEYS.items()} for i in got[old]] if new == "items" else got[old] for old, new in KEYS.items()}


def _in_message(value, text):
    """The model may only return words and numbers that are in the message."""
    words = re.findall(r"[^\W_]+", value.lower())
    have = set(re.findall(r"[^\W_]+", text.lower()))
    return bool(words) and all(w in have for w in words)


def _as_typed(name, text):
    """The model corrects spelling ("coper" -> "copper"). Give back the word that was typed, so nothing is saved that is not in the message."""
    typed = {w.lower(): w for w in re.findall(r"[^\W\d_]{4,}", text)}

    def word(m):
        near = difflib.get_close_matches(m.group().lower(), typed, 1, 0.8)
        return typed[near[0]] if near else m.group()
    return name if _in_message(name, text) else re.sub(r"[^\W\d_]{4,}", word, name)


EXPENSE_WORDS = (r"\b(tea|chai|coffee|petrol|diesel|fuel|rent|kiraya|electricity|bijli|internet|wifi|phone|mobile recharge|recharge|courier|"
                 r"postage|stationery|insurance|licen[cs]e|maintenance|subscription|freight|transport|bhada|repair\w*|cleaning|safai|food|khana|lunch|snacks|travel|taxi|toll|parking|"
                 r"salary|wages|mazdoori|tankh?wah?|tankha|pagaa?r|fees?|printing|water bill)\b")


_MONEY = r"(?:rs|rupees?|rupa?y\w*|cash|nakad|naqad|upi|gpay|phonepe|paytm|online|cheque|advance|ud+haa?r|paise|paisa|wapas|dues|wages|fees|charges|expenses|lakhs|days|months|years|plus|minus|this|towards|bhi|aur|kal|aaj)\b"
COUNTED = rf"(?<![\d.])\d{{1,3}}\s+(?!{_MONEY})[a-z]{{3,}}s\b"  # "10 chairs", "3 blankets"
_COUNTED_HI = rf"(?<![\d.])\d{{1,3}}\s+(?!{_MONEY})[a-z]{{3,}}\s+(?:diy[ae]|di|bhej\w*|aay[aei]|mil[aei]|liy[ae]|li)\b"  # "2 pankhe diye"


def cue_intent(text):
    """Intent from fixed cue words, or "" when they are absent or point both ways. A 0.8B model mixes up who paid whom."""
    t = re.sub(r"^\W*(?:(?:today|already|just|now|also|and|then|finally|aaj|abhi)\b\W*)+", "", text.lower())
    first = re.split(r"\W+(?:(?:and|aur|for|the|goods|ma+l|sama+n|loan) )*(?:he|she|they|jo|us ?ne|unho\w*)\b", t, maxsplit=1)[0]  # "sold 5 bags to Rashid, he paid us 1000": the second half is another story
    t = first if re.search(r"\d", first) else t
    r = roles(text)

    def has(p):
        return re.search(p, t) is not None
    we = has(r"^(?:i|we)\b|\b(?:mai|main|ham|hum) ?ne\b")
    from_us = has(r"\bfrom (?:us|me|(?:our|my) (?:shop|store|godown|dukaa?n))\b|\b(?:hum|ham|mujh) ?se\b") or not we and has(r"[a-z] took\b.*\bfrom (?:the )?(?:shop|store|godown|dukaa?n)\b")
    to_us = not we and (has(r"\b(?:sold|gave|sent|supplied|delivered|billed|paid|transferred)\s+(?:us|me)\b|\b(?:sold|gave|sent|supplied|delivered|billed|paid|transferred)\b.*\bto (?:us|me|our|my)\b")
                         or has(r"\b(?:hum ?ko|ham ?ko|hum(?:e|ei?n)|ham(?:e|ei?n)|mujh ?(?:e|ko))\b.*\b(?:diy[ae]|di|bhej[aei]\w*|bech[aei]|mil[aei])\b") and not has(r"\b(?!hum|ham|mujh)[a-z]+ ko\b"))  # but "hume Dar ko 5000 bheje"
    goods = bool(r["price"] or re.search(rf"\b{NUM}\s*{UNITS}\b", t) or re.search(r"\b(qty|quantity)\b", t))
    if not goods:
        if has(r"\bhsn\b"):
            return "hsn_lookup"
        if has(r"\b(due dates?|last date|gstr\W?\d\w?)\b"):
            return "due_dates"
        money = re.search(r"\d", t)
        if not money and has(r"\b(statement|ledger|hisaa?b|khata)\b"):
            return "ledger"
        if not money and has(r"\b(profit|loss|munafa|nafa|nuksaa?n|p ?(?:&|and) ?l)\b"):
            return "profit"
        if not money and has(r"\b(expenses?|kharch\w*)\b") and has(r"\b(show|total|how much|kitn\w*|list|report|month|year|mahin\w*|saal)\b"):
            return "expense_report"
        if not money and has(r"\bgst\b") and has(r"\b(how much|kitn\w*|total|summary|report|liability|payable|collected|show)\b"):
            return "gst_report"
        if not money and has(r"\b(bank|cash|account)\b.*\bbalance\b|\bbalance\b.*\b(bank|cash)\b|\b(cash|bank)\b.*\bkitn\w*"):
            return "balances"
        if not money and has(r"\bowes?\s+(me|us)\b|\bud+haar\b|\breceivables?\b|\bkisne\b.*\bden[aei]|\bkis(\s?kis)?\s*se\b.*\blen[aei]|\bpending payments?\b|\boutstanding\b"):
            return "receivables"
        if not money and has(r"\b(i|we)\s+owe\b|\bpayables?\b|\bkis(ko|e|\s?kis\s?ko)\b.*\bden[aei]"):
            return "payables"
        if not money:
            if has(r"\bstock\b|\b(bach[aei]|bacha hua)\b|\bleft\b"):
                return "stock"
            if has(r"\b(sales?|bikri)\b") and not has(r"\b(make|create|bana\w*|raise)\b"):
                return "sales_report"
    made = has(r"\b(invoice (?:to|for|on|bana\w*)|(?:make|create|raise|need|tax|sales?) (?:an? )?(?:\w+ )?(?:invoice|bill)|solde?|sld|sell|sale(?!\s+(?:house|cent(?:re|er)|corner|point|depot|shop|store|mart|emporium|agenc\w+|corporation)\b)|billed|bech\w*)\b|\bbill (bana\w*|for)\b|^\s*bill\b(?!\s*(no|number|#))|\bke liye bill\b|\bka (invoice|bill) (ban|kaat|bhej)\w*")
    made = made or has(r"^\s*invoice\b(?!\s*(no|number|#))")
    bought = bool(r["bill_no"]) and not has(r"\b(solde?|sld|sell|bech\w*)\b") or has(r"\b(purch\w*|bought|buy|kha?r[ei]+d\w*|mangw\w*|mangay\w*)\b")
    goods = goods or has(COUNTED) or has(r"\bma+l\s+(?:diya|liya|bhej\w*|aa ?y?a|gaya|mila|uthaya)\b")
    traded = goods or made
    if from_us and (goods or bought or has(r"\bma+l\b")):  # "Nusrat bought an almirah from us"
        made, bought = True, False
    elif to_us and traded and not has(r"^(?:sold|sale|invoice|bill)\b(?!.*\bto us\b)"):  # "Khyber Cement sold us 50 bags"
        made, bought = False, True
    if traded or made or has(r"\bpurch\w*"):
        if has(r"\b(?:wapas|waapis|return\w*)\b") or has(rf"\b(?:gave|paid|sent|transferred|took|charged|got|rec\w*ved) (?:(?:us|me) )?(?:rs\.? ?)?{NUM}\b(?! ?{UNITS}\b)(?! [a-z]{{3,}}s\b).*\b(?:for|ke|ka) \d") or has(
                rf"\bk[aei] (?:rs\.? ?)?{NUM}(?: ?(?:rs|rupa?ye?))?(?: cash)? (?:diy[ae]|liy[ae]|mil[ae]|bhej\w*|aay[ae])\b"):  # goods coming back, or "5 bag cement ke 2000 diye", which is money
            return ""
        if bought and not (we or from_us or to_us) and has(r"^(?!(?:goods|stock|ma+l)\b)[^\d]*[a-z]\s+(?:bought|purchased)\b|\bne\b.*\bkha?r[ei]+d\w*") and not has(r"\bfrom\b|\bse\b"):  # "Hotel Shah bought 5 bags": the customer bought
            return ""
        if not made and not bought:
            bought = we and has(r"\bne\b.*(?<!ke )(?<!re )\b(liya|liye|li|uthay[aei])\b") or has(r"\bse\b.*(?<!ke )(?<!re )\b(liya|liye|li|aaya|aaye|uthay[aei])\b|\b(liya|liye|aaya)\b.*\bse\b|\b(got|took|rec\w*ved)\b.*\bfrom\b")
            made = has(r"\bko\b.*\b(diya|diye|di|bhej\w*|(?:mil|chal[aei]) gay[aei])\b|\bko gay[aei]\b|\b(diya|diye|bhej\w*)\b.*\bko\b|\bnikl[aei]\b.*\bke liye\b|\bbik[aei]\b|\b(gave|sent|supplied|delivered)\b.*\bto\b") or we and has(r"\bne\b.*\bke liye\b.*\b(?:diy[ae]|di|bhej\w*|nikal\w*)\b") or not we and not has(r"\bse\b|\b(mer[aei]|h[au]m[ae]r[aei]|apn[aei])\b") and has(
                r"\bne\b.*(?<!ke )(?<!re )\b(liya|liye|li|uthay[aei])\b|\ble gay[aei]\b|\w\s+took\b(?!.*\bfrom\b)")  # the customer took the goods
        return "" if made == bought else ("sale" if made else "purchase")
    if not re.search(r"\d", t):
        return ""
    if from_us != to_us:  # "Dar ne humse 5000 liye", "Rashid gave me 5000"
        return "receipt" if to_us else "" if has(r"\b(?:diy[ae]|wapas|return\w*)\b") else "payment"
    if has(_COUNTED_HI) or has(r"\b(?:not|never|nahi+n?|nhi|will (?:pay|give|send)|den[aei]|len[aei])\b|n't\b"):  # goods with no known unit; or nothing has moved
        return ""
    if has(r"\bbill (?:\d[\d,.]* )?(?:rs )?(?:aa\w*|mila|rec\w*ved)\b"):  # "bijli ka bill aaya 2300"
        return "expense" if has(EXPENSE_WORDS) else ""
    if has(r"\bby (?:us|me)\b"):
        return "payment"
    if has(r"^(?:i|we) (?:was|were|have been|got) (?:paid|given|sent)\b"):
        return "receipt"
    if has(r"\b(?:paid|given|sent|transferred|payment of \d+) by (?!cash|upi|gpay|google|phonepe|paytm|cheque|check|bank|neft|rtgs|imps|card|online|hand|transfer)"):  # "5000 paid by Rashid"
        return ""
    if has(r"\b(?:was|were|been) (?:paid|given|sent)\b"):  # "Riyaz was paid 700"
        return "expense" if has(EXPENSE_WORDS) else "payment"
    if has(r"\bko\b.*\bmil[aei]?\b") and not has(r"\bse\b"):  # "Rashid ko 5000 mile"
        return ""
    if re.search(r"\b(?:[A-Z][\w.&'-]*\s+)+(?:[A-Z][\w.&'-]*)\s+ko\b|\bto\s+(?:[A-Z][\w.&'-]*\s*){2,}", text) and has(EXPENSE_WORDS) and not has(rf"{EXPENSE_WORDS}.*\b(?:bill|charges?)\b") and not re.search(EXPENSE_WORDS, re.sub(r"\b[A-Z][\w.&'-]*", " ", text)):  # "New India Insurance Agency ko 4000 diye"
        return ""
    if we and has(r"\bse\b.*(?<!ke )\bliy[ae]\b") or has(r"^(?:i |we )?took\b.*\bfrom\b"):  # "maine Rashid se 2000 liye"
        return "receipt"
    if we and has(r"\bne\b.*\b(diy[ae]|di|bhej\w*|dal\w*|transfer\w*)\b|\bdiy[ae] (?:hum|ham|mai|main) ?ne\b|\bcleared\b"):  # "hum ne Rashid ko 5000 diye"
        return "expense" if has(EXPENSE_WORDS) else "payment"
    if has(EXPENSE_WORDS) and not has(r"\b(se|ne)\b") and has(rf"{NUM}\s*(?:rs\.?|rupa?ye?)?\s*k[aei]\s+a+y[ae]\b"):  # "diesel 1100 ka aaya"
        return "expense"
    who = re.search(r"([a-z]+) (?:received|got) (?:rs\.? ?)?\d", t)
    if has(r"^(?:paid|payed|pay|gave|sent|send|transferred|transfer)\b"):  # "paid Rashid 5000 and got the bill"
        pass
    elif who and not we and not re.match(r"(?:cash|payment|amount|money|advance|upi|gpay|cheque|online|dues|balance|have|has)$", who[1]):  # "Rashid received 5000"
        return ""
    elif has(r"\b(rec\w*ved|rcvd|recv?d|receipt|collected|got|mil[aei]|mil gay[aei]|va?soo?l\w*|jama)\b|\bpaid (us|me)\b|\bne\b.*\b(diy[ae]|di|bhej\w*|dal\w*|transfer\w*|payment)\b|\b(diy[ae]|di|bhej\w*)\b.*\bne\b|\baa(y[aei]|\s?gay[aei])\b|[a-z]\s+cleared\b.*\b(his|her|their)\b"):
        return "receipt"
    if has(r"\b(paid|gave|sent|transferred)\b"):  # "Gupta Kirana paid 10000" is money in, "paid 10000 to ..." and "gave Ali 500" are money out
        if not we and has(r"^(?!have\b|(?:cash|advance|cheque|check|upi|amount|payment|money|online|balance)\s+(?:paid|gave|sent|transferred)\b)[^\d]*[a-z]\s+(paid|gave|sent|transferred)\s+(rs\.?\s*)?\d") and not has(r"\bto\b"):
            if not has(EXPENSE_WORDS):
                return "receipt"
            if re.match(r"(?:[A-Z][\w.&'-]*\s+){2,}(?:paid|gave)\b", text) and not has(r"\b(bill|charges?|expenses?)\b"):  # "New India Insurance paid 45000"
                return ""
    if has(r"\b(spent|spend|kharch\w*|expenses?|lage|laga)\b") or has(EXPENSE_WORDS):
        return "expense"
    if has(r"\bko\b|\bchuk\w*\s+(diy[ae]|di|kiy[ae]|ki|kar\w*)\b|\b(pay|paid|payed|sent|send|transfer\w*|gave)\b|^(?:payment|pa?ym?n?t)\b|\b(?:payment|pa?ym?n?t)\b.*\b(?:to|done|made|kiy[ae]|kar\w*)\b"):  # "Nazir payment 2500" does not say who paid
        return "payment"
    return ""


def transfer(text, cfg):
    """(debit, credit) for money moving between the user's own accounts, owner's money, loans and GST payments. ("", "") when it is something else."""
    t, other = text.lower(), cfg["other_accounts"]

    def has(p):
        return re.search(p, t) is not None
    if not re.search(r"\d", t) or has(rf"\b{NUM}\s*{UNITS}\b|@"):
        return "", ""
    named = sorted((m.start(), a) for a in cfg["cash_accounts"] + cfg["bank_accounts"] for m in [re.search(rf"\b{re.escape(a.lower())}\b", t)] if m)
    cash, bank = has(r"\bcash\b"), has(r"\b(bank|atm|account|a/c|khat[ae])\b")
    money = named[0][1] if len(named) == 1 else "Bank" if has(r"\b(bank|upi|neft|rtgs|imps|cheque|online)\b") else "Cash" if cash else ""
    if len(named) == 2 and has(r"\b(transfer\w*|moved?|shift\w*|from)\b"):
        a, b = [n for _, n in named]
        return (a, b) if has(rf"\bto\s+{re.escape(a.lower())}\b") else (b, a)
    if bank and not has(r"\bne\b") and has(r"\b(deposit\w*|jama)\b") and not has(r"\b(from|se)\s+(?!cash)[a-z]"):
        return next((n for _, n in named if n in cfg["bank_accounts"]), "Bank"), "Cash"
    if has(r"\b(withdr[ae]w\w*|nikal\w*)\b") and (bank or cash) and "personal" not in t and not has(EXPENSE_WORDS) and not has(r"\bko\b"):
        return "Cash", next((n for _, n in named if n in cfg["bank_accounts"]), "Bank")
    for account, words, comes_in in (("Owner's drawings", r"\b(drawings?|personal use|personal kharch\w*|ghar ke liye|for home)\b", False), ("Owner's capital", r"\b(capital|invested|own money|apna paisa)\b", True),
                                     ("PF payable", r"\b(?:e?pf|provident fund)\b", False), ("ESI payable", r"\besic?\b", False), ("TDS payable", r"\btds\b", False),
                                     ("GST paid to government", r"\b(paid gst|gst (?:paid|challan|payment|bhar\w*|deposit\w*)|gst ka challan)\b", False),
                                     ("Loans taken", r"\bloan\b.*\b(received|taken|took|liya|mila|credited)\b|\b(received|took|liya)\b.*\bloan\b", True),
                                     ("Loans taken", r"\b(repaid|loan (?:repayment|emi|instal+ment|kist))\b", False), ("Interest and bank charges", r"\b(bank charges?|interest paid|paid interest)\b", False)):
        if account in other and has(words):
            return (money, account) if comes_in else (account, money)
    return "", ""


_LOOSE = tuple(u for u, x in gst.UNITS.items() if x[2] in ("weight", "volume", "length", "tola"))  # units that measure, unlike bags or boxes


def _clean_name(name, qty, unit):
    """'25 ball valve' with qty 25 -> 'ball valve'; '3 rolls garden hose' -> 'garden hose'."""
    name = re.sub(rf"^{NUM}\s*(?:rs\.?\s*)?(?:/|per\s)\s*{UNITS}\s+", "", name, flags=re.I)  # "265 per litre asian paint"
    m = re.match(rf"({NUM})\s+(?:{UNITS}\s+(?:of\s+)?)?(.+)", name, re.I)
    if m and _plain(m.group(1)) == qty:
        name = m.group(2)
    return name.strip(" ,.:")


ENTRIES = ("sale", "purchase", "receipt", "payment", "expense")


def _split_joined(raw, text):
    """The model sometimes returns "walnuts to Dar Dry Fruits" as one name. Split it only when it follows "sold" or "bought" in the message.
    With a second "to" or "from" the right place is a guess ("Ready to Eat meals to Dar"), so both names are left blank and the app asks."""
    word = {"sale": "to", "purchase": "from"}.get(raw["intent"])
    party, items = raw["party"].strip(" ,."), [dict(i, name=i["name"].strip(" ,.")) for i in raw["items"]]
    if not word or not party:
        return dict(raw, party=party, items=items)
    parts = re.split(rf"\s+{word}\s+", party, flags=re.I)
    if len(parts) > 1 and re.search(rf"\b(?:sold|sell|sale(?:\s+of)?|bought|buy|purchased?)\s+(?:{NUM}\s*(?:{UNITS}\s+)?(?:of\s+)?)?{re.escape(party)}(?!\w)", text, re.I):
        goods, name = parts if len(parts) == 2 else ("", "")
        for i in items:
            if i["name"].lower() == party.lower():
                i["name"] = goods.strip(" ,")
        party = name
    for i in items if party else ():
        i["name"] = re.sub(rf"\s+{word}\s+{re.escape(party)}$", "", i["name"], flags=re.I)
    return dict(raw, party=party, items=items)


_NO_NAME = re.compile(r"(counter|walk.?in|maal( aa?ya)?|goods|stock|sent|send|paid|pay|gave|received|got|sold|bought|purchased?|payment|cash|bank|cheque|upi|neft|rtgs|imps|phone ?pe|gpay|google( pay)?|bhim|paytm|hdfc|icici|sbi|axis|pnb|jkb|atm|bill|invoice|"
                      r"customer|vendor|supplier|party|client|today|yesterday|aaj|kal|maine|humne|hamne|mujhe|hume|rs|inr|rupees|(mon|tues|wednes|thurs|fri|satur|sun)day)", re.I)
_CAPS = r"(?:[A-Z][\w.'-]*|&)(?:\s+(?:[A-Z][\w.'-]*|&))*"


def _whole_name(party, intent, text, goods):
    """Puts back what the model left out, using capital letters: "Yasmeen" of "Yasmeen Jan, ...", or no name at all in "from Pampore Growers". `goods` are the item names."""
    if text.isupper():
        return party
    if party:
        m = re.search(rf"\b{re.escape(party)}((?:\s+[A-Z][a-z]+){{1,2}})(?=\s*,|\s+(?:ko|ne|se|\d))", text)
        for w in m.group(1).split() if m else ():
            if _NO_NAME.fullmatch(w) or re.fullmatch(_TOWN, w, re.I) or w.lower() in goods.lower().split() and len(re.findall(rf"\b{w}\b", text, re.I)) == 1:
                break  # "Rashid Rs 5000", "Altaf Sopore ne", "to Rashid Cement 5 bags"
            party += " " + w
        return party
    before, after = {"sale": ("to", "ko"), "payment": ("to", "ko"), "purchase": ("from", "se"), "receipt": ("from", "ne|se")}[intent]
    found = re.findall(rf"\b{before}\s+({_CAPS})|({_CAPS})\s+(?:wal[aei]\s+)?(?:{after})\b", text)
    words = "".join(found[0]).strip(" .").split() if len(found) == 1 else []  # with two such places it would be a guess
    while words and _NO_NAME.fullmatch(words[0]):  # "Aaj Rashid ne", "UPI se"
        words.pop(0)
    return "" if words and words[-1].lower() == "bank" else " ".join(words)


def check(raw, text, chosen=""):
    """Keep only what the message supports. Returns fields; anything doubtful is left blank so the app asks.
    The model alone is not trusted with the type of entry: without a clear cue word the intent is "unsure" and the user picks (`chosen`)."""
    r = roles(text)
    intent = chosen or cue_intent(text)
    if not intent:
        intent = "unsure" if re.search(r"\d", text) or raw["intent"] in ("sale", "purchase") else raw["intent"]
        if intent in ENTRIES:
            intent = "unknown"
    raw = _split_joined(dict(raw, intent=intent, party=_as_typed(raw["party"], text)), text)
    numbers = {_plain(n) for n in re.findall(NUM, re.sub(SIZE, " ", text, flags=re.I))}

    def number(v):
        m = re.fullmatch(rf"\s*(?:rs\.?|₹)?\s*({NUM})\s*(?:/-)?\s*", normalise(str(v)).lower())
        return _plain(m.group(1)) if m and _plain(m.group(1)) in numbers else ""
    f = {"intent": raw["intent"], "party": re.sub(r"^(bill|invoice|sale|sold|bech[aei]|cleared|settled|paid|sent)\s+(to\s+|for\s+)?|'s$", "", raw["party"].strip(), flags=re.I) if _in_message(raw["party"], text) else "",
         "gst_rate": _plain(r["gst_rate"][0]) if len(set(r["gst_rate"])) == 1 else "",
         "discount": _plain(r["discount"][0]) if len(set(r["discount"])) == 1 else "", "notes": [],
         "gst_mode": r["gst_mode"], "account": r["account"], "bill_no": r["bill_no"][0] if r["bill_no"] else "",
         "amount": "", "category": "", "items": []}
    f["party"] = "" if _NO_NAME.fullmatch(f["party"]) else f["party"]
    if f["intent"] in ENTRIES[:4]:
        f["party"] = _whole_name(f["party"], f["intent"], text, " ".join(i["name"] for i in raw["items"]))
    if f["intent"] in ("sale", "purchase", "stock", "hsn_lookup"):
        for it in raw["items"]:
            it = {**it, "name": _as_typed(it["name"], text)}
            if _in_message(it["name"], text) and (not f["party"] or _in_message(it["name"], re.sub(re.escape(f["party"]), " ", text, flags=re.I))) and not re.fullmatch(r"[\d.%\s]*(gst|tax)\b.*", it["name"].strip(), re.I):
                f["items"].append({"name": it["name"].strip(" ,."), "qty": number(it["qty"]), "unit": it["unit"].strip().lower(), "price": number(it["price"])})
        if len(r["price"]) < len(f["items"]) == len(r["prices"]):  # "@8500 ... 1800 each"
            r["price"] = r["prices"]
        # More prices than items means the model skipped an item: ask for the numbers again, and for the item it missed.
        skipped = f["intent"] in ("sale", "purchase") and f["items"] and len(r["price"]) > len(f["items"])
        if skipped:
            for it in f["items"]:
                it["qty"] = it["price"] = ""
            f["items"] += [{"name": "", "qty": "", "unit": "", "price": ""} for _ in range(len(r["price"]) - len(f["items"]))]
        # Words such as "qty" and "@" beat the model; a disagreement in a longer list is left blank.
        for key in () if skipped else ("qty", "price"):
            said = [_plain(n) for n in r[key]]
            if len(said) == len(f["items"]):
                for it, n in zip(f["items"], said):
                    it[key] = n
            else:
                for it in f["items"]:
                    if said and it[key] not in said:
                        it[key] = ""
        for it in f["items"]:  # "500 g raisins, total 210": 210 is not the price of one gram
            if it["price"] in [_plain(n) for n in r["total"]] and it["price"] not in [_plain(n) for n in r["prices"]]:
                it["price"] = ""
                if len(f["items"]) == 1:
                    it["total"] = _plain(r["total"][0])
        # One number cannot do two jobs. Keep the job its neighbouring words support, otherwise leave it blank.
        used = [(it, k) for it in f["items"] for k in ("qty", "price") if it[k]]
        for n in {it[k] for it, k in used}:
            same = [(it, k) for it, k in used if it[k] == n]
            if len(same) > [_plain(x) for x in re.findall(NUM, text)].count(n):
                backed = [(it, k) for it, k in same if n in [_plain(x) for x in r[k]]]
                for it, k in same:
                    if len(backed) != 1 or it is not backed[0][0] or k != backed[0][1]:
                        it[k] = ""
        kept = {}
        for it in f["items"]:
            lead = re.match(rf"({NUM})\s+\D", it["name"])  # "25 ball valve" and no other quantity given
            if lead and not it["qty"] and f["intent"] in ("sale", "purchase"):
                it["qty"] = _plain(lead.group(1))
            it["name"] = _clean_name(it["name"], it["qty"], it["unit"])
            if it["price"]:  # "wood tray large 1800" at 1800
                it["name"] = re.sub(rf"\s+(?:rs\.?\s*)?{re.escape(it['price'])}$", "", it["name"], flags=re.I)
            before = it["name"] and re.search(rf"\b({NUM})\s+{re.escape(it['name'])}", text, re.I)  # "4 ball valve"
            if before and not it["qty"] and f["intent"] in ("sale", "purchase") and _plain(before.group(1)) != it["price"]:
                it["qty"] = _plain(before.group(1))
            if it["qty"] and len(re.findall(rf"(?<![\d.]){re.escape(it['qty'])}\s*{UNITS}\b", text, re.I)) == 1:  # "paracetamol 500mg 40 strips", but not "5 pcs cooker 5 ltr"
                it["name"] = re.sub(rf"\s+{re.escape(it['qty'])}\s*{UNITS}$", "", it["name"], flags=re.I)
            full = re.search(rf"((?:\b{SIZE}\s*)*)\b{re.escape(it['name'])}((?:\s+(?:{SIZE}|size\s+(?:{SIZE}|{NUM}|x*[sml]|small|medium|large|free)\b|\d+\s?x\s?\d+(?:\s?x\s?\d+)?\b))*)", text, re.I)  # the model sometimes drops "4 inch"
            if full and it["name"]:
                it["name"] = full.group(0).strip()
            strength = it["name"] and it["qty"] and it["price"] and re.search(rf"\b{re.escape(it['name'])}\s+({NUM})\s+{re.escape(it['qty'])}\s*{UNITS}\b", text, re.I)
            if strength and _plain(strength.group(1)) != it["price"]:  # "paracetamol 650 20 strips"
                it["name"] += " " + strength.group(1)
            if it["qty"] and it["price"]:  # "cement 5x400" is quantity x price, "tiles 2x2" is a size
                it["name"] = re.sub(rf"\s+{re.escape(it['qty'])}\s?x\s?{re.escape(it['price'])}$", "", it["name"], flags=re.I)
            # The model sometimes lists one item twice, once for its size. Keep the copy that has a quantity.
            twin = kept.get(it["name"].lower()) if it["name"] else None
            if twin is None or (it["qty"] and it["price"] and twin["qty"] and twin["price"]):
                kept[it["name"].lower() + (" " * len(kept) if twin or not it["name"] else "")] = it
            elif it["qty"] and not twin["qty"]:
                twin.update(it)
        f["items"] = list(kept.values())
        for it in f["items"]:
            near = it["qty"] and re.search(rf"(?<![\d.]){re.escape(it['qty'])}\s*({UNITS})\b", text, re.I)
            it["unit"] = gst.unit(near.group(1)) if near else gst.unit(it["unit"]) if _in_message(it["unit"], text) else ""
            first, _, rest = it["name"].partition(" ")
            if rest and it["unit"] and gst.unit(first) == it["unit"] and not re.match(r"(?:files?|sheets?|plates?|sealers?|cutters?|openers?|handles?|holders?|stands?|tops?|metal|sticks?|brush\w*|caps?|roofs?|on|gas|pump|wire)\b", rest, re.I):  # "2 tola attar" read as "tola attar", but not "10 box file" or "20 tin sheet"
                it["name"] = rest
            size = len(f["items"]) == 1 and it["qty"] and re.search(rf"\b{re.escape(it['name'])}\s+({NUM})\s*({UNITS})\b", text, re.I)
            if size and _plain(size.group(1)) != it["price"] and gst.unit(size.group(2)) in _LOOSE and gst.unit(size.group(2)) != it["unit"]:  # "8 pcs pressure cooker 5 ltr"
                it["name"] = size.group(0)
            it["price_unit"] = r["price_unit"] if len(f["items"]) == 1 or r["price_unit"] == it["unit"] else ""
        if f["intent"] in ("sale", "purchase") and not f["discount"] and re.search(r"\b(discount|chh?oot)\b", text, re.I):
            f["notes"].append("Your message mentions a discount I couldn't read. Set the discount % under Edit.")
        if f["intent"] == "hsn_lookup" and not f["items"]:
            m = re.search(r"\b(?:for|of)\s+(.+)$", text, re.I) or re.search(r"^(.+?)\s+k[aei]\s+(?:hsn|gst)", text, re.I)
            f["items"] = [{"name": m.group(1).strip(" ?."), "qty": "", "unit": "", "price": ""}] if m else []
    if f["intent"] in ("receipt", "payment", "expense"):
        # One number in the message is the amount. With more than one, trust the model only if the number is really there.
        f["amount"] = next(iter(numbers)) if len(numbers) == 1 else number(raw["amount"])
    if f["intent"] == "expense":
        known = re.search(EXPENSE_WORDS, text, re.I)
        usable = _in_message(raw["category"], text) and not roles(raw["category"])["account"]
        f["category"] = raw["category"].strip() if usable and (not known or known.group(1).lower() in raw["category"].lower()) else known.group(1).lower() if known else ""
    return f


_ROAD = (r"\b(road|rd|street|lane|gali|chowk|nagar|colony|bazaa?r|market|mandi|sector|plot|block|floor|shop no|near|opp|opposite|marg|bagh|mohalla|complex|building|"
         r"tower|house no|h\.? ?no|industrial|estate|phase|village|tehsil|district|dist|highway|bypass|pin ?code|bridge|gate|stand|station)\b|\b\d{6}\b")
# Words that end an address inside a sentence
_GOODS = (rf"(?=[,;.]?\s*(?:\b(?:total|qty|quantity|rate|price|gst|plus|discount|bill|invoice|inv|for|ko|ne|se|sold|bought|becha|kharida|received|paid|cash|upi|by|via|through|bank|cheque|item|items|gstin|address|delivery|deliver|dated|on \d)\b|@|"
          rf"\bat\s+(?:rs\.?|₹)?\s*\d|{NUM}\s*{UNITS}\b|[-–]\s*(?!\d{{6}}\b)\d)|[,;.]?\s*$)")


_TOWN = "(?:" + "|".join(sorted(gst.CITIES, key=len, reverse=True)) + ")"


def _is_place(s):
    return bool(re.search(_ROAD, s, re.I) or gst.place_state(s))


def take_details(text):
    """(details, text without them). Address, delivery address and GSTIN said in the message, so the app fills them in instead of asking.
    Taking them out also keeps house numbers and PIN codes away from the quantity and price."""
    d = {"address": "", "ship_to": "", "gstin": ""}
    m = re.search(r"\b(?:gstin|gst\s*(?:no|number|in))?\s*[:.#-]*\s*\b(\d{2}[a-z]{5}\d{4}[a-z][0-9a-z]z[0-9a-z])\b", text, re.I)
    if m:
        d["gstin"], text = m.group(1).upper(), text[:m.start()] + " " + text[m.end():]
    for key, cue in (("ship_to", r"(?:delivery|shipping|ship to|site)\s+(?:address|addr|pata)|deliver(?:ed|y)?\s+(?:to|at)|ship(?:ped)?\s+to"), ("address", r"(?:billing\s+)?(?:address|addr|pata)")):
        m = re.search(rf"[,;.]?\s*\b(?:{cue})\b\s*(?:is|hai|:|=|-)*\s*(\S.*?){_GOODS}", text, re.I)
        if m and (key == "address" or _is_place(m.group(1))):
            d[key], text = m.group(1).strip(" ,.;"), text[:m.start()] + " " + text[m.end():]
    if not d["address"]:
        # "... to Dar Dry Fruits, Residency Road, Srinagar, 10 kg ...": the run of comma parts that read like places
        parts, at = re.split(r",(?!\d\d)", text), None
        for i, p in enumerate(parts[1:], 1):
            m = re.match(rf"\s*(.+?){_GOODS}", p, re.I)
            if not m or not (_is_place(m.group(1)) or at is not None and re.fullmatch(r"\s*[A-Za-z .]{3,30}", p) and any(_is_place(x) for x in parts[i + 1:])):
                if at is not None:
                    break
                continue
            at = i if at is None else at
            d["address"] += (", " if d["address"] else "") + m.group(1).strip(" .")
            rest = p[m.end():]
            parts[i] = "\0" if not rest.strip(" .;") else "\0" + rest
            if rest.strip(" .;"):
                break
        if at is not None:
            text = re.sub(r",?\0,?", " ", ",".join(parts))
    if not d["address"]:
        m = re.search(rf"\s(?:of|in|from|at)\s+((?:[A-Za-z]+\s+){{0,3}}?{_TOWN}(?:\s+\d{{6}})?){_GOODS}", text, re.I)
        # "from Srinagar" alone names a place; "from Srinagar Traders" is a vendor and never gets here
        if m and _is_place(m.group(1)) and not re.match(r"(hotel|cafe|restaurant|dhaba|bank)\s+\S+$", m.group(1), re.I):  # "Hotel Srinagar" is a name
            d["address"], keep = m.group(1).strip(), ""
            name = re.fullmatch(rf"\s+from\s+(\S+.*?)\s+({_TOWN}(?:\s+\d{{6}})?)", m.group(0).rstrip(), re.I)
            if name and not re.search(_ROAD + r"|^(new|old|navi|greater)$", name.group(1), re.I):  # "from Showkat Orchards Shopian"
                keep, d["address"] = f" from {name.group(1)}", name.group(2)
            text = text[:m.start()] + keep + " " + text[m.end():]
    d["address"] = re.sub(r"\s+wal[aei]$", "", d["address"], flags=re.I)
    return d, re.sub(r"\s+([,.])", r"\1", re.sub(r"\s+", " ", text)).strip(" ,")


_MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
_MONTH = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"


_DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
_DAY = r"((?:mon|tues|wednes|thurs|fri|satur|sun)day)"


def take_date(text, today):
    """(date or None, text without the date words). The date is always shown in the preview and can be changed there."""
    found = None
    lead = r"\b(?:(?:bill\s+)?(?:dated|date|dt|on)\s+)?"
    for pat, order in ((lead + r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4}|\d{2})\b", "num"),
                       (lead + rf"(\d{{1,2}})(?:st|nd|rd|th)?\s+{_MONTH}\b(?:\s+(\d{{4}}))?", "name")):
        m = re.search(pat, text, re.I)
        if m:
            month = int(m.group(2)) if order == "num" else _MONTHS.index(m.group(2)[:3].lower()) + 1
            year = int(m.group(3)) if m.group(3) else today.year
            try:
                found = dt.date(year + 2000 if year < 100 else year, month, int(m.group(1)))
            except ValueError:
                return None, text
            if not m.group(3) and found > today:
                found = found.replace(year=found.year - 1)
            break
    else:
        m = re.search(r"\b(yesterday|kal)\b", text, re.I)
        if m:
            found = today - dt.timedelta(days=1)
        else:
            m = re.search(rf"\b(?:on\s+)?(last|pichh?l[aei]|on)\s+{_DAY}\b(?:\s+ko\b)?|\b{_DAY}\s+ko\b", text, re.I)
            if m and (re.search(r"\bwill\b|\w(?-i:eg[aei]|enge|ung[aei])\b", re.sub(r"\b[A-Z]\w*", "", text)) or re.search(
                    r"\b(?:(?<!made )payment|delivery|deliver|balance|ba[kq]i|paisa|paise|due|collect|payable|pay|next|agle|(?:for|ke liye) \w+|ke liye)\s*(?:next|agle)?\s*$", text[:m.start()], re.I)):
                m = None  # a promise for next Monday
            if m:
                back = (today.weekday() - _DAYS.index((m.group(2) or m.group(3))[:3].lower())) % 7
                found = today - dt.timedelta(days=back or 7 * ((m.group(1) or "on").lower() != "on"))
                typed = re.match(r"\W{0,2}(\d{1,2})[/.-](\d{1,2})\b(?![/.-]?\d)", text[m.end():])
                if typed:  # "on Friday 18/12"
                    try:
                        found = dt.date(today.year, int(typed[2]), int(typed[1]))
                        found = found if found <= today else found.replace(year=today.year - 1)
                    except ValueError:
                        return None, text
                    return found, re.sub(r"\s+", " ", text[:m.start()] + " " + text[m.end() + typed.end():]).strip()
    return (found, re.sub(r"\s+", " ", text[:m.start()] + " " + text[m.end():]).strip()) if found else (None, text)


def understand(message, cfg, today, chosen=""):
    date, text = take_date(message, today)
    details, text = take_details(text)
    text = normalise(text)
    debit, credit = transfer(text, cfg) if chosen in ("", "journal") else ("", "")
    kind = chosen or ("journal" if debit or credit else cue_intent(text))
    if kind == "journal":
        amounts = set(re.findall(NUM, text))
        return {"intent": kind, "debit": debit, "credit": credit, "amount": _plain(amounts.pop()) if len(amounts) == 1 else "", "items": [], "date": str(date) if date else ""}
    quick = kind in ("receivables", "payables", "sales_report", "due_dates", "ledger", "profit", "expense_report", "gst_report", "balances")  # these need no names, so no model
    blank = {"intent": kind, "party": "", "items": [], "amount": "", "category": ""}
    f = check(blank if quick else ask_model(text, cfg, kind), text, chosen)
    f.update(details, date=str(date) if date else "")
    if "," in f.get("party", "") and not f["address"] and not re.search(r",.*\b(and|&|co|company|sons|bro(ther)?s|traders|stores?|enterprises)\b", f["party"], re.I):  # "Kissan Beej Bhandar, R S Pura se"
        f["party"], f["address"] = (x.strip() for x in f["party"].split(",", 1))
    if f.get("party") and not f["address"]:  # "Nadeem Hardware Baramulla ko": the town after a name of two words or more is the address
        m = re.search(rf"\b({re.escape(f['party'])})\s+(?:ko\s+(?:bhej[aei]\s+|diy[ae]\s+|di\s+)?(?!gaya\b))?({_TOWN})\b", text, re.I) or re.fullmatch(rf"(\S+\s+\S.*?)\s+({_TOWN})", f["party"], re.I) or re.fullmatch(
            r"(\S+\s+\S.*?)\s+((?:house|shop|plot|flat|ward)\s+(?:no\.?\s*)?\d.*|[a-z]+\s+(?:chowk|nagar|colony|road|marg|mohalla))", f["party"], re.I)
        if m:
            f["party"], f["address"] = m.group(1), m.group(2)
    if "account" in f:  # "by HDFC" names the account itself
        f["account"] = next((a for a in cfg["cash_accounts"] + cfg["bank_accounts"] if re.search(rf"\b{re.escape(a.lower())}\b", text.lower())), f["account"])
    return f
