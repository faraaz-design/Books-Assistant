"""The books: SQLite storage, balances and posting. Money is stored as whole paise, quantities as thousandths."""
import datetime as dt
import difflib
import hashlib
import json
import os
import re
import sqlite3
import uuid
from decimal import Decimal

import gst

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS parties(id INTEGER PRIMARY KEY, name TEXT NOT NULL, norm TEXT NOT NULL UNIQUE, gstin TEXT NOT NULL DEFAULT '',
  state_code TEXT NOT NULL, address TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS staff(party_id INTEGER PRIMARY KEY REFERENCES parties, pay INTEGER NOT NULL, per TEXT NOT NULL, job TEXT NOT NULL DEFAULT '',
  joined TEXT NOT NULL DEFAULT '', left_on TEXT NOT NULL DEFAULT '', pf INTEGER NOT NULL DEFAULT 0, esi INTEGER NOT NULL DEFAULT 0, uan TEXT NOT NULL DEFAULT '', esi_no TEXT NOT NULL DEFAULT '',
  relative TEXT NOT NULL DEFAULT '', bank TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS items(id INTEGER PRIMARY KEY, name TEXT NOT NULL, norm TEXT NOT NULL UNIQUE, unit TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS item_tax(id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL REFERENCES items, from_date TEXT NOT NULL,
  hsn TEXT NOT NULL, rate TEXT NOT NULL, confirmed_at TEXT NOT NULL, ca_note TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS drafts(id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, message TEXT NOT NULL, status TEXT NOT NULL, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS vouchers(id INTEGER PRIMARY KEY, uid TEXT NOT NULL UNIQUE, type TEXT NOT NULL, fy TEXT NOT NULL, seq INTEGER NOT NULL,
  number TEXT NOT NULL, date TEXT NOT NULL, party_id INTEGER REFERENCES parties, bill_no TEXT NOT NULL DEFAULT '', total INTEGER NOT NULL,
  details TEXT NOT NULL, draft_id INTEGER NOT NULL UNIQUE REFERENCES drafts, reverses INTEGER UNIQUE REFERENCES vouchers, created_at TEXT NOT NULL,
  UNIQUE(type, fy, seq), UNIQUE(type, number));
CREATE TABLE IF NOT EXISTS lines(id INTEGER PRIMARY KEY, voucher_id INTEGER NOT NULL REFERENCES vouchers, item_id INTEGER NOT NULL REFERENCES items,
  hsn TEXT NOT NULL, unit TEXT NOT NULL, moved INTEGER NOT NULL, price TEXT NOT NULL, rate TEXT NOT NULL,
  taxable INTEGER NOT NULL, cgst INTEGER NOT NULL, sgst INTEGER NOT NULL, igst INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS entries(id INTEGER PRIMARY KEY, voucher_id INTEGER NOT NULL REFERENCES vouchers, account TEXT NOT NULL,
  party_id INTEGER REFERENCES parties, amount INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS rules(id INTEGER PRIMARY KEY, kind TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL, UNIQUE(kind, key));
CREATE TABLE IF NOT EXISTS samples(id INTEGER PRIMARY KEY, at TEXT NOT NULL, message TEXT NOT NULL UNIQUE, fields TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sync(id INTEGER PRIMARY KEY, voucher_id INTEGER NOT NULL REFERENCES vouchers, target TEXT NOT NULL, status TEXT NOT NULL,
  remote_id TEXT NOT NULL DEFAULT '', detail TEXT NOT NULL DEFAULT '', at TEXT NOT NULL, UNIQUE(voucher_id, target));
CREATE TABLE IF NOT EXISTS bank_rows(id INTEGER PRIMARY KEY AUTOINCREMENT, account TEXT NOT NULL, date TEXT NOT NULL, text TEXT NOT NULL, ref TEXT NOT NULL, amount INTEGER NOT NULL,
  balance INTEGER, file TEXT NOT NULL, number TEXT NOT NULL, added TEXT NOT NULL, aside TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS bank_matches(row_id INTEGER NOT NULL REFERENCES bank_rows, voucher_id INTEGER NOT NULL REFERENCES vouchers, account TEXT NOT NULL,
  PRIMARY KEY(voucher_id, account));
CREATE INDEX IF NOT EXISTS bank_rows_account ON bank_rows(account, date, id);
CREATE INDEX IF NOT EXISTS bank_matches_row ON bank_matches(row_id);
CREATE INDEX IF NOT EXISTS lines_voucher ON lines(voucher_id);
CREATE INDEX IF NOT EXISTS lines_item ON lines(item_id);
CREATE INDEX IF NOT EXISTS entries_voucher ON entries(voucher_id);
CREATE INDEX IF NOT EXISTS entries_account ON entries(account, party_id);
CREATE INDEX IF NOT EXISTS vouchers_date ON vouchers(date, id);
CREATE INDEX IF NOT EXISTS vouchers_party ON vouchers(party_id, type);
CREATE TABLE IF NOT EXISTS log(id INTEGER PRIMARY KEY, at TEXT NOT NULL, action TEXT NOT NULL, what TEXT NOT NULL, before TEXT, after TEXT);
""" + "".join(f"""
CREATE TRIGGER IF NOT EXISTS {t}_no_{op.lower()} BEFORE {op} ON {t} BEGIN SELECT RAISE(ABORT, '{t} cannot be changed or deleted'); END;
""" for t in ("vouchers", "lines", "entries", "log") for op in ("UPDATE", "DELETE"))

PREFIX = {"purchase": "PUR/", "receipt": "RCT/", "payment": "PAY/", "expense": "EXP/", "credit_note": "CN/", "debit_note": "DN/", "reversal": "REV/", "journal": "JV/", "opening": "OB/", "salary": "SAL/"}
PAYROLL = ("PF payable", "ESI payable", "TDS payable")  # kept back from pay and owed to the government
NOT_REVERSED = "v.reverses IS NULL AND NOT EXISTS(SELECT 1 FROM vouchers r WHERE r.reverses=v.id)"


def norm(name):
    return re.sub(r"[\W_]+", " ", name.lower()).strip()


def now():
    return dt.datetime.now().isoformat(timespec="seconds")


def picture_kind(data):
    """What the browser can show and scan.py can read, told by the first bytes and never by the name."""
    return "jpg" if data[:3] == b"\xff\xd8\xff" else "png" if data[:8] == b"\x89PNG\r\n\x1a\n" else "pdf" if b"%PDF-" in data[:1024] else ""


def put(path, data):
    """Writes a file whole or not at all."""
    if not os.path.exists(path):
        with open(path + ".part", "wb") as f:
            f.write(data)
        os.replace(path + ".part", path)


class Books:
    def __init__(self, cfg, root="."):
        self.cfg = cfg
        self.rules = {k: v["value"] for k, v in cfg["rules_for_ca_to_review"].items()}
        co = cfg["company"]
        problem = gst.gstin_error(co["gstin"]) or ("" if co["gstin"][:2] == co["state_code"] else "state_code does not match the GSTIN")
        if problem:
            raise SystemExit(f"config.json, company: {problem}")
        self.path = os.path.join(root, cfg["database"])
        self.backup_dir = os.path.join(root, cfg["backup_folder"])
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        self.db = sqlite3.connect(self.path, isolation_level=None, check_same_thread=False)
        try:
            self.db.row_factory = sqlite3.Row
            self.db.execute("PRAGMA foreign_keys=ON")
            self.db.executescript(SCHEMA)
            for table, column, kind in (("vouchers", "against", "INTEGER REFERENCES vouchers"), ("lines", "discount", "TEXT NOT NULL DEFAULT '0'")):
                if column not in [r["name"] for r in self.all(f"PRAGMA table_info({table})")]:  # books made with the first version
                    self.db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
            self.db.execute("INSERT OR IGNORE INTO meta VALUES('gstin',?)", (co["gstin"],))
            if self.one("SELECT value FROM meta WHERE key='gstin'")["value"] != co["gstin"]:
                raise SystemExit(f"{cfg['database']} belongs to another GSTIN. Set a different database name in config.json for each company.")
        except BaseException:
            self.db.close()  # Windows keeps a file locked while it is open
            raise

    # ---- small helpers
    def all(self, sql, *a):
        return self.db.execute(sql, a).fetchall()

    def one(self, sql, *a):
        return self.db.execute(sql, a).fetchone()

    def log(self, action, what, before=None, after=None):
        def js(v): return None if v is None else json.dumps(v, ensure_ascii=False, default=str)
        self.db.execute("INSERT INTO log(at,action,what,before,after) VALUES(?,?,?,?,?)", (now(), action, what, js(before), js(after)))

    # ---- pictures of bills: files beside the books, named by what is in them, so the same picture is kept once
    @property
    def pictures(self):
        return os.path.splitext(self.path)[0] + "-bills"

    def keep_picture(self, data):
        name = f"{hashlib.sha256(data).hexdigest()}.{picture_kind(data)}"
        os.makedirs(self.pictures, exist_ok=True)
        put(os.path.join(self.pictures, name), data)
        return name

    def backup(self, fresh=False):
        """One copy a day, or a copy right now when asked. SQLite's own backup is safe while the app is running."""
        os.makedirs(self.backup_dir, exist_ok=True)
        name = os.path.splitext(os.path.basename(self.path))[0]
        target = os.path.join(self.backup_dir, f"{name}-{dt.datetime.now():{'%Y-%m-%d %H%M%S' if fresh else '%Y-%m-%d'}}.db")
        if not os.path.exists(target):
            copy = sqlite3.connect(target + ".part")
            self.db.backup(copy)
            copy.close()
            os.replace(target + ".part", target)
        if os.path.isdir(self.pictures):  # each one once
            kept = os.path.join(self.backup_dir, name + "-bills")
            os.makedirs(kept, exist_ok=True)
            for n in {n for n in os.listdir(self.pictures) if not n.endswith(".part")} - set(os.listdir(kept)):
                with open(os.path.join(self.pictures, n), "rb") as f:
                    put(os.path.join(kept, n), f.read())
        return target

    def backups(self):
        """Copies of this company in the backup folder, newest first."""
        start = os.path.splitext(os.path.basename(self.path))[0] + "-20"
        names = os.listdir(self.backup_dir) if os.path.isdir(self.backup_dir) else []
        return sorted((n for n in names if n.startswith(start) and n.endswith(".db")), key=lambda n: n[:-3], reverse=True)

    # ---- names
    def find(self, table, name):
        """(exact row or None, similar rows)"""
        n = norm(name)
        rows = self.all(f"SELECT * FROM {table}")
        exact = [r for r in rows if r["norm"] == n]
        if exact:
            return exact[0], []
        words = set(n.split())

        def score(r):
            other = set(r["norm"].split())
            return 1 if words and (words <= other or other <= words) else difflib.SequenceMatcher(None, n, r["norm"]).ratio()
        near = sorted(((score(r), r["name"], r) for r in rows), key=lambda x: (-x[0], x[1]))
        return None, [r for s, _, r in near if s >= 0.6][:6]

    def add_party(self, name, state_code, address="", gstin=""):
        cur = self.db.execute("INSERT INTO parties(name,norm,gstin,state_code,address) VALUES(?,?,?,?,?)", (name, norm(name), gstin, state_code, address))
        self.log("add name", name, None, {"gstin": gstin, "state": state_code, "address": address})
        return cur.lastrowid

    def update_party(self, pid, **new):
        old = dict(self.one("SELECT * FROM parties WHERE id=?", pid))
        for k, v in new.items():
            if k not in ("name", "gstin", "state_code", "address"):
                raise ValueError(k)
            self.db.execute(f"UPDATE parties SET {k}=? WHERE id=?", (v, pid))
            if k == "name":
                self.db.execute("UPDATE parties SET norm=? WHERE id=?", (norm(v), pid))
        self.log("edit name", old["name"], {k: old[k] for k in new}, new)

    def staff(self, party_id):
        """The pay details of a worker, or None for everybody else."""
        return self.one("SELECT p.name, s.* FROM staff s JOIN parties p ON p.id=s.party_id WHERE party_id=?", party_id)

    def save_staff(self, party_id, new):
        """Pay and details from now on. Months already entered keep what they were made with."""
        old = self.staff(party_id)
        self.db.execute(f"INSERT OR REPLACE INTO staff({','.join(new)},party_id) VALUES({'?,' * len(new)}?)", (*new.values(), party_id))
        self.log("edit worker" if old else "add worker", self.staff(party_id)["name"], dict(old) if old else None, new)

    def add_item(self, name, unit):
        cur = self.db.execute("INSERT INTO items(name,norm,unit) VALUES(?,?,?)", (name, norm(name), unit))
        self.log("add item", name, None, {"unit": unit})
        return cur.lastrowid

    def tax_of(self, item_id, date):
        return self.one("SELECT * FROM item_tax WHERE item_id=? AND from_date<=? ORDER BY from_date DESC, id DESC LIMIT 1", item_id, str(date))

    def set_tax(self, item_id, hsn, rate, from_date):
        """Adds a new dated record, so past invoices keep the rate they were made with."""
        old = self.tax_of(item_id, from_date)
        self.db.execute("INSERT INTO item_tax(item_id,from_date,hsn,rate,confirmed_at,ca_note) VALUES(?,?,?,?,?,'')", (item_id, str(from_date), hsn, rate, now()))
        self.log("set HSN and GST rate", self.one("SELECT name FROM items WHERE id=?", item_id)["name"],
                 dict(old) if old else None, {"hsn": hsn, "rate": rate, "from": str(from_date), "status": "CA to confirm"})

    def ca_approve(self, item_id, note):
        row = self.one("SELECT t.*, i.name FROM item_tax t JOIN items i ON i.id=t.item_id WHERE item_id=? ORDER BY from_date DESC, t.id DESC LIMIT 1", item_id)
        if not row or not note.strip():
            raise ValueError("Write who approved it and when")
        self.db.execute("UPDATE item_tax SET ca_note=? WHERE id=?", (note.strip(), row["id"]))
        self.log("CA approval recorded", row["name"], {"ca_note": row["ca_note"]}, {"ca_note": note.strip(), "hsn": row["hsn"], "rate": row["rate"]})

    # ---- balances
    def stock(self, item_id):
        return Decimal(self.one("SELECT COALESCE(SUM(moved),0) s FROM lines WHERE item_id=?", item_id)["s"]) / 1000

    def balance(self, account, party_id=None):
        if party_id:
            return self.one("SELECT COALESCE(SUM(amount),0) s FROM entries WHERE account=? AND party_id=?", account, party_id)["s"]
        return self.one("SELECT COALESCE(SUM(amount),0) s FROM entries WHERE account=?", account)["s"]

    def party_balances(self, account, sign):
        rows = self.all("SELECT p.name, SUM(e.amount)*? AS due FROM entries e JOIN parties p ON p.id=e.party_id WHERE e.account=? GROUP BY p.id HAVING due<>0 ORDER BY due DESC", sign, account)
        return [(r["name"], r["due"]) for r in rows]

    def open_bills(self, kind, party_id):
        """Unpaid invoices or bills, oldest first, as (number, date, amount left). Money received or paid always settles the oldest first."""
        account, sign = {"sale": ("Debtors", 1), "purchase": ("Creditors", -1)}[kind]
        paid, bills = 0, []
        for r in self.all(f"""SELECT v.id, v.type, v.number, v.date, e.amount FROM entries e JOIN vouchers v ON v.id=e.voucher_id
                              WHERE v.type IN ('opening','receipt','payment') AND e.account=? AND e.party_id=? AND {NOT_REVERSED}""", account, party_id):
            if sign * r["amount"] > 0:  # money given back uses up an advance, just as a bill does
                bills.append(((r["date"], r["type"] != "opening", r["id"]), "Opening balance" if r["type"] == "opening" else r["number"], r["date"], sign * r["amount"]))
            else:
                paid -= sign * r["amount"]
        for v in self.all(f"""SELECT v.*, (SELECT COALESCE(SUM(c.total),0) FROM vouchers c WHERE c.against=v.id) back FROM vouchers v
                              WHERE type=? AND party_id=? AND {NOT_REVERSED}""", kind, party_id):
            bills.append(((v["date"], True, v["id"]), v["bill_no"] or v["number"], v["date"], v["total"] - v["back"]))
        out = []
        for _, number, date, due in sorted(bills):
            used = min(paid, due)
            paid -= used
            if due > used:
                out.append((number, date, due - used))
        return out

    def ledger(self, party_id, accounts=("Debtors", "Creditors")):
        """Every entry for one name, oldest first, with a running balance. Positive means they owe you."""
        out, total = [], 0
        for r in self.all(f"""SELECT v.id, v.date, v.number, v.type, v.bill_no, SUM(e.amount) amount FROM entries e JOIN vouchers v ON v.id=e.voucher_id
                             WHERE e.party_id=? AND e.account IN ({','.join('?' * len(accounts))}) GROUP BY v.id ORDER BY v.date, v.id""", party_id, *accounts):
            total += r["amount"]
            out.append({**dict(r), "balance": total})
        return out

    def stock_values(self, date="9999-12-31"):
        """{item_id: (quantity in thousandths, value in paise)} at the end of a day, at moving average cost. Services (HSN 99) hold no stock."""
        out = {}
        for r in self.all("""SELECT l.item_id, l.moved, l.taxable, v.type FROM lines l JOIN vouchers v ON v.id=l.voucher_id
                             WHERE v.date<=? AND l.hsn NOT LIKE '99%' ORDER BY v.date, v.id, l.id""", str(date)):
            qty, value, avg = out.get(r["item_id"], (0, Decimal(0), Decimal(0)))
            new = qty + r["moved"]
            if r["type"] in ("sale", "credit_note"):
                value += avg * r["moved"]
            elif qty < 0 < r["moved"]:  # goods sold before they were bought: only what is left over has value
                value = Decimal(r["taxable"]) * max(new, 0) / r["moved"]
            else:
                value += r["taxable"]
            value = max(value, Decimal(0)) if new > 0 else Decimal(0)
            out[r["item_id"]] = (new, value, value / new if new > 0 else avg)
        return {k: (q, int(v.quantize(Decimal(1)))) for k, (q, v, _) in out.items()}

    def kind_of(self, account):
        """asset, liability, equity, income or expense"""
        if account in ("Debtors", "Stock") + tuple(self.cfg["cash_accounts"]) + tuple(self.cfg["bank_accounts"]) or account.startswith("Input "):
            return "asset"
        if account in ("Creditors", "Staff", *PAYROLL) or account.startswith("Output "):
            return "liability"
        if account in ("Purchases", "Round off") or account.startswith("Expense: "):
            return "expense"
        return {"Sales": "income", "Opening balance": "equity"}.get(account) or self.cfg["other_accounts"][account]

    def money_accounts(self):
        return self.cfg["cash_accounts"] + self.cfg["bank_accounts"]

    # ---- closed months
    def locked_until(self):
        r = self.one("SELECT value FROM meta WHERE key='locked_until'")
        return r["value"] if r else ""

    def lock(self, until, reason):
        """until: last closed day, or '' for none. Moving it back opens months again, so that needs a reason."""
        old = self.locked_until()
        if until < old and not reason.strip():
            raise ValueError("Please say why a closed month is being opened again")
        self.db.execute("INSERT INTO meta VALUES('locked_until',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (until,))
        self.log("close month" if until > old else "open a closed month", until or "no month closed", old, {"until": until, "reason": reason.strip()})

    # ---- learned rules
    def rule(self, kind, key):
        r = self.one("SELECT value FROM rules WHERE kind=? AND key=? AND active=1", kind, key)
        return json.loads(r["value"]) if r else None

    def save_rule(self, kind, key, value):
        old = self.one("SELECT value, active FROM rules WHERE kind=? AND key=?", kind, key)
        self.db.execute("INSERT INTO rules(kind,key,value,created_at) VALUES(?,?,?,?) ON CONFLICT(kind,key) DO UPDATE SET value=excluded.value, active=1",
                        (kind, key, json.dumps(value, ensure_ascii=False), now()))
        self.log("save rule", f"{kind}: {key}", dict(old) if old else None, value)

    def set_rule(self, rule_id, action):
        r = self.one("SELECT * FROM rules WHERE id=?", rule_id)
        if not r or action not in ("on", "off", "remove"):
            raise ValueError("No such rule")
        if action == "remove":
            self.db.execute("DELETE FROM rules WHERE id=?", (rule_id,))
        else:
            self.db.execute("UPDATE rules SET active=? WHERE id=?", (action == "on", rule_id))
        self.log("rule " + action, f"{r['kind']}: {r['key']}", dict(r), None)

    def turnover(self, fy):
        """Sales before tax, less credit notes."""
        return self.one("SELECT COALESCE(SUM(-l.amount),0) s FROM entries l JOIN vouchers v ON v.id=l.voucher_id WHERE l.account='Sales' AND v.fy=?", fy)["s"]

    def sales(self, start, end):
        r = self.one("""SELECT COALESCE(SUM(CASE WHEN e.account='Sales' THEN -e.amount END),0) net,
            COALESCE(SUM(CASE WHEN e.account LIKE 'Output %' THEN -e.amount END),0) tax FROM entries e JOIN vouchers v ON v.id=e.voucher_id
            WHERE v.date BETWEEN ? AND ?""", str(start), str(end))
        n = self.one("SELECT COUNT(*) n FROM vouchers WHERE type='sale' AND date BETWEEN ? AND ?", str(start), str(end))["n"]
        return n, r["net"], r["tax"]

    # ---- posting
    def next_number(self, vtype, date):
        year = gst.fy(date)
        last = self.one("SELECT MAX(seq) m FROM vouchers WHERE type=? AND fy=?", vtype, year)["m"]
        first = self.cfg["first_invoice_number"] if vtype == "sale" and not self.one("SELECT 1 FROM vouchers WHERE type='sale'") else 1
        seq = last + 1 if last else first
        prefix = self.cfg["invoice_prefix"] if vtype == "sale" else PREFIX[vtype]
        return year, seq, f"{prefix}{year}/{seq:04d}"

    def post(self, draft_id, v):
        """Writes one voucher. The caller holds the transaction. Reads it back and refuses if anything differs."""
        if sum(a for _, _, a in v["entries"]):
            raise RuntimeError("debits and credits do not match")
        if v["date"] <= self.locked_until():
            raise ValueError("That month is closed")
        year, seq, number = self.next_number(v["type"], dt.date.fromisoformat(v["date"]))
        vid = self.db.execute("""INSERT INTO vouchers(uid,type,fy,seq,number,date,party_id,bill_no,total,details,draft_id,reverses,against,created_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (str(uuid.uuid4()), v["type"], year, seq, number, v["date"], v.get("party_id"), v.get("bill_no", ""), v["total"],
                                                   json.dumps(v["details"], ensure_ascii=False), draft_id, v.get("reverses"), v.get("against"), now())).lastrowid
        for ln in v["lines"]:
            self.db.execute("INSERT INTO lines(voucher_id,item_id,hsn,unit,moved,price,rate,discount,taxable,cgst,sgst,igst) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                            (vid, *(ln[k] for k in ("item_id", "hsn", "unit", "moved", "price", "rate", "discount", "taxable", "cgst", "sgst", "igst"))))
        for account, party_id, amount in v["entries"]:
            self.db.execute("INSERT INTO entries(voucher_id,account,party_id,amount) VALUES(?,?,?,?)", (vid, account, party_id, amount))
        back = [(r["account"], r["party_id"], r["amount"]) for r in self.all("SELECT * FROM entries WHERE voucher_id=? ORDER BY id", vid)]
        if back != [tuple(e) for e in v["entries"]] or self.one("SELECT total FROM vouchers WHERE id=?", vid)["total"] != v["total"]:
            raise RuntimeError("the saved entry does not match the preview")
        if v.get("reverses"):  # its row of the bank statement is open again
            self.db.execute("DELETE FROM bank_matches WHERE row_id IN (SELECT row_id FROM bank_matches WHERE voucher_id=?)", (v["reverses"],))
        self.log("post " + v["type"], number, None, v)
        return vid
