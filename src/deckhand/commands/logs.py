"""deckhand logs: what deckhand saved in the log folder (runs, installs, moves, dry-runs, ship and push),
newest first. Reads files only; no Fleet call."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

_NAME = re.compile(r"^(?P<kind>[a-z]+)-(?:(?P<what>.+?)-)?(?P<ts>\d{8}-\d{6})(?:-\d+)?\.(?:txt|log|patch)$")
_RESULT = re.compile(r"^RESULT:\s*(.*)$", re.M)
_EXIT = re.compile(r"^# exit code (-?\d+)", re.M)


def read_logs(folder):
    """[{kind, what, when, file, script, result}] for every log file, newest first."""
    d = Path(folder)
    if not d.is_dir():
        return []
    rows = []
    for f in d.iterdir():
        m = _NAME.match(f.name)
        if not m or not f.is_file():
            continue
        when = datetime.strptime(m.group("ts"), "%Y%m%d-%H%M%S")
        script, result = "", ""
        if m.group("kind") in ("run", "install", "move"):
            try:
                text = f.read_text(encoding="utf-8", errors="replace")
            except OSError:
                text = ""
            first = text.split("\n", 1)[0]
            if first.startswith("# "):
                script = first[2:].split(" on ", 1)[0].split(" at ", 1)[0][:50]
            res = _RESULT.findall(text)
            ex = _EXIT.search(text)
            result = res[-1].strip()[:60] if res else ("exit %s" % ex.group(1) if ex else "")
        rows.append({"kind": m.group("kind"), "what": m.group("what") or "", "when": when.strftime("%Y-%m-%d %H:%M"),
                     "file": str(f), "script": script, "result": result, "_sort": when})
    rows.sort(key=lambda r: r["_sort"], reverse=True)
    for r in rows:
        del r["_sort"]
    return rows


class LogCommands:
    def c_logs(self, args):
        opts, pos = self.parse(args, max_pos=1)
        u = self.ui
        folder = self.cfg.log_dir
        if opts.get("--open"):
            return self._open_folder(folder)
        rows = read_logs(folder)
        if pos:
            want = pos[0].lower()
            rows = [r for r in rows if want in r["what"].lower() or want in r["script"].lower() or want == r["kind"]]
        limit = int(opts.get("--limit", "20"))
        if opts.get("--last"):
            if not rows:
                u.die("No log%s in %s." % (" for %s" % pos[0] if pos else "", folder))
            f = Path(rows[0]["file"])
            u.info("%s  %s(%s)%s" % (f, u.D, rows[0]["when"], u.R))
            self.out(f.read_text(encoding="utf-8", errors="replace").rstrip("\n"))
            return 0
        if opts.get("--json"):
            self.out(json.dumps(rows[:limit]))
            return 0
        if not rows:
            u.info("No logs%s in %s yet." % (" for %s" % pos[0] if pos else "", folder))
            return 4 if pos else 0
        self.emit(["When", "What", "Host / name", "Script", "Result"],
                  [[r["when"], r["kind"], r["what"] or "-", r["script"] or "-", r["result"] or "-"] for r in rows[:limit]],
                  opts, flex=3, footer="%d of %d logs in %s%s" % (min(limit, len(rows)), len(rows), folder,
                                                                 "; --limit shows more" if len(rows) > limit else ""))
        return 0

    def _open_folder(self, folder):
        if not os.path.isdir(folder):
            self.ui.die("No log folder yet: %s" % folder)
        try:
            if sys.platform == "win32":
                os.startfile(folder)   # noqa: S606 - opens Explorer on the user's own folder
            else:
                subprocess.run(["open" if sys.platform == "darwin" else "xdg-open", folder], check=False)
        except OSError as e:
            self.ui.die("Could not open %s: %s" % (folder, e))
        self.ui.ok("Opened %s" % folder)
        return 0
