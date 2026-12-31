"""Looks at public official pages, read only. webread.py does the reading in a process of its own that knows nothing about the books."""
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
from urllib.parse import quote, urlsplit

from books import now

OFFICIAL = [w + h for h in ("cbic.gov.in", "cbic-gst.gov.in", "taxinformation.cbic.gov.in", "gst.gov.in", "gstcouncil.gov.in") for w in ("", "www.")]
READER = [sys.executable, "-I", os.path.join(os.path.dirname(os.path.abspath(__file__)), "webread.py")]
SITE = "https://taxinformation.cbic.gov.in"
LIST = SITE + "/api/cbic-notification-msts/fetchNotificationByYearAndCategory?page=0&size=500&year={}&category={}&taxId=1000001"  # 1000001 is GST
DUE = re.compile(r"\b(due|last) dates?\b|\bextend\w*\b.*\b(dates?|time\w*|period)\b|\btime[ -]limit", re.I)
HOUR, DAY, PER_HOUR = 3600, 86400, 30


def stop(code, why, url):
    return {"ok": False, "stop": code, "why": why, "url": url, "official": False, "checked": now()}


class Web:
    lock = threading.Lock()  # one for all, because the app makes a new Web for each company

    def __init__(self, options, root):
        self.on, self.folder = options.get("on") is True, os.path.join(root, "data", "web_cache")

    def _load(self, name):
        try:
            with open(os.path.join(self.folder, name), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def _save(self, name, data):
        os.makedirs(self.folder, exist_ok=True)
        with open(os.path.join(self.folder, name), "w", encoding="utf-8") as f:
            json.dump(data, f)

    def read(self, url, approved=False):
        """One page, at most a day old. approved: the user agreed to open exactly this site, which is not an official one."""
        return self._read(url, approved)

    def _read(self, url, approved=False, **more):
        if not self.on:
            return stop("off", "Looking at web pages is switched off in the settings", url)
        try:
            host = urlsplit(url).hostname or ""
        except ValueError:
            host = ""
        request = {"url": url, "allowed": OFFICIAL, "approved": host if approved else "", **more}
        name, at = hashlib.sha256(url.encode()).hexdigest() + ".json", time.time()
        with self.lock:
            old = self._load(name)
            if old and old["request"] == request and 0 <= at - old["at"] < DAY:
                return old["answer"]
            used = [t for t in self._load("used.json") or [] if 0 <= at - t < HOUR]
            if len(used) >= PER_HOUR:
                return stop("busy", f"{PER_HOUR} pages were read in the last hour. Please try again later.", url)
            self._save("used.json", used + [at])
        a = self._run(request)
        site = urlsplit(a["url"]) if a["ok"] else None
        a = {**a, "official": bool(site) and site.scheme == "https" and site.hostname in OFFICIAL, "checked": now()}  # plain http could have been changed on the way
        if a["ok"]:
            with self.lock:
                self._save(name, {"request": request, "at": at, "answer": a})
        return a

    def _run(self, request):
        env = {k: os.environ[k] for k in ("SYSTEMROOT", "HTTPS_PROXY", "SSL_CERT_FILE") if k in os.environ}
        try:
            done = subprocess.run(READER, input=json.dumps(request).encode(), capture_output=True, env=env, timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            a = json.loads(done.stdout)
            if a["ok"] is False and a["why"] or a["ok"] is True and isinstance(a["url"], str):
                return a
        except (OSError, ValueError, KeyError, TypeError, RecursionError, subprocess.TimeoutExpired):
            pass
        return stop("failed", "The page could not be read. Please try again later.", request["url"])

    def news(self, since):
        """GST notifications dated on or after `since`, newest first. due: the title talks about a due date. Raises ValueError when a list can't be read, so no news is never a guess."""
        since, out = dt.date.fromisoformat(str(since)), []
        for category in ("Central Tax (Rate)", "Central Tax"):
            for year in range(since.year, dt.date.today().year + 1):
                a = self._read(LIST.format(year, quote(category)), language="en")
                if not a["ok"]:
                    raise ValueError(f"The list of notifications could not be read. {a['why']}")
                try:
                    for n in a["data"]:
                        title, date = " ".join(n["notificationName"].split())[:1000], dt.date.fromisoformat(n["notificationDt"][:10])
                        if date >= since:
                            out.append({"number": " ".join(n["notificationNo"].split()), "date": date.isoformat(), "title": title,
                                        "link": f"{SITE}/view-pdf/{int(n['id'])}/ENG/Notifications", "due": bool(DUE.search(title))})
                except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
                    raise ValueError(f"The list of notifications has a new form that can't be read here. Please look at {SITE} yourself.")
        return sorted(out, key=lambda n: n["date"], reverse=True)
