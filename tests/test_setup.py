"""deckhand login: the step-by-step setup, against the fake Fleet with scripted answers."""
import io
import json
import os
import shutil
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from fakefleet import FakeFleet

from deckhand import config, setup, ui
from deckhand.api import Fleet


class TTY(io.StringIO):
    def isatty(self):
        return True


ME = (200, {"user": {"name": "Pat Admin", "global_role": "admin"}})
TEAMS = (200, {"teams": [{"id": 1, "name": "Pilot", "host_count": 3}, {"id": 2, "name": "Main", "host_count": 40}]})


class NormalizeTests(unittest.TestCase):
    def test_adds_https_and_drops_the_page(self):
        self.assertEqual(setup.normalize_url("Fleet.Example.com/dashboard"), "https://fleet.example.com")
        self.assertEqual(setup.normalize_url(" https://fleet.example.com/ "), "https://fleet.example.com")

    def test_refuses_plain_http_and_junk(self):
        for bad in ("http://fleet.example.com", "", "https://"):
            with self.assertRaises(ValueError):
                setup.normalize_url(bad)


class SaveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_merges_and_keeps_other_settings(self):
        p = self.tmp / "config.json"
        p.write_text(json.dumps({"browser": "Firefox"}))
        config.save({"fleet_url": "https://f.example.com"}, p)
        self.assertEqual(json.loads(p.read_text()), {"browser": "Firefox", "fleet_url": "https://f.example.com"})

    @unittest.skipIf(os.name == "nt", "symlinks need admin rights on Windows")
    def test_writes_through_a_symlink(self):
        real = self.tmp / "team" / "config.json"
        real.parent.mkdir()
        real.write_text("{}")
        link = self.tmp / "config.json"
        link.symlink_to(real)
        config.save({"default_fleet": "Pilot"}, link)
        self.assertTrue(link.is_symlink())
        self.assertEqual(json.loads(real.read_text()), {"default_fleet": "Pilot"})

    def test_unknown_key_is_refused(self):
        with self.assertRaises(config.ConfigError):
            config.save({"nope": "x"}, self.tmp / "c.json")


class SetupFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.conf = self.tmp / "config.json"
        self.fake = FakeFleet({("GET", "/api/v1/fleet/version"): (401, {"message": "Authentication required"}),
                               ("GET", "/api/v1/fleet/me"): ME, ("GET", "/api/v1/fleet/fleets?per_page=500"): TEAMS})
        self.saved_tokens = []
        env = {k: v for k, v in os.environ.items() if not k.startswith("DECKHAND_") and k != "FLEET_API_TOKEN"}
        env["DECKHAND_CONFIG"] = str(self.conf)
        self.patches = [mock.patch.dict(os.environ, env, clear=True),
                        mock.patch.object(setup.sys, "platform", "darwin"),
                        mock.patch.object(setup.secrets, "load_token", lambda env=None: (None, None)),
                        mock.patch.object(setup.secrets, "save_token", lambda t: self.saved_tokens.append(t) or "Keychain (test)"),
                        mock.patch.object(setup.browser, "find", lambda name: ["open", "-a", name]),
                        mock.patch.object(setup.shutil, "which", lambda exe: "/usr/bin/" + exe)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.fake.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def go(self, answers, team=None, token="tok-123", token_only=False):
        err = io.StringIO()
        u = ui.UI(stdin=TTY("\n".join(answers) + "\n"), stdout=io.StringIO(), stderr=err, env={})
        u.spin = lambda label, fn, *a, **kw: fn(*a, **kw)
        cfg = config.load(env={}, path=self.conf)
        app = types.SimpleNamespace(ui=u, cfg=cfg, fleet=Fleet(cfg, u))
        ran = []
        s = setup.Setup(app, team, read_secret=lambda prompt: token, run=lambda cmd, **kw: ran.append(cmd) or 0)
        try:
            rc = s.main(token_only=token_only)
        except ui.Abort as e:
            rc = e.code
        return rc, err.getvalue(), ran

    def settings(self):
        return json.loads(self.conf.read_text()) if self.conf.exists() else {}

    def test_url_and_token_then_stop(self):
        host = self.fake.url.replace("http://", "")
        rc, out, _ = self.go(["http://" + host + "/dashboard", "n"])
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.settings(), {"fleet_url": self.fake.url})
        self.assertEqual(self.saved_tokens, ["tok-123"])
        self.assertIn("Signed in to Fleet as Pat Admin (admin)", out)
        self.assertIn("Skipped", out)

    def test_bad_token_saves_nothing(self):
        self.fake.routes[("GET", "/api/v1/fleet/me")] = (401, {"message": "Authentication required"})
        rc, out, _ = self.go([self.fake.url], token="wrong")
        self.assertEqual(rc, 1, out)
        self.assertEqual(self.saved_tokens, [])
        self.assertEqual(self.settings(), {})
        self.assertIn("No token saved", out)

    def test_not_a_fleet_server_asks_first(self):
        self.fake.routes[("GET", "/api/v1/fleet/version")] = (404, "not fleet")
        rc, out, _ = self.go([self.fake.url, "n", self.fake.url, "n", self.fake.url, "n"])
        self.assertEqual(rc, 1, out)
        self.assertIn("not like a Fleet server", out)
        self.assertIn("No Fleet URL saved", out)
        self.assertEqual(self.settings(), {})

    def test_guided_part(self):
        logo = self.tmp / "logo.png"
        logo.write_bytes(b"\x89PNG")
        answers = [self.fake.url, "y",   # url, set up what's missing
                   "2",                   # default fleet: Main
                   "n",                   # no gitops repo
                   "y", str(logo)]        # logo
        rc, out, ran = self.go(answers)
        self.assertEqual(rc, 0, out)
        self.assertIn("Set up default fleet, gitops repo, logo now?", out)  # browser and tools are fine: not asked
        s = self.settings()
        self.assertEqual((s["default_fleet"], s["logo"]), ("Main", str(logo)))
        self.assertNotIn("repo", s)
        self.assertNotIn("browser", s)
        self.assertIn(["gh", "auth", "status"], ran)  # gh is "installed": only its sign-in is checked
        self.assertIn("Setup done", out)

    def test_everything_set_offers_changes(self):
        logo = self.tmp / "logo.png"
        logo.write_bytes(b"\x89PNG")
        (self.tmp / "repo" / ".git").mkdir(parents=True)
        self.conf.write_text(json.dumps({"fleet_url": self.fake.url, "default_fleet": "Main", "logo": str(logo),
                                         "repo": str(self.tmp / "repo")}))
        rc, out, _ = self.go(["", "n"])
        self.assertEqual(rc, 0, out)
        self.assertIn("Change any of these now?", out)
        self.assertIn("Skipped. Run deckhand login again", out)

    def test_missing_tool_is_offered_and_installed_only_after_yes(self):
        with mock.patch.object(setup.shutil, "which", lambda exe: None if exe == "pwsh" else "/usr/bin/" + exe):
            rc, out, ran = self.go([self.fake.url, "y", "", "n", "n", "y"])
        self.assertEqual(rc, 0, out)
        self.assertIn(["brew", "install", "--cask", "powershell"], ran)
        with mock.patch.object(setup.shutil, "which", lambda exe: None if exe == "pwsh" else "/usr/bin/" + exe):
            rc, out, ran = self.go([self.fake.url, "y", "", "n", "n", "n"])
        self.assertNotIn(["brew", "install", "--cask", "powershell"], ran)

    def test_team_file_suggests_and_copies(self):
        team = self.tmp / "team.json"
        team.write_text(json.dumps({"fleet_url": self.fake.url, "default_fleet": "Pilot", "team_name": "Acme",
                                    "team_color": "#009CDE", "branch_prefix": "team/", "check_script": "ci/check.py",
                                    "pr_label": "production", "pr_label_script": "ci/guard.py"}))
        rc, out, _ = self.go(["", "n"], team=team)   # Enter accepts the suggested URL; the team's answers are kept
        self.assertEqual(rc, 0, out)
        s = self.settings()
        self.assertEqual(s["fleet_url"], self.fake.url)
        self.assertEqual(s["default_fleet"], "Pilot")
        self.assertEqual((s["branch_prefix"], s["check_script"]), ("team/", "ci/check.py"))
        self.assertEqual((s["team_name"], s["team_color"]), ("Acme", "#009CDE"))
        self.assertIn("Acme edition loaded", out)
        self.assertIn("Branches start with team/", out)
        self.assertEqual((s["pr_label"], s["pr_label_script"]), ("production", "ci/guard.py"))
        self.assertIn("ship asks before adding the PR label production", out)

    def test_team_file_answers_count_when_the_optional_part_is_skipped(self):
        logo = self.tmp / "logo.png"
        logo.write_bytes(b"\x89PNG")
        team = self.tmp / "team.json"
        team.write_text(json.dumps({"fleet_url": self.fake.url, "default_fleet": "Pilot", "browser": "Firefox",
                                    "logo": "./logo.png", "team_name": "Acme"}))
        self.conf.write_text(json.dumps({"browser": "Safari"}))   # your own choice stays
        rc, out, _ = self.go(["", "n"], team=team)
        self.assertEqual(rc, 0, out)
        s = self.settings()
        self.assertEqual((s["default_fleet"], s["logo"], s["browser"]), ("Pilot", str(logo.resolve()), "Safari"))
        self.assertIn("Skipped. Run deckhand login again", out)

    def test_team_file_support_list_is_next_to_it(self):
        (self.tmp / "support.yml").write_text("title: Acme desk\n")
        team = self.tmp / "team.json"
        team.write_text(json.dumps({"fleet_url": self.fake.url, "team_name": "Acme", "support_file": "./support.yml"}))
        rc, out, _ = self.go(["", "n"], team=team)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.settings()["support_file"], str((self.tmp / "support.yml").resolve()))
        self.assertIn("Support desk list (deckhand serve)", out)

    def test_token_only_needs_a_url(self):
        rc, out, _ = self.go([], token_only=True)
        self.assertEqual(rc, 1, out)
        self.assertIn("No Fleet URL is set yet", out)


if __name__ == "__main__":
    unittest.main()
