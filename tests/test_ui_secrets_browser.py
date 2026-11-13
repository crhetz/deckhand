import io
import sys
import unittest
from unittest import mock

from deckhand import browser, secrets, ui


class TTY(io.StringIO):
    def isatty(self):
        return True


class UITests(unittest.TestCase):
    def make(self, stdin_text="", **kw):
        err = io.StringIO()
        u = ui.UI(stdin=TTY(stdin_text), stdout=io.StringIO(), stderr=err, env={}, **kw)
        return u, err

    def test_no_color_when_not_a_terminal(self):
        u, err = self.make()
        u.ok("done")
        self.assertNotIn("\033[", err.getvalue())

    def test_confirm_only_yes(self):
        for answer, want in (("y\n", True), ("YES\n", True), ("\n", False), ("n\n", False), ("yep\n", False)):
            u, _ = self.make(answer)
            self.assertEqual(u.confirm("Go?"), want, answer)

    def test_confirm_refuses_without_terminal(self):
        u = ui.UI(stdin=io.StringIO("y\n"), stdout=io.StringIO(), stderr=io.StringIO(), env={})
        with self.assertRaises(ui.Abort):
            u.confirm("Go?")

    def test_die_exit_codes(self):
        u, err = self.make()
        with self.assertRaises(ui.Abort) as e:
            u.usage_die("Which host?", "deckhand host <name>")
        self.assertEqual(e.exception.code, 2)
        self.assertIn("Which host?", err.getvalue())

    def test_quiet_hides_info_not_errors(self):
        u, err = self.make(quiet=True)
        u.info("hidden")
        u.error("shown")
        self.assertNotIn("hidden", err.getvalue())
        self.assertIn("shown", err.getvalue())

    def test_helpers(self):
        self.assertEqual(ui.duration(65), "1m 05s")
        self.assertEqual(ui.size(2048), "2.0 KB")


class SecretTests(unittest.TestCase):
    def test_env_wins(self):
        self.assertEqual(secrets.load_token({"FLEET_API_TOKEN": "abc"}), ("abc", "FLEET_API_TOKEN"))

    def test_rejects_junk(self):
        with self.assertRaises(secrets.SecretError):
            secrets.save_token("has space")

    @unittest.skipUnless(sys.platform == "darwin", "macOS only")
    def test_mac_write_keeps_token_off_the_command_line(self):
        with mock.patch("subprocess.run") as run:
            run.return_value = mock.Mock(returncode=0, stdout="", stderr="")
            secrets._mac_write("tok123")
            argv = run.call_args[0][0]
            self.assertEqual(argv, ["security", "-i"])
            self.assertIn("tok123", run.call_args[1]["input"])


class BrowserTests(unittest.TestCase):
    def test_missing_browser_is_an_error_not_a_fallback(self):
        with mock.patch.object(browser.sys, "platform", "linux"), mock.patch("shutil.which", return_value=None):
            with self.assertRaisesRegex(browser.BrowserError, "not installed"):
                browser.open_url("https://x", "Microsoft Edge")

    def test_mac_uses_open_dash_a(self):
        calls = []

        def fake_run(cmd, **kw):
            calls.append(cmd)
            return mock.Mock(returncode=0, stdout="", stderr="")
        with mock.patch.object(browser.sys, "platform", "darwin"), mock.patch("subprocess.run", side_effect=fake_run):
            browser.open_url("https://x/hosts/1", "Microsoft Edge")
        self.assertEqual(calls, [["open", "-Ra", "Microsoft Edge"], ["open", "-a", "Microsoft Edge", "https://x/hosts/1"]])


if __name__ == "__main__":
    unittest.main()
