"""cancel: take queued work (scripts, installs, uninstalls) off a host's Fleet queue, after a card and a [y/N].

Fleet runs a host's scripts and installs one at a time, in its "upcoming activities" queue
(host page > Activity > Upcoming). Setup-experience items go first (priority 100), then work a
person started (10), then Fleet's own policy automations (0); oldest first within a priority.
The first item may already be handed to the PC. Fleet still cancels it, but a script or
install the PC has already started keeps running there until it ends or hits the script
timeout: Fleet has no way to stop it on the PC.
"""
from __future__ import annotations


from .. import endpoints as E
from .. import render
from .lookups import describe
from ..change import Change
from .targets import split_names

MAX = 500
KIND = {"ran_script": "Script", "installed_software": "Install", "uninstalled_software": "Uninstall",
        "installed_app_store_app": "App Store install"}


def item(a):
    """(kind, name) of one queued item: "Script", "Fix.ps1"."""
    what, name = describe(a)
    return KIND.get(a.get("type") or "", what), name


class CancelCommands:
    def c_cancel(self, args):
        opts, pos = self.parse(args)
        self.dry = bool(opts.get("--dry-run"))
        label, hfile = opts.get("--label", ""), opts.get("--hosts-file", "")
        idents = split_names(pos)
        if not idents and not label and not hfile:
            self.ui.usage_die("Which host?", "deckhand cancel <host>")
        if len(idents) > 1 or label or hfile:
            if opts.get("--list") or opts.get("--json"):
                self.ui.usage_die("--list and --json are for one host.", "Run: deckhand cancel --help")
            hosts, _ = self.gather_hosts(idents, label, hfile, verb="cancels on", same_os=False)
            return self._cancel_many(hosts, opts.get("--scripts-only"))
        u = self.ui
        h = self.resolve(idents[0])
        body = self.get(E.host_upcoming_activities(h["id"], per_page=MAX), "Reading %s's queue" % h["name"],
                        label="Reading what's queued on %s" % h["name"])
        queue = body.get("activities") or []
        more = (body.get("meta") or {}).get("has_next_results")
        picked = [a for a in queue if a.get("type") == "ran_script"] if opts.get("--scripts-only") else list(queue)
        if opts.get("--json"):
            self.out_json(picked, raw=picked)
            return 0
        rows = [self.queue_row(n, a, queue) for n, a in enumerate(picked, 1)]
        heads = ["#", "What", "Name", "Queued by", "Queued", "Note"]
        if opts.get("--list"):
            self.emit(heads, rows, opts, flex=2, footer="%d queued on %s" % (len(picked), h["name"]))
            return 0

        if not picked:
            rest = len(queue) - len(picked)
            u.ok("Nothing %squeued on %s.%s" % ("script " if opts.get("--scripts-only") else "", h["name"],
                                                 " (%d other item%s left alone.)" % (rest, "" if rest == 1 else "s") if rest else ""))
            return 0
        ch = Change("cancel", "%d queued item%s" % (len(picked), "" if len(picked) == 1 else "s"), "Cancel queued work on %s" % h["name"], [h],
                    "Cancel %s on %s?" % ("this item" if len(picked) == 1 else "these %d items" % len(picked), h["name"]),
                    stopped="Stopped. Nothing was canceled.", undo="none: run or install it again", check="deckhand cancel %s --list" % h["name"])
        ch.kv("Host", self.host_card_line())
        ch.table(heads, rows, 2)
        if more:
            ch.warn("Fleet has more than %d items queued; this cancels the first %d. Run it again for the rest." % (MAX, MAX))
        if picked[0] is queue[0]:
            ch.hint("#1 is first in line. If %s already started it, Fleet cancels it but it keeps running on the PC "
                   "until it ends (scripts stop at the script timeout)." % h["name"])
        def act():

            failed = self._cancel_items(h, picked, queue)
            ch.done(h, "canceled %d of %d" % (len(picked) - len(failed), len(picked)))

            st, b = self.fleet.call("GET", E.host_upcoming_activities(h["id"], per_page=MAX), label="Checking the queue again")
            if 200 <= st < 300:
                left = (b or {}).get("activities") or []
                if opts.get("--scripts-only"):
                    left = [a for a in left if a.get("type") == "ran_script"]
                if left:
                    u.warn("%d item%s still queued on %s (new, or not canceled): deckhand cancel %s --list" % (
                        len(left), "" if len(left) == 1 else "s", h["name"], h["name"]))
                else:
                    u.ok("%s's queue is clear%s." % (h["name"], " of scripts" if opts.get("--scripts-only") else ""))
            else:
                u.warn("Could not re-read the queue: %s" % self.fleet.explain("Checking the queue", st, b))
            return 1 if failed else 0
        return self.apply_change(ch, act)

    def _cancel_items(self, h, picked, queue):
        """Cancels the picked queue entries on h (last first) and says how each went. Returns the failed ones."""
        u = self.ui
        # Last first: canceling #1 first would let Fleet hand #2 to the PC before we get to it.
        done, gone, failed = [], [], []
        for n in range(len(picked), 0, -1):
            a = picked[n - 1]
            what, name = item(a)
            if not a.get("uuid"):   # without an id the DELETE would 404 and look like "already gone"
                failed.append((n, what, name, "Fleet's queue entry has no id, so it can't be canceled from here; cancel it on the host's page in Fleet"))
                continue
            st, b = self.fleet.call("DELETE", E.host_upcoming_activity(h["id"], a["uuid"]),
                                    label="Canceling %d of %d: %s" % (len(picked) - n + 1, len(picked), name))
            if 200 <= st < 300:
                done.append((n, what, name, a is queue[0]))
            elif st == 404:
                gone.append((n, what, name))
            else:
                failed.append((n, what, name, str(self.fleet.explain("Canceling %s" % name, st, b))))

        for n, what, name, first in sorted(done):
            u.ok("Canceled #%d %s %s %s" % (n, what.lower(), u.S["sep"], name))
            if first:
                u.hint("If %s had already started it, it is still running there; Fleet just won't wait for it." % h["name"])
        for n, what, name in sorted(gone):
            u.info("#%d %s %s %s finished or left the queue before it could be canceled." % (n, what.lower(), u.S["sep"], name))
        for n, what, name, why in sorted(failed):
            u.error("#%d %s %s %s was NOT canceled: %s" % (n, what.lower(), u.S["sep"], name, why))
        return failed

    def _cancel_many(self, hosts, scripts_only):
        """Several hosts: read every queue, one card with a line per host, one [y/N], cancel each."""
        u = self.ui
        work = []
        for h in hosts:
            body = self.get(E.host_upcoming_activities(h["id"], per_page=MAX), "Reading %s's queue" % h["name"],
                            label="Reading what's queued on %s" % h["name"])
            queue = body.get("activities") or []
            picked = [a for a in queue if a.get("type") == "ran_script"] if scripts_only else list(queue)
            work.append((h, picked, queue, (body.get("meta") or {}).get("has_next_results")))
        total = sum(len(w[1]) for w in work)
        if not total:
            u.ok("Nothing %squeued on these hosts." % ("script " if scripts_only else ""))
            return 0
        ch = Change("cancel", "%d queued item%s" % (total, "" if total == 1 else "s"),
                    "Cancel queued %s on %d hosts" % ("scripts" if scripts_only else "work", len(hosts)), [w[0] for w in work if w[1]],
                    "Cancel %d item%s on %d hosts?" % (total, "" if total == 1 else "s", sum(1 for w in work if w[1])),
                    stopped="Stopped. Nothing was canceled.", undo="none: run or install it again", check="deckhand cancel <host> --list")
        for h, picked, _queue, more in work:
            kinds = {}
            for a in picked:
                k = item(a)[0]
                kinds[k] = kinds.get(k, 0) + 1
            what = ", ".join("%d %s" % (n, k.lower()) for k, n in sorted(kinds.items())) or "nothing queued"
            ch.kv("", "%s%-20s%s %s%s%s" % (u.B, h["name"], u.R, u.D, what + (" (more than %d)" % MAX if more else ""), u.R))
        ch.hint("The first item on each host may already be running there; Fleet cancels it, but it keeps running until it ends.")
        def act():
            bad = 0
            for h, picked, queue, _ in work:
                if picked:
                    self.rule(h["name"])
                    failed = self._cancel_items(h, picked, queue)
                    bad += len(failed)
                    ch.done(h, "canceled %d of %d" % (len(picked) - len(failed), len(picked)))
            return 1 if bad else 0
        return self.apply_change(ch, act)

    def queue_row(self, n, a, queue):
        what, name = item(a)
        d = a.get("details") or {}
        who = "Fleet" if a.get("fleet_initiated") else (a.get("actor_full_name") or "-")
        note = []
        if a is queue[0]:
            note.append("first in line, may be running")
        if d.get("policy_name"):
            note.append("policy: %s" % d["policy_name"])
        return [str(n), what, name, who, render.ago(a.get("created_at") or ""), "; ".join(note) or "-"]
