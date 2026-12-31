"""deckhand gitops, the commands: ship, push and sync (branch, commit, push, draft PR)."""
from __future__ import annotations

import json
import re
import subprocess
from datetime import datetime
from pathlib import Path
from urllib.parse import quote
from .. import browser
from ..ui import is_terminal

from .gitio import Git, GitError, logged, scratch_tree, staged_commit
from . import prlabel, textcheck
from .preflight import preflight
from .staging import ManifestError, SHIPPED, apply_manifest, load_manifest, pick_folder, pushed_record, ready_folders, run_apply_sh, title_of


# ============================================================================ commands
def _fresh_main(app, git, why):
    u = app.ui
    dirty = git.dirty()
    if dirty:
        u.warn("The clone has uncommitted changes (on %s), not part of %s:" % (git.branch(), why))
        for line in dirty[:30]:
            u._e("     " + line)
        if not u.confirm("Set them aside with git stash (get them back with: git stash pop) and continue?"):
            u.die("Stopped. Nothing changed.", "Commit, push or discard those changes first.")
        git("stash", "push", "--include-untracked", "-q", "-m", "deckhand %s: set aside before %s" % (stamp(), why))
        u.ok("Stashed. Get them back later with: git stash list; git stash pop")
    git.ensure_signed_in(app.cfg)
    if git.live("fetch", "-q", "origin", "--prune"):
        u.die("git fetch failed (above).", "Check your sign-in to github.com and your network.")
    base = git.base()
    git("switch", "-q", base)
    p = git("pull", "-q", "--ff-only", "origin", base, check=False)
    if p.returncode:
        u.die("Local %s has commits that are not on GitHub." % base, "Look at: git --no-pager log origin/%s..%s" % (base, base))
    u.ok(git("log", "-1", "--format=%s is at %%h %%ad %%s" % base, "--date=short").strip())
    return base


def stamp():
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def _set_aside(app, git, why):
    """Moves the applied changes to git stash, so the clone is clean and nothing is lost."""
    if git.dirty():
        git("stash", "push", "--include-untracked", "-q", "-m", "deckhand %s: %s" % (stamp(), why))
        app.ui.info("The changes are kept in git stash (%s). The clone is clean again." % why)


def ship(app, want, title=None, all_ps=False):
    u = app.ui
    repo = Path(app.cfg.repo)
    if not (repo / ".git").exists():
        u.die("%s is not a git clone." % repo, "Clone your gitops repo there, or set \"repo\" in the config file / DECKHAND_REPO.")
    prlabel.check_settings(app)
    d = pick_folder(app, want)
    manifest = None
    if (d / "ship.json").is_file():
        try:
            manifest = load_manifest(d)
        except ManifestError as e:
            u.die(str(e))
    elif not (d / "apply.sh").is_file():
        u.die("%s has no ship.json or apply.sh, so deckhand does not know what it changes." % d)
    rec = pushed_record(d)
    if rec:
        u.warn("%s was already pushed on %s as branch %s%s." % (d.name, rec.get("at", "?"), rec.get("branch", "?"),
                                                                ("  PR: " + rec["pr"]) if rec.get("pr") else ""))
        if not u.confirm("Ship it again as a new PR?"):
            u.info("Stopped. Nothing changed.")
            return 0
    title = title or (manifest or {}).get("title") or title_of(d)
    if not title:
        u.die("%s has no PR title." % d.name, "Give one: deckhand ship %s \"<title>\"" % d.name)
    _check_pr_text(app, title, (manifest or {}).get("body") or "",
                   "Reword it in %s, then run: deckhand ship %s" % (d / ("ship.json" if manifest else "apply.sh"), d.name))
    with logged(app, "ship") as log:
        u.header("Ship %s" % d.name)
        u.kv("PR title", title)
        u.kv("Log", str(log))
        git = Git(repo, u)
        try:
            u.header("1/4 Fresh main")
            base = _fresh_main(app, git, d.name)
            u.header("2/4 Apply %s" % d.name)
            try:
                if manifest:
                    apply_manifest(u, repo, d, manifest)
                elif run_apply_sh(app, repo, d):
                    _set_aside(app, git, "%s apply.sh failed" % d.name)
                    u.die("apply.sh failed (above).")
            except ManifestError as e:
                _set_aside(app, git, "%s did not apply" % d.name)
                u.die(str(e))
            if git.branch() != base:
                git("switch", "-q", base)  # an old apply.sh may switch branches itself
            if not git.dirty():
                u.die("%s made no changes. Already on main?" % d.name, "Check: deckhand tidy")
            body = (manifest or {}).get("body") or ""
            return _finish(app, git, base, title, body + "\n\nShipped with `deckhand ship` from %s." % d.name,
                           all_ps, retry="deckhand ship %s" % d.name, staged=d)
        except GitError as e:
            u.die(str(e))


def push(app, title, all_ps=False):
    """The changes already in the clone (or an unpushed commit on a branch) -> PR."""
    u = app.ui
    repo = Path(app.cfg.repo)
    if not (repo / ".git").exists():
        u.die("%s is not a git clone." % repo)
    prlabel.check_settings(app)
    git = Git(repo, u)
    with logged(app, "push") as log:
        try:
            u.kv("Log", str(log))
            cur = git.branch()
            if not git.dirty() and not _unpushed(git, cur):
                u.info("Nothing has changed in %s. Nothing to push." % repo)
                return 0
            if not title:
                u.die("A PR title is needed.", "deckhand push \"<title>\"")
            _check_pr_text(app, title, "", "Reword the title, then run: deckhand push \"<title>\"")
            git.ensure_signed_in(app.cfg)
            if git.live("fetch", "-q", "origin", "--prune"):
                u.warn("git fetch failed: lint compares against your last fetch of origin/main.")
            base = git.base()
            state = _pr_state(git, cur) if cur not in (base, "HEAD") else ""
            if cur not in (base, "HEAD") and state == "CLOSED":
                new = _branch_name(app, title)
                u.info("The PR for %s was closed without merging. Its work goes on a new branch, %s, with a new PR." % (cur, new))
                git("switch", "-q", "-c", new)
            elif cur != base and (state == "MERGED" or git("merge-base", "--is-ancestor", "HEAD", "origin/" + base, check=False).returncode == 0) and git.dirty():
                u.info("Branch %s is already in %s (its PR merged). Moving the changes onto a fresh %s." % (cur, base, base))
                git("stash", "push", "--include-untracked", "-q", "-m", "deckhand %s: move off %s" % (stamp(), cur))
                git("switch", "-q", base)
                git("pull", "-q", "--ff-only", "origin", base)
                if git("stash", "pop", "-q", check=False).returncode:
                    u.die("Your changes conflict with the latest %s. They are kept in git stash list." % base)
            elif cur in (base, "HEAD"):
                _catch_up(app, git, base)
                if not git.dirty():
                    u.info("The latest %s already has these changes. Nothing to push." % base)
                    return 0
            return _finish(app, git, base, title, "Pushed with `deckhand push`.", all_ps, retry="deckhand push \"%s\"" % title)
        except GitError as e:
            u.die(str(e))


def _catch_up(app, git, base):
    """push from main: brings the clone to the latest main under the changes, so pre-flight, the text check, the
    label check and the review card all see what is pushed. Stops, with the clone as it was, when it can't."""
    u, new = app.ui, "origin/" + base
    if git("merge-base", "--is-ancestor", "HEAD", new, check=False).returncode:
        u.die("Local %s has commits that are not on GitHub, and deckhand never pushes to %s." % (base, base),
              "Put them on a branch: git switch -c <name>", "Then run deckhand push again. Nothing changed.")
    behind = git("rev-list", "--count", "HEAD.." + new).strip()
    if behind == "0":
        return
    git("add", "-A")
    mine = staged_commit(git, "deckhand: your changes")
    git("reset", "-q")
    with scratch_tree(git, new) as tree:   # tried out there first
        clash = Git(tree, u)("cherry-pick", "-n", mine, check=False).returncode
        files = Git(tree, u)("diff", "--name-only", "--diff-filter=U").split("\n") if clash else []
    if clash:
        u.die("Your changes conflict with the latest %s%s." % (base, ": " + ", ".join(f for f in files if f) if any(files) else ""),
              "Nothing changed. Bring them up to date by hand: git stash -u; git pull; git stash pop", "Fix the conflict, then run deckhand push again.")
    git("stash", "push", "--include-untracked", "-q", "-m", "deckhand %s: onto the latest %s" % (stamp(), base))
    git("merge", "-q", "--ff-only", new)
    if git("stash", "pop", "-q", check=False).returncode:
        u.die("Your changes could not be put back on the latest %s. They are kept in git stash list." % base)
    u.info("Your clone was %s commit(s) behind. It is on the latest %s now, with your changes on top." % (behind, base))


def _since(git, base, branch):
    """Where an existing branch's unpushed work starts: what GitHub has of the branch, else where it left main."""
    for ref in ("origin/" + branch, "origin/" + base):
        p = git("merge-base", "HEAD", ref, check=False)
        if p.returncode == 0:
            return p.stdout.strip()
    raise GitError(("merge-base", "HEAD", "origin/" + base), "%s shares no history with %s" % (branch, base))


def _text_rules(app):
    return textcheck.rules(textcheck.names_of(app.cfg.private_names))


def _check_pr_text(app, title, body, fix):
    """A PR title or body that names a person (private_names) or AI-chat context stops here, before anything changes."""
    hits = textcheck.scan_pr(title, body, _text_rules(app))
    if hits:
        app.ui.error("The PR text names a person or AI-chat context, which should not land in the repo:")
        textcheck.show(app.ui, hits)
        app.ui.die("Nothing changed.", "Say what changed and why, not who asked or where it was discussed.", fix)


def _check_added_lines(app, git, staged, retry, since):
    """Lines the change adds since that commit that name a person or AI-chat context: listed, then one y/N (No
    without a terminal)."""
    u = app.ui
    names = textcheck.names_of(app.cfg.private_names)
    hits = textcheck.scan_diff(git("diff", "--cached", "-U0", "--no-color", "--no-ext-diff", since), _text_rules(app))
    if not hits:
        u.ok("Text check: no names%s or AI-chat context in the added lines" % ("" if names else " (private_names is empty)"))
        return
    u.header("Text check")
    u.warn("%d added line(s) name a person or AI-chat context:" % len(hits))
    textcheck.show(u, hits)
    u.hint("Comments should say what changed and why, not who asked. Names checked: %s" % (", ".join(names) or "none (set private_names)"))
    if is_terminal(u.stdin) and u.confirm("Ship these lines anyway?"):
        u.warn("Shipping with %d flagged line(s), as you chose." % len(hits))
        return
    git("reset", "-q")
    if staged:
        _set_aside(app, git, "text check")
    u.die("Nothing was committed or pushed.", "Reword those lines, then run: %s" % retry)


def _branch_name(app, title):
    return "%s%s-%s" % (app.cfg.branch_prefix, (re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40] or "change"),
                        datetime.now().strftime("%Y%m%d-%H%M"))


def _pr_state(git, branch):
    """MERGED, CLOSED or OPEN for the newest PR from branch, or "" when gh is missing, signed out or knows none."""
    gh = prlabel.signed_in_gh()
    if not gh:
        return ""
    p = subprocess.run([gh, "pr", "list", "--head", branch, "--state", "all", "--limit", "1", "--json", "state",
                        "--jq", ".[0].state // empty"], cwd=str(git.repo), capture_output=True, text=True)
    return p.stdout.strip() if p.returncode == 0 else ""


def _unpushed(git, cur):
    """A branch with commits that are not on GitHub yet."""
    if cur == "HEAD":
        return False
    for ref in ("@{u}", "origin/main"):
        p = git("rev-list", "--count", "%s..HEAD" % ref, check=False)
        if p.returncode == 0:
            return p.stdout.strip() != "0"
    return True


def _finish(app, git, base, title, body, all_ps, retry, staged=False):
    """Pre-flight, the review card, one [y/N], then branch, commit, push, PR."""
    u = app.ui
    repo = git.repo
    u.header("%sPre-flight" % ("3/4 " if staged else ""))
    notes = []
    if not preflight(app, repo, all_ps, notes):
        if staged:
            _set_aside(app, git, "failed pre-flight")
            u.die("Nothing was committed or pushed.", "Fix the staging folder, then run: %s" % retry)
        u.die("Nothing was committed or pushed. The changes are still in the clone.", "Fix them, then run: %s" % retry)

    if notes:
        body = (body.rstrip() + "\n\n" + "\n".join(notes)).strip()
    name, email = git("config", "user.name", check=False).stdout.strip(), git("config", "user.email", check=False).stdout.strip()
    if not name or not email:
        u.die("Git does not know your name and email yet.",
              "git config --global user.name \"Your Name\"", "git config --global user.email you@example.com")
    cur = git.branch()
    new_branch = cur in (base, "HEAD")
    branch = _branch_name(app, title) if new_branch else cur
    git("add", "-A")
    since = "HEAD" if new_branch else _since(git, base, branch)   # commits made earlier are pushed too, so they are checked and shown
    _check_added_lines(app, git, staged, retry, since)
    try:
        why_label = prlabel.reasons(app, git, base)
    except prlabel.LabelError as e:
        git("reset", "-q")
        if staged:
            _set_aside(app, git, "label check")
        u.die(str(e), *e.hints, "Nothing was committed or pushed. Then run: %s" % retry)
    pr = None if new_branch else prlabel.open_pr(git, branch)
    stat = git("diff", "--cached", "--stat", since).rstrip()
    patch = Path(app.cfg.log_dir) / ("push-%s.patch" % stamp())
    patch.write_text(git("diff", "--cached", since), encoding="utf-8")
    slug = git.github_slug() or "?"

    u.header("%sReview" % ("4/4 " if staged else ""))
    u.kv("PR title", title)
    u.kv("Branch", "%s %s new, from %s" % (branch, u.S["sep"], base) if new_branch else "%s (adding to it)" % branch)
    earlier = int(git("rev-list", "--count", since + "..HEAD").strip())
    if earlier:
        u.kv("Includes", "%d commit(s) already on this branch and not on GitHub yet" % earlier)
    u.kv("Repo", "%s, %s into %s" % (slug, "open PR #%s" % pr["number"] if pr else "draft PR", base))
    u.kv("As", "%s <%s>" % (name, email))
    if notes:
        u.kv("Dry run", "NOT finished here (upstream download error); the PR body says so and its check runs it again")
    u.kv("Full diff", str(patch))
    if stat:
        for line in stat.splitlines():
            u._e("    " + line)
    u._e("")
    label = prlabel.ask(app, why_label, pr)
    if not u.confirm("Commit and push this %s?" % ("to the open PR" if pr else "as a draft PR")):
        git("reset", "-q")
        if staged:
            _set_aside(app, git, "not pushed")
        u.info("Stopped. Nothing was committed or pushed.")
        return 0
    if new_branch:
        git("stash", "push", "--include-untracked", "-q", "-m", "deckhand %s: to %s" % (stamp(), branch))
        git("switch", "-q", "-c", branch, "origin/" + base)
        if git("stash", "pop", "-q", check=False).returncode:
            u.die("Your changes conflict with the latest %s. They are kept in git stash list; resolve on %s." % (base, branch))
        git("add", "-A")
    if git.dirty():
        git("commit", "-q", "-m", title)
        u.ok(git("log", "-1", "--format=Committed %h  %s").strip())
    if git.live("push", "-q", "-u", "origin", branch):
        u.die("Push failed (above). Your commit is safe on %s." % branch, "Fix the sign-in, then run: deckhand push \"%s\"" % title)
    u.ok("Pushed %s" % branch)
    if pr:
        url = pr["url"]
        u.ok("PR #%s is already open; the new commit is on it." % pr["number"])
        labelled = not label or prlabel.add(app, slug, url, label)
        _show(app, url)
    else:
        url, labelled = _open_pr(app, slug, base, branch, title, body, label)
    if staged:
        (staged / SHIPPED).write_text(json.dumps({"branch": branch, "pr": url, "title": title,
                                                  "at": datetime.now().strftime("%Y-%m-%d %H:%M")}, indent=1), encoding="utf-8")
    git("switch", "-q", base)
    u.ok("Back on %s, ready for the next change." % base)
    if url:
        u.kv("PR", url)
    more = ready_folders(app.cfg)
    if more:
        u.info("%d more staging folder(s) ready: %s. Next: deckhand ship" % (len(more), ", ".join(r["dir"].name for r in more[:5])))
    else:
        u.info("Nothing else is waiting to ship. After the PR merges, deckhand tidy clears the staging folder.")
    if not labelled:
        u.warn("The PR is there, but still without its %s label (see above)." % label)
        return 1
    return 0


def _show(app, url):
    try:
        browser.open_url(url, app.cfg.browser)
    except browser.BrowserError as e:
        app.ui.warn("%s, so the PR was not opened." % e)


def _open_pr(app, slug, base, branch, title, body, label=""):
    """(the PR's link, False when the label it needs could not be added)."""
    u = app.ui
    gh = prlabel.signed_in_gh()
    if gh:
        p = subprocess.run([gh, "pr", "create", "--repo", slug, "--base", base, "--head", branch, "--draft",
                            "--title", title, "--body", body.strip()], capture_output=True, text=True)
        if p.returncode == 0:
            url = p.stdout.strip().splitlines()[-1] if p.stdout.strip() else ""
            u.ok("Draft PR created.")
            labelled = not label or prlabel.add(app, slug, url, label)
            if url:
                _show(app, url)
            return url, labelled
        u.warn("gh could not create the PR (%s). Using the browser." % (p.stderr.strip().splitlines() or ["?"])[-1])
    url = "https://github.com/%s/compare/%s...%s?expand=1" % (slug, base, branch)
    if label:
        url += "&labels=" + quote(label)
    try:
        browser.open_url(url, app.cfg.browser)
        u.ok("Opened GitHub's new-PR page in %s. Mark it as a draft there if you like." % app.cfg.browser)
    except browser.BrowserError as e:
        u.warn("%s. Create the PR here: %s" % (e, url))
    if label:
        u.warn("The %s label is filled in on that page. Check it is there before you create the PR." % label)
    return url, True


def sync(app):
    """Fresh main, and local branches git confirms are merged are deleted (git branch -d)."""
    u = app.ui
    repo = Path(app.cfg.repo)
    git = Git(repo, u)
    try:
        if git.dirty():
            u.error("Uncommitted changes in %s:" % repo)
            for line in git.dirty()[:30]:
                u._e("     " + line)
            u.hint("Commit, push or stash them first. Nothing changed.")
            return 1
        base = _fresh_main(app, git, "sync")
        for b in git("for-each-ref", "--format=%(refname:short)", "refs/heads/").split():
            if b == base:
                continue
            if git("branch", "-d", b, check=False).returncode == 0:
                u.ok("Deleted merged branch %s" % b)
            else:
                u.dim("  Kept %s (git does not see it as merged; squash-merged PRs look like this, deckhand tidy handles them)" % b)
    except GitError as e:
        u.die(str(e))
    return 0
