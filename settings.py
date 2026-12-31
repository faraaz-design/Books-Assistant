"""Your companies and settings. Kept in data/settings.json, so installing a newer version never overwrites them."""
import copy
import json
import os
import re

import gst
from books import PAYROLL

OWN = ("company", "invoice_prefix", "first_invoice_number", "round_invoice_to_rupee", "cash_accounts", "bank_accounts", "expense_categories", "other_accounts", "invoice_footer")
TEST = "test"  # the company in config.json


class Settings:
    def __init__(self, root):
        self.root, self.path = root, os.path.join(root, "data", "settings.json")
        with open(os.path.join(root, "config.json"), encoding="utf-8") as f:
            self.base = json.load(f)
        self.data = {"current": TEST, "companies": {}, "shared": {}}
        if os.path.exists(self.path):
            with open(self.path, encoding="utf-8") as f:
                self.data = json.load(f)

    def write(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path + ".new", "w", encoding="utf-8") as f:  # a power cut half way leaves the old file whole
            json.dump(self.data, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(self.path + ".new", self.path)

    def cfg(self):
        """config.json with this computer's settings and the open company's settings on top."""
        c, shared = copy.deepcopy(self.base), copy.deepcopy(self.data["shared"])
        for k, v in shared.pop("rules", {}).items():
            c["rules_for_ca_to_review"][k] = v
        c.update(shared)
        c.update(copy.deepcopy(self.data["companies"].get(self.data["current"], {})))
        return c

    def companies(self):
        out = [{"key": TEST, "name": self.data["companies"].get(TEST, self.base)["company"]["name"], "gstin": self.base["company"]["gstin"]}]
        out += [{"key": k, "name": c["company"]["name"], "gstin": c["company"]["gstin"]} for k, c in self.data["companies"].items() if k != TEST]
        return [{**c, "open": c["key"] == self.data["current"]} for c in out]

    def add_company(self, f):
        g = str(f.get("gstin", "")).upper().replace(" ", "")
        problem = "Please fill in the GSTIN" if not g else gst.gstin_error(g)
        if not problem and g in [c["gstin"] for c in self.companies()]:
            problem = "That company is already here"
        if problem:
            raise ValueError(problem)
        co = company({**f, "gstin": g})
        self.data["companies"][g] = {"database": f"data/{g}.db", "company": co, "invoice_prefix": prefix(f.get("invoice_prefix") or "INV/"), "first_invoice_number": number(f.get("first_invoice_number") or 1)}
        self.data["current"] = g
        self.write()

    def use(self, key):
        if key not in [c["key"] for c in self.companies()]:
            raise ValueError("No such company")
        self.data["current"] = key
        self.write()

    def save(self, new, books):
        """Checks and saves settings of the open company, and the few that are for the whole app."""
        cfg, own, shared = self.cfg(), {}, {}
        for k, v in new.items():
            if k == "company":
                own[k] = company({**cfg["company"], **v, "gstin": cfg["company"]["gstin"]})
            elif k == "invoice_prefix":
                own[k] = prefix(v)
            elif k == "first_invoice_number":
                own[k] = number(v)
            elif k == "round_invoice_to_rupee":
                own[k] = bool(v)
            elif k == "invoice_footer":
                own[k] = str(v).strip()[:300]
            elif k in ("cash_accounts", "bank_accounts", "expense_categories"):
                own[k] = list(dict.fromkeys(str(x).strip()[:60] for x in v if str(x).strip()))
                if not own[k]:
                    raise ValueError("Keep at least one")
                used = [a for a in cfg[k] if a not in own[k] and (books.one("SELECT 1 FROM entries WHERE account=?", ("Expense: " if k == "expense_categories" else "") + a) or books.one("SELECT 1 FROM bank_rows WHERE account=?", a))]
                if used:
                    raise ValueError(f"“{used[0]}” already has entries, so it can't be removed")
            elif k == "backup_folder":
                path = os.path.join(self.root, str(v).strip() or "backups")
                try:
                    os.makedirs(path, exist_ok=True)
                except OSError as e:
                    raise ValueError(f"That folder can't be used: {e.strerror}")
                shared[k] = str(v).strip() or "backups"
            elif k == "model":
                shared[k] = str(v).strip()[:80] or self.base["model"]
            elif k == "rules":
                shared[k] = {**self.data["shared"].get("rules", {}), **{name: rule(name, r, cfg) for name, r in v.items()}}
            elif k == "transfers":  # each company has its own place in the other program
                own[k] = v
            elif k == "web":
                shared[k] = v
            else:
                raise ValueError(f"Unknown setting: {k}")
        taken = [a.lower() for a in (own.get("cash_accounts") or cfg["cash_accounts"]) + (own.get("bank_accounts") or cfg["bank_accounts"]) + list(cfg["other_accounts"])]
        reserved = {"staff", *(a.lower() for a in PAYROLL), "debtors", "creditors", "sales", "purchases", "stock", "round off", "opening balance"}
        if len(set(taken)) != len(taken) or reserved & set(taken) or any(a.startswith(("input ", "output ", "expense: ")) for a in taken):
            raise ValueError("Each account needs its own name")
        before = {k: cfg.get(k) for k in {**own, **shared}}
        if own:
            self.data["companies"].setdefault(self.data["current"], {"company": cfg["company"]}).update(own)
        self.data["shared"].update(shared)
        self.write()
        books.log("change settings", ", ".join(before), before, {**own, **shared})


def company(f):
    co = {k: str(f.get(k) or "").strip()[:300] for k in ("name", "address", "gstin", "phone", "email", "bank")}
    if not co["name"] or not co["address"]:
        raise ValueError("Please fill in the company name and address")
    return {**co, "state_code": co["gstin"][:2]}


def prefix(v):
    v = str(v).strip()
    if not re.fullmatch(r"[A-Za-z0-9/-]{1,6}", v):
        raise ValueError("The invoice prefix can be up to 6 letters, digits, - or /")
    if v.upper() in ("PUR/", "RCT/", "PAY/", "EXP/", "CN/", "DN/", "REV/", "JV/", "OB/", "SAL/"):
        raise ValueError("That prefix is used for other entries")
    return v


def number(v):
    if not re.fullmatch(r"\d{1,4}", str(v)) or int(v) < 1:
        raise ValueError("The first invoice number must be from 1 to 9999")
    return int(v)


def rule(name, r, cfg):
    old = cfg["rules_for_ca_to_review"].get(name)
    if not old:
        raise ValueError(f"Unknown rule: {name}")
    try:
        if isinstance(old["value"], list):
            value = [format(gst.dec(x, 2).normalize(), "f") for x in (r["value"] if isinstance(r["value"], list) else str(r["value"]).split(","))]
        elif isinstance(old["value"], str):  # a percentage
            value = format(gst.dec(str(r["value"]).rstrip("% "), 2).normalize(), "f")
            if gst.dec(value, 2) > 100:
                raise ValueError
        else:
            value = int(str(r["value"]).replace(",", ""))
            if value < 0 or name.endswith("_due_day") and not 1 <= value <= 28:
                raise ValueError
    except ValueError:
        raise ValueError(f"{name.replace('_', ' ')}: that value can't be used")
    return {"value": value, "source": str(r.get("source", "")).strip()[:300], "checked": str(r.get("checked", "")).strip()[:10]}
