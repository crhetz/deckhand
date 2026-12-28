"""When deckhand run asks: a script that passes the read-only check (readonly.py) runs right after the
card, without a [y/N] and without a terminal; every other script asks, and no option skips that.
--yes only insists: it stops, before the card, unless the script is read-only. The card and the
question themselves are drawn in changes.py."""
from __future__ import annotations

from .. import endpoints as E
from .. import readonly
from ..api import FleetError

SEND_LIMIT = 10000  # characters; Fleet's UnsavedScriptMaxRuneLen (server/fleet/scripts.go). Saved scripts may be 500,000.


class RunGuard:
    def check_read_only(self, label, text, saved, hosts, insist=False):
        """Checks the script (a library script in every fleet it runs from) before the card. Returns
        (why, pinned). why: [] = read-only, runs without a question; else the reasons it asks.
        pinned: {fleet id: checked text} for a library script; run sends that exact text, so an edit
        made in Fleet between the check and the run can't slip through unchecked. A script that can't
        be read or sent that way is never taken as read-only. insist (--yes): stop instead of asking.
        Sets ro_how: what checked it, for the line that says it does not ask."""
        copies, why = ([(None, label, text)], []) if not saved else self.library_texts(saved, hosts)
        self.ro_how = ""
        for _tid, where, body in copies:
            _ok, reasons, self.ro_how = readonly.check_full(body, readonly.kind_of(saved or label))
            why += [("%s: %s" % (where, w)) if len(hosts) > 1 and saved else w for w in reasons]
        if saved and not why:
            why = ["%s: over %s characters, so deckhand can't send the checked text" % (where, format(SEND_LIMIT, ","))
                   for _tid, where, body in copies if len(body) > SEND_LIMIT]
        if why and insist:
            self.ui.usage_die("--yes is only for read-only scripts, and %s may change the PC. Nothing ran." % label,
                              *(some(why, 6) + ["Leave out --yes and answer the y/N. Why it isn't read-only: deckhand lint %s" % label]))
        return why, ({tid: body for tid, _where, body in copies} if saved and not why else {})

    def library_texts(self, name, hosts):
        """([(fleet id, fleet, text)], [what could not be read]) for the library script with this exact
        name in each of the hosts' fleets. A fleet without it stops the run."""
        out, unread = [], []
        for tid, tname in {x["team_id"]: x["team"] for x in hosts}.items():
            rows = self.get(E.scripts(tid), "Listing scripts in %s" % tname, label="Loading scripts in %s" % tname).get("scripts") or []
            sid = next((s.get("id") for s in rows if s.get("name") == name), None)
            if sid is None:
                self.ui.die("No script named '%s' in %s; nothing ran." % (name, tname), "List them: deckhand scripts --fleet \"%s\"" % tname)
            try:
                body = self.fleet.get(E.script_contents(sid), "Reading %s" % name, label="Reading %s in %s" % (name, tname))
            except FleetError as e:
                unread.append("%s: could not be read to check it (%s)" % (tname, e))
                continue
            if isinstance(body, str):
                out.append((tid, tname, body))
            else:
                unread.append("%s: Fleet did not send it as text, so it could not be checked" % tname)
        return out, unread


def kind_text(why):
    """The card's Kind line: whether it asks, and why."""
    return "may change the PC: %s" % "; ".join(some(why, 3)) if why else "read-only, runs without a question"


def some(items, n):
    return items[:n] + (["... and %d more" % (len(items) - n)] if len(items) > n else [])
