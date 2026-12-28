"""`deckhand lint`: checks a script before it goes to a PC. Pure: text in, findings out.

  lint(text, name) -> Result   size, read-only verdict, header, and (for a diag) the PASS/FAIL format
  split(text, name, limit)     a diag cut into parts at its section calls, each under the limit
  strip(text, kind)            the script without comment lines and blank lines (here-strings kept)

Fleet runs at most 10,000 characters in an ad-hoc script and keeps the last 10,000 characters of
output. deckhand measures what it sends: the text with line endings as \\n.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import readonly

LIMIT = 10000      # Fleet's ad-hoc script limit
AIM = 9500         # leave room for small edits
_DIAG_NAME = re.compile(r"diag", re.I)
_SECTION = re.compile(r"^(?:[A-Za-z][\w-]*Section|Section|section|sec)\b(?!\s*[=(]\s*$)(?!.*\bfunction\b)", re.M)
_FUNC_DEF = re.compile(r"^\s*(?:function\s+\S+|[A-Za-z_]\w*\s*\(\)\s*\{?)", re.I)


@dataclass
class Result:
    name: str
    kind: str
    chars: int
    stripped: int
    read_only: bool
    reasons: list
    diag: bool
    checks: list = field(default_factory=list)   # (state, check, detail)

    @property
    def ok(self):
        return not any(s == "FAIL" for s, _, _ in self.checks)

    def as_dict(self):
        return {"name": self.name, "kind": self.kind, "chars": self.chars, "limit": LIMIT, "stripped_chars": self.stripped,
                "read_only": self.read_only, "reasons": self.reasons, "diag": self.diag, "ok": self.ok,
                "checks": [{"state": s, "check": c, "detail": d} for s, c, d in self.checks]}


def _normalize(text):
    return text.replace("\r\n", "\n").replace("\r", "\n")


def is_diag(name, text):
    """A diag: the name says diag, or its code (not a comment) prints a RESULT line."""
    return bool(_DIAG_NAME.search(name)) or "RESULT:" in "\n".join(_code_lines(text, readonly.kind_of(name)))


def lint(text, name):
    text = _normalize(text)
    kind = readonly.kind_of(name)
    ro, reasons, how = readonly.check_full(text, kind)
    diag = is_diag(name, text)
    r = Result(name, kind, len(text), len(strip(text, kind)), ro, reasons, diag)
    def c(state, check, detail):
        r.checks.append((state, check, detail))

    if not text.strip():
        c("FAIL", "not empty", "the script is empty")
        return r
    if r.chars > LIMIT:
        c("FAIL", "size", "%d characters; Fleet runs at most %d. Without comments and blank lines: %d%s" % (
            r.chars, LIMIT, r.stripped, " (fits)" if r.stripped <= LIMIT else ""))
    elif r.chars > AIM:
        c("WARN", "size", "%d characters, close to Fleet's %d (aim under %d)" % (r.chars, LIMIT, AIM))
    else:
        c("PASS", "size", "%d of %d characters" % (r.chars, LIMIT))

    if ro:
        c("PASS", "read-only", "a comment says read-only and everything it calls is on the read-only list")
    else:
        why = "; ".join(reasons[:4]) + (" (+%d more)" % (len(reasons) - 4) if len(reasons) > 4 else "")
        named = bool(_DIAG_NAME.search(name))   # a script named ...Diag must be read-only; others may change things
        c("FAIL" if named else "INFO", "read-only", ("a diag must be read-only: " if named else "changes the PC: ") + why)
    c("INFO", "checked with", how)

    lines = text.split("\n")
    first = lines[1] if lines[0].startswith("#!") and len(lines) > 1 else lines[0]
    if first.startswith("#") and len(first.lstrip("# ").strip()) > 3:
        c("PASS", "header", first.lstrip("# ").strip()[:70])
    else:
        c("WARN", "header", "the first line should be a comment: '# <name> - what it does'")

    if diag:
        code = "\n".join(_code_lines(text, kind))
        c("PASS" if "RESULT:" in code else "FAIL", "RESULT line",
          "prints RESULT:" if "RESULT:" in code else "no 'RESULT: PASS|FAIL ...' line; deckhand run reads it")
        has_states = all(re.search(r"\b%s\b" % s, code) for s in ("PASS", "FAIL"))
        c("PASS" if has_states else "WARN", "check lines",
          "PASS/FAIL lines" if has_states else "no PASS and FAIL check lines found")
        exits = re.search(r"\bexit\s+1\b", code)
        c("PASS" if exits else "WARN", "exit code", "exits 1 on FAIL" if exits else "no 'exit 1': a FAIL should end with exit 1")
        if r.chars > LIMIT and _sections(lines):
            c("INFO", "split", "it has %d sections; deckhand lint --split %s writes parts that fit" % (len(_sections(lines)), name))
    return r


def _code_lines(text, kind):
    """Code lines without comments (for the format checks)."""
    split = readonly._split_ps if kind == "ps1" else readonly._split_sh
    return split(text)[1]


# ---------------------------------------------------------------------------------------- strip
def strip(text, kind):
    """Drops comment lines and blank lines outside here-strings/heredocs. Keeps the first comment
    line (the header), `#!`, `#requires` and every line of code as it is."""
    text = _normalize(text)
    out, in_here, here_end, in_block = [], False, None, False
    for n, ln in enumerate(text.split("\n")):
        s = ln.strip()
        if in_here:
            out.append(ln)
            if (kind == "ps1" and ln.startswith(here_end)) or (kind == "sh" and s == here_end):
                in_here = False
            continue
        if in_block:
            if "#>" in ln:
                in_block = False
                rest = ln.split("#>", 1)[1]
                if rest.strip():
                    out.append(rest)
            continue
        if kind == "ps1" and s.startswith("<#"):
            if "#>" not in s:
                in_block = True
            continue
        keep_comment = n == 0 or s.startswith("#!") or s.lower().startswith("#requires")
        if not s or (s.startswith("#") and not keep_comment):
            continue
        out.append(ln.rstrip())
        if kind == "ps1" and re.search(r"@[\"']\s*$", ln):
            in_here, here_end = True, ln.rstrip()[-1] + "@"
        elif kind == "sh":
            m = re.search(r"<<-?\s*['\"]?(\w+)['\"]?", ln)
            if m:
                in_here, here_end = True, m.group(1)
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------------------------------- split
class SplitError(Exception):
    pass


def _sections(lines):
    return [i for i, ln in enumerate(lines) if _SECTION.match(ln) and not _FUNC_DEF.match(ln)]


def _epilogue_start(lines, after):
    """Where the closing block (tally and RESULT line) starts: the comment or blank line just
    before the first RESULT line after `after`, at most 10 lines back."""
    res = next((i for i in range(after, len(lines)) if "RESULT" in lines[i] and not lines[i].lstrip().startswith("#")), None)
    if res is None:
        raise SplitError("no RESULT line after the last section; --split keeps the RESULT block in every part")
    for i in range(res - 1, max(after, res - 10), -1):
        if lines[i].lstrip().startswith("#"):
            return i
    for i in range(res - 1, max(after, res - 10), -1):
        if not lines[i].strip():
            return i + 1
    return res


def split(text, name, limit=AIM):
    """[(file name, text)] parts of a diag, cut at its section calls: each part is the setup code
    (everything before the first section) + some sections + the RESULT block, under `limit`.
    The first line of each part names it. SplitError when the script has no sections, no RESULT
    block, or one section is too big on its own."""
    text = _normalize(text)
    lines = text.rstrip("\n").split("\n")
    secs = _sections(lines)
    if len(secs) < 2:
        raise SplitError("it needs at least two section calls at the start of a line (for example Out-Section 'Title')")
    end = _epilogue_start(lines, secs[-1])
    head, tail = lines[:secs[0]], lines[end:]
    blocks = [lines[a:b] for a, b in zip(secs, secs[1:] + [end])]
    base = len("\n".join(head + tail)) + 120   # + the part line
    if base >= limit:
        raise SplitError("the setup code and RESULT block alone are %d characters" % base)
    groups, cur, size = [], [], base
    for b in blocks:
        n = len("\n".join(b)) + 1
        if base + n > limit:
            raise SplitError("one section is too big on its own: %s" % b[0].strip()[:60])
        if cur and size + n > limit:
            groups.append(cur)
            cur, size = [], base
        cur.append(b)
        size += n
    groups.append(cur)
    stem, ext = (name.rsplit(".", 1) + [""])[:2]
    stem = stem.rsplit("/", 1)[-1]
    out = []
    for k, g in enumerate(groups, 1):
        titles = ", ".join(_title(b[0]) for b in g)
        first = head[0] if head and head[0].startswith("#") else ""
        h = head[1:] if first else head
        top = ["%s (part %d of %d: %s)" % (first or "# " + stem, k, len(groups), titles)]
        body = top + h + [ln for b in g for ln in b] + tail
        out.append(("%s-part%d.%s" % (stem, k, ext), "\n".join(body) + "\n"))
    return out


def _title(line):
    m = re.search(r"['\"](.+?)['\"]", line)
    return (m.group(1) if m else line.split(None, 1)[-1]).strip()[:40]
