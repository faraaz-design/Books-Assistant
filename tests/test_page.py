"""The page in a real browser. Needs Node.js with Playwright, which only a developer has, and is skipped without them."""
import subprocess
import unittest

import test_app  # not its classes by name, or their tests would run twice
from test_books import ROOT


def ready():
    try:
        return subprocess.run(["node", "-e", "require('playwright')"], capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


@unittest.skipUnless(ready(), "Playwright is not installed")
class Page(unittest.TestCase):
    maxDiff = None

    def test_page(self):
        s = test_app.Server()
        s.setUp()
        self.addCleanup(s.tearDown)

        def confirm(card):
            s.api("confirm", {"draft": card["draft"], "hash": card["preview"]["hash"]})
        confirm(s.api("opening", {"date": s.api("state")["fy_start"], "rows": {"items": [{"name": "Almonds", "qty": "20", "unit": "kg", "cost": "500", "hsn": "0802", "rate": "5"}]}})["card"])
        sale = s.sale("Test Kirana", s.api("state")["today"], "4")
        confirm(s.api("reverse", {"voucher": sale["id"], "reason": "made-up return"})["card"])
        r = subprocess.run(["node", "tests/page_check.js", str(s.port), str(sale["id"])], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=180)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, ""), r.stderr[-600:])
