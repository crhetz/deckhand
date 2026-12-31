"""Keeps the deckhand root folder (DECKHAND_ROOT) in shape. Used by `deckhand tidy`.

  report(root, repo_name) -> (rc, plan)   say what is out of place (changes nothing)
  apply(root, plan) -> rc      carry out a plan that report() made

What it looks for
  layout     anything at the top of the root folder that is not in the layout
  staging    staging folders whose files are all already on main (shipped), whose PR title is a
             commit on main (merged), or that a newer version of the same staging folder replaced (superseded)
  logs       files in logs/ older than LOG_DAYS
  cache      files in .cache/ older than CACHE_DAYS
  fleetctl   fleetctl downloads (tools/bin/fleetctl-<version>) other than the server's version and the
             newest one (each is about 100 MB; preflight downloads the one it needs again)
  branches   local gitops-repo branches whose work is on main. One whose GitHub branch is gone but whose work
             is not on main (a PR closed without merging) is listed and kept

`apply` does exactly two things: it MOVES folders and files to <trash>/deckhand-tidy-<time>/ (macOS:
~/.Trash, open the Trash to get anything back; Windows: %LOCALAPPDATA%\\deckhand\\trash, a plain
folder, because the Recycle Bin can't take a folder tree back in one piece), and it DELETES local gitops-repo branches that are already merged
(the work is on main and GitHub; `git reflog` can bring a branch back). Nothing else changes.
Output is the PASS/FAIL diag format (PASS/FAIL/WARN/INFO lines and a RESULT line); exit 1 if anything
is out of place, so it can gate other commands.
Standard library only (Python 3.9).
"""
from __future__ import annotations

import datetime as dt
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys

LOG_DAYS = 30
CACHE_DAYS = 7
# The agreed top level of the root folder. Value = what it is for (shown in the report).
# The gitops clone's folder name comes from the "repo" setting (see layout()).
LAYOUT = {
    "tools": "tools (fleetctl cache and helper scripts)",
    "staging": "one folder per change on its way to the gitops repo",
    "automation": "other repos you work on",
    "diag": "diagnostic scripts you run with deckhand run",
    "logs": "tool logs, kept %d days" % LOG_DAYS,
    ".cache": "tool caches, kept %d days" % CACHE_DAYS,
}
IGNORE = {".DS_Store", ".localized"}
# Older spots that are accepted, with a note.
LEGACY = {
    re.compile(r"^staging-.+"): "belongs in staging/",
}
# Staging files that are tooling, not deliverables, so they never land on main.
NOT_SHIPPED = re.compile(r"(^|/)(apply[\w.-]*\.(sh|py)|ship\.json|\.[\w-]*shipped\.json|widen\.py|base[\w.-]*|.*\.sha256|.*\.md|.*\.txt|"
                         r"source/.*|tests?/.*|x/.*|__pycache__/.*|\.DS_Store)$")
TRASH = "Trash"  # short word in report rows
VERSIONED = re.compile(r"^(.*?)-(\d+(?:\.\d+)+)$")
# The PR title in an older apply.sh: its last `<name>-push.sh "Title"` line.
TITLE_IN_APPLY = re.compile(r'[\w-]*push\.sh \\?"([^"\\]*)\\?"')


class Report:
    def __init__(self):
        self.n = {"PASS": 0, "FAIL": 0, "WARN": 0}
        self.failing = []

    def line(self, status, check, detail=""):
        if status in self.n:
            self.n[status] += 1
        if status == "FAIL":
            self.failing.append(check)
        print("  %-4s  %-28s %s" % (status, check, detail))

    def rows(self, rows):
        for r in rows:
            print("          " + r)

    def finish(self):
        ok = not self.failing
        print("\nRESULT: %s  %d pass, %d fail, %d warn%s" % (
            "PASS" if ok else "FAIL", self.n["PASS"], self.n["FAIL"], self.n["WARN"],
            "  (failing: %s)" % ", ".join(self.failing) if self.failing else ""))
        return 0 if ok else 1


def age_days(p):
    newest = p.stat().st_mtime
    if p.is_dir():
        for q in p.rglob("*"):
            try:
                newest = max(newest, q.stat().st_mtime)
            except OSError:
                pass
    return (dt.datetime.now().timestamp() - newest) / 86400


def size_mb(p):
    if p.is_file():
        return p.stat().st_size / 1e6
    return sum(q.stat().st_size for q in p.rglob("*") if q.is_file()) / 1e6


def trash_root():
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(pathlib.Path.home() / "AppData" / "Local")
        return pathlib.Path(base) / "deckhand" / "trash"
    return pathlib.Path.home() / ".Trash"


def trash_name():
    return "the Trash" if sys.platform != "win32" else "the tidy trash folder"


def git(repo, *args):
    try:
        p = subprocess.run(["git", "-C", str(repo)] + list(args), capture_output=True, text=True)
    except FileNotFoundError:
        return 127, ""
    return p.returncode, p.stdout


def main_blobs(repo):
    """Every file content (git blob id) on main, so a staged file counts as shipped wherever it landed."""
    code, out = git(repo, "ls-tree", "-r", "main")
    if code:
        return None
    return {line.split()[2] for line in out.splitlines() if line.split()[1] == "blob"}


def main_subjects(repo):
    """Every commit subject on main. A shipped PR's title is one of them (its own commit, or the squash)."""
    code, out = git(repo, "log", "--format=%s", "main")
    return None if code else {line.strip() for line in out.splitlines() if line.strip()}


def staged_title(d):
    """The PR title a staging folder ships under: ship.json "title", else apply.sh's push line."""
    m = d / "ship.json"
    if m.is_file():
        try:
            return (json.loads(m.read_text(encoding="utf-8")).get("title") or "").strip()
        except (OSError, ValueError, AttributeError):
            return ""
    a = d / "apply.sh"
    if a.is_file():
        found = TITLE_IN_APPLY.findall(a.read_text(encoding="utf-8", errors="replace"))
        return found[-1].strip() if found else ""
    return ""


def blob_id(path):
    try:
        p = subprocess.run(["git", "hash-object", "--", str(path)], capture_output=True, text=True)
    except FileNotFoundError:
        return ""
    return p.stdout.strip()


def layout(repo_name, extra=()):
    lay = dict({repo_name: "gitops repo clone (git)"}, **LAYOUT)
    lay.update({n: "yours (tidy_layout setting)" for n in extra})
    return lay


def extra_names(setting):
    """The tidy_layout setting ("a, b") as folder names."""
    return [n.strip().strip("/\\") for n in (setting or "").split(",") if n.strip().strip("/\\")]


def check_layout(rep, root, plan, repo_name, extra=()):
    print("\nLayout (%s)" % root)
    lay = layout(repo_name, extra)
    stray, legacy = [], []
    for p in sorted(root.iterdir()):
        if p.name in lay or p.name in IGNORE:
            continue
        note = next((why for rx, why in LEGACY.items() if rx.match(p.name)), None)
        if note:
            legacy.append("%-34s %s" % (p.name, note))
        elif p.name == "_to_delete":
            plan.append({"move": str(p), "why": "_to_delete folder"})
            stray.append("%-34s -> %s (you set this folder aside)" % (p.name, TRASH))
        else:
            stray.append("%-34s not part of the layout: your call (tidy never moves it)" % p.name)
    rep.line("FAIL" if stray else "PASS", "top-level layout", "%d out of place" % len(stray) if stray else "")
    rep.rows(stray)
    if stray:
        rep.rows(["allowed: " + ", ".join(lay),
                  "yours to keep there? list them in the tidy_layout setting of your config file, e.g. \"tidy_layout\": \"a, b\""])
    if legacy:
        rep.line("WARN", "old folder spots", "%d in an older layout: your call (tidy never moves these)" % len(legacy))
        rep.rows(legacy)
    missing = [k for k in lay if not (root / k).exists()]
    if missing:
        print("          (not created yet: %s)" % ", ".join(missing))


def staging_dirs(root):
    dirs = [p for p in root.glob("staging-*") if p.is_dir()]
    if (root / "staging").is_dir():
        dirs += [p for p in (root / "staging").iterdir() if p.is_dir()]
    return sorted(dirs)


def classify_staging(root, repo_name):
    """Every staging folder with its state: shipped (all files on main), merged (a commit on main has
    its PR title), superseded (a newer version of the same name exists) or active. Returns (main readable, [dict])."""
    dirs = staging_dirs(root)
    blobs = main_blobs(root / repo_name) if dirs else set()
    subjects = main_subjects(root / repo_name) if dirs else set()
    newest = {}  # staging-setup-status-0.14.3 -> setup-status
    for d in dirs:
        m = VERSIONED.match(d.name.replace("staging-", "", 1))
        if m:
            base, ver = m.group(1), tuple(int(x) for x in m.group(2).split("."))
            if ver > newest.get(base, ((), None))[0]:
                newest[base] = (ver, d.name)
    out = []
    for d in dirs:
        files = [f for f in d.rglob("*") if f.is_file() and not NOT_SHIPPED.search(f.relative_to(d).as_posix())]
        shipped = sum(1 for f in files if blobs is not None and blob_id(f) in blobs)
        m = VERSIONED.match(d.name.replace("staging-", "", 1))
        newer = newest.get(m.group(1), (None, d.name))[1] if m else d.name
        title = staged_title(d)
        state = ("shipped" if files and shipped == len(files) else "merged" if title and subjects and title in subjects
                 else "superseded" if newer != d.name else "active")
        out.append({"dir": d, "state": state, "newer": newer, "shipped": shipped, "files": len(files), "days": age_days(d),
                    "title": title})
    return blobs is not None, out


def check_staging(rep, root, plan, repo_name):
    print("\nStaging")
    if not staging_dirs(root):
        rep.line("PASS", "staging folders", "none")
        return
    readable, items = classify_staging(root, repo_name)
    if not readable:
        rep.line("WARN", "staging folders", "cannot read main in %s: shipped" % repo_name + " check skipped")
    done, active = [], []
    for it in items:
        d, days = it["dir"], it["days"]
        label = "%-32s %3dd  %d/%d files on main" % (d.name, days, it["shipped"], it["files"])
        if it["state"] == "shipped":
            plan.append({"move": str(d), "why": "shipped: every file is on main"})
            done.append(label + "  shipped -> " + TRASH)
        elif it["state"] == "merged":
            plan.append({"move": str(d), "why": "merged: main has a commit titled \"%s\"" % it["title"]})
            done.append(label + "  merged -> " + TRASH)
        elif it["state"] == "superseded":
            plan.append({"move": str(d), "why": "superseded by " + it["newer"]})
            done.append(label + "  replaced by " + it["newer"] + " -> " + TRASH)
        else:
            active.append(label + ("  (older than 14 days: ship it or drop it?)" if days > 14 else ""))
    rep.line("WARN" if done else "PASS", "finished staging folders",
             "%d finished: will move to %s" % (len(done), trash_name()) if done else "none")
    rep.rows(done)
    rep.line("INFO", "staging in progress", "%d folder(s)" % len(active))
    rep.rows(active)


def check_aged(rep, root, sub, days, plan):
    d = root / sub
    if not d.is_dir():
        return
    old = [f for f in sorted(d.iterdir()) if f.name not in IGNORE and age_days(f) > days]
    mb = sum(size_mb(f) for f in old)
    for f in old:
        plan.append({"move": str(f), "why": "%s older than %d days" % (sub, days)})
    rep.line("WARN" if old else "PASS", "%s/ older than %d days" % (sub, days),
             "%d file(s), %.1f MB: will move to %s" % (len(old), mb, trash_name()) if old else "")
    if old:
        rep.rows(["%s ... %s" % (old[0].name, old[-1].name) if len(old) > 1 else old[0].name])


def work_on_main(repo, branch):
    """Is everything on branch on main (local or as last fetched)? Its commits, the same changes picked one by
    one, or all of them as one squashed commit. When git can't say, the answer is no and the branch is kept."""
    me = ("-c", "user.name=deckhand", "-c", "user.email=deckhand@localhost")
    for main in ("main", "origin/main"):
        code, fork = git(repo, "merge-base", main, branch)
        if code:
            continue
        code, squash = git(repo, *me, "commit-tree", branch + "^{tree}", "-p", fork.strip(), "-m", "deckhand: is it on main?")
        _, n = git(repo, "rev-list", "--count", "--merges", main + ".." + branch)   # git cherry leaves merges out, so they need the squash look
        for tip in ([branch] if n.strip() == "0" else []) + ([squash.strip()] if code == 0 else []):
            code, out = git(repo, "cherry", main, tip)   # "- <commit>": main has that change, "+": it does not
            if code == 0 and not any(line.startswith("+") for line in out.splitlines()):
                return True
    return False


def check_branches(rep, root, plan, repo_name):
    repo = root / repo_name
    if not (repo / ".git").exists():
        return
    print("\n%s branches" % repo_name)
    _, cur = git(repo, "branch", "--show-current")
    _, merged = git(repo, "branch", "--merged", "main", "--format=%(refname:short)")
    _, track = git(repo, "for-each-ref", "refs/heads", "--format=%(refname:short) %(upstream:track)")
    gone = {l.split()[0] for l in track.splitlines() if "[gone]" in l}
    merged = set(merged.split())
    kept = sorted(b for b in gone - merged - {"main", cur.strip()} if not work_on_main(repo, b))
    stale = sorted((merged | gone) - set(kept) - {"main", cur.strip()})
    for b in stale:
        plan.append({"branch": b, "repo": str(repo), "why": "merged into main" if b in merged else "its work is on main, GitHub branch deleted"})
    rep.line("WARN" if stale else "PASS", "merged local branches", "%d merged: local copy will be deleted (the work is on main)" % len(stale) if stale else "")
    rep.rows(stale[:15] + (["... and %d more" % (len(stale) - 15)] if len(stale) > 15 else []))
    if kept:
        rep.line("WARN", "unmerged local branches", "%d kept: GitHub branch deleted, but the work is not on main" % len(kept))
        rep.rows(["%s   (don't need it? git branch -D %s)" % (b, b) for b in kept[:15]] + (["... and %d more" % (len(kept) - 15)] if len(kept) > 15 else []))
    if cur.strip() != "main":
        rep.line("WARN", "clone is not on main", "on %s: finish that ship or run deckhand sync before staging new work" % cur.strip())


_FLEETCTL_DIR = re.compile(r"^fleetctl-(\d+(?:\.\d+)*)$")


def _vkey(v):
    return tuple(int(x) for x in v.split("."))


def check_fleetctl(rep, bin_dir, plan, keep=()):
    """Old fleetctl downloads. Keeps the server's version (keep) and the newest; the rest go to the trash."""
    bin_dir = pathlib.Path(bin_dir) if bin_dir else None
    if not bin_dir or not bin_dir.is_dir():
        return
    found = {m.group(1): d for d in bin_dir.iterdir() if d.is_dir() for m in [_FLEETCTL_DIR.match(d.name)] if m}
    if not found:
        return
    newest = max(found, key=_vkey)
    keepers = {newest} | {v for v in keep if v in found}
    old = [found[v] for v in sorted(found, key=_vkey) if v not in keepers]
    mb = sum(size_mb(d) for d in old)
    for d in old:
        plan.append({"move": str(d), "why": "fleetctl not matching the server (kept: %s)" % ", ".join(sorted(keepers, key=_vkey))})
    rep.line("WARN" if old else "PASS", "old fleetctl downloads",
             "%d, %.0f MB: will move to %s (keeping %s)" % (len(old), mb, trash_name(), ", ".join(sorted(keepers, key=_vkey)))
             if old else "keeping %s" % ", ".join(sorted(keepers, key=_vkey)))


def report(root, repo_name="gitops", fleetctl_dir=None, keep_fleetctl=(), extra_layout=()):
    root = pathlib.Path(os.path.expanduser(str(root))).resolve()
    if not root.is_dir():
        print("ERROR: %s does not exist" % root)
        return 1, []
    rep, plan = Report(), []
    print("deckhand tidy  %s" % root)
    check_layout(rep, root, plan, repo_name, extra_layout)
    check_staging(rep, root, plan, repo_name)
    print("\nLogs and caches")
    check_aged(rep, root, "logs", LOG_DAYS, plan)
    check_aged(rep, root, ".cache", CACHE_DAYS, plan)
    check_fleetctl(rep, fleetctl_dir if fleetctl_dir is not None else root / "tools" / "bin", plan, keep_fleetctl)
    check_branches(rep, root, plan, repo_name)
    moves = sum(1 for i in plan if "move" in i)
    branches = len(plan) - moves
    if plan:
        what = []
        if moves:
            what.append("move %d item(s) to %s" % (moves, _short(trash_root() / "deckhand-tidy-<time>") + os.sep))
        if branches:
            what.append("delete %d merged local branch(es) (git reflog can restore one)" % branches)
        print("\n`deckhand tidy --apply` will %s. Nothing else changes." % " and ".join(what))
    return rep.finish(), plan


def _short(p):
    home, p = str(pathlib.Path.home()), str(p)
    return "~" + p[len(home):] if p.startswith(home) else p


def apply(root, plan):
    root = pathlib.Path(os.path.expanduser(str(root))).resolve()
    trash = trash_root() / ("deckhand-tidy-" + dt.datetime.now().strftime("%Y%m%d-%H%M%S"))
    errors = moved = deleted = 0
    for item in plan:
        if "move" in item:
            src = pathlib.Path(item["move"])
            if not src.exists():
                print("  INFO  already gone: %s" % src)
                continue
            dest = trash / src.relative_to(root)
            dest.parent.mkdir(parents=True, exist_ok=True)
            try:
                shutil.move(str(src), str(dest))
                moved += 1
                print("  PASS  moved to %s: %s  (%s)" % (trash_name(), src.name, item["why"]))
            except OSError as e:
                errors += 1
                print("  FAIL  could not move %s: %s" % (src, e))
        elif "branch" in item:
            code, _ = git(item["repo"], "branch", "-D", item["branch"])
            print("  %s  %s local branch %s  (%s)" % ("PASS" if code == 0 else "FAIL", "deleted" if code == 0 else "could not delete", item["branch"], item["why"]))
            errors += code != 0
            deleted += code == 0
    print("\nRESULT: %s  moved %d item(s) to %s%s, deleted %d local branch(es)%s" % (
        "PASS" if not errors else "FAIL", moved, trash_name(), " (%s)" % trash if moved else "", deleted,
        ", %d failed" % errors if errors else ""))
    return 1 if errors else 0

