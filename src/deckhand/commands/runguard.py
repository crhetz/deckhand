"""The --yes gate of deckhand run: it may skip the [y/N] only for a script that passes the
read-only check (readonly.py), and it says so on screen and in the run's log."""
from __future__ import annotations

from .. import endpoints as E
from .. import readonly


SEND_LIMIT = 10000  # characters; Fleet's UnsavedScriptMaxRuneLen (server/fleet/scripts.go). Saved scripts may be 500,000.


class RunGuard:
    def must_be_read_only(self, label, text, saved, hosts):
        """--yes is only for read-only scripts (readonly.check). A library script is checked in every
        fleet it runs from. Stops, naming the reasons, when it is not; nothing has run yet.
        Returns {fleet id: checked text} for a library script ({} for a file): run sends that exact
        text, so an edit made in Fleet between the check and the run can't slip through unchecked."""
        copies = [(None, label, text)] if not saved else self.library_texts(saved, hosts)
        reasons = []
        for _tid, where, body in copies:
            ok, why = readonly.check(body, readonly.kind_of(saved or label))
            reasons += [("%s: %s" % (where, w)) if saved and len(copies) > 1 else w for w in why]
        if reasons:
            shown = reasons[:6] + (["... and %d more" % (len(reasons) - 6)] if len(reasons) > 6 else [])
            self.ui.usage_die("--yes is only for read-only scripts, and %s may change the PC. Nothing ran." % label,
                              *(shown + ["Leave out --yes and answer the y/N, or mark a real diagnostic read-only in a comment."]))
        if not saved:
            return {}
        big = [where for _tid, where, body in copies if len(body) > SEND_LIMIT]
        if big:
            self.ui.usage_die("--yes sends the checked text of %s, and it is over Fleet's %s-character limit for that (%s). Nothing ran."
                              % (label, format(SEND_LIMIT, ","), ", ".join(big)),
                              "Leave out --yes and answer the y/N: Fleet then runs its saved copy by name.")
        return {tid: body for tid, _where, body in copies}

    def library_texts(self, name, hosts):
        """[(fleet id, fleet, text)] of the library script with this exact name in each of the hosts' fleets."""
        out = []
        for tid, tname in {x["team_id"]: x["team"] for x in hosts}.items():
            rows = self.get(E.scripts(tid), "Listing scripts in %s" % tname, label="Loading scripts in %s" % tname).get("scripts") or []
            sid = next((s.get("id") for s in rows if s.get("name") == name), None)
            if sid is None:
                self.ui.die("No script named '%s' in %s; nothing ran." % (name, tname), "List them: deckhand scripts --fleet \"%s\"" % tname)
            body = self.get(E.script_contents(sid), "Reading %s" % name, label="Reading %s in %s" % (name, tname))
            if not isinstance(body, str):
                self.ui.die("Fleet did not send %s (%s) as text, so it can't be checked for --yes." % (name, tname),
                            "Leave out --yes and answer the y/N.")
            out.append((tid, tname, body))
        return out

    def go_ahead(self, question, yes):
        """The [y/N] after the card. With --yes (checked read-only before the card) it says so plainly
        instead of asking; the line shows even with -q, and the run's log records it."""
        if not yes:
            return self.ui.confirm(question)
        self.ui.warn("Confirmation skipped (--yes): the script passed the read-only check.")
        return True
