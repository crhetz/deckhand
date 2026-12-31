"""ship / push / preflight / sync / upload, end to end against a local "GitHub" (a bare git
repo) and the fake Fleet. fleetctl is a stand-in (fakefleetctl.py), so no download happens.
Prompts run under a pseudo-terminal (POSIX only; Windows CI runs the non-interactive parts).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from fakefleet import FakeFleet

ROOT = Path(__file__).resolve().parent.parent
POSIX = sys.platform != "win32"
GITENV = {"GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "Test",
          "GIT_COMMITTER_EMAIL": "t@example.com"}
WORKFLOW = """name: x
on: [push]
jobs:
  gitops:
    runs-on: ubuntu-latest
    steps:
      - uses: ./.github/gitops
        env:
          FLEET_URL: x
          FLEET_API_TOKEN: x
          FLEET_SECRET_X: x
"""


def git(cwd, *a, check=True):
    return subprocess.run(["git", *a], cwd=str(cwd), capture_output=True, text=True, check=check,
                          env=dict(os.environ, **GITENV)).stdout


class GitopsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="deckhand-gitops-"))
        self.home = self.tmp / "home"
        self.root = self.home / "deckhand"
        origin = self.tmp / "origin.git"
        seed = self.tmp / "seed"
        seed.mkdir(parents=True)
        (seed / "default.yml").write_text("labels:\n  - path: ./labels/a.yml\n")
        (seed / "labels").mkdir()
        (seed / "labels" / "a.yml").write_text("- name: test-devices\n  description: test\n")
        (seed / "fleets").mkdir()
        (seed / "fleets" / "pilot.yml").write_text("name: Pilot\n")
        (seed / ".github" / "workflows").mkdir(parents=True)
        (seed / ".github" / "workflows" / "workflow.yml").write_text(WORKFLOW)
        (seed / "platforms").mkdir()
        (seed / "platforms" / "old.ps1").write_text("Write-Output old\n")
        git(seed, "init", "-q", "-b", "main")
        git(seed, "add", ".")
        git(seed, "commit", "-qm", "init")
        git(self.tmp, "clone", "-q", "--bare", str(seed), str(origin))
        self.root.mkdir(parents=True)
        self.repo = self.root / "gitops"
        git(self.tmp, "clone", "-q", str(origin), str(self.repo))
        git(self.repo, "config", "user.name", "Test")
        git(self.repo, "config", "user.email", "t@example.com")
        self.origin = origin
        # fleetctl stand-in for Fleet 4.96.0: records its arguments, fails if FAIL_DRYRUN is set
        tools = self.root / "tools"
        # (the "fleetctl" setting points at it: a .cmd on Windows, a shell script elsewhere)
        tools.mkdir(parents=True)
        stand_in = Path(__file__).resolve().parent / "fakefleetctl.py"
        if POSIX:
            self.fleetctl = tools / "fleetctl"
            self.fleetctl.write_text('#!/bin/sh\nexec "%s" "%s" "$@"\n' % (sys.executable, stand_in))
            self.fleetctl.chmod(0o755)
        else:
            self.fleetctl = tools / "fleetctl.cmd"
            self.fleetctl.write_text('@"%s" "%s" %%*\n@exit /b %%ERRORLEVEL%%\n' % (sys.executable, stand_in))
        self.fake = FakeFleet({("GET", "/api/v1/fleet/version"): (200, {"version": "4.96.0"}),
                               ("GET", "/api/v1/fleet/fleets?per_page=500"): (200, {"teams": [{"id": 3, "name": "Pilot"}]})})
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        # deckhand opens links with `open -a <browser>` on macOS: a stand-in records them instead,
        # so a test run never opens real browser tabs (the ship tests open the PR link).
        self.opened = self.tmp / "opened.txt"
        if POSIX:
            for name in ("open", "xdg-open"):
                stub = self.bin / name
                stub.write_text("#!/bin/sh\nprintf '%%s\\n' \"$*\" >> '%s'\nexit 0\n" % self.opened)
                stub.chmod(0o755)

    def tearDown(self):
        self.fake.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def stage(self, name, manifest, files):
        d = self.root / name
        (d / "files").mkdir(parents=True)
        (d / "ship.json").write_text(json.dumps(manifest))
        for rel, text in files.items():
            p = d / "files" / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
        return d

    def run_cli(self, args, answer=None, extra=None):
        env = {"PATH": str(self.bin) + os.pathsep + os.environ["PATH"], "HOME": str(self.home), "LANG": "C.UTF-8",
               "DECKHAND_FLEET_URL": self.fake.url, "FLEET_API_TOKEN": "tok", "NO_COLOR": "1", "DECKHAND_NO_SPINNER": "1",
               "DECKHAND_CONFIG": str(self.tmp / "none.json"), "DECKHAND_ROOT": str(self.root), "TERM": "xterm",
               "PYTHONPATH": str(ROOT / "src"), "PYTHONIOENCODING": "utf-8", "USER": "t",
               "DECKHAND_FLEETCTL": str(self.fleetctl), **GITENV}
        if not POSIX:  # Python and git need these on Windows; the home folder is the test's
            env.update({k: os.environ[k] for k in ("SYSTEMROOT", "COMSPEC", "PATHEXT", "TEMP", "TMP") if k in os.environ})
            env.update({"USERPROFILE": str(self.home), "APPDATA": str(self.home / "AppData" / "Roaming"),
                        "LOCALAPPDATA": str(self.home / "AppData" / "Local")})
        env.update(extra or {})
        cmd = [sys.executable, "-m", "deckhand", *args]
        if answer is None:
            p = subprocess.run(cmd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
                               timeout=120, stdin=subprocess.DEVNULL)
            return p.returncode, p.stdout + p.stderr
        from ptyhelper import run_pty
        out, err, rc = run_pty(cmd, env, answer, str(self.tmp))
        return rc, out + err

    def remote_branches(self):
        return [b.strip() for b in git(self.origin, "branch", "--format=%(refname:short)").split()]

    # ------------------------------------------------------------------ ship
    @unittest.skipUnless(POSIX, "needs a pty")
    def test_ship_pick_and_push(self):
        self.stage("staging-teams-1.2.0", {"title": "Add Teams 1.2", "body": "Pilot only.", "delete": ["platforms/old.ps1"]},
                   {"platforms/windows/new.ps1": "Write-Output new\n"})
        rc, out = self.run_cli(["ship"], answer="1|y")
        self.assertEqual(rc, 0, out)
        self.assertIn("Ready to ship", out)
        self.assertIn("Add Teams 1.2", out)
        branches = [b for b in self.remote_branches() if b.startswith("deckhand/add-teams-1-2-")]
        self.assertEqual(len(branches), 1, out)
        tree = git(self.origin, "ls-tree", "-r", "--name-only", branches[0])
        self.assertIn("platforms/windows/new.ps1", tree)
        self.assertNotIn("platforms/old.ps1", tree)
        self.assertEqual(git(self.origin, "log", "-1", "--format=%s", branches[0]).strip(), "Add Teams 1.2")
        self.assertEqual(git(self.repo, "rev-parse", "--abbrev-ref", "HEAD").strip(), "main")
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")
        self.assertIn("fleetctl dry-run PASSED", out)
        self.assertIn("--dry-run", (self.home / "fleetctl.log").read_text())
        self.assertNotIn("main", [b for b in self.remote_branches() if b != "main" and b == "main"])
        self.assertEqual(git(self.origin, "rev-list", "--count", "main").strip(), "1", "main on origin must not move")
        self.assertTrue((self.root / "staging-teams-1.2.0" / ".deckhand-shipped.json").is_file())
        rc, out2 = self.run_cli(["ship", "--list"])
        self.assertNotIn("staging-teams-1.2.0", out2, "a pushed folder is not offered again")
        logs = list((self.root / "logs").glob("ship-*.log"))
        self.assertTrue(logs and "Pre-flight summary" in logs[0].read_text())
        self.assertNotIn("tok", logs[0].read_text().replace("Token:", ""))

    @unittest.skipUnless(POSIX, "needs a pty")
    def test_ship_by_name_say_no(self):
        self.stage("staging-thing", {"title": "Thing"}, {"platforms/t.ps1": "x\n"})
        rc, out = self.run_cli(["ship", "thing"], answer="n")
        self.assertEqual(rc, 0, out)
        self.assertIn("Nothing was committed or pushed", out)
        self.assertEqual(self.remote_branches(), ["main"])
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")
        self.assertIn("not pushed", git(self.repo, "stash", "list"))

    @unittest.skipUnless(POSIX, "needs a pty")
    def test_preflight_failure_leaves_clean_clone(self):
        self.stage("staging-bad", {"title": "Bad"}, {"labels/b.yml": "- name: [unclosed\n"})
        rc, out = self.run_cli(["ship", "bad"], answer="y")
        self.assertEqual(rc, 1, out)
        self.assertIn("YAML does not parse", out)
        self.assertIn("Fix the staging folder", out)
        self.assertEqual(self.remote_branches(), ["main"])
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")
        self.assertIn("failed pre-flight", git(self.repo, "stash", "list"))

    def test_dryrun_failure_stops(self):
        self.stage("staging-x", {"title": "X"}, {"platforms/x.ps1": "x\n"})
        rc, out = self.run_cli(["ship", "staging-x"], extra={"FAIL_DRYRUN": "1"})
        self.assertEqual(rc, 1, out)
        self.assertIn("dry-run error: bad thing", out)
        self.assertEqual(self.remote_branches(), ["main"])

    @unittest.skipUnless(POSIX, "needs a pty")
    def test_upstream_download_error_say_yes_ships(self):
        self.stage("staging-x", {"title": "X"}, {"platforms/x.ps1": "x\n"})
        rc, out = self.run_cli(["ship", "staging-x"], answer="y|y", extra={"FAIL_DOWNLOAD": "EOF"})
        self.assertEqual(rc, 0, out)
        self.assertIn("Upstream download failed, not your change", out)
        self.assertIn("http://127.0.0.1:9/Tool-1.0-x64.msi", out)
        self.assertIn("still failing", out)
        self.assertIn("was NOT checked here", out)
        self.assertIn("SKIPPED past an upstream download error (Tool)", out)
        self.assertNotIn("Pre-flight FAILED", out)
        self.assertEqual(len([b for b in self.remote_branches() if b != "main"]), 1, out)

    @unittest.skipUnless(POSIX, "needs a pty")
    def test_upstream_download_error_say_no_stops(self):
        self.stage("staging-x", {"title": "X"}, {"platforms/x.ps1": "x\n"})
        rc, out = self.run_cli(["ship", "staging-x"], answer="n", extra={"FAIL_DOWNLOAD": "EOF"})
        self.assertEqual(rc, 1, out)
        self.assertIn("Upstream download failed, not your change", out)
        self.assertIn("Pre-flight FAILED", out)
        self.assertEqual(self.remote_branches(), ["main"])

    def test_upstream_download_error_without_terminal_stops(self):
        self.stage("staging-x", {"title": "X"}, {"platforms/x.ps1": "x\n"})
        rc, out = self.run_cli(["ship", "staging-x"], extra={"FAIL_DOWNLOAD": "EOF"})
        self.assertEqual(rc, 1, out)
        self.assertIn("No terminal to ask on, so this stays FAILED", out)
        self.assertEqual(self.remote_branches(), ["main"])

    def test_upstream_error_on_a_package_the_change_touches_stops(self):
        self.stage("staging-x", {"title": "X"}, {"fleets/tool.yml": "- name: Tool\n"})
        rc, out = self.run_cli(["ship", "staging-x"], extra={"FAIL_DOWNLOAD": "EOF"})
        self.assertEqual(rc, 1, out)
        self.assertIn("This change touches Tool (fleets/tool.yml)", out)
        self.assertNotIn("not your change", out)
        self.assertEqual(self.remote_branches(), ["main"])

    def test_http_404_is_not_treated_as_upstream(self):
        self.stage("staging-x", {"title": "X"}, {"platforms/x.ps1": "x\n"})
        rc, out = self.run_cli(["ship", "staging-x"], extra={"FAIL_DOWNLOAD": "unexpected status code: 404 Not Found"})
        self.assertEqual(rc, 1, out)
        self.assertNotIn("not your change", out)
        self.assertIn("fleetctl dry-run FAILED", out)

    def test_missing_fleetctl_setting_stops(self):
        self.stage("staging-x", {"title": "X"}, {"platforms/x.ps1": "x\n"})
        rc, out = self.run_cli(["ship", "staging-x"], extra={"DECKHAND_FLEETCTL": str(self.tmp / "no-such-fleetctl")})
        self.assertEqual(rc, 1, out)
        self.assertIn("which is not there", out)
        self.assertNotIn("Downloading fleetctl", out)  # never falls back to a download
        self.assertEqual(self.remote_branches(), ["main"])

    @unittest.skipUnless(POSIX, "needs a pty")
    def test_dirty_clone_asks_first(self):
        (self.repo / "stray.txt").write_text("mine\n")
        self.stage("staging-y", {"title": "Y"}, {"platforms/y.ps1": "y\n"})
        rc, out = self.run_cli(["ship", "staging-y"], answer="n")
        self.assertEqual(rc, 1, out)
        self.assertIn("stray.txt", out)
        self.assertTrue((self.repo / "stray.txt").exists())
        self.assertEqual(git(self.repo, "stash", "list"), "")

    def test_no_terminal_never_pushes(self):
        self.stage("staging-z", {"title": "Z"}, {"platforms/z.ps1": "z\n"})
        rc, out = self.run_cli(["ship", "staging-z"])
        self.assertEqual(rc, 1, out)
        self.assertIn("no terminal", out)
        self.assertEqual(self.remote_branches(), ["main"])

    def test_name_in_pr_title_stops_before_anything(self):
        self.stage("staging-n", {"title": "Thing (jd's PC only)", "body": "Faster."}, {"platforms/n.ps1": "n\n"})
        rc, out = self.run_cli(["ship", "staging-n"], extra={"DECKHAND_PRIVATE_NAMES": "jd"})
        self.assertEqual(rc, 1, out)
        self.assertIn("names a person or AI-chat context", out)
        self.assertIn("PR title", out)
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")
        self.assertEqual(self.remote_branches(), ["main"])

    def test_ai_chat_link_in_pr_body_stops(self):
        self.stage("staging-c", {"title": "C", "body": "Audit: https://claude.ai/artifact/abc"}, {"platforms/c.ps1": "c\n"})
        rc, out = self.run_cli(["ship", "staging-c"])
        self.assertEqual(rc, 1, out)
        self.assertIn("AI chat link", out)

    def test_name_in_added_line_without_terminal_stops(self):
        self.stage("staging-l", {"title": "L"}, {"platforms/l.ps1": "# 0.2 (jd, 2026-12-18): faster\nWrite-Output l\n"})
        rc, out = self.run_cli(["ship", "staging-l"], extra={"DECKHAND_PRIVATE_NAMES": "jd"})
        self.assertEqual(rc, 1, out)
        self.assertIn("Reword those lines", out)
        self.assertEqual(self.remote_branches(), ["main"])
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")

    @unittest.skipUnless(POSIX, "needs a pty")
    def test_name_in_added_line_listed_then_no(self):
        self.stage("staging-m", {"title": "M"}, {"platforms/m.ps1": "# 0.2 (jd, 2026-12-18): faster\nWrite-Output m\n"})
        rc, out = self.run_cli(["ship", "staging-m"], answer="n", extra={"DECKHAND_PRIVATE_NAMES": "jd"})
        self.assertEqual(rc, 1, out)
        self.assertIn("platforms/m.ps1:1", out)
        self.assertIn("Ship these lines anyway?", out)
        self.assertEqual(self.remote_branches(), ["main"])
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")
        self.assertIn("text check", git(self.repo, "stash", "list"))

    @unittest.skipUnless(POSIX, "needs a pty")
    def test_name_in_added_line_yes_ships(self):
        self.stage("staging-y", {"title": "Y"}, {"platforms/y.ps1": "# for jd\n"})
        rc, out = self.run_cli(["ship", "staging-y"], answer="y|y", extra={"DECKHAND_PRIVATE_NAMES": "jd"})
        self.assertEqual(rc, 0, out)
        self.assertIn("Shipping with 1 flagged line(s)", out)
        self.assertEqual(len([b for b in self.remote_branches() if b != "main"]), 1, out)

    @unittest.skipUnless(POSIX, "needs a pty")
    def test_clean_change_says_text_check_ok(self):
        self.stage("staging-ok", {"title": "OK"}, {"platforms/ok.ps1": "# neutral\n"})
        rc, out = self.run_cli(["ship", "staging-ok"], answer="y", extra={"DECKHAND_PRIVATE_NAMES": "jd"})
        self.assertEqual(rc, 0, out)
        self.assertIn("Text check: no names", out)

    def test_manifest_cannot_escape_repo(self):
        self.stage("staging-evil", {"title": "Evil", "delete": ["../../outside"]}, {})
        rc, out = self.run_cli(["ship", "evil"])
        self.assertEqual(rc, 1, out)
        self.assertIn("must be relative to the repo", out)
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")

    def test_list_skips_shipped(self):
        self.stage("staging-done", {"title": "Done"}, {"platforms/old.ps1": "Write-Output old\n"})
        self.stage("staging-new", {"title": "New one"}, {"platforms/n.ps1": "n\n"})
        rc, out = self.run_cli(["ship", "--list"], extra={"DECKHAND_FORCE_TABLE": "1"})
        self.assertEqual(rc, 0, out)
        self.assertIn("New one", out)
        self.assertNotIn("staging-done", out)

    # ------------------------------------------------------------------ push / sync
    @unittest.skipUnless(POSIX, "needs a pty")
    def test_push_changes_in_clone(self):
        (self.repo / "platforms" / "hand.ps1").write_text("Write-Output fixed\n")
        rc, out = self.run_cli(["push", "Fix by hand"], answer="y")
        self.assertEqual(rc, 0, out)
        b = [x for x in self.remote_branches() if x.startswith("deckhand/fix-by-hand-")]
        self.assertEqual(len(b), 1, out)

    @unittest.skipUnless(POSIX, "needs a pty and a shell-script gh")
    def test_push_after_closed_pr_makes_new_branch(self):
        git(self.repo, "switch", "-q", "-c", "deckhand/old-work")
        (self.repo / "platforms" / "w.ps1").write_text("Write-Output work\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "old work")
        git(self.repo, "push", "-q", "-u", "origin", "deckhand/old-work")
        (self.repo / "platforms" / "more.ps1").write_text("Write-Output more\n")
        gh = self.bin / "gh"
        gh.write_text('#!/bin/sh\ncase "$1 $2" in "auth status") exit 0;; "pr list") echo CLOSED;; *) exit 1;; esac\n')
        gh.chmod(0o755)
        rc, out = self.run_cli(["push", "Redo"], answer="y")
        self.assertEqual(rc, 0, out)
        self.assertIn("closed without merging", out)
        b = [x for x in self.remote_branches() if x.startswith("deckhand/redo-")]
        self.assertEqual(len(b), 1, out)
        files = git(self.repo, "ls-tree", "-r", "--name-only", "origin/" + b[0])
        self.assertIn("platforms/w.ps1", files)  # the closed PR's work came along
        self.assertIn("platforms/more.ps1", files)

    def patch_text(self):
        return sorted((self.root / "logs").glob("push-*.patch"))[-1].read_text()

    @unittest.skipUnless(POSIX, "needs a pty")
    def test_push_checks_and_shows_commits_made_earlier(self):
        git(self.repo, "switch", "-q", "-c", "deckhand/work")
        (self.repo / "platforms" / "w.ps1").write_text("# asked by jdoe\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "work")
        rc, out = self.run_cli(["push", "Work"], extra={"DECKHAND_PRIVATE_NAMES": "jdoe"})
        self.assertEqual(rc, 1, out)
        self.assertIn("1 added line(s) name a person", out)
        self.assertEqual(self.remote_branches(), ["main"])
        rc, out = self.run_cli(["push", "Work"], answer="y")
        self.assertEqual(rc, 0, out)
        self.assertIn("1 commit(s) already on this branch", out)
        self.assertIn("platforms/w.ps1", out)
        self.assertIn("+# asked by jdoe", self.patch_text())
        # the next push shows only what GitHub does not have yet
        git(self.repo, "switch", "-q", "deckhand/work")
        (self.repo / "platforms" / "more.ps1").write_text("Write-Output more\n")
        rc, out = self.run_cli(["push", "More"], answer="y")
        self.assertEqual(rc, 0, out)
        self.assertIn("more.ps1", self.patch_text())
        self.assertNotIn("w.ps1", self.patch_text())
        self.assertNotIn("already on this branch", out)

    def upstream(self, files):
        """Someone else's commit on GitHub's main that the clone does not have yet."""
        other = self.tmp / "other"
        git(self.tmp, "clone", "-q", str(self.origin), str(other))
        for rel, text in files.items():
            (other / rel).write_text(text)
        git(other, "add", "-A")
        git(other, "commit", "-qm", "upstream")
        git(other, "push", "-q", "origin", "main")

    @unittest.skipUnless(POSIX, "needs a pty")
    def test_push_from_an_old_main_checks_what_it_pushes(self):
        self.upstream({"labels/new.yml": "- name: dup\n", "default.yml": "labels:\n  - path: ./labels/a.yml\n  - path: ./labels/new.yml\n"})
        (self.repo / "labels" / "a.yml").write_text("- name: test-devices\n  description: test\n- name: dup\n")   # fine on the old main only
        (self.repo / "untracked.yml").write_text("a: 1\n")
        rc, out = self.run_cli(["push", "Mine"], answer="y")
        self.assertEqual(rc, 1, out)
        self.assertIn("1 commit(s) behind", out)
        self.assertIn("'dup' is defined twice", out)
        self.assertEqual(self.remote_branches(), ["main"])
        self.assertTrue((self.repo / "untracked.yml").is_file())
        (self.repo / "labels" / "a.yml").write_text("- name: test-devices\n  description: mine\n")
        rc, out = self.run_cli(["push", "Mine"], answer="y")
        self.assertEqual(rc, 0, out)
        self.assertEqual(git(self.repo, "stash", "list"), "")

    @unittest.skipUnless(POSIX, "needs a pty")
    def test_push_from_an_old_main_with_a_conflict_changes_nothing(self):
        self.upstream({"fleets/pilot.yml": "name: Theirs\n"})
        (self.repo / "fleets" / "pilot.yml").write_text("name: Mine\n")
        (self.repo / "new.yml").write_text("a: 1\n")
        before = git(self.repo, "rev-parse", "HEAD"), git(self.repo, "status", "--porcelain")
        rc, out = self.run_cli(["push", "Mine"], answer="y")
        self.assertEqual(rc, 1, out)
        self.assertIn("conflict with the latest main: fleets/pilot.yml", out)
        self.assertEqual((git(self.repo, "rev-parse", "HEAD"), git(self.repo, "status", "--porcelain")), before)
        self.assertEqual((self.repo / "fleets" / "pilot.yml").read_text(), "name: Mine\n")
        self.assertEqual(git(self.repo, "stash", "list"), "")
        self.assertEqual(len(git(self.repo, "worktree", "list").splitlines()), 1)

    def test_push_from_a_main_with_its_own_commits_stops(self):
        (self.repo / "one.yml").write_text("a: 1\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "on main")
        rc, out = self.run_cli(["push", "Mine"])
        self.assertEqual(rc, 1, out)
        self.assertIn("has commits that are not on GitHub", out)
        self.assertIn("git switch -c", out)
        self.assertEqual(self.remote_branches(), ["main"])

    def test_push_nothing(self):
        rc, out = self.run_cli(["push", "Nothing"])
        self.assertEqual(rc, 0, out)
        self.assertIn("Nothing to push", out)

    def test_sync_deletes_merged_branch(self):
        git(self.repo, "branch", "old-merged")
        rc, out = self.run_cli(["sync"])
        self.assertEqual(rc, 0, out)
        self.assertIn("Deleted merged branch old-merged", out)

    # ------------------------------------------------------------------ upload
    def test_upload_already_in_fleet(self):
        f = self.tmp / "App-1.0.msi"
        f.write_bytes(b"msi bytes")
        import hashlib
        sha = hashlib.sha256(b"msi bytes").hexdigest()
        self.fake.routes[("GET", "/api/v1/fleet/software/titles?fleet_id=0&available_for_install=true&per_page=1000&hash_sha256=" + sha)] = (
            200, {"software_titles": [{"id": 9, "name": "App", "hash_sha256": sha, "software_package": {"version": "1.0"}}]})
        rc, out = self.run_cli(["upload", str(f)])
        self.assertEqual(rc, 0, out)
        self.assertIn("Already in Fleet (Unassigned)", out)
        self.assertIn("hash_sha256: " + sha, out)
        self.assertFalse(any(m == "POST" for m, *_ in self.fake.requests))

    @unittest.skipUnless(POSIX, "needs a pty")
    def test_upload_replaces_old_staging_copy_after_yes(self):
        f = self.tmp / "App-2.0.msi"
        f.write_bytes(b"new msi " * 1000)
        import hashlib
        sha = hashlib.sha256(f.read_bytes()).hexdigest()
        q = "/api/v1/fleet/software/titles?fleet_id=%s&available_for_install=true&per_page=1000&hash_sha256=" + sha
        posts = []

        def package(fake):
            posts.append(1)
            if len(posts) == 1:
                return 409, {"message": "Couldn't add. App already has a package or app available for install on the No team."}
            return 200, {"software_package": {"title_id": 10}}

        def unassigned_hash(fake):
            if posts and len(posts) >= 2:
                return 200, {"software_titles": [{"id": 10, "name": "App", "hash_sha256": sha, "software_package": {"version": "2.0"}}]}
            return 200, {"software_titles": []}
        self.fake.routes.update({
            ("GET", q % 0): (unassigned_hash, None),
            ("GET", q % 3): (200, {"software_titles": []}),
            ("POST", "/api/v1/fleet/software/package"): (package, None),
            ("GET", "/api/v1/fleet/software/titles?fleet_id=0&available_for_install=true&per_page=1000"):
                (200, {"software_titles": [{"id": 8, "name": "App"}]}),
            ("GET", "/api/v1/fleet/software/titles/8?fleet_id=0"): (200, {"software_title": {"name": "App", "software_package": {
                "version": "1.0", "install_script": "# Staging copy for the gitops repo (upload script)\nexit 1\n"}}}),
            ("DELETE", "/api/v1/fleet/software/titles/8/available_for_install?fleet_id=0"): (204, {}),
        })
        rc, out = self.run_cli(["upload", str(f)], answer="y")
        self.assertEqual(rc, 0, out)
        self.assertIn("Removed the older staging copy (title 8)", out)
        self.assertIn("hash_sha256: " + sha, out)
        body = [b for m, p, h, b in self.fake.requests if m == "POST"][-1]
        self.assertIn(b"new msi new msi", body)
        self.assertIn(b"exit 1", body)


if __name__ == "__main__":
    unittest.main()
