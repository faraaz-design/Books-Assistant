"""Copies confirmed entries into Tally, Busy, Zoho Books and Marg. Nothing is sent until you switch a program to live.
These books stay the main record. A copy is only ever added: nothing in the other program is changed or deleted."""
import contextlib
import importlib
import json
import threading
from decimal import Decimal

from books import now

NAMES = {"tally": "Tally", "busy": "Busy", "zoho": "Zoho Books", "marg": "Marg"}
DEFAULTS = {"tally": {"live": False, "from": "", "host": "127.0.0.1", "port": 9000, "company": "AI TEST", "names": {}},
            "busy": {"live": False, "from": "", "host": "127.0.0.1", "port": 981, "company": "AI TEST", "user": "", "series": "Main", "place": "Main Store", "names": {}},
            "zoho": {"live": False, "from": "", "company": "AI TEST", "organisation_id": "", "names": {}},
            "marg": {"live": False, "from": "", "names": {}}}
BUSY_SENDING = threading.Lock()  # for the whole app, so a double click or a second tab can't post an entry twice


class Refused(ValueError):
    """The other program clearly said no, so nothing was added there. The text is shown to the user."""


class Unsure(ValueError):
    """The connection broke after sending, so the entry may or may not be there."""


def load(b, voucher_id):
    """Everything one entry needs, as plain values. Money in paise, plus = debit in `entries`."""
    r = b.one("SELECT * FROM vouchers WHERE id=?", voucher_id)
    if not r:
        raise Refused("No such entry")
    v = {**dict(r), "details": json.loads(r["details"])}
    v["party"] = v["details"].get("party")
    v["ref"] = "BA-" + r["uid"]  # our own mark, written into the other program so an entry can be found again
    v["lines"] = [{**dict(ln), "qty": Decimal(abs(ln["moved"])) / 1000} for ln in b.all("SELECT l.*, i.name FROM lines l JOIN items i ON i.id=l.item_id WHERE voucher_id=? ORDER BY l.id", voucher_id)]
    v["entries"] = [dict(e) for e in b.all("SELECT e.account, e.amount, p.name AS party FROM entries e LEFT JOIN parties p ON p.id=e.party_id WHERE voucher_id=? ORDER BY e.id", voucher_id)]
    old = r["reverses"] or r["against"]
    v["original"] = dict(b.one("SELECT id, uid, type, number, date, bill_no FROM vouchers WHERE id=?", old)) if old else None
    return v


class Transfers:
    def __init__(self, books, options, lock, make=None):
        self.b, self.lock = books, lock
        self.options = {k: {**d, **options.get(k, {})} for k, d in DEFAULTS.items()}
        self.make = make or (lambda key: getattr(importlib.import_module(f"transfers.{key}"), key.title())(self.options[key], books.cfg))

    def rows(self, target, limit=200, status=""):
        """Newest first: each entry with what happened to it in one program."""
        since = self.options[target]["from"]
        return [dict(r) for r in self.b.all("""SELECT v.id, v.date, v.number, v.type, v.total, json_extract(v.details,'$.party.name') AS name, COALESCE(s.status,'') AS status, COALESCE(s.remote_id,'') AS remote_id,
            COALESCE(s.detail,'') AS detail FROM vouchers v LEFT JOIN sync s ON s.voucher_id=v.id AND s.target=? WHERE v.date>=? AND (?='' OR COALESCE(s.status,'')=?) ORDER BY v.id DESC LIMIT ?""",
                                            target, since, status, "" if status == "new" else status, limit)] if status != "new" else self.waiting(target, limit)

    def waiting(self, target, limit=200):
        """Oldest first, because a return can only follow its invoice."""
        return [dict(r) for r in self.b.all("""SELECT v.id, v.date, v.number, v.type, v.total, json_extract(v.details,'$.party.name') AS name, COALESCE(s.status,'') AS status, COALESCE(s.remote_id,'') AS remote_id,
            COALESCE(s.detail,'') AS detail FROM vouchers v LEFT JOIN sync s ON s.voucher_id=v.id AND s.target=? WHERE v.date>=? AND COALESCE(s.status,'') NOT IN ('sent','file') ORDER BY v.id LIMIT ?""",
                                            target, self.options[target]["from"], limit)]

    def counts(self, target):
        r = self.b.one("""SELECT COUNT(*) n, COALESCE(SUM(s.status IN ('sent','file')),0) done, COALESCE(SUM(s.status IN ('refused','unsure','sending')),0) problems
            FROM vouchers v LEFT JOIN sync s ON s.voucher_id=v.id AND s.target=? WHERE v.date>=?""", target, self.options[target]["from"])
        return {"waiting": r["n"] - r["done"], "done": r["done"], "problems": r["problems"]}

    def _load(self, ids):
        with self.lock:
            return [load(self.b, i) for i in sorted(ids)]  # oldest first: a return follows its invoice, and a new item starts with its first GST rate

    def _mark(self, target, voucher_id, status, remote_id="", detail=""):
        with self.lock:
            self.b.db.execute("INSERT INTO sync(voucher_id,target,status,remote_id,detail,at) VALUES(?,?,?,?,?,?) ON CONFLICT(voucher_id,target) DO UPDATE SET "
                              "status=excluded.status, remote_id=excluded.remote_id, detail=excluded.detail, at=excluded.at", (voucher_id, target, status, str(remote_id), detail[:500], now()))
            if status != "sending":
                self.b.log(f"{NAMES[target]}: {status}", self.b.one("SELECT number FROM vouchers WHERE id=?", voucher_id)["number"], None, {"id": str(remote_id), "detail": detail[:500]})

    def test(self, target):
        """Is it running, and is the right company open? Changes nothing."""
        return self.make(target).check()

    def _undoes(self, target, v, going=()):
        """An undo makes sense only where the entry itself is. Entries from before the start date were typed there by hand."""
        old = v["original"]
        if not old or old["id"] in going or old["date"] < (self.options[target]["from"] or ""):
            return
        with self.lock:
            there = self.b.one("SELECT 1 FROM sync WHERE voucher_id=? AND target=? AND status IN ('sent','file')", old["id"], target)
        if not there:
            raise Refused(f"{v['number']} {'undoes' if v['type'] == 'reversal' else 'is for'} {old['number']}, which is not in {NAMES[target]} yet. Send that one first, or put both in one file. If you typed it there yourself, tick it and choose “Mark as imported”.")

    def dry_run(self, target, ids):
        """What would be sent, word for word. Needs no connection."""
        t = self.make(target)
        out = []
        for v in self._load(ids):
            try:
                text = t.prepare(v)
                self._undoes(target, v, ids)
                out.append({"id": v["id"], "number": v["number"], "text": text, "problem": ""})
            except Refused as e:
                out.append({"id": v["id"], "number": v["number"], "text": "", "problem": str(e)})
        return out

    def missing(self, target, ids):
        """Names these entries need that the other program does not have yet."""
        t = self.make(target)
        t.check()
        return t.missing(self._load(ids))

    def create_names(self, target, ids):
        """Adds the missing names, only after the user has seen the list and asked for it."""
        self._must_be_live(target)
        with self._alone():
            t = self.make(target)
            t.check()
            made = t.create(t.missing(self._load(ids)))
        with self.lock:
            self.b.log(f"{NAMES[target]}: add names", ", ".join(made)[:300], None, made)
        return made

    def _must_be_live(self, target):
        if not self.options[target]["live"]:
            raise Refused(f"{NAMES[target]} is on dry run, so nothing was sent. Switch it to live first.")

    @contextlib.contextmanager
    def _alone(self):
        if not BUSY_SENDING.acquire(blocking=False):
            raise Refused("Entries are still being sent. Wait until that is done, then look at the list.")
        try:
            yield
        finally:
            BUSY_SENDING.release()

    def send(self, target, ids):
        """Sends each entry once. Stops at the first broken connection."""
        self._must_be_live(target)
        with self._alone():
            return self._send(target, ids)

    def _send(self, target, ids):
        t = self.make(target)
        t.check()
        out = []
        for v in self._load(ids):
            if out and target != "zoho":  # someone can open another company in Tally or Busy meanwhile. Zoho names the company in every request
                t.check()
            with self.lock:
                old = self.b.one("SELECT * FROM sync WHERE voucher_id=? AND target=?", v["id"], target)
            if old and old["status"] in ("sent", "file"):
                out.append({"id": v["id"], "status": old["status"], "detail": "Already there"})
                continue
            try:
                if old:  # an earlier try may have worked even though its answer never came back
                    there = t.find(v)
                    if there is None and old["status"] in ("sending", "unsure"):
                        raise Unsure(f"Look for {v['number']} in {NAMES[target]} yourself. If it is there, choose “It is there”. If not, choose “Not there”.")
                    if there:
                        note = getattr(t, "note", "") or "Found from an earlier try"
                        self._mark(target, v["id"], "sent", there, note)
                        out.append({"id": v["id"], "status": "sent", "detail": note})
                        continue
                t.prepare(v)
                self._undoes(target, v)
                self._mark(target, v["id"], "sending")
                remote, note = t.send(v), getattr(t, "note", "")  # note: it is there, but something needs a look
                self._mark(target, v["id"], "sent", remote, note)
                out.append({"id": v["id"], "status": "sent", "detail": note})
            except Refused as e:
                self._mark(target, v["id"], "refused", detail=str(e))
                out.append({"id": v["id"], "status": "refused", "detail": str(e)})
            except Unsure as e:
                self._mark(target, v["id"], "unsure", detail=str(e))
                out.append({"id": v["id"], "status": "unsure", "detail": str(e)})
                break
        return out

    def settle(self, target, voucher_id, there):
        """The user looked in the other program and says whether an unsure entry is there."""
        with self._alone(), self.lock:
            old = self.b.one("SELECT status FROM sync WHERE voucher_id=? AND target=?", voucher_id, target)
        if not old or old["status"] not in ("unsure", "sending"):
            raise Refused("There is nothing to settle for this entry")
        self._mark(target, voucher_id, "sent" if there else "refused", detail="You checked it yourself: " + ("it is there" if there else "it is not there"))

    def file(self, target, ids):
        """(file name, bytes) for the other program's own import screen."""
        ids = list(dict.fromkeys(ids))
        for r in self.b.all("SELECT v.id, v.number FROM sync s JOIN vouchers v ON v.id=s.voucher_id WHERE s.target=? AND s.status IN ('sending','unsure')", target):
            if r["id"] in ids:
                raise Refused(f"{r['number']} may already be in {NAMES[target]}. Look there and choose “It is there” or “Not there” first.")
        entries = self._load(ids)
        for v in entries:
            self._undoes(target, v, ids)
        return self.make(target).file(entries)

    def mark_file(self, target, ids):
        """The user says the file was imported."""
        for i in ids:
            self._mark(target, i, "file")

    def for_pack(self):
        """Rows for the CA pack's transfers sheet. Programs never used are left out."""
        used = [t for t in NAMES if self.options[t]["live"] or self.b.one("SELECT 1 FROM sync WHERE target=?", t)]
        return [{"target": NAMES[t], "voucher_id": r["id"], "status": r["status"], "remote_id": r["remote_id"], "remote_total": None} for t in used
                for r in self.b.all("SELECT v.id, COALESCE(s.status,'') status, COALESCE(s.remote_id,'') remote_id FROM vouchers v LEFT JOIN sync s ON s.voucher_id=v.id AND s.target=? WHERE v.date>=? ORDER BY v.id",
                                    t, self.options[t]["from"])]
