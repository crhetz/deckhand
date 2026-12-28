"""The desk's page in a real browser (Microsoft Edge, headless) against the fake Fleet: the base
for every page's tests. Skipped where Playwright or Edge is not installed; deckhand itself needs neither."""
import time
import unittest

import test_serve as ts

from deckhand import support

try:
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

SUP = ts.SUP.replace("actions:\n", "  - {id: uptime, name: Uptime, icon: clock, builtin: uptime}\nactions:\n", 1).replace(
    "    name: Network\n", "    name: Network\n    aliases: [wifi]\n")
HOST = dict(ts.PC, uptime=20 * 86400 * 10**9, primary_ip="10.0.0.5", end_users=[{"idp_username": "jdoe@example.com", "idp_full_name": "Jane <b>Doe"}])
FIND = ts.H + "?per_page=12&device_mapping=true&populate_end_users=true&query=%s"


@unittest.skipUnless(sync_playwright, "Playwright is not installed")
class DeskPage(unittest.TestCase):
    look = None   # a desklook.Look

    @classmethod
    def setUpClass(cls):
        cls.pw = sync_playwright().start()
        try:
            cls.browser = cls.pw.chromium.launch(channel="msedge", headless=True)
        except PlaywrightError as e:
            cls.pw.stop()
            raise unittest.SkipTest("Edge did not start: %s" % str(e).splitlines()[0]) from e

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()

    def setUp(self):
        self.t = t = ts.ServerTests("test_refetch")
        t.setUp()
        self.addCleanup(t.tearDown)
        t.fake.routes[("GET", ts.H + "/7")] = (200, {"host": HOST})
        for q in ("zzz", "zzz%40example.com"):
            t.fake.routes[("GET", FIND % q)] = (200, {"hosts": []})
        t.desk.sup = support.load(ts.write(t.tmp, SUP))
        t.desk.look = self.look
        self.ctx = self.browser.new_context(viewport={"width": 780, "height": 800}, reduced_motion="reduce")
        self.addCleanup(self.ctx.close)
        self.pg = self.ctx.new_page()
        self.pg.set_default_timeout(5000)
        self.errors = []
        self.pg.on("pageerror", lambda e: self.errors.append(str(e)))
        self.pg.on("console", lambda m: self.errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
        self.pg.goto(t.srv.link())

    def tearDown(self):
        self.assertEqual(self.errors, [])

    def until(self, what, want=True):
        """what(): polled until it gives `want`. The page's policy blocks Playwright's own waiting."""
        for _ in range(60):
            got = what()
            if got == want or (want is True and got):
                return got
            time.sleep(0.05)
        self.fail("still %r, wanted %r" % (got, want))

    def key(self, *keys):
        for k in keys:
            self.pg.keyboard.press(k)

    def text(self, sel):
        return self.pg.locator(sel).inner_text()
