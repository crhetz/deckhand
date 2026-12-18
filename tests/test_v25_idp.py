"""deckhand 2.5.0: the hosts list asks Fleet for each host's IdP user (populate_end_users) and shows
the IdP user first, then an IdP-sourced device mapping, then any other mapped email."""
import unittest

import test_commands as tc
from test_commands import PC

from deckhand import endpoints as E
from deckhand import render

CHROME = {"email": "home@example.org", "source": "google_chrome_profiles"}
IDP_MAP = {"email": "jdoe@example.com", "source": "mdm_idp_accounts"}
END_USER = {"idp_username": "jane.doe@example.com", "idp_full_name": "Jane Doe"}


class UserOfTests(unittest.TestCase):
    def test_end_user_wins(self):
        self.assertEqual(render.user_of(dict(PC, end_users=[END_USER], device_mapping=[CHROME, IDP_MAP])), "jane.doe@example.com")

    def test_idp_mapping_beats_chrome_profile(self):
        self.assertEqual(render.user_of(dict(PC, device_mapping=[CHROME, IDP_MAP])), "jdoe@example.com")

    def test_other_email_when_no_idp(self):
        self.assertEqual(render.user_of(dict(PC, device_mapping=[CHROME])), "home@example.org")

    def test_nothing_mapped(self):
        self.assertEqual(render.user_of(dict(PC, device_mapping=None)), "")
        self.assertEqual(render.full_name_of(PC), "")

    def test_full_name(self):
        self.assertEqual(render.full_name_of(dict(PC, end_users=[{"idp_username": "x"}, END_USER])), "Jane Doe")


class HostsCommandTests(unittest.TestCase):
    setUp, tearDown, deckhand = tc.CommandTests.setUp, tc.CommandTests.tearDown, tc.CommandTests.deckhand

    def test_path_asks_for_end_users(self):
        self.assertIn("&populate_end_users=true", E.hosts(50, end_users=True))
        self.assertIn("populate_end_users", E.hosts(50))   # every host list asks for it now (2.5.1)
        self.assertNotIn("populate_end_users", E.hosts(50, end_users=False))

    def test_hosts_list_and_csv_show_idp_user_and_name(self):
        pc = dict(PC, end_users=[END_USER], device_mapping=[CHROME])
        self.fake.routes[("GET", E.hosts("50", order_key="display_name", extra=[], end_users=True))] = (200, {"hosts": [pc]})
        rc, out, err = self.deckhand("hosts")
        self.assertEqual(rc, 0, err)
        self.assertIn("jane.doe@example.com", out)
        self.assertNotIn("home@example.org", out)
        rc, out, err = self.deckhand("hosts", "--csv")
        self.assertEqual(rc, 0, err)
        self.assertIn("Full name", out.splitlines()[0])
        self.assertIn("Jane Doe", out)


if __name__ == "__main__":
    unittest.main()
