"""Commands that change a PC, always after a card and a [y/N]: refetch, install. (run is in run.py.)"""
from __future__ import annotations

import json
import time
from datetime import datetime

from .. import render
from .. import endpoints as E
from ..api import FleetError
from ..ui import duration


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
        ident, pkg = (pos or [""])[0], " ".join(pos[1:])
        list_, js, wait, tmin = opts.get("--list"), opts.get("--json"), not opts.get("--no-wait"), opts.get("--timeout", "15")
        if not tmin.isdigit() or tmin == "0":
            self.ui.usage_die("--timeout takes minutes, for example 15.", "Run: deckhand install --help")
        if js and pkg:
            self.ui.usage_die("--json goes with --list, not with an install.", "Run: deckhand install --help")
        if not ident:
            self.ui.usage_die("Which host?", "deckhand install <host> <package>   or   deckhand install <host> --list")
        u = self.ui
        h = self.resolve(ident)
        sw_path = E.host_software(h["id"])
        body = self.get(sw_path, "Listing software for %s" % h["name"], label="Loading what %s can install" % h["name"])
        if js:
            self.out(json.dumps(body))
            return 0
        if list_ or not pkg:
            u.header("Software %s can install" % h["name"])
            render.cmd_hostsw_table(body)
            if not pkg and not list_:
                u.hint("Install one: deckhand install %s \"<name>\"" % h["name"])
            return 0
        want = pkg.strip().lower()
        titles = body.get("software") or []
        names = lambda t: {(t.get("display_name") or "").lower(), (t.get("name") or "").lower(), (render._sw_pkg(t).get("name") or "").lower()} - {""}
        pick = [t for t in titles if want in names(t)] or [t for t in titles if any(want in n for n in names(t))]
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

        u_quiet, u.quiet = u.quiet, False
        u._e("")
        u.header("Install %s on %s" % (name, h["name"]))
        now = {"installed": "%sinstalled%s %s(installs again)%s" % (u.GRN, u.R, u.D, u.R),
               "pending_install": "%salready pending%s" % (u.YEL, u.R),
               "failed_install": "%slast install failed%s" % (u.RED, u.R)}.get(st, "%snot installed%s" % (u.D, u.R))
        u.kv("Host", self.host_card_line())
        u.kv("Package", "%s  %s%s%s%s" % (name, u.D, ver, (" %s %s" % (u.S["sep"], file)) if file else "", u.R))
        u.kv("Now", now)
        u.kv("Runs as", "SYSTEM (the package's install script)" if h["platform"] == "windows" else "root (the package's install script)")
        if h["status"] != "online":
            u.warn("%s is %s. It installs when it comes back online." % (h["name"], h["status"]))
        if st == "pending_install":
            u.warn("An install of %s is already pending on %s." % (name, h["name"]))
        u.err.write("\n")
        ok = u.confirm("Install %s on %s now?" % (name, h["name"]))
        u.quiet = u_quiet
        if not ok:
            u.info("Stopped. Nothing was installed.")
            return 0
        self.fleet.post(E.host_software_install(h["id"], tid), "Installing %s on %s" % (name, h["name"]),
                        label="Asking Fleet to install %s" % name)
        u.ok("Queued in Fleet.")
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
            return 130
        secs = int(time.time() - t0)
        if res is None:
            u.warn("%s is still pending on %s after %s minutes." % (name, h["name"], tmin))
            u.hint("It keeps going in Fleet. Check later: deckhand install %s --list" % h["name"])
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
        return 0 if fst == "installed" else 1
