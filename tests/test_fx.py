"""deckhand fx (fleetctl with deckhand's login) and the short-lived fleetctl token file it shares
with preflight. fleetctl is a stand-in (fakefleetctl_fx.py); Fleet is the fake Fleet."""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from fakefleet import FakeFleet

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from deckhand.api import FleetError  # noqa: E402
from deckhand.commands.fx import classify  # noqa: E402
from deckhand.gitops import ctlconfig  # noqa: E402

POSIX = sys.platform != "win32"


class ClassifyTests(unittest.TestCase):
    def test_kinds(self):
        cases = {
            (): "help", ("--help",): "help", ("help",): "help",
            ("get", "hosts"): "read", ("get", "hosts", "--json"): "read", ("query", "--hosts", "A", "--query", "select 1"): "read",
            ("debug", "connection"): "read", ("debug", "errors", "--flush"): "change",
            ("gitops", "-f", "default.yml"): "dry-run-only", ("gitops", "-f", "default.yml", "--dry-run"): "read",
            ("apply", "-f", "x.yml"): "dry-run-only", ("apply", "-f", "x.yml", "--dry-run=true"): "read",
            ("gitops", "-f", "d.yml", "--dry-run=false"): "dry-run-only",
            ("login",): "refused:login", ("logout",): "refused:logout", ("config", "get", "--token"): "refused:config",
            ("setup",): "refused:setup", ("preview",): "refused:preview",
            ("get", "hosts", "--config", "/x"): "refused:flag", ("get", "hosts", "--context=prod"): "refused:flag",
            ("mdm", "wipe", "--host", "A"): "cant-undo", ("mdm", "lock", "--host", "A"): "cant-undo",
            ("user", "delete", "--email", "a@b"): "cant-undo", ("hosts", "transfer", "--fleet", "X", "--hosts", "A"): "cant-undo",
            ("run-script", "--host", "A", "--script-path", "x.ps1"): "change", ("api", "/api/v1/fleet/me"): "change",
            ("mdm", "wipe", "--help"): "read",
        }
        for args, want in cases.items():
            self.assertEqual(classify(list(args)), want, args)


class TokenConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="deckhand-fx-"))
        self.cfg = SimpleNamespace(cache_dir=str(self.tmp / "cache"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_file_lives_only_inside_block(self):
        os.environ["FLEET_API_TOKEN"] = "x"
        try:
            with ctlconfig.token_config(self.cfg, "https://fleet.example.com", "tok123") as env:
                conf = Path(env["CONFIG"])
                self.assertTrue(conf.is_file())
                self.assertEqual(env["CONTEXT"], ctlconfig.CONTEXT)
                self.assertNotIn("FLEET_API_TOKEN", env)
                self.assertIn("token: tok123", conf.read_text())
                if POSIX:
                    self.assertEqual(stat.S_IMODE(conf.stat().st_mode), 0o600)
                    self.assertEqual(stat.S_IMODE(conf.parent.stat().st_mode), 0o700)
                    self.assertEqual(stat.S_IMODE(ctlconfig.base_dir(self.cfg).stat().st_mode), 0o700)
        finally:
            del os.environ["FLEET_API_TOKEN"]
        self.assertFalse(conf.exists())
        self.assertFalse(conf.parent.exists())

    def test_removed_after_error(self):
        with self.assertRaises(RuntimeError):
            with ctlconfig.token_config(self.cfg, "https://f", "tok") as env:
                conf = Path(env["CONFIG"])
                raise RuntimeError("boom")
        self.assertFalse(conf.exists())

    def test_refuses_bad_token_and_url(self):
        for url, tok in (("https://f", ""), ("https://f", "a b"), ("", "tok")):
            with self.assertRaises(FleetError):
                with ctlconfig.token_config(self.cfg, url, tok):
                    pass

    def test_sweep_removes_dead_runs_only(self):
        base = ctlconfig.base_dir(self.cfg)
        base.mkdir(parents=True, mode=0o700)
        dead = base / "run-dead"
        dead.mkdir()
        (dead / "pid").write_text("999999999")
        (dead / "config").write_text("token: old\n")
        live = base / "run-live"
        live.mkdir()
        (live / "pid").write_text(str(os.getpid()))
        self.assertEqual(ctlconfig.leftovers(self.cfg), 1)
        self.assertEqual(ctlconfig.sweep(self.cfg), 1)
        self.assertFalse(dead.exists())
        self.assertTrue(live.exists())

    @unittest.skipUnless(POSIX, "POSIX modes")
    def test_loose_folder_is_tightened(self):
        base = ctlconfig.base_dir(self.cfg)
        base.mkdir(parents=True)
        os.chmod(base, 0o755)
        with ctlconfig.token_config(self.cfg, "https://f", "tok"):
            pass
        self.assertEqual(stat.S_IMODE(base.stat().st_mode), 0o700)

    @unittest.skipUnless(POSIX, "symlinks")
    def test_symlinked_folder_refused(self):
        real = self.tmp / "elsewhere"
        real.mkdir()
        (self.tmp / "cache").mkdir()
        os.symlink(real, ctlconfig.base_dir(self.cfg))
        with self.assertRaises(FleetError):
            with ctlconfig.token_config(self.cfg, "https://f", "tok"):
                pass
        self.assertEqual(list(real.iterdir()), [])


class FxCliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="deckhand-fxcli-"))
        self.home = self.tmp / "home"
        self.root = self.home / "deckhand"
        tools = self.root / "tools"
        tools.mkdir(parents=True)
        stand_in = Path(__file__).resolve().parent / "fakefleetctl_fx.py"
        if POSIX:
            self.fleetctl = tools / "fleetctl"
            self.fleetctl.write_text('#!/bin/sh\nexec "%s" "%s" "$@"\n' % (sys.executable, stand_in))
            self.fleetctl.chmod(0o755)
        else:
            self.fleetctl = tools / "fleetctl.cmd"
            self.fleetctl.write_text('@"%s" "%s" %%*\n@exit /b %%ERRORLEVEL%%\n' % (sys.executable, stand_in))
        self.fake = FakeFleet({("GET", "/api/v1/fleet/version"): (200, {"version": "5.0.1"})})

    def tearDown(self):
        self.fake.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_cli(self, args, extra=None):
        env = {"PATH": os.environ["PATH"], "HOME": str(self.home), "LANG": "C.UTF-8",
               "DECKHAND_FLEET_URL": self.fake.url, "FLEET_API_TOKEN": "tok", "NO_COLOR": "1", "DECKHAND_NO_SPINNER": "1",
               "DECKHAND_CONFIG": str(self.tmp / "none.json"), "DECKHAND_ROOT": str(self.root),
               "PYTHONPATH": str(ROOT / "src"), "PYTHONIOENCODING": "utf-8", "USER": "t", "USERNAME": "t",
               "DECKHAND_FLEETCTL": str(self.fleetctl)}
        if not POSIX:
            env.update({k: os.environ[k] for k in ("SYSTEMROOT", "COMSPEC", "PATHEXT", "TEMP", "TMP", "USERNAME", "USERDOMAIN")
                        if k in os.environ})
            env.update({"USERPROFILE": str(self.home), "LOCALAPPDATA": str(self.home / "AppData" / "Local")})
        env.update(extra or {})
        p = subprocess.run([sys.executable, "-m", "deckhand", *args], env=env, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=120, stdin=subprocess.DEVNULL)
        return p.returncode, p.stdout + p.stderr

    def test_read_only_runs_with_private_config(self):
        rc, out = self.run_cli(["fx", "get", "hosts", "--json"])
        self.assertEqual(rc, 0, out)
        self.assertIn("ARGS get hosts --json", out)
        self.assertIn("CONFIG exists", out)
        self.assertIn("HAS_TOKEN yes", out)
        self.assertIn("API_TOKEN_ENV unset", out)
        self.assertIn("CONTEXT deckhand", out)
        if POSIX:
            self.assertIn("MODE 600", out)
            self.assertIn("DIRMODE 700", out)
        used = Path((self.home / "fx-config-path").read_text())
        self.assertFalse(used.exists(), "token file must be gone after fleetctl exits")
        self.assertNotIn(str(used), out, "the token file's path is never printed")

    def test_fleetctl_flags_pass_through_untouched(self):
        rc, out = self.run_cli(["fx", "get", "hosts", "-h", "--debug", "-q"])
        self.assertEqual(rc, 0, out)
        self.assertIn("ARGS get hosts -h --debug -q", out)

    def test_exit_code_passes_through(self):
        rc, out = self.run_cli(["fx", "get", "hosts"], {"FX_EXIT": "3"})
        self.assertEqual(rc, 3, out)

    def test_change_needs_a_terminal_yes(self):
        rc, out = self.run_cli(["fx", "mdm", "wipe", "--host", "PC-1"])
        self.assertNotEqual(rc, 0)
        self.assertIn("can't be undone", out)
        self.assertNotIn("ARGS", out)

    def test_refusals(self):
        for args, word in ((["fx", "logout"], "logout"), (["fx", "config", "get"], "config"),
                           (["fx", "get", "hosts", "--config", "/tmp/x"], "--config"),
                           (["fx", "gitops", "-f", "default.yml"], "--dry-run")):
            rc, out = self.run_cli(args)
            self.assertEqual(rc, 2, out)
            self.assertIn(word, out)
            self.assertNotIn("ARGS", out)

    def test_no_args_shows_help(self):
        rc, out = self.run_cli(["fx"])
        self.assertEqual(rc, 0, out)
        self.assertIn("only read an API token from its config file", out)


if __name__ == "__main__":
    unittest.main()
