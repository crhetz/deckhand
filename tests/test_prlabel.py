"""The PR label a repo asks for on some changes: ship and push run the repo's own script, ask, and add it.
Same local "GitHub" and fake Fleet as test_gitops; gh is a stand-in that writes down its arguments."""
from __future__ import annotations

import unittest

import test_gitops
from test_gitops import POSIX, git

# The shape of a real guard: production/ needs the label, broken.yml makes the script fail for another reason.
GUARD = """import os, subprocess, sys
base = sys.argv[sys.argv.index("--base") + 1]
files = subprocess.run(["git", "diff", "--name-only", base + "...HEAD"], capture_output=True, text=True, check=True).stdout.split()
if os.environ.get("PR_NUMBER"):
    sys.exit("must not see a PR number")
if "broken.yml" in files:
    print("ERROR: broken.yml does not parse")
    print("RESULT: guard FAILED: a file could not be read")
    sys.exit(1)
hits = [f for f in files if f.startswith("production/")]
for f in hits:
    print("ERROR: %s is a production file" % f)
print("RESULT: guard FAILED: %d file(s) changed without the release-ok label" % len(hits) if hits else "RESULT: guard OK")
sys.exit(1 if hits else 0)
"""
GH = """#!/bin/sh
printf '%%s\\n' "$*" >> '%s'
case "$1 $2" in
  "auth status") exit 0;;
  "pr list") case "$*" in *number,url,labels*) printf '%%s' '%s';; esac; exit 0;;
  "pr create") %s;;
  "api --method") %s;;
esac
exit 1
"""
URL = "https://github.com/acme/gitops/pull/7"
QUESTION = "Add the release-ok label to the PR?"


@unittest.skipUnless(POSIX, "needs a pty and a shell-script gh")
class PrLabelTests(unittest.TestCase):
    tearDown, stage = test_gitops.GitopsTests.tearDown, test_gitops.GitopsTests.stage
    remote_branches = test_gitops.GitopsTests.remote_branches

    def setUp(self):
        test_gitops.GitopsTests.setUp(self)
        (self.repo / "ci").mkdir()
        (self.repo / "ci" / "guard.py").write_text(GUARD)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "guard")
        git(self.repo, "push", "-q", "origin", "main")
        self.calls = self.tmp / "gh.txt"

    def gh(self, open_prs="[]", create="echo %s; exit 0" % URL, api="exit 0"):
        f = self.bin / "gh"
        f.write_text(GH % (self.calls, open_prs, create, api))
        f.chmod(0o755)

    def run_cli(self, args, answer=None, **extra):
        env = {"DECKHAND_PR_LABEL": "release-ok", "DECKHAND_PR_LABEL_SCRIPT": "ci/guard.py", "PR_NUMBER": "99", **extra}
        return test_gitops.GitopsTests.run_cli(self, args, answer, env)

    def gh_calls(self):
        return self.calls.read_text() if self.calls.exists() else ""

    def labelled(self):
        return "repos/?/issues/7/labels -f labels[]=release-ok" in self.gh_calls()

    def clean(self):
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")
        self.assertEqual(len(git(self.repo, "worktree", "list").splitlines()), 1)

    def test_yes_adds_the_label(self):
        self.gh()
        self.stage("staging-x-1", {"title": "Prod change"}, {"production/a.yml": "a: 1\n"})
        rc, out = self.run_cli(["ship", "staging-x-1"], answer="y|y")
        self.assertEqual(rc, 0, out)
        self.assertIn("production/a.yml is a production file", out)
        self.assertIn(QUESTION, out)
        self.assertIn("Label release-ok added", out)
        self.assertTrue(self.labelled(), self.gh_calls())
        self.clean()

    def test_enter_opens_the_pr_without_it(self):
        self.gh()
        self.stage("staging-x-1", {"title": "Prod change"}, {"production/a.yml": "a: 1\n"})
        rc, out = self.run_cli(["ship", "staging-x-1"], answer="|y")
        self.assertEqual(rc, 0, out)
        self.assertIn("fails until someone adds release-ok", out)
        self.assertIn("pr create", self.gh_calls())
        self.assertFalse(self.labelled(), self.gh_calls())

    def test_label_yes_then_no_pushes_nothing(self):
        self.gh()
        self.stage("staging-x-1", {"title": "Prod change"}, {"production/a.yml": "a: 1\n"})
        rc, out = self.run_cli(["ship", "staging-x-1"], answer="y|n")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.remote_branches(), ["main"])
        self.assertFalse(self.labelled())
        self.clean()

    def test_not_needed_is_not_asked(self):
        self.gh()
        self.stage("staging-x-1", {"title": "Pilot change"}, {"pilot/a.yml": "a: 1\n"})
        rc, out = self.run_cli(["ship", "staging-x-1"], answer="y")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("release-ok", out)
        self.assertFalse(self.labelled())

    def test_without_the_setting_nothing_changes(self):
        self.gh()
        self.stage("staging-x-1", {"title": "Prod change"}, {"production/a.yml": "a: 1\n"})
        rc, out = self.run_cli(["ship", "staging-x-1"], answer="y", DECKHAND_PR_LABEL="", DECKHAND_PR_LABEL_SCRIPT="")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("release-ok", out)

    def test_script_that_cannot_tell_stops(self):
        self.gh()
        self.stage("staging-x-1", {"title": "Broken"}, {"broken.yml": "a: 1\n", "production/a.yml": "a: 1\n"})
        rc, out = self.run_cli(["ship", "staging-x-1"], answer="y|y")
        self.assertNotEqual(rc, 0, out)
        self.assertIn("could not tell if this PR needs the release-ok label", out)
        self.assertIn("broken.yml does not parse", out)
        self.assertEqual(self.remote_branches(), ["main"])
        self.clean()

    def test_missing_script_stops(self):
        self.gh()
        self.stage("staging-x-1", {"title": "Prod change"}, {"production/a.yml": "a: 1\n"})
        rc, out = self.run_cli(["ship", "staging-x-1"], answer="y|y", DECKHAND_PR_LABEL_SCRIPT="ci/gone.py")
        self.assertNotEqual(rc, 0, out)
        self.assertIn("ci/gone.py is not in the repo", out)
        self.assertEqual(self.remote_branches(), ["main"])
        self.clean()

    def test_one_setting_without_the_other_stops_first(self):
        (self.repo / "x.yml").write_text("a: 1\n")
        rc, out = self.run_cli(["push", "X"], answer="y", DECKHAND_PR_LABEL_SCRIPT="")
        self.assertNotEqual(rc, 0, out)
        self.assertIn("pr_label is set but pr_label_script is not", out)

    def test_failed_label_is_an_error_with_the_link(self):
        self.gh(api="echo 'HTTP 403: Forbidden' >&2; exit 1")
        self.stage("staging-x-1", {"title": "Prod change"}, {"production/a.yml": "a: 1\n"})
        rc, out = self.run_cli(["ship", "staging-x-1"], answer="y|y")
        self.assertIn("label was NOT added (HTTP 403: Forbidden)", out)
        self.assertIn("under Labels: " + URL, out)
        self.assertNotIn("Label release-ok added", out)
        self.assertEqual(rc, 1, "the PR is there without its label: not a success")
        self.assertIn("still without its release-ok label", out)
        self.clean()

    def guard(self, text):
        (self.repo / "ci" / "guard.py").write_text(text)
        git(self.repo, "commit", "-qam", "guard")
        git(self.repo, "push", "-q", "origin", "main")
        self.stage("staging-x-1", {"title": "T"}, {"a.yml": "a: 1\n"})

    def test_part_of_another_word_is_not_the_label(self):
        self.gh()
        self.guard("print('RESULT: the pre-release-ok list is missing'); raise SystemExit(2)\n")
        rc, out = self.run_cli(["ship", "staging-x-1"], answer="y|y")
        self.assertEqual(rc, 1, out)
        self.assertIn("could not tell", out)
        self.assertNotIn(QUESTION, out)
        self.clean()

    def test_script_does_not_hear_that_the_label_is_there(self):
        self.gh()
        self.guard("import os\nif os.environ.get('RELEASE_OK_LABEL'): raise SystemExit(0)\nprint('RESULT: needs release-ok'); raise SystemExit(1)\n")
        rc, out = self.run_cli(["ship", "staging-x-1"], answer="y|y", RELEASE_OK_LABEL="true")
        self.assertEqual(rc, 0, out)
        self.assertIn(QUESTION, out)

    def test_script_that_hangs_stops(self):
        from types import SimpleNamespace as NS
        from unittest import mock

        from deckhand.gitops import prlabel
        from deckhand.gitops.gitio import Git
        self.guard("import time; time.sleep(30)\n")
        app = NS(cfg=NS(pr_label="release-ok", pr_label_script="ci/guard.py"))
        with mock.patch.object(prlabel, "TIMEOUT", 1), self.assertRaisesRegex(prlabel.LabelError, "did not finish in 1 seconds"):
            prlabel.reasons(app, Git(self.repo, mock.Mock()), "main")
        self.assertEqual(len(git(self.repo, "worktree", "list").splitlines()), 1)

    def test_browser_page_has_the_label_filled_in(self):
        self.gh(create="echo 'blocked' >&2; exit 1")
        self.stage("staging-x-1", {"title": "Prod change"}, {"production/a.yml": "a: 1\n"})
        rc, out = self.run_cli(["ship", "staging-x-1"], answer="y|y")
        self.assertEqual(rc, 0, out)
        # opened in the browser, or printed when that browser is not on this computer
        self.assertIn("&labels=release-ok", out + (self.opened.read_text() if self.opened.exists() else ""))
        self.assertIn("Check it is there", out)

    def on_open_pr(self, labels, answer):
        self.gh('[{"number":7,"url":"%s","labels":[%s]}]' % (URL, labels))
        git(self.repo, "switch", "-q", "-c", "deckhand/work")
        (self.repo / "one.yml").write_text("a: 1\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "one")
        git(self.repo, "push", "-q", "-u", "origin", "deckhand/work")
        (self.repo / "production").mkdir()
        (self.repo / "production" / "a.yml").write_text("a: 1\n")
        rc, out = self.run_cli(["push", "More"], answer=answer)
        self.assertEqual(rc, 0, out)
        self.assertIn("PR #7 is already open", out)
        self.assertNotIn("pr create", self.gh_calls())
        return out

    def test_open_pr_gets_the_label(self):
        self.assertIn(QUESTION, self.on_open_pr("", "y|y"))
        self.assertTrue(self.labelled(), self.gh_calls())

    def test_open_pr_that_has_the_label_is_not_asked(self):
        out = self.on_open_pr('{"name":"release-ok"}', "y")
        self.assertIn("already on the PR", out)
        self.assertNotIn(QUESTION, out)
