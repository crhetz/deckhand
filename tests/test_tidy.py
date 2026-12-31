import contextlib
import io
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from deckhand import tidy


def tree(home):
    """A small deckhand root: a gitops clone with a merged branch, a shipped and a superseded
    staging folder, one in progress, a stray folder, old and new logs."""
    root = Path(home, "deckhand")
    repo = root / "gitops"
    (repo / "platforms").mkdir(parents=True)
    (repo / "platforms" / "a.ps1").write_text("Write-Output a\n")
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
    for a in (["init", "-q", "-b", "main"], ["add", "."], ["commit", "-qm", "init"], ["branch", "old-feature"]):
        subprocess.run(["git", "-C", str(repo), *a], capture_output=True, check=True, env=env)
    shipped = root / "staging-teams-1.1.0"
    shipped.mkdir()
    (shipped / "a.ps1").write_text("Write-Output a\n")
    (shipped / "apply.sh").write_text("echo\n")
    (root / "staging-teams-1.0.0").mkdir()
    (root / "staging-teams-1.0.0" / "b.ps1").write_text("old\n")
    (root / "staging-new-thing").mkdir()
    (root / "staging-new-thing" / "c.ps1").write_text("new\n")
    (root / "random-folder").mkdir()
    logs = root / "logs"
    logs.mkdir()
    old = time.time() - 40 * 86400
    (logs / "run-a.txt").write_text("x")
    os.utime(logs / "run-a.txt", (old, old))
    (logs / "run-new.txt").write_text("x")
    return root


class TidyTests(unittest.TestCase):
    def test_report_finds_what_can_go_and_changes_nothing(self):
        with tempfile.TemporaryDirectory() as home:
            root = tree(home)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc, plan = tidy.report(root, "gitops")
            text = out.getvalue()
            self.assertEqual(rc, 1)
            self.assertIn("random-folder", text)
            moves = {Path(p["move"]).name: p["why"] for p in plan if "move" in p}
            self.assertIn("shipped", moves["staging-teams-1.1.0"])
            self.assertIn("superseded", moves["staging-teams-1.0.0"])
            self.assertIn("run-a.txt", moves)
            self.assertNotIn("staging-new-thing", moves)
            self.assertNotIn("random-folder", moves, "tidy never moves a stray folder")
            self.assertEqual([p["branch"] for p in plan if "branch" in p], ["old-feature"])
            self.assertTrue((root / "staging-teams-1.1.0").is_dir(), "report changes nothing")


    def test_staging_folder_whose_pr_title_is_on_main_counts_as_merged(self):
        """apply.sh rewrites files when it runs (hashes, scope edits), so their blobs never match main.
        The PR title on main is what says the folder shipped."""
        with tempfile.TemporaryDirectory() as home:
            root = tree(home)
            repo = root / "gitops"
            env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
            (repo / "platforms" / "w.yml").write_text("widened\n")
            for a in (["add", "."], ["commit", "-qm", "Wallpaper: widen to all of Pilot"]):
                subprocess.run(["git", "-C", str(repo), *a], capture_output=True, check=True, env=env)
            sh = root / "staging-widen"
            sh.mkdir()
            (sh / "apply.sh").write_text('echo "  bash ~/acme/tools/acme-push.sh \\"Wallpaper: widen to all of Pilot\\""\n')
            (sh / "x.yml").write_text("not what main has\n")
            js = root / "staging-manifest"
            (js / "files").mkdir(parents=True)
            (js / "ship.json").write_text('{"title": "Wallpaper: widen to all of Pilot"}')
            (js / "files" / "y.yml").write_text("also not on main\n")
            _, items = tidy.classify_staging(root, "gitops")
            state = {it["dir"].name: it["state"] for it in items}
            self.assertEqual(state["staging-widen"], "merged")
            self.assertEqual(state["staging-manifest"], "merged")
            self.assertEqual(state["staging-new-thing"], "active", "no title: stays active")
            with contextlib.redirect_stdout(io.StringIO()):
                _, plan = tidy.report(root, "gitops")
            moves = {Path(p["move"]).name: p["why"] for p in plan if "move" in p}
            self.assertIn("merged", moves["staging-widen"])


    def test_a_branch_deleted_on_github_goes_only_when_its_work_is_on_main(self):
        with tempfile.TemporaryDirectory() as home:
            root = tree(home)
            repo = root / "gitops"
            env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")

            def g(*a):
                subprocess.run(["git", "-C", str(repo), *a], capture_output=True, check=True, env=env)
            subprocess.run(["git", "init", "-q", "--bare", str(root.parent / "o.git")], check=True)
            g("remote", "add", "origin", str(root.parent / "o.git"))
            for b in ("squashed", "closed", "half", "with-merge"):
                g("switch", "-q", "-c", b, "old-feature")
                for i in (1, 2):
                    (repo / ("%s%d.txt" % (b, i))).write_text("%s %d\n" % (b, i))
                    g("add", ".")
                    g("commit", "-qm", "%s %d" % (b, i))
            g("switch", "-q", "main")
            g("merge", "-q", "--squash", "squashed")
            g("commit", "-qm", "Squashed PR")
            g("cherry-pick", "half~1")
            g("switch", "-q", "with-merge")
            g("merge", "-q", "--no-edit", "main")
            g("switch", "-q", "main")
            for b in ("squashed", "closed", "half", "with-merge"):
                g("push", "-q", "-u", "origin", b)
                g("push", "-q", "origin", "--delete", b)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                _, plan = tidy.report(root, "gitops")
            self.assertEqual(sorted(p["branch"] for p in plan if "branch" in p), ["old-feature", "squashed"])
            self.assertIn("3 kept: GitHub branch deleted, but the work is not on main", out.getvalue())
            self.assertIn("git branch -D closed", out.getvalue())


if __name__ == "__main__":
    unittest.main()
