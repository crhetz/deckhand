"""Windows-only checks, run by the windows-latest CI job: Credential Manager and Edge."""
import sys
import unittest

from deckhand import browser, secrets


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class WindowsTests(unittest.TestCase):
    def test_credential_manager_round_trip(self):
        old = secrets.SERVICE
        secrets.SERVICE = "deckhand-ci-test-token"
        try:
            where = secrets.save_token("ci-token-123")
            self.assertIn("Credential Manager", where)
            self.assertEqual(secrets.load_token(env={}), ("ci-token-123", secrets.store_name()))
        finally:
            secrets.SERVICE = old

    def test_edge_is_found(self):
        cmd = browser.find("Microsoft Edge")
        self.assertTrue(cmd[0].lower().endswith("msedge.exe"), cmd)

    def test_missing_browser_is_an_error(self):
        with self.assertRaises(browser.BrowserError):
            browser.find("No Such Browser 123")


if __name__ == "__main__":
    unittest.main()
