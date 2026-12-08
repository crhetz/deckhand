"""Adds one `- path: ...` line to a section of a gitops YAML file, keeping its comments and layout.

Used by the staging folders that `deckhand export` writes (ship.json "run"):
    python -m deckhand.gitops.addpath <file> <section> <path>
section is labels, policies, reports (queries before Fleet 5 works too) or controls.scripts.
Refuses, and changes nothing, when the file leaves the section out: adding it would make gitops
manage (and delete) everything of that kind that the repo doesn't list.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import yaml


class AddPathError(Exception):
    pass


def _key_line(lines, key, indent, start=0, end=None):
    pat = re.compile(r"^%s%s:\s*(\[\s*\])?\s*(#.*)?$" % (re.escape(" " * indent), re.escape(key)))
    for i in range(start, len(lines) if end is None else end):
        if pat.match(lines[i].rstrip("\n")):
            return i
    return None


def _block_end(lines, i, indent):
    """First line after line i that is back at indent or less (a non-blank, non-comment line)."""
    for j in range(i + 1, len(lines)):
        s = lines[j]
        if s.strip() and not s.lstrip().startswith("#") and len(s) - len(s.lstrip()) <= indent and not s.lstrip().startswith("- "):
            return j
    return len(lines)


def add(text, section, path):
    lines = text.splitlines(keepends=True)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    keys = ("reports", "queries") if section in ("reports", "queries") else (section,)
    if section == "controls.scripts":
        c = _key_line(lines, "controls", 0)
        if c is None:
            raise AddPathError("The file has no controls: section.")
        end = _block_end(lines, c, 0)
        i = next((n for n in (_key_line(lines, "scripts", k, c + 1, end) for k in (2, 4)) if n is not None), None)
    else:
        i = next((n for n in (_key_line(lines, k, 0) for k in keys) if n is not None), None)
    if i is None:
        raise AddPathError("The file has no %s: section, so gitops leaves those alone today. Adding one would make "
                           "gitops delete every one the repo doesn't list. Add the section by hand if that's what you want." % section)
    key_indent = len(lines[i]) - len(lines[i].lstrip())
    m = re.match(r"^(\s*[\w.]+:)\s*\[\s*\]\s*(#.*)?$", lines[i].rstrip("\n"))
    if m:
        lines[i] = m.group(1) + (" " + m.group(2) if m.group(2) else "") + "\n"
    item_indent = None
    for j in range(i + 1, len(lines)):
        s = lines[j]
        if not s.strip() or s.lstrip().startswith("#"):
            continue
        if s.lstrip().startswith("- ") and len(s) - len(s.lstrip()) >= key_indent:
            item_indent = len(s) - len(s.lstrip())
        break
    if item_indent is None:
        item_indent = key_indent + 2
    want = "- path: %s" % path
    if any(x.strip() in (want, "- path: '%s'" % path, '- path: "%s"' % path) for x in lines):
        raise AddPathError("%s is already listed." % path)
    lines.insert(i + 1, " " * item_indent + want + "\n")
    out = "".join(lines)
    try:
        yaml.safe_load(out)
    except yaml.YAMLError as e:
        raise AddPathError("The file would not parse after adding the line: %s" % str(e).split("\n")[0]) from e
    return out


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 3:
        print("usage: python -m deckhand.gitops.addpath <file> <section> <path>", file=sys.stderr)
        return 2
    f, section, path = argv
    p = Path(f)
    try:
        p.write_text(add(p.read_text(encoding="utf-8"), section, path), encoding="utf-8")
    except (OSError, AddPathError) as e:
        print("Could not add %s to %s under %s: %s" % (path, f, section, e), file=sys.stderr)
        return 1
    print("Added '- path: %s' under %s in %s" % (path, section, f))
    return 0


if __name__ == "__main__":
    sys.exit(main())
