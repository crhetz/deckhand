"""deckhand gitops, text check: keeps people's names and AI-chat context out of what lands in the repo.

Checked before anything is pushed: the PR title and body (ship.json or `push "title"`), and every line
the change adds. Two kinds of words are flagged:
  - names from the private_names setting (comma-separated, e.g. "jdoe, Doe"). A name of 3 characters or
    fewer matches only as written (so "jd" does not hit "JD"); a longer one ignores case. A name inside a
    longer word, a host name (jd.example.com), DOMAIN\\user or a hyphenated label (jd-test) is not a hit.
  - built-in AI chat context: chat/assistant links, session ids, "as we discussed", "in this thread" and
    AI assistant names.
Nothing organization-specific is built in: the names come from your settings or your team file.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

BUILT_IN = (
    (r"https?://(?:claude\.ai|chatgpt\.com|chat\.openai\.com)/\S*", "AI chat link"),
    (r"\bsession_[0-9A-Za-z]{12,}\b", "chat session id"),
    (r"\b(?:in|from|per|see) (?:this|our|the|that) (?:chat|thread|conversation)\b", "chat context"),
    (r"\bas (?:we|you|I) (?:discussed|asked|agreed|decided)\b", "chat context"),
    (r"\b(?:Claude|ChatGPT)\b", "AI assistant name"),
)


@dataclass(frozen=True)
class Hit:
    where: str      # "PR title", "PR body" or a repo path
    line: int       # 1-based; for a file, the line number in the new file
    word: str       # what matched
    why: str        # "name" or the built-in rule's reason
    text: str       # the line, trimmed


def names_of(setting: str):
    """The private_names setting as a list, blanks and duplicates dropped, order kept."""
    out = []
    for n in (setting or "").split(","):
        n = n.strip()
        if n and n not in out:
            out.append(n)
    return out


def rules(names):
    """(compiled regex, reason) for each name, then the built-in rules."""
    out = []
    for n in names:
        flags = 0 if len(n) <= 3 else re.I
        out.append((re.compile(r"(?<![\w.\\/=$@'-])%s(?![\w\\/-]|\.\w)" % re.escape(n), flags), "name"))
    out += [(re.compile(p, re.I if why != "AI assistant name" else 0), why) for p, why in BUILT_IN]
    return out


def scan_text(text, where, rs, first_line=1):
    hits = []
    for i, line in enumerate((text or "").splitlines(), first_line):
        for rx, why in rs:
            m = rx.search(line)
            if m:
                hits.append(Hit(where, i, m.group(0), why, line.strip()[:140]))
                break
    return hits


def scan_pr(title, body, rs):
    return scan_text(title, "PR title", rs) + scan_text(body, "PR body", rs)


HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def scan_diff(diff, rs):
    """Hits in the lines a unified diff (git diff -U0) adds. Removed and unchanged lines are not checked."""
    hits, path, n = [], None, 0
    for line in (diff or "").splitlines():
        if line.startswith("+++ "):
            p = line[4:]
            path = None if p == "/dev/null" else (p[2:] if p.startswith("b/") else p)
        elif line.startswith("diff --git"):
            path = None  # until its +++ line; a binary file has none
        elif HUNK.match(line):
            n = int(HUNK.match(line).group(1))
        elif line.startswith("+") and path:
            hits += scan_text(line[1:], path, rs, n)
            n += 1
        elif line.startswith(" ") and path:
            n += 1
    return hits


def show(ui, hits, limit=40):
    for h in hits[:limit]:
        where = h.where if h.where.startswith("PR ") else "%s:%d" % (h.where, h.line)
        ui._e("    %s%s%s  %s\"%s\"%s (%s)  %s%s%s" % (ui.B, where, ui.R, ui.YEL, h.word, ui.R, h.why, ui.D, h.text, ui.R))
    if len(hits) > limit:
        ui._e("    ... and %d more" % (len(hits) - limit))
