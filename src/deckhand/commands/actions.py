"""Commands that change a PC, always after a card and a [y/N]: install, move (refetch only asks for fresh data).
(run is in run.py.)"""
from __future__ import annotations

import time
from datetime import datetime

from .. import render
from .. import endpoints as E
from ..api import FleetError
from ..ui import duration
from ..change import Change
from .targets import MAX_HOSTS as MOVE_MAX, split_names   # bigger moves belong on Fleet's Hosts page

SHOW_HOSTS = 15     # hosts listed on a card


class ActionCommands:
    # ======================================================================== refetch
    def c_refetch(self, args):
        opts, pos = self.parse(args)
        if len(pos) > 1:
            self.ui.usage_die("One host at a time.", "Run: deckhand refetch --help")
        ident, wait = (pos or [""])[0], not opts.get("--no-wait")
        if not ident:
            self.ui.usage_die("Which host?", "deckhand refetch <host>")
        h = self.resolve(ident)
        self.fleet.post(E.host_refetch(h["id"]), "Asking %s to refetch" % h["name"], timeout=30,
                        label="Asking %s for fresh data" % h["name"])
        self.ui.ok("Asked %s to send fresh data." % h["name"])
        if h["status"] != "online":
            self.ui.info("%s is %s. It sends fresh data when it comes back online." % (h["name"], h["status"]))
            return 0
        if not wait:
            self.ui.hint("Check in a minute: deckhand host %s" % h["name"])
            return 0
        t0 = time.time()

        def poll():
            while True:
                time.sleep(5)
                st, body = self.fleet.call("GET", E.host(h["id"]), timeout=30)
                if not 200 <= st < 300:
                    raise self.fleet.explain("Checking on %s" % h["name"], st, body)
                if not ((body or {}).get("host") or {}).get("refetch_requested"):
                    return True
                if time.time() - t0 >= 180:
                    return False

        try:
            done = self.ui.spin("Waiting for %s to report back" % h["name"], poll)
        except FleetError as e:
            self.fail(e)
        except KeyboardInterrupt:
            self.ui.warn("Cancelled. Stopped waiting. The refetch is still requested in Fleet.")
            return 130
        if done:
            self.ui.ok("%s reported back in %s %s%s see it: deckhand host %s%s" % (
                h["name"], duration(int(time.time() - t0)), self.ui.D, self.ui.S["sep"], h["name"], self.ui.R))
            return 0
        self.ui.warn("%s has not reported back after 3 minutes." % h["name"])
        self.ui.hint("The refetch stays requested; it happens at the host's next check-in.")
        return 4

    # ======================================================================== install
    def c_install(self, args):
        opts, pos = self.parse(args)
        self.dry = bool(opts.get("--dry-run"))
        label, hfile = opts.get("--label", ""), opts.get("--hosts-file", "")
        if label or hfile:   # the hosts come from the label/file, so every word is the package
            idents, pkg = [], " ".join(pos)
        else:                # first word: one host, or several joined with commas
            idents, pkg = split_names(pos[:1]), " ".join(pos[1:])
        ident = idents[0] if len(idents) == 1 and not (label or hfile) else ""
        list_, js, wait, tmin = opts.get("--list"), opts.get("--json"), not opts.get("--no-wait"), opts.get("--timeout", "15")
        if not tmin.isdigit() or tmin == "0":
            self.ui.usage_die("--timeout takes minutes, for example 15.", "Run: deckhand install --help")
        if js and pkg:
            self.ui.usage_die("--json goes with --list, not with an install.", "Run: deckhand install --help")
        if len(idents) > 1 or label or hfile:
            if list_ or js:
                self.ui.usage_die("--list and --json are for one host.", "Run: deckhand install --help")
            if not pkg:
                self.ui.usage_die("Which package?", "deckhand install A,B <package>   or   deckhand install --label <label> <package>")
            return self._install_many(self.gather_hosts(idents, label, hfile, verb="installs on", same_os=False)[0], pkg)
        if not ident:
            self.ui.usage_die("Which host?", "deckhand install <host> <package>   or   deckhand install <host> --list")
        u = self.ui
        h = self.resolve(ident)
        sw_path = E.host_software(h["id"])
        body = self.get(sw_path, "Listing software for %s" % h["name"], label="Loading what %s can install" % h["name"])
        if js:
            self.out_json(body, raw=body)
            return 0
        if list_ or not pkg:
            u.header("Software %s can install" % h["name"])
            render.cmd_hostsw_table(body)
            if not pkg and not list_:
                u.hint("Install one: deckhand install %s \"<name>\"" % h["name"])
            return 0
        pick = _pick_package(body.get("software") or [], pkg)
        if not pick:
            u.die("Fleet offers no package called '%s' to %s." % (pkg, h["name"]),
                  "See what it can install: deckhand install %s --list" % h["name"],
                  "The package must be in the host's fleet (%s)." % h["team"])
        if len(pick) > 1:
            u.die("'%s' matches several packages: %s" % (pkg, ", ".join(sorted(render._sw_name(t) for t in pick))), "Use the full name in quotes.")
        t = pick[0]
        p = render._sw_pkg(t)
        tid, name, ver, st, file = t.get("id"), render._sw_name(t), p.get("version") or "", t.get("status") or "-", p.get("name") or p.get("app_store_id") or ""
        old = (p.get("last_install") or {}).get("install_uuid") or "-"

        ch = Change("install", name, "Install %s on %s" % (name, h["name"]), [h], "Install %s on %s now?" % (name, h["name"]),
                    stopped="Stopped. Nothing was installed.", undo="uninstall it from the host's Software tab in Fleet",
                    check="deckhand install %s --list" % h["name"])
        now = {"installed": "%sinstalled%s %s(installs again)%s" % (u.GRN, u.R, u.D, u.R),
               "pending_install": "%salready pending%s" % (u.YEL, u.R),
               "failed_install": "%slast install failed%s" % (u.RED, u.R)}.get(st, "%snot installed%s" % (u.D, u.R))
        ch.kv("Host", self.host_card_line())
        ch.kv("Package", "%s  %s%s%s%s" % (name, u.D, ver, (" %s %s" % (u.S["sep"], file)) if file else "", u.R))
        ch.kv("Now", now)
        ch.kv("Runs as", "SYSTEM (the package's install script)" if h["platform"] == "windows" else "root (the package's install script)")
        if h["status"] != "online":
            ch.warn("%s is %s. It installs when it comes back online." % (h["name"], h["status"]))
        if st == "pending_install":
            ch.warn("An install of %s is already pending on %s." % (name, h["name"]))
        def act():
            self.fleet.post(E.host_software_install(h["id"], tid), "Installing %s on %s" % (name, h["name"]),
                            label="Asking Fleet to install %s" % name)
            u.ok("Queued in Fleet.")
            ch.done(h, "queued")
            if not wait or h["status"] != "online":
                u.hint("Check on it: deckhand install %s --list" % h["name"])
                return 0
            t0, maxs = time.time(), int(tmin) * 60

            def poll():
                while True:
                    time.sleep(5)
                    s, b = self.fleet.call("GET", sw_path, timeout=30)
                    if not 200 <= s < 300:
                        raise self.fleet.explain("Checking the install on %s" % h["name"], s, b)
                    for x in (b or {}).get("software") or []:
                        if x.get("id") == tid:
                            stt = x.get("status") or "-"
                            uuid = (render._sw_pkg(x).get("last_install") or {}).get("install_uuid") or "-"
                            if stt in ("installed", "failed_install") and uuid != old:
                                return stt, uuid
                    if time.time() - t0 >= maxs:
                        return None

            try:
                res = u.spin("Installing on %s %s(waiting for the host, up to %s min)%s" % (h["name"], u.D, tmin, u.R), poll)
            except FleetError as e:
                self.fail(e)
            except KeyboardInterrupt:
                u.warn("Cancelled. Stopped waiting. The install stays queued in Fleet: deckhand install %s --list" % h["name"])
                ch.done(h, "queued; stopped waiting (Ctrl+C)")
                return 130
            secs = int(time.time() - t0)
            if res is None:
                u.warn("%s is still pending on %s after %s minutes." % (name, h["name"], tmin))
                u.hint("It keeps going in Fleet. Check later: deckhand install %s --list" % h["name"])
                ch.done(h, "queued; still pending after %s min" % tmin)
                return 4
            fst, uuid = res
            out = ""
            s, b = (0, None) if uuid == "-" else self.fleet.call("GET", E.software_install_result(uuid), timeout=30,
                                                                label="Getting the install output")
            if 200 <= s < 300:
                r = (b or {}).get("results") or {}
                parts = []
                for lbl, key in (("Pre-install check", "pre_install_query_output"), ("Install script", "output"),
                                 ("Post-install script", "post_install_script_output")):
                    o = (r.get(key) or "").rstrip()
                    if o:
                        parts.append("# " + lbl + "\n" + o)
                out = "\n\n".join(parts)
            else:
                u.warn("Could not read the install output (HTTP %s). It is on the host's Activity tab: %s" % (
                    "%03d" % s if s else "?", self.cfg.host_url(h["id"])))
            logf = self.log_file("install", h["name"])
            if logf:
                try:
                    logf.write_text("# %s on %s (id %s, fleet %s) at %s\n# status %s, install %s\n\n%s\n" % (
                        name, h["name"], h["id"], h["team"], datetime.now().strftime("%Y-%m-%d %H:%M:%S"), fst, uuid, out), encoding="utf-8")
                except OSError:
                    logf = None
            self.rule("install output")
            if out:
                self.out(out)
            else:
                u.dim("(no output)")
            self.rule()
            if fst == "installed":
                u.ok("Installed %s in %s" % (name, duration(secs)))
            else:
                u._e("%s%s%s %s did not install%s" % (u.RED, u.S["err"], u.R + u.B, name, u.R))
            if logf:
                u.dim("  Saved: %s" % logf)
            ch.done(h, fst, logf)
            return 0 if fst == "installed" else 1
        return self.apply_change(ch, act)

    def _install_many(self, hosts, pkg):
        """One package on several hosts: each host's own offer is checked, one card, one [y/N], then
        each install is queued (no waiting: check one with deckhand install <host> --list)."""
        u = self.ui
        plan, left_out = [], []
        for h in hosts:
            body = self.get(E.host_software(h["id"]), "Listing software for %s" % h["name"], label="Checking %s" % h["name"])
            pick = _pick_package(body.get("software") or [], pkg)
            if len(pick) == 1:
                plan.append((h, pick[0]))
            else:
                left_out.append((h, "no package called '%s' in %s" % (pkg, h["team"]) if not pick else
                                 "'%s' matches several: %s" % (pkg, ", ".join(sorted(render._sw_name(t) for t in pick)))))
        if not plan:
            u.die("None of the %d hosts can install '%s'." % (len(hosts), pkg), *["%s: %s" % (h["name"], why) for h, why in left_out[:8]])
        names_ = sorted({render._sw_name(t) for _, t in plan})
        ch = Change("install", " / ".join(names_), "Install %s on %d hosts" % (" / ".join(names_), len(plan)), [h for h, _ in plan],
                    "Install it on these %d hosts now?" % len(plan), stopped="Stopped. Nothing was installed.",
                    undo="uninstall from each host's Software tab in Fleet", check="deckhand install <host> --list")
        for h, t in plan[:SHOW_HOSTS]:
            st = t.get("status") or "-"
            now = {"installed": "installed (installs again)", "pending_install": "already pending", "failed_install": "last install failed"}.get(st, "not installed")
            ch.kv("", "%s%-20s%s %s%s %s %s%s" % (u.B, h["name"], u.R, u.D, h["status"], u.S["sep"], now, u.R))
        if len(plan) > SHOW_HOSTS:
            ch.kv("", "%s... and %d more%s" % (u.D, len(plan) - SHOW_HOSTS, u.R))
        for h, why in left_out:
            ch.warn("Left out %s: %s" % (h["name"], why))
        ch.kv("Runs as", "SYSTEM or root (the package's install script)")
        off = [h for h, _ in plan if h["status"] != "online"]
        if off:
            ch.info("%d of %d %s not online; %s when back online." % (len(off), len(plan), "is" if len(off) == 1 else "are",
                                                                   "it installs" if len(off) == 1 else "they install"))
        def act():
            lines, bad = [], 0
            for h, t in plan:
                st, b = self.fleet.call("POST", E.host_software_install(h["id"], t.get("id")), label="Queuing on %s" % h["name"])
                if 200 <= st < 300:
                    u.ok("Queued on %s" % h["name"])
                    ch.done(h, "queued")
                    lines.append("%s (id %s): queued %s" % (h["name"], h["id"], render._sw_name(t)))
                else:
                    bad += 1
                    e = self.fleet.explain("Installing on %s" % h["name"], st, b)
                    u.error(str(e), *e.hints)
                    lines.append("%s (id %s): NOT queued: %s" % (h["name"], h["id"], e.reason or st))
                    ch.done(h, "NOT queued: %s" % (e.reason or st))
            logf = self.log_file("install", "%d-hosts" % len(plan))
            if logf:
                try:
                    logf.write_text("# install %s at %s\n%s\n" % (pkg, datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "\n".join(lines)), encoding="utf-8")
                    u.dim("  Saved: %s" % logf)
                except OSError:
                    pass
            u.hint("Fleet installs them one by one as each host checks in. Check one: deckhand install <host> --list")
            return 1 if bad else 0
        return self.apply_change(ch, act)

    # ======================================================================== move
    def c_move(self, args):
        """Moves hosts to another fleet (fleetctl hosts transfer), after one card and [y/N]."""
        opts, pos = self.parse(args)
        u = self.ui
        self.dry = bool(opts.get("--dry-run"))
        want = opts.get("--fleet") or ""
        label, hfile = opts.get("--label", ""), opts.get("--hosts-file", "")
        idents = split_names(pos)
        if not idents and not label and not hfile:
            u.usage_die("Which host?", "deckhand move <host> [<host>...] --fleet <name|unassigned>")
        if not want:
            u.usage_die("Which fleet? Add --fleet <name>, or --fleet unassigned.", "Run: deckhand move --help")
        if len(idents) > MOVE_MAX:
            u.usage_die("deckhand moves at most %d hosts at once." % MOVE_MAX, "For more, use Fleet's Hosts page (select, then Transfer).")
        try:
            fid, fname = self.fleet.find_team(want)
        except FleetError as e:
            self.fail(e)
        hosts, _ = self.gather_hosts(idents, label, hfile, verb="moves", same_os=False)
        todo = [h for h in hosts if (h["team_id"] or 0) != fid]
        for h in hosts:
            if h not in todo:
                u.info("%s is already in %s." % (h["name"], fname))
        if not todo:
            return 0

        who = todo[0]["name"] if len(todo) == 1 else "%d hosts" % len(todo)
        olds = sorted({h["team"] for h in todo})
        ch = Change("move", fname, "Move %s to %s" % (who, fname), todo,
                    "Move %s to %s now?" % (todo[0]["name"] if len(todo) == 1 else "these %d hosts" % len(todo), fname),
                    stopped="Stopped. Nothing was moved.",
                    undo=("deckhand move %s --fleet \"%s\"" % (",".join(h["name"] for h in todo[:5]) + ("..." if len(todo) > 5 else ""), olds[0]))
                    if len(olds) == 1 else "move each back to its old fleet (listed above)",
                    check="deckhand host %s" % todo[0]["name"])
        if len(todo) == 1:
            self.host = todo[0]
            ch.kv("Host", self.host_card_line())
        else:
            for h in todo:
                ch.kv("", "%s%-20s%s %sfrom %s%s" % (u.B, h["name"], u.R, u.D, h["team"], u.R))
        ch.kv("From", ", ".join(sorted({h["team"] for h in todo})))
        ch.kv("To", "%s%s%s" % (u.B, fname, u.R))
        ch.warn("The new fleet's policies, software, scripts and profiles apply instead of the old one's, "
               "from the next check-in (profiles from the old fleet can be removed).")
        def act():
            self.fleet.post(E.HOSTS_TRANSFER, "Moving hosts to %s" % fname, body={"fleet_id": fid or None, "hosts": [h["id"] for h in todo]},
                            label="Moving to %s" % fname)
            logf = self.log_file("move", todo[0]["name"] if len(todo) == 1 else "%d-hosts" % len(todo))
            if logf:
                try:
                    logf.write_text("# move to %s (fleet id %s) at %s\n%s\n" % (
                        fname, fid, datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        "\n".join("%s (id %s) from %s" % (h["name"], h["id"], h["team"]) for h in todo)), encoding="utf-8")
                except OSError:
                    logf = None
            for h in todo:
                ch.done(h, "moved from %s" % h["team"], logf)
            u.ok("Moved %s to %s." % (todo[0]["name"] if len(todo) == 1 else "%d hosts" % len(todo), fname))
            if logf:
                u.dim("  Saved: %s" % logf)
            return 0
        return self.apply_change(ch, act)


def _pick_package(titles, pkg):
    """The titles a package name matches: exact name first, else every title containing it."""
    want = pkg.strip().lower()
    names = lambda t: {(t.get("display_name") or "").lower(), (t.get("name") or "").lower(), (render._sw_pkg(t).get("name") or "").lower()} - {""}
    return [t for t in titles if want in names(t)] or [t for t in titles if any(want in n for n in names(t))]
