"""deckhand 2.5.1: every screen with host data shows the same user (render.user_of: IdP user first),
including the card before run, install and cancel."""
import unittest

import test_commands as tc
from test_commands import PC

from deckhand import dex, support
from deckhand import endpoints as E
from deckhand.commands import questions

CHROME = {"email": "home@example.org", "source": "google_chrome_profiles"}
END_USER = {"idp_username": "jane.doe@example.com", "idp_full_name": "Jane Doe"}
H = dict(PC, end_users=[END_USER], device_mapping=[CHROME])


class OneUserRuleTests(unittest.TestCase):
    def test_every_copy_uses_the_idp_user(self):
        self.assertEqual(dex.user_of(H), "jane.doe")
        self.assertEqual(questions._user(H), "jane.doe@example.com")
        self.assertEqual(support._user(H, [CHROME]), "jane.doe@example.com")
        self.assertEqual(questions._user(dict(PC, device_mapping=[])), "-")

    def test_host_search_asks_for_users(self):
        self.assertIn("populate_end_users=true", E.host_search("pc"))
        self.assertIn("device_mapping=true", E.host_search("pc"))


class CardShowsUser(unittest.TestCase):
    setUp, tearDown, deckhand = tc.CommandTests.setUp, tc.CommandTests.tearDown, tc.CommandTests.deckhand
    diags = tc.CommandTests.diags

    def test_run_card_shows_idp_user(self):
        self.fake.routes[tc.ident(PC)] = (200, {"host": H})
        self.diags()
        rc, _, err = self.deckhand("run", "PC-0001", "disk", answers=["n"])
        self.assertIn("jane.doe@example.com", err)
        self.assertNotIn("home@example.org", err)


if __name__ == "__main__":
    unittest.main()
