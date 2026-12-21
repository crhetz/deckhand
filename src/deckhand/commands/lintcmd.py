"""deckhand lint: check a script before it goes to a PC (no Fleet call, changes nothing on a PC).
--split and --strip write new files next to the script (never over an existing file)."""
from __future__ import annotations

import json
import os
from pathlib import Path

from .. import lint


class LintCommands:
    def c_lint(self, args):
        opts, pos = self.parse(args)
        u = self.ui
        if not pos:
            u.usage_die("Which script?", "deckhand lint <file.ps1|file.sh|name in the diag folder>")
        if (opts.get("--split") or opts.get("--strip")) and len(pos) > 1:
            u.usage_die("--split and --strip take one script.", "Run: deckhand lint --help")
        if opts.get("--split") and opts.get("--strip"):
            u.usage_die("Use --split or --strip, not both.", "Run: deckhand lint --help")
        files = [self._lint_file(p) for p in pos]
        if opts.get("--split"):
            return self._lint_write(files[0], "split", opts.get("--out"))
        if opts.get("--strip"):
            return self._lint_write(files[0], "strip", opts.get("--out"))
        results = []
        for f in files:
            results.append(lint.lint(f.read_text(encoding="utf-8-sig", errors="replace"), f.name))
        if opts.get("--json"):
            self.out(json.dumps([r.as_dict() for r in results] if len(results) > 1 else results[0].as_dict()))
            return 0 if all(r.ok for r in results) else 1
        for f, r in zip(files, results):
            self._lint_print(f, r)
        return 0 if all(r.ok for r in results) else 1

    def _lint_file(self, want):
        """A path, or a name in the diag folder (with or without .ps1/.sh)."""
        p = Path(os.path.expanduser(want))
        if p.is_file():
            return p
        d = Path(self.cfg.diag_dir)
        for cand in (d / want, d / (want + ".ps1"), d / (want + ".sh")):
            if cand.is_file():
                return cand
        self.ui.die("No script %s" % want, "Give a .ps1/.sh path, or a file name in %s." % self.cfg.diag_dir)

    def _lint_print(self, f, r):
        u = self.ui
        u.header("lint %s  %s%s%s" % (f.name, u.D, "diag" if r.diag else "script", u.R))
        for state, check, detail in r.checks:
            self.out("  %-4s  %-14s %s" % (state, check, detail))
        n = {s: sum(1 for x, _, _ in r.checks if x == s) for s in ("PASS", "FAIL", "WARN")}
        failing = [c for s, c, _ in r.checks if s == "FAIL"]
        self.out("RESULT: %s  %d pass, %d fail, %d warn%s" % ("PASS" if r.ok else "FAIL", n["PASS"], n["FAIL"], n["WARN"],
                                                              "  (failing: %s)" % ", ".join(failing) if failing else ""))

    def _lint_write(self, f, how, out_dir):
        u = self.ui
        text = f.read_text(encoding="utf-8-sig", errors="replace")
        dest = Path(os.path.expanduser(out_dir)) if out_dir else f.parent
        if how == "split":
            try:
                parts = lint.split(text, f.name)
            except lint.SplitError as e:
                u.die("Could not split %s: %s." % (f.name, e),
                      "Trim it instead, or try: deckhand lint --strip %s" % f.name)
        else:
            stem, ext = f.name.rsplit(".", 1)
            parts = [("%s-stripped.%s" % (stem, ext), lint.strip(text, lint.readonly.kind_of(f.name)))]
        targets = [(dest / n, t) for n, t in parts]
        there = [str(p) for p, _ in targets if p.exists()]
        if there:
            u.die("Already there, so nothing was written: %s" % ", ".join(there), "Move or delete them first.")
        dest.mkdir(parents=True, exist_ok=True)
        for p, t in targets:
            p.write_text(t, encoding="utf-8")
        bad = 0
        for p, t in targets:
            r = lint.lint(t, p.name)
            bad += not r.ok
            mark = u.ok if r.ok else u.warn
            mark("%s  %d characters%s" % (p, len(t), "" if r.ok else ": " + "; ".join(c for s, c, _ in r.checks if s == "FAIL")))
        if how == "split":
            u.hint("Each part repeats the setup code and the RESULT block. Run them one after another: deckhand run <host> %s" % targets[0][0].stem)
        return 1 if bad else 0
