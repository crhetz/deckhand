"""The classic page in a real browser: headless Edge through Playwright (deskbrowser.py). Skipped without it."""
import unittest

import deskbrowser as db
from deckhand import desklook


class ClassicDesk(db.DeskPage):
    look = desklook.CLASSIC

    def test_ticket_and_recents(self):
        self.pg.keyboard.type("jdoe")
        self.pg.wait_for_timeout(600)
        self.key("Enter")
        self.until(lambda: "VPN tunnel is down" in self.text("#app"))
        self.assertIsNone(self.pg.evaluate("localStorage.getItem('dk-recent')"))
        self.assertIn("PC-0001", self.pg.evaluate("sessionStorage.getItem('dk-recent')"))


if __name__ == "__main__":
    unittest.main()
