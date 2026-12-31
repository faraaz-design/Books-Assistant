"""How well the AI model reads messages: python modelcheck/run.py   (Ollama must be running). Prints accuracy and seconds per reply.

  heldout      use the second set, written by the author of the rules
  independent, independent2, independent3, independent4, independent5   use sets written by someone who never saw the rules
  mine        use the messages you corrected in the open company's books. Run it after changing the model
  replay      re-check saved model replies without running the model (fast, for changes to the rules only)
"""
import datetime as dt
import importlib
import json
import os
import re
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import gst  # noqa: E402
import nlu  # noqa: E402
from settings import Settings  # noqa: E402

TODAY = dt.date(2026, 12, 26)


def plain(s):
    return re.sub(r"\W+", " ", str(s).lower()).strip()


def same(key, got, want):
    if key == "items":
        def norm(l): return [(plain(i["name"]), *(nlu._plain(i[k]) if i[k] else "" for k in ("qty", "price"))) for i in l]
        units = all(gst.unit(i.get("unit") or "") == gst.unit(w["unit"]) for i, w in zip(got, want) if "unit" in w)
        return norm(got) == norm(want) and units
    if key == "category":  # only a note beside the category question, so "bijli" and "bijli ka bill" are both fine
        return bool(got) and (got.lower() in want.lower() or want.lower() in got.lower())
    return plain(got or "") == plain(want or "")


def mine():
    import sqlite3
    db = sqlite3.connect(os.path.join(ROOT, Settings(ROOT).cfg()["database"]))
    return [(m, json.loads(f)) for m, f in db.execute("SELECT message, fields FROM samples ORDER BY id")]


def main():
    name = next((n for n in ("mine", "heldout", "independent6", "independent5", "independent4", "independent3", "independent2", "independent") if n in sys.argv), "commands")
    COMMANDS = mine() if name == "mine" else importlib.import_module(name).COMMANDS
    if not COMMANDS:
        return print("No corrected messages yet. They are kept when you change something the app misread.")
    cfg = Settings(ROOT).cfg() if name == "mine" else json.load(open(os.path.join(ROOT, "config.json"), encoding="utf-8"))
    saved, replay, ask = os.path.join(ROOT, "modelcheck", name + "_replies.json"), "replay" in sys.argv, nlu.ask_model
    replies = json.load(open(saved, encoding="utf-8")) if replay else {}
    if not replay:
        ask("hello", cfg)  # load the model first, so loading is not counted

    def remember(text, cfg, kind=""):
        key = f"{kind}|{text}"
        if key not in replies:
            replies[key] = ask(text, cfg, kind)
        return replies[key]
    nlu.ask_model = remember
    rows, times, asked = [], [], set()
    for msg, want in COMMANDS:
        t = time.perf_counter()
        try:
            got = nlu.understand(msg, cfg, TODAY)
            took = time.perf_counter() - t
            if got["intent"] == "unsure":  # the app asks what kind of entry it is, then reads the message again
                asked.add(msg)
                t = time.perf_counter()
                got = nlu.understand(msg, cfg, TODAY, want["intent"])
                took = max(took, time.perf_counter() - t)
        except Exception as e:
            got, took = {"error": repr(e)}, time.perf_counter() - t
        times.append(took)
        bad = {k: (got.get(k), v) for k, v in want.items() if not same(k, got.get(k, ""), v)}
        # Blank is safe because the app then asks. A wrong value would have to be caught in the preview.
        wrong = {k: gw for k, gw in bad.items() if k == "intent" or (k != "items" and gw[0]) or
                 (k == "items" and any(i.get(f) and (plain(i[f]) != plain(w[f]) if f == "name" else gst.unit(i[f]) != gst.unit(w[f]) if f == "unit" else i[f] != w[f]) for i, w in zip(gw[0] or [], gw[1]) for f in ("name", "qty", "price", "unit") if f in w))}
        rows.append((msg, bad, wrong))
    right = sum(not b and m not in asked for m, b, _ in rows)
    risky = [r for r in rows if r[2]]
    for msg, bad, wrong in rows:
        if not bad and msg in asked:
            print("ASKED " + msg)
        if bad:
            print(("WRONG " if wrong else "BLANK ") + msg)
            for k, (g, w) in bad.items():
                print(f"       {k}: got {g!r}, wanted {w!r}")
    with open(saved, "w", encoding="utf-8") as f:
        json.dump(replies, f, ensure_ascii=False, indent=0)
    times.sort()
    print(f"\nFully right at once: {right}/{len(rows)}. App asks for something first: {len(rows) - right - len(risky)}. Wrong value to catch in the preview: {len(risky)}.")
    print(f"Asked what kind of entry it is: {len(asked)}.")
    if not replay:
        print(f"Seconds per reply: middle {times[len(times) // 2]:.1f}, slowest {times[-1]:.1f}")


if __name__ == "__main__":
    main()
