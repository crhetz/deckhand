"""deckhand gitops, the PR label a repo asks for on some changes (settings pr_label and pr_label_script).

Some repos have a check that fails a PR touching certain files (production, say) until the PR has a label. The
repo's own script says when; deckhand only asks it, so the rule lives in one place:

  python <pr_label_script> --base origin/main     run on the change as it would be committed
  exit 0                                          no label needed
  not 0, and its RESULT: line names the label     needed; its ERROR: lines say why
  anything else                                   the script could not tell: an error, never "not needed"
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys

from .gitio import scratch_tree, staged_commit

SHOWN = 10  # reasons listed on the card
TIMEOUT = 120  # seconds the repo's script gets


class LabelError(Exception):
    def __init__(self, msg, *hints):
        super().__init__(msg)
        self.hints = hints


def check_settings(app):
    """Both settings or neither: stops before anything changes."""
    label, script = app.cfg.pr_label, app.cfg.pr_label_script
    if bool(label) != bool(script):
        have, miss = ("pr_label", "pr_label_script") if label else ("pr_label_script", "pr_label")
        app.ui.die("%s is set but %s is not, so deckhand can't tell when a PR needs the label." % (have, miss),
                   "Set both in your settings file, or neither.")


def reasons(app, git, base):
    """Why the staged change needs the label: the script's own lines. [] when it doesn't (or no label is set).
    The change is checked as a commit in a throwaway worktree, so the clone and its branch stay as they are."""
    label, script = app.cfg.pr_label, app.cfg.pr_label_script
    if not label:
        return []
    with scratch_tree(git, staged_commit(git, "deckhand: label check")) as tree:
        if not (tree / script).is_file():
            raise LabelError("pr_label_script %s is not in the repo, so deckhand can't tell if this PR needs the %s label." % (script, label),
                             "Fix pr_label_script in your settings file.")
        # In CI such a script learns the PR's labels from these (PROD_CHANGE_LABEL for prod-change). Here the
        # question is whether the label is needed, so it must not hear that the PR has it.
        drop = ("PR_NUMBER", "GH_TOKEN", "GITHUB_TOKEN", re.sub(r"\W+", "_", label).upper() + "_LABEL")
        env = {k: v for k, v in os.environ.items() if k not in drop}
        env["PYTHONIOENCODING"] = "utf-8"
        try:
            p = subprocess.run([sys.executable, str(tree / script), "--base", "origin/" + base], cwd=str(tree), env=env, timeout=TIMEOUT,
                               stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace")
        except subprocess.TimeoutExpired as e:
            raise LabelError("%s did not finish in %d seconds, so deckhand can't tell if this PR needs the %s label." % (script, TIMEOUT, label)) from e
    if p.returncode == 0:
        return []
    lines = p.stdout.splitlines()
    result = next((x for x in reversed(lines) if x.startswith("RESULT:")), "")
    if not re.search(r"(?<![\w-])%s(?![\w-])" % re.escape(label), result):   # the whole label: prod is not in non-production
        said = [x for x in (p.stdout + "\n" + p.stderr).splitlines() if x.strip()][-5:]
        raise LabelError("%s could not tell if this PR needs the %s label (exit %d)." % (script, label, p.returncode),
                         *(said or ["It printed nothing."]))
    return [x[len("ERROR:"):].strip() for x in lines if x.startswith("ERROR:")] or [result[len("RESULT:"):].strip()]


def open_pr(git, branch):
    """The open PR from branch as {"number", "url", "labels"}, or None: there is none, or gh is missing or signed out."""
    gh = signed_in_gh()
    if not gh:
        return None
    p = subprocess.run([gh, "pr", "list", "--head", branch, "--state", "open", "--limit", "1", "--json", "number,url,labels"],
                       cwd=str(git.repo), capture_output=True, text=True)
    try:
        found = json.loads(p.stdout) if p.returncode == 0 else []
        pr = found[0] if found else None
        return pr and {"number": pr["number"], "url": pr["url"], "labels": [x["name"] for x in pr["labels"]]}
    except (ValueError, KeyError, TypeError):
        return None


def signed_in_gh():
    gh = shutil.which("gh")
    if gh and subprocess.run([gh, "auth", "status", "--hostname", "github.com"], capture_output=True).returncode == 0:
        return gh
    return None


def ask(app, why, pr):
    """The question on the review card. Returns the label to add, or ""."""
    u, label = app.ui, app.cfg.pr_label
    if not why:
        return ""
    if pr and label in pr["labels"]:
        u.kv("Label", "%s (already on the PR)" % label)
        return ""
    u.warn("This change needs the %s label:" % label)
    for line in why[:SHOWN]:
        u._e("     " + line)
    if len(why) > SHOWN:
        u._e("     and %d more" % (len(why) - SHOWN))
    if u.confirm("Add the %s label to the PR?" % label):
        return label
    u.info("No label. The PR's check fails until someone adds %s." % label)
    return ""


def add(app, slug, url, label):
    """Puts the label on the PR and says so: True. A failure says how to do it by hand: False."""
    u = app.ui
    number = url.rstrip("/").rsplit("/", 1)[-1]
    gh = signed_in_gh()
    if gh and number.isdigit():
        p = subprocess.run([gh, "api", "--method", "POST", "repos/%s/issues/%s/labels" % (slug, number), "-f", "labels[]=" + label],
                           capture_output=True, text=True)
        if p.returncode == 0:
            u.ok("Label %s added." % label)
            return True
        why = (p.stderr.strip().splitlines() or ["gh gave no reason"])[-1]
    else:
        why = "gh is not signed in, or gave no PR number"
    u.error("The %s label was NOT added (%s)." % (label, why))
    u.hint("Add it on the PR page, under Labels: %s" % url)
    return False
