"""Reads a fleetctl gitops repo for `deckhand drift` and `deckhand export`: which labels, reports,
policies and scripts each file names, and which folders its paths: globs pull in.

The repo has default.yml (global: labels, reports, policies, controls) and fleets/*.yml (one per
fleet, with name:). A list item is either inline (name: ...) or - path: / - paths: pointing at
more YAML (or, for scripts, at the script file). A section that a file leaves out is not managed
by gitops, so it is reported as such, never compared.
"""
from __future__ import annotations

import fnmatch
import glob
import os
from pathlib import Path

import yaml

KINDS = ("label", "report", "policy", "script")
UNASSIGNED = ("unassigned", "no team", "no-team")


class RepoError(Exception):
    pass


def _load(path):
    try:
        with open(path, "rb") as fh:
            return yaml.safe_load(fh)
    except (OSError, yaml.YAMLError) as e:
        raise RepoError("Cannot read %s: %s" % (path, str(e).split("\n")[0])) from e


def section_key(data, kind):
    """The key a file uses for kind, or None when the file leaves it out (gitops then leaves it alone).
    Reports are "queries" before Fleet 5; both are read."""
    if not isinstance(data, dict):
        return None
    if kind == "script":
        c = data.get("controls")
        return "controls.scripts" if isinstance(c, dict) and "scripts" in c else None
    keys = {"label": ("labels",), "report": ("reports", "queries"), "policy": ("policies",)}[kind]
    return next((k for k in keys if k in data), None)


def _section(data, key):
    if key == "controls.scripts":
        return data["controls"]["scripts"]
    return data.get(key)


def _names(items, src, kind, depth=0):
    """Names in a list of items, following path:/paths: (relative to the file that names them)."""
    out = []
    base = os.path.dirname(src)
    for item in items if isinstance(items, list) else ([items] if items else []):
        if not isinstance(item, dict):
            continue
        if isinstance(item.get("name"), str) and "path" not in item and "paths" not in item:
            out.append(item["name"])
            continue
        targets = []
        if isinstance(item.get("path"), str):
            targets.append(os.path.normpath(os.path.join(base, item["path"])))
        if isinstance(item.get("paths"), str):
            targets += sorted(glob.glob(os.path.join(base, item["paths"])))
        for t in targets:
            if kind == "script":
                out.append(os.path.basename(t))
            elif t.endswith((".yml", ".yaml")) and depth < 3:
                if not os.path.exists(t):
                    raise RepoError("path: %s points at nothing (in %s). Run deckhand check first." % (item.get("path"), src))
                out += _names(_load(t), t, kind, depth + 1)
    return out


def root_files(repo):
    """[(scope, fleet name or None, path)]: ("global", None, default.yml) and one per fleets/*.yml."""
    repo = Path(repo)
    d = repo / "default.yml"
    if not d.is_file():
        raise RepoError("No default.yml in %s: is that your gitops clone?" % repo)
    out = [("global", None, d)]
    for f in sorted(list((repo / "fleets").glob("*.yml")) + list((repo / "teams").glob("*.yml"))):
        data = _load(f) or {}
        name = data.get("name") if isinstance(data, dict) else None
        if not isinstance(name, str) or not name.strip():
            name = "Unassigned" if f.stem.lower() in ("unassigned", "no-team") else None
        if name:
            out.append(("fleet", name, f))
    return out


def names_in(path):
    """{kind: sorted names, or None when the file doesn't manage that kind}."""
    data = _load(path) or {}
    out = {}
    for kind in KINDS:
        key = section_key(data, kind)
        out[kind] = None if key is None else sorted(set(_names(_section(data, key), str(path), kind)))
    return out


def fleet_file(repo, fleet_name):
    """The file for a fleet (by its name: inside), or None."""
    want = fleet_name.strip().lower()
    for scope, name, path in root_files(repo):
        if scope == "fleet" and (name.lower() == want or (want in UNASSIGNED and name.lower() in UNASSIGNED)):
            return path
    return None


def globbed_by(repo, rel):
    """The repo files whose paths: globs would pull in repo-relative path rel (so a new file there
    would go live by itself). [(file, glob)]."""
    repo = Path(repo).resolve()
    target = (repo / rel).resolve().as_posix()
    hits = []
    for _, _, f in root_files(repo):
        for pat, src in _globs(_load(f), f):
            full = os.path.normpath(os.path.join(os.path.dirname(src), pat)).replace("\\", "/")
            if fnmatch.fnmatch(target, full):
                hits.append((str(Path(src).relative_to(repo)), pat))
    return hits


def _globs(node, src, depth=0):
    out = []
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "paths" and isinstance(v, str):
                out.append((v, str(src)))
            elif k == "path" and isinstance(v, str) and v.endswith((".yml", ".yaml")) and depth < 3:
                t = os.path.normpath(os.path.join(os.path.dirname(str(src)), v))
                if os.path.isfile(t):
                    out += _globs(_load(t), t, depth + 1)
            else:
                out += _globs(v, src, depth)
    elif isinstance(node, list):
        for x in node:
            out += _globs(x, src, depth)
    return out
