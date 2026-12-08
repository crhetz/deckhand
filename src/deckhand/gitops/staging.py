"""deckhand gitops, staging folders: which are ready, their manifests (ship.json + files/ or apply.sh), applying them."""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
from pathlib import Path
from .. import tidy
from ..ui import Abort, is_terminal

from .gitio import find_bash, stream


TITLE_IN_APPLY = re.compile(r'[\w-]*push\.sh \\?"([^"\\]*)\\?"')


# ============================================================================ staging folders
def staging_root(cfg):
    return Path(os.environ.get("DECKHAND_ROOT", str(Path(cfg.repo).parent)))


def title_of(d: Path):
    m = d / "ship.json"
    if m.is_file():
        try:
            return (json.loads(m.read_text(encoding="utf-8")).get("title") or "").strip()
        except ValueError:
            return ""
    a = d / "apply.sh"
    if a.is_file():
        found = TITLE_IN_APPLY.findall(a.read_text(encoding="utf-8", errors="replace"))
        return found[-1] if found else ""
    return ""


SHIPPED = ".deckhand-shipped.json"  # written into a staging folder once its PR is pushed


def pushed_record(d: Path):
    """The shipped record, also under an older name (any .<name>-shipped.json)."""
    for f in [d / SHIPPED] + sorted(d.glob(".*-shipped.json")):
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
    return None


def ready_folders(cfg):
    """Staging folders not on main, not replaced and not already pushed as a PR, with their
    title. Newest first."""
    readable, items = tidy.classify_staging(staging_root(cfg), Path(cfg.repo).name)
    out = [dict(it, title=title_of(it["dir"])) for it in items if it["state"] == "active"
           and not pushed_record(it["dir"])
           and ((it["dir"] / "ship.json").is_file() or (it["dir"] / "apply.sh").is_file())]
    return sorted(out, key=lambda it: it["days"])


def load_manifest(d: Path):
    m = d / "ship.json"
    try:
        data = json.loads(m.read_text(encoding="utf-8"))
    except ValueError as e:
        raise ManifestError("%s is not valid JSON: %s" % (m, e)) from e
    if not isinstance(data, dict):
        raise ManifestError("%s must hold a JSON object." % m)
    unknown = sorted(set(data) - {"title", "body", "delete", "must_not_exist", "run"})
    if unknown:
        raise ManifestError("%s has unknown key(s): %s" % (m, ", ".join(unknown)))
    if not isinstance(data.get("title"), str) or not data["title"].strip():
        raise ManifestError("%s needs a \"title\" (the PR title)." % m)
    for k in ("delete", "must_not_exist"):
        if not all(isinstance(x, str) for x in data.get(k) or []):
            raise ManifestError("%s: \"%s\" must be a list of repo paths." % (m, k))
    for r in data.get("run") or []:
        if not (isinstance(r, list) and r and all(isinstance(x, str) for x in r)):
            raise ManifestError("%s: each \"run\" entry is a command as a list, e.g. [\"python\", \"ci/x.py\"]." % m)
    if not (d / "files").is_dir() and not data.get("delete"):
        raise ManifestError("%s has no files/ folder and nothing to delete: it would change nothing." % d)
    return data


class ManifestError(Exception):
    pass


def inside(repo: Path, rel: str) -> Path:
    """repo/rel, refusing anything outside the clone or inside .git."""
    if os.path.isabs(rel) or rel.replace("\\", "/").split("/")[0] in ("..", ".git"):
        raise ManifestError("Path %r must be relative to the repo and not inside .git." % rel)
    p = (repo / rel).resolve()
    if repo.resolve() not in p.parents:
        raise ManifestError("Path %r points outside the repo." % rel)
    return p


def apply_manifest(ui, repo: Path, d: Path, data):
    for rel in data.get("must_not_exist") or []:
        if inside(repo, rel).exists():
            raise ManifestError("%s is already on main. Rebase this change onto main." % rel)
    files = d / "files"
    n = 0
    if files.is_dir():
        for src in sorted(files.rglob("*")):
            if src.is_file() and src.name != ".DS_Store":
                rel = src.relative_to(files).as_posix()
                dest = inside(repo, rel)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dest)
                n += 1
    ui.info("Copied %d file(s) from %s/files" % (n, d.name))
    for rel in data.get("delete") or []:
        p = inside(repo, rel)
        if not p.exists():
            raise ManifestError("%s is listed under delete but is not in the repo." % rel)
        shutil.rmtree(p) if p.is_dir() else p.unlink()
        ui.info("Deleted %s" % rel)
    for cmd in data.get("run") or []:
        argv = [sys.executable if (i == 0 and c in ("python", "python3")) else c for i, c in enumerate(cmd)]
        ui.info("Running: %s" % " ".join(cmd))
        rc, _ = stream(ui, argv, repo)
        if rc:
            raise ManifestError("%s exited with %d (above)." % (" ".join(cmd), rc))


def run_apply_sh(app, repo: Path, d: Path):
    bash = find_bash()
    if not bash:
        app.ui.die("%s has an apply.sh, which needs bash." % d.name,
                   "On Windows, install Git for Windows (brings Git Bash): winget install Git.Git",
                   "Or convert the folder to ship.json + files/ (no bash needed).")
    env = dict(os.environ, DECKHAND_REPO=str(repo), DECKHAND_GITOPS_DIR=str(repo))
    rc, _ = stream(app.ui, [bash, str(d / "apply.sh")], repo, env, prefix="  | ")
    return rc


def pick_folder(app, want):
    u = app.ui
    ready = ready_folders(app.cfg)
    if want:
        p = Path(os.path.expanduser(want))
        if p.is_dir():
            return p.resolve()
        hits = [r for r in ready if want.lower() in r["dir"].name.lower()]
        if not hits:  # pushed before, but not merged yet: allowed when named, after a warning
            _, items = tidy.classify_staging(staging_root(app.cfg), Path(app.cfg.repo).name)
            hits = [dict(it, title=title_of(it["dir"])) for it in items
                    if it["state"] == "active" and pushed_record(it["dir"]) and want.lower() in it["dir"].name.lower()]
        if len(hits) == 1:
            return hits[0]["dir"]
        if not hits:
            u.die("No staging folder ready to ship matches '%s'." % want, "See them: deckhand ship --list")
        u.error("'%s' matches %d staging folders:" % (want, len(hits)))
        for r in hits:
            u._e("    %s" % r["dir"].name)
        u.hint("Use more of the name.")
        raise Abort(2)
    if not ready:
        u.info("Nothing is waiting to ship in %s." % staging_root(app.cfg))
        raise Abort(0)
    u.header("Ready to ship")
    for n, r in enumerate(ready, 1):
        u._e("  %s%2d%s  %-34s %s%s  %dd%s" % (u.CYN, n, u.R, r["dir"].name, r["title"] or "(no title)", u.D, r["days"], u.R))
    if not is_terminal(u.stdin):
        u.die("Picking needs a terminal.", "Name the folder: deckhand ship <name>")
    u.err.write("%s?%s Which one? %s[1-%d]%s " % (u.CYN + u.B, u.R, u.D, len(ready), u.R))
    u.err.flush()
    a = u.stdin.readline().strip()
    if not a.isdigit() or not 1 <= int(a) <= len(ready):
        u.info("Stopped. Nothing was shipped.")
        raise Abort(0)
    return ready[int(a) - 1]["dir"]


def list_ready(app):
    ready = ready_folders(app.cfg)
    if not ready:
        app.ui.info("Nothing is waiting to ship in %s." % staging_root(app.cfg))
        return 0
    from .. import render
    render.table(["Folder", "Title", "Kind", "Age"], [[r["dir"].name, r["title"] or "-",
                 "ship.json" if (r["dir"] / "ship.json").is_file() else "apply.sh", "%dd" % r["days"]] for r in ready])
    return 0
