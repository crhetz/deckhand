"""Which script a name means, for deckhand run: the right one first time where the name allows it.

Rules, strongest first (each only when it leaves exactly one script):
  1. exact: the whole file name, with or without .ps1/.sh, ignoring case, spaces, - and _
  2. main script: the name plus only a verb in front (Get-, Test-, Invoke-, Show-, any prefix) and
     nothing after it but "Diag" (setuprecorder -> Get-XSetupRecorderDiag, not ...SetupRecorderStop)
  3. the only read-only script among the matches
  4. the script picked from the list the last time this same name matched several
Else a list, best first (main scripts, then read-only, then the rest), Enter = 1.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

MAIN_SUFFIXES = ("", "diag")
PICKS_FILE = "run-picks.json"


def norm(s):
    """Lower case, no .ps1/.sh, letters and digits only: 'Get-Setup_Recorder.ps1' -> 'getsetuprecorder'."""
    s = re.sub(r"\.(ps1|sh)$", "", (s or "").strip(), flags=re.I)
    return re.sub(r"[^a-z0-9]", "", s.lower())


def matches(items, want):
    """Every item whose normalized name contains the normalized want."""
    w = norm(want)
    return [x for x in items if w and w in norm(x.get("name"))] if w else []


def is_main(item, want):
    """The name ends with want, or want + 'Diag': the script that is just about that thing."""
    n, w = norm(item.get("name")), norm(want)
    return any(n.endswith(w + s) for s in MAIN_SUFFIXES)


def is_readonly(item):
    return item.get("kind") == "read-only"


def ordered(hits, want):
    """Best first: main scripts, then read-only ones, then by name."""
    return sorted(hits, key=lambda x: (not is_main(x, want), not is_readonly(x), x.get("name", "").lower()))


def choose(hits, want, remembered=""):
    """(item, why) when one script is clearly meant, else (None, ""). hits come from matches()."""
    if len(hits) == 1:
        return hits[0], ""
    w = norm(want)
    for why, test in (("exact name", lambda x: norm(x.get("name")) == w),
                      ("main script", lambda x: is_main(x, want)),
                      ("the only read-only one", is_readonly)):
        one = [x for x in hits if test(x)]
        if len(one) == 1:
            return one[0], why
        if len(one) > 1 and why == "main script":
            hits = one   # several main scripts: the read-only rule and the last pick look only at them
    if remembered:
        one = [x for x in hits if x.get("name") == remembered]
        if one:
            return one[0], "your last pick for '%s'" % want
    return None, ""


def suggest(items, want, n=3):
    """Names close to a want that matched nothing (a typo), best first."""
    import difflib
    w = norm(want)
    names = {norm(x.get("name")): x.get("name") for x in items}
    close = difflib.get_close_matches(w, list(names), n=n, cutoff=0.6)
    if not close:   # a typo in a long name: compare with the part of each name of the same length
        scored = []
        for k, v in names.items():
            best = max((difflib.SequenceMatcher(None, w, k[i:i + len(w)]).ratio() for i in range(max(1, len(k) - len(w) + 1))), default=0)
            if best >= 0.8:
                scored.append((-best, v))
        return [v for _, v in sorted(scored)[:n]]
    return [names[c] for c in close]


class Picks:
    """The last script picked from a list for each name, in <cache_dir>/run-picks.json. Losing the file
    only means the list shows again."""

    def __init__(self, cache_dir):
        self.path = Path(os.path.expanduser(cache_dir or ".")) / PICKS_FILE

    def _load(self):
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def get(self, want):
        return str(self._load().get(norm(want)) or "")

    def put(self, want, name):
        d = self._load()
        d[norm(want)] = name
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(d, indent=1, sort_keys=True), encoding="utf-8")
        except OSError:
            pass   # a read-only cache folder costs one more pick next time, nothing else
