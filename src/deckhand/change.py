"""A change to PCs (run, install, cancel, move), and the audit log every change writes.

A command builds a Change (who it touches, what it does, the card's lines, the question) and hands it,
with the action, to apply_change (commands/changes.py). That is the only place that shows the card and
asks [y/N]. After the action, one JSON line per host goes to <log_dir>/changes-YYYYMM.jsonl:
  {"when", "who", "via", "action", "target", "host", "host_id", "serial", "result", "log", "deckhand"}
The support desk (supportjobs.py) writes the same lines, with via "serve" and also {"run", "state",
"item", "kind", "secs"}: one when a run starts and one when it ends, so a run cut short leaves a trace.
fold() makes one row of the two."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import __version__


@dataclass
class Change:
    action: str                 # run, install, cancel, move
    target: str                 # the script, package, fleet or queue items
    title: str                  # the card's header
    hosts: list                 # host dicts (api.host_card)
    question: str               # the [y/N] question
    stopped: str = "Stopped. Nothing ran."
    stopped_rc: int = 0         # the exit code after a no
    yes: bool = False           # a run of a script that passed the read-only check: no question asked
    undo: str = ""              # how to undo it, on the card
    check: str = ""             # how to check it afterwards, on the card
    lines: list = field(default_factory=list)
    results: dict = field(default_factory=dict)

    # the card's lines, drawn by apply_change in this order
    def kv(self, key, value):
        self.lines.append(("kv", key, value))

    def warn(self, text):
        self.lines.append(("warn", text))

    def info(self, text):
        self.lines.append(("info", text))

    def hint(self, text):
        self.lines.append(("hint", text))

    def table(self, heads, rows, flex=None):
        self.lines.append(("table", heads, rows, flex))

    def done(self, h, result, log=None):
        """What happened on host h (for the audit log); h = {} for a change that names no host."""
        self.results[h.get("id")] = (str(result), str(log) if log else "")


def file_for(log_dir, when=None):
    return Path(log_dir) / ("changes-%s.jsonl" % (when or datetime.now()).strftime("%Y%m"))


def entries(ch, who, rc, via="cli", extra=None):
    """One audit entry per host of a change that was carried out; one without a host when it named none
    (fx). A host with no result recorded says why (cancelled or stopped by an error), never nothing.
    extra: more fields (the support desk's run id and state)."""
    now = datetime.now().isoformat(timespec="seconds")
    out = []
    for h in ch.hosts or [{}]:
        result, log = ch.results.get(h.get("id"), ("cancelled (Ctrl+C) before a result" if rc == 130 else "no result: stopped by an error", ""))
        out.append({"when": now, "who": who, "via": via, "action": ch.action, "target": ch.target, "host": h.get("name"),
                    "host_id": h.get("id"), "serial": h.get("serial") or "", "result": result, "log": log, "asked": not ch.yes,
                    "deckhand": __version__, **(extra or {})})
    return out


def record(log_dir, rows):
    """Appends audit entries. Raises OSError when the file can't be written (the caller says so)."""
    if not rows:
        return None
    f = file_for(log_dir)
    f.parent.mkdir(parents=True, exist_ok=True)
    with open(f, "a", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return f


def fold(rows):
    """Newest-first entries with a finished desk run's start line left out; a start line that stays is a
    run still going, or one cut short."""
    ended = {r["run"] for r in rows if r.get("run") and r.get("state") != "started"}
    return [r for r in rows if not (r.get("state") == "started" and r.get("run") in ended)]


def read(log_dir):
    """Every audit entry in the log folder, newest first. Lines that are not JSON are skipped and counted."""
    d = Path(log_dir)
    rows, bad = [], 0
    if not d.is_dir():
        return rows, bad
    for f in sorted(d.glob("changes-*.jsonl")):
        for ln in f.read_text(encoding="utf-8", errors="replace").splitlines():
            if not ln.strip():
                continue
            try:
                r = json.loads(ln)
            except ValueError:
                bad += 1
                continue
            if isinstance(r, dict):
                rows.append(r)
    rows.sort(key=lambda r: r.get("when") or "", reverse=True)
    return rows, bad
