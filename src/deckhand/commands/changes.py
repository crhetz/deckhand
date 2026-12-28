"""The one safety path for everything that changes a PC: apply_change draws the card (always, even
with -q), stops for --dry-run, asks [y/N] (or, for a run of a read-only script, says it didn't
need to), carries out the action and writes the audit log (change.py). No other command module
shows a card or asks: a test checks that."""
from __future__ import annotations

import sys

from .. import change as C
from .. import render
from .. import endpoints as E


class ChangeCommands:
    def apply_change(self, ch, act):
        """ch: change.Change. act(): carries it out, calls ch.done(host, result, log) per host and
        returns the exit code. Returns that code, or 0 when nothing was done."""
        u = self.ui
        quiet, u.quiet = u.quiet, False   # the card is the safety check: it shows even with -q
        try:
            u._e("")
            u.header(ch.title)
            for kind, *rest in ch.lines:
                if kind == "kv":
                    u.kv(rest[0], rest[1])
                elif kind == "table":
                    with render.to_stream(sys.stderr, u.color_err):
                        render.table(rest[0], rest[1], flex=rest[2])
                else:
                    getattr(u, kind)(rest[0])
            if ch.undo:
                u.kv("Undo", "%s%s%s" % (u.D, ch.undo, u.R))
            if ch.check:
                u.kv("Check", "%s%s%s" % (u.D, ch.check, u.R))
            u.err.write("\n")
            if self.dry_stop():
                return 0
            ok = self.go_ahead(ch.question, ch.yes)
        finally:
            u.quiet = quiet
        if not ok:
            u.info(ch.stopped)
            return ch.stopped_rc
        rc = None
        try:
            rc = act()
            return rc
        except KeyboardInterrupt:
            rc = 130
            raise
        finally:
            self._audit(ch, rc)

    def go_ahead(self, question, yes):
        """The [y/N] after the card. For a read-only run (checked before the card) it says so plainly
        instead of asking; the line shows even with -q, and the run's log records it."""
        if not yes:
            return self.ui.confirm(question)
        how = getattr(self, "ro_how", "")
        self.ui.info("Read-only: running without a question%s." % (" (%s)" % how if how else ""))
        return True

    def dry_stop(self):
        """After the card: with --dry-run, say nothing was sent and stop (True). It never asks, so it
        also works without a terminal."""
        if getattr(self, "dry", False):
            self.ui.info("Dry run: that is what would happen. Nothing was sent to Fleet.")
            return True
        return False

    def _audit(self, ch, rc):
        try:
            C.record(self.cfg.log_dir, C.entries(ch, self._who(), rc))
        except OSError as e:
            self.ui.warn("Could not add this change to the audit log in %s: %s" % (self.cfg.log_dir, e))

    def _who(self):
        """The Fleet user making the change (/me), read once per command."""
        if getattr(self, "_who_cache", None) is None:
            st, b = self.fleet.call("GET", E.ME, timeout=20, label="Checking your user")
            usr = (b or {}).get("user") or {} if 200 <= st < 300 and isinstance(b, dict) else {}
            self._who_cache = usr.get("email") or usr.get("name") or "unknown (could not read /me, HTTP %03d)" % st
        return self._who_cache
