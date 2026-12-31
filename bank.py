"""Bank matching: rows of the bank's statement beside the entries in the books. It keeps the rows and which entry each belongs to, and never touches an entry."""
import datetime as dt
import functools
import itertools
import json
import re

import statement
from books import NOT_REVERSED, norm, now
from gst import day, show

EARLY, LATE = 3, 10  # an entry may be dated this many days after the bank's row, or before it
CHEQUE = 90          # a cheque may take this long to pass


# ---- rows
def first_day(b, account):
    """The day of the account's opening balance, if it has one. The bank's rows before it are history."""
    return b.one("SELECT COALESCE(MIN(v.date),'') d FROM vouchers v JOIN entries e ON e.voucher_id=v.id WHERE v.type='opening' AND e.account=? AND " + NOT_REVERSED, account)["d"]


def fresh(b, account, rows):
    """The rows that aren't there yet. Statements may overlap, and two equal payments on one day are both real."""
    have = {}
    for r in b.all("SELECT date, amount, balance, text FROM bank_rows WHERE account=?", account):
        have.setdefault((r["date"], r["amount"]), []).append(r)
    out = []
    for r in rows:
        old = have.get((r["date"], r["amount"]), [])
        same = next((i for i, o in enumerate(old) if (o["balance"] == r["balance"] if None not in (o["balance"], r["balance"]) else norm(o["text"]) == norm(r["text"]))), None)
        if same is None:
            out.append(r)
        else:
            old.pop(same)
    return out


def add(b, account, read, name):
    """Adds what statement.read() found. Returns the number of new rows."""
    if account not in b.cfg["bank_accounts"]:
        raise ValueError("Choose the bank account")
    new, at = fresh(b, account, read["rows"]), now()
    b.db.executemany("INSERT INTO bank_rows(account,date,text,ref,amount,balance,file,number,added) VALUES(?,?,?,?,?,?,?,?,?)",
                     [(account, r["date"], r["text"], r["ref"], r["amount"], r["balance"], name, read["account"], at) for r in new])
    b.log("add bank statement", f"{account}: {name}", None, {"rows": len(new), "already there": len(read["rows"]) - len(new)})
    return len(new)


def remove(b, account, name, added):
    """Takes a statement out again, such as one added to the wrong account. Banks give every download the same name, so the time it was added counts too."""
    these = "SELECT id FROM bank_rows WHERE account=? AND file=? AND added=?"
    if b.one(f"SELECT 1 FROM bank_matches WHERE row_id IN ({these})", account, name, added):
        raise ValueError("Some rows of this statement are matched. Undo those matches first")
    if b.one(f"SELECT 1 FROM drafts WHERE status='open' AND json_extract(data,'$.bank_row') IN ({these})", account, name, added):
        raise ValueError("An entry you started from this statement is still open. Confirm or cancel it first")
    n = b.db.execute("DELETE FROM bank_rows WHERE account=? AND file=? AND added=?", (account, name, added)).rowcount
    b.log("remove bank statement", f"{account}: {name}", {"rows": n}, None)


def open_rows(b, account):
    """Rows still to be matched, oldest first."""
    return b.all("""SELECT * FROM bank_rows r WHERE account=? AND aside='' AND date>=? AND NOT EXISTS(SELECT 1 FROM bank_matches m WHERE m.row_id=r.id)
                    ORDER BY date, id""", account, first_day(b, account))


def open_entries(b, account):
    """Entries that moved money in the account and have no row of the statement yet."""
    rows = b.all(f"""SELECT v.id, v.date, v.number, v.type, v.party_id, v.details, SUM(e.amount) amount FROM vouchers v JOIN entries e ON e.voucher_id=v.id
                     WHERE e.account=? AND v.type<>'opening' AND {NOT_REVERSED} AND NOT EXISTS(SELECT 1 FROM bank_matches m WHERE m.voucher_id=v.id AND m.account=e.account)
                     GROUP BY v.id HAVING amount<>0 ORDER BY v.date, v.id""", account)
    return [_entry(r) for r in rows]


def _entry(r):
    d = json.loads(r["details"])
    party = (d.get("party") or {}).get("name", "")
    return {"id": r["id"], "date": r["date"], "number": r["number"], "type": r["type"], "amount": r["amount"], "party_id": r["party_id"], "party": party, "name": party or d.get("note") or d.get("category") or "", "note": d.get("note") or "",
            "other": d.get("credit" if r["amount"] > 0 else "debit") or ""}


# ---- finding the entry of a row
@functools.lru_cache(5000)  # every saved name may be tried on every row
def _words(name):
    return re.sub(r"^(m s|ms|mr|mrs|messrs|shri|smt) (?=.)", "", norm(name)).split()


@functools.lru_cache(5000)
def _said(text):
    return _words(statement.party(text))


def named(name, text):
    """Whether the bank's text gives this name. Banks cut names short and join words, so the end may be missing or follow; any other difference means somebody else."""
    own, said = "".join(_words(name)), _said(text)
    if not said:  # the bank names nobody: then the whole name has to stand somewhere in the text
        said = norm(text).split()
        return len(own) > 4 and any("".join(said[i:]).startswith(own) for i in range(len(said)))
    short = "".join(said)
    return own == short or len(short) > 4 and own.startswith(short) or len(own) > 4 and any("".join(said[:i]) == own for i in range(1, len(said)))


def _numbered(ref, note):
    """Whether the note of an entry gives the bank's reference. Excel drops the zeros in front of a cheque number, and what is left of it can be any number: only a cheque word makes sure."""
    short = ref.lstrip("0")
    ways = [rf"\b(?:cheque|chq|check)\b\W*(?:no|num|number)?\W*0*{re.escape(short)}"] + [rf"(?<!\d){re.escape(x)}" for x in (ref, short) if len(x) > 5]
    return bool(short) and any(re.search(way + r"(?!\d)", note, re.I) for way in ways)


def _usual(b, r):
    """The account on the other side of a row that is no deal with a person: cash, interest or bank charges."""
    a = {"cash": next(iter(b.cfg["cash_accounts"]), ""), "charges": "Interest and bank charges", "interest": "Other income" if r["amount"] > 0 else "Interest and bank charges"}.get(statement.sort_of(r["text"], r["amount"]), "")
    return a if a in b.cfg["cash_accounts"] or a in b.cfg["other_accounts"] else ""


def suggest(b, account):
    """[(row, [entries that fit, best first], sure)] for each open row."""
    by_amount, rows, out, taken = {}, open_rows(b, account), [], {}
    for e in open_entries(b, account):
        by_amount.setdefault(e["amount"], []).append(e)
    names = {r["id"]: r["name"] for r in b.all("SELECT id, name FROM parties")}
    for r in rows:
        said = statement.party(r["text"])
        meant = names.get((b.rule("bank", norm(said)) or {}).get("party")) if said else None
        fits, usual = [], _usual(b, r)
        for e in by_amount.get(r["amount"], []):
            days = (dt.date.fromisoformat(r["date"]) - dt.date.fromisoformat(e["date"])).days
            if not -EARLY <= days <= (CHEQUE if _cheque(r["text"]) else LATE):
                continue
            number, name = _numbered(r["ref"], e["note"]), bool(e["party"]) and (e["party"] == meant or named(e["party"], r["text"]))
            name = name or bool(usual) and e["other"] == usual
            fits.append(((not number, not name, bool(said and e["party"]) and not name, abs(days)), number or name and (e["party"] == meant or not e["party"] or "name"), e))
        fits.sort(key=lambda x: x[0])
        alone = len(fits) == 1 or len(fits) > 1 and fits[0][0][:3] < fits[1][0][:3]
        sure = bool(fits) and bool(fits[0][1]) and alone
        if sure and fits[0][1] == "name" and _words(fits[0][2]["party"]) != _words(said):  # a cut or longer name can be another customer's too: Bashir, and Bashir Ahmad Dar
            sure = not any(i != fits[0][2]["party_id"] and named(n, r["text"]) for i, n in names.items())
        out.append([r, [e for _, _, e in fits], sure])
        if fits:
            taken.setdefault(fits[0][2]["id"], []).append(len(out) - 1)
    for places in taken.values():  # one entry can't be the sure answer for two rows
        if len(places) > 1:
            for i in places:
                out[i][2] = False
    return out


def _cheque(text):
    return any(w in ("chq", "cheque", "clg", "clearing", "chqs") for w in norm(text).split())


def match(b, row_id, voucher_ids, seen=None):
    """Says that a row of the statement is these entries. The amounts must be equal to the paisa. seen: the open entries of each account, kept between many matches."""
    r, seen = _row(b, row_id), {} if seen is None else seen
    have = seen[r["account"]] = seen.get(r["account"]) or {e["id"]: e for e in open_entries(b, r["account"])}
    ids = list(dict.fromkeys(int(i) for i in voucher_ids))
    if not ids or any(i not in have for i in ids):
        raise ValueError("That entry is already matched, or it was undone")
    total = sum(have[i]["amount"] for i in ids)
    if total != r["amount"]:
        raise ValueError(f"The entries come to Rs {show(total)}, but the bank says Rs {show(r['amount'])}")
    b.db.executemany("INSERT INTO bank_matches(row_id,voucher_id,account) VALUES(?,?,?)", [(row_id, i, r["account"]) for i in ids])
    b.log("match with bank", ", ".join(have.pop(i)["number"] for i in ids), None, {"date": r["date"], "amount": r["amount"], "text": r["text"]})


def _row(b, row_id):
    r = b.one("SELECT * FROM bank_rows WHERE id=?", row_id)
    if not r or r["aside"] or b.one("SELECT 1 FROM bank_matches WHERE row_id=?", row_id):
        raise ValueError("That row of the statement is no longer open")
    return r


def unmatch(b, row_id):
    old = b.all("SELECT v.number FROM bank_matches m JOIN vouchers v ON v.id=m.voucher_id WHERE m.row_id=?", row_id)
    b.db.execute("DELETE FROM bank_matches WHERE row_id=?", (row_id,))
    b.log("undo match with bank", ", ".join(r["number"] for r in old), {"row": row_id}, None)


def aside(b, row_ids, reason):
    """Leaves rows out, such as a cheque that came back. An empty reason brings them in again."""
    for i in row_ids:
        if reason:
            _row(b, i)
        b.db.execute("UPDATE bank_rows SET aside=? WHERE id=?", (reason, i))
    b.log("leave out bank rows" if reason else "bring back bank rows", reason, None, {"rows": list(row_ids)})


def aside_before(b, account, date):
    """Leaves out every open row before a day, for books that began in the middle of a statement."""
    ids = [r["id"] for r in open_rows(b, account) if r["date"] < date]
    if not ids:
        raise ValueError(f"There are no open rows before {day(date)}")
    aside(b, ids, "Before these books began")


def settle(b, row_id, voucher_id):
    """After an entry was made from a row: match the two if they agree. If the user changed the amount or account, both stay open."""
    r = b.one("SELECT * FROM bank_rows WHERE id=?", row_id)
    if any(e["id"] == voucher_id and e["amount"] == r["amount"] for e in open_entries(b, r["account"])):
        match(b, row_id, [voucher_id])


def guess(b, r):
    """What a row without an entry most likely is, as the start of a form. The user checks it like any other entry."""
    said, into = statement.party(r["text"]), r["amount"] > 0
    out = {"date": r["date"], "amount": show(abs(r["amount"])).replace(",", ""), "account": r["account"], "note": f"Bank reference {r['ref']}" if r["ref"] else "", "bank_row": r["id"]}
    known, usual = b.rule("bank", norm(said)) if said else None, _usual(b, r)  # a rule says who or what it is. The bank's row alone says which way the money went
    if known and known.get("category") and not into:
        return {**out, "kind": "expense", "category": known["category"]}
    to = known and known.get("other") or usual
    if to:
        return {**out, "kind": "journal", "debit": r["account"] if into else to, "credit": to if into else r["account"]}
    p = known and known.get("party") and b.one("SELECT name FROM parties WHERE id=?", known["party"])
    if said and not p:
        exact, near = b.find("parties", said)
        p = exact or next((n for n in near if named(n["name"], r["text"])), None)
    return {**out, "kind": "receipt" if into else "payment", "party": p["name"] if p else said}


# ---- does it all add up
def reconcile(b, account, end):
    """Explains the difference between the books and the bank at the end of a day. Everything in paise."""
    rows = in_order(b.all("SELECT * FROM bank_rows WHERE account=? AND date>=? AND date<=? ORDER BY date, id", account, first_day(b, account), end))
    rows = rows[next((i for i, r in enumerate(rows) if not r["aside"]), 0):]  # rows left out at the start are history too
    books = b.one("SELECT COALESCE(SUM(e.amount),0) s FROM entries e JOIN vouchers v ON v.id=e.voucher_id WHERE e.account=? AND v.date<=?", account, end)["s"]
    if not rows or rows[0]["balance"] is None or rows[-1]["balance"] is None:
        return {"books": books, "bank": None, "rows": rows}
    start = rows[0]["date"]
    links = {}
    for m in b.all("""SELECT m.row_id, m.voucher_id, v.date, SUM(e.amount) amount FROM bank_matches m JOIN vouchers v ON v.id=m.voucher_id JOIN entries e ON e.voucher_id=v.id AND e.account=m.account
                      WHERE m.account=? AND v.date<=? GROUP BY m.voucher_id""", account, end):
        links.setdefault(m["row_id"], []).append(m)
    shown = {r["id"] for r in rows}
    passed = {m["voucher_id"]: m for i, ms in links.items() if i in shown for m in ms}
    before, waiting = 0, []
    all_ = b.all("""SELECT v.id, v.date, v.number, v.type, v.party_id, v.details, v.reverses, SUM(e.amount) amount FROM vouchers v JOIN entries e ON e.voucher_id=v.id
                      WHERE e.account=? AND v.date<=? GROUP BY v.id HAVING amount<>0 ORDER BY v.date, v.id""", account, end)
    undone, later = {v["reverses"] for v in b.all("SELECT reverses FROM vouchers WHERE reverses IS NOT NULL")}, 0  # an entry and its undo leave nothing for the bank to show, also when the undo is dated after this day
    for v in all_:
        if v["id"] in undone or v["reverses"]:
            later += v["amount"]
            continue
        if v["type"] == "opening" or v["date"] < start:
            before += v["amount"]
        elif v["id"] not in passed:
            waiting.append(_entry(v))
    early = sum(m["amount"] for m in passed.values() if m["date"] < start)
    left = [(r, r["amount"] - sum(m["amount"] for m in links.get(r["id"], []))) for r in rows]
    opening, bank = rows[0]["balance"] - rows[0]["amount"], rows[-1]["balance"]
    out = {"books": books, "undone": later, "bank": bank, "from": start, "to": rows[-1]["date"], "rows": rows, "waiting": waiting, "missing": [r for r, n in left if n and not r["aside"]],
           "aside": [r for r, n in left if n and r["aside"]], "start": opening - before + early, "gap": bank - opening - sum(r["amount"] for r in rows)}
    out["missing_sum"], out["aside_sum"] = (sum(n for r, n in left if bool(r["aside"]) == x) for x in (False, True))
    out["waiting_sum"] = sum(e["amount"] for e in waiting)
    if books - later + out["start"] - out["waiting_sum"] + out["missing_sum"] + out["aside_sum"] + out["gap"] != bank:
        raise RuntimeError("the bank reconciliation does not add up")
    return out


def in_order(rows):
    """Rows by date, and within a day by the bank's running balance: when a day comes from two files, the order they were added in says nothing."""
    out = []
    for _, some in itertools.groupby(rows, key=lambda r: r["date"]):
        some = list(some)
        out += _chain(some, out[-1]["balance"] if out else None) if gaps([*out[-1:], *some]) and all(r["balance"] is not None for r in some) else some
    return out


def _chain(rows, before):
    """An order in which each balance follows from the one before it, or the order given when there is none."""
    after, starts, ends = {}, [r["balance"] - r["amount"] for r in rows], [r["balance"] for r in rows]
    for r in reversed(rows):
        after.setdefault(r["balance"] - r["amount"], []).append(r)
    stack, path = [(before if before in after else next((s for s in starts if starts.count(s) > ends.count(s)), starts[0]), None)], []
    while stack:  # a path that uses every row once (Hierholzer)
        if after.get(stack[-1][0]):
            r = after[stack[-1][0]].pop()
            stack.append((r["balance"], r))
        else:
            path.append(stack.pop()[1])
    path = [r for r in reversed(path) if r]
    return path if len(path) == len(rows) and not gaps(path) else rows


def gaps(rows):
    """Days on which the bank's running balance doesn't follow from the row before, so rows are missing."""
    return [r["date"] for a, r in zip(rows, rows[1:]) if None not in (a["balance"], r["balance"]) and a["balance"] + r["amount"] != r["balance"]]


def report(b, start, end):
    """The bank reconciliation of every account at the end of a day, for the reports and the CA pack."""
    from reports import section
    out, notes = [], []
    for a in b.cfg["bank_accounts"]:
        r = reconcile(b, a, end)
        if not r["rows"]:
            notes.append(f"{a}: no bank statement has been added.")
            continue
        if r["bank"] is None:
            notes.append(f"{a}: the statement has no running balance, so it can't be compared.")
            continue
        lines = [["Balance in the books", r["books"]], ["Entries undone after this day", -r["undone"]], ["Money paid out in the books, not yet out of the bank", -sum(e["amount"] for e in r["waiting"] if e["amount"] < 0)],
                 ["Money received in the books, not yet in the bank", -sum(e["amount"] for e in r["waiting"] if e["amount"] > 0)], ["In the statement, not in the books", r["missing_sum"]],
                 ["Left out by you", r["aside_sum"]], [f"Difference already there before {day(r['from'])}", r["start"]], ["Rows missing from the statement", r["gap"]]]
        out.append(section(a, "Line, Amount:money", [x for i, x in enumerate(lines) if x[1] or not i], [f"Balance in the bank statement on {day(r['to'])}", r["bank"]]))
        if r["waiting"]:
            out.append(section(f"{a}: in the books, not in the bank", "Date:date, Number, Name, In:money, Out:money", [[e["date"], e["number"], e["name"], max(e["amount"], 0) or None, max(-e["amount"], 0) or None] for e in r["waiting"]]))
        if r["missing"]:
            out.append(section(f"{a}: in the bank, not in the books", "Date:date, Details, In:money, Out:money", [[x["date"], x["text"], max(x["amount"], 0) or None, max(-x["amount"], 0) or None] for x in r["missing"]]))
        if r["start"]:
            notes.append(f"{a}: the bank and the books already differed before the first row of the statement. Look for a wrong opening balance, or older cheques the bank had not yet passed.")
        for d in gaps(r["rows"])[:5]:
            notes.append(f"{a}: the bank's balance doesn't follow on {day(d)}. Some rows of the statement may be missing.")
    return out, notes or ["Compared with the bank's own running balance."]
