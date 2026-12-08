"""Commands that change a PC, always after a card and a [y/N]: run, refetch, install, diag."""
from __future__ import annotations

import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

from .. import render
from ..api import FleetError
from ..ui import Abort, duration, size


class ActionCommands:
    # ======================================================================== run
    def c_run(self, args):
        ident, file, saved, log = "", "", "", True
        i = 0
        while i < len(args):
            a = args[i]
            if a == "--saved":
                saved = self.need_val(a, args, i)
                i += 1
            elif a == "--no-log":
                log = False
            elif a.startswith("-"):
                self.bad_option(a)
            elif not ident:
                ident = a
            elif not file:
                file = a
            else:
                self.ui.usage_die("Too many arguments.", "Run: deckhand run --help")
            i += 1
        if not ident:
            self.ui.usage_die("Which host?", "deckhand run <host> <file.ps1>")
        if file and saved:
            self.ui.usage_die("Give a file or --saved, not both.", "Run: deckhand run --help")
        if not file and not saved:
            self.ui.usage_die("Which script? Give a file or --saved <name>.", "deckhand run %s <file.ps1>" % ident)
        if file and not os.path.isfile(file):
            self.ui.die("No file %s" % file)
        return self.run_on_host(ident, file, saved, log)

    def run_on_host(self, ident, file, saved, log, desc=""):
        u = self.ui
        h = self.resolve(ident)
        if file:
            base = os.path.basename(file)
            if file.endswith(".ps1"):
                if h["platform"] != "windows":
                    u.die("%s is %s; a .ps1 script needs a Windows host." % (h["name"], h["platform"]))
            elif file.endswith(".sh"):
                if h["platform"] == "windows":
                    u.die("%s is Windows; a .sh script needs a Mac or Linux host." % h["name"])
            else:
                u.die("Fleet runs .ps1 (Windows) and .sh (Mac/Linux) scripts, not %s." % base)
            nbytes = os.path.getsize(file)
            if nbytes == 0:
                u.die("%s is empty." % file)
            try:
                text = Path(file).read_text(encoding="utf-8-sig")
            except UnicodeDecodeError:
                u.die("Could not read %s as UTF-8 text." % file)
            if len(text) > 10000:
                u.die("%s is %d characters; Fleet runs at most 10,000 in an ad-hoc script." % (base, len(text)),
                      "Trim it, or add it as a saved script in the repo and run it with: deckhand run <host> --saved <name>")
            kind, label = size(nbytes), base
        else:
            label, kind = saved, "saved script in %s" % h["team"]

        u_quiet, u.quiet = u.quiet, False  # the confirmation card always shows, even with -q: it is the safety check
        u._e("")
        u.header("Run %s on %s" % (label, h["name"]))
        u.kv("Host", self.host_card_line())
        shown = file
        home = str(Path.home())
        if file and os.path.abspath(file).startswith(home + os.sep):
            shown = "~" + os.path.abspath(file)[len(home):]
        u.kv("Script", "%s  %s%s%s" % (shown or saved, u.D, kind, u.R))
        if desc:
            u.kv("Does", desc)
        u.kv("Runs as", "SYSTEM" if h["platform"] == "windows" else "root")
        if h["status"] != "online":
            u.warn("%s is %s. Fleet may refuse, or the run may time out." % (h["name"], h["status"]))
        u.err.write("\n")
        ok = u.confirm("Run it on %s now?" % h["name"])
        u.quiet = u_quiet
        if not ok:
            u.info("Stopped. Nothing ran.")
            return 0

        body = {"host_id": h["id"]}
        if file:
            body["script_contents"] = text
        else:
            body["script_name"], body["fleet_id"] = saved, h["team_id"]
        t0 = time.time()
        try:
            r = self.fleet.request("POST", "/api/v1/fleet/scripts/run/sync", "Running the script on %s" % h["name"], body=body, timeout=330,
                                   label="Running on %s %s(Fleet waits up to 5 min)%s" % (h["name"], u.D, u.R))
        except FleetError as e:
            if saved and e.status == 404:
                self.ui.die("Running %s: not found (404)." % saved,
                            "No script named '%s' in %s. List them: deckhand scripts --fleet \"%s\"" % (saved, h["team"], h["team"]))
            self.fail(e)
        except KeyboardInterrupt:
            u.warn("Cancelled. The script may still run. Check the host's Activity in Fleet: %s" % self.cfg.host_url(h["id"]))
            return 130
        r = r if isinstance(r, dict) else {}
        output = r.get("output") or ""
        code = r.get("exit_code")
        msg = (r.get("message") or "").replace("\n", " ")
        secs = int(time.time() - t0)

        logf = self.log_file("run", h["name"]) if log else None
        if logf:
            try:
                logf.write_text("# %s on %s (id %s, fleet %s) at %s\n# exit code %s, execution %s\n\n%s\n" % (
                    label, h["name"], h["id"], h["team"], datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "-" if code is None else code, r.get("execution_id") or "-", output), encoding="utf-8")
            except OSError:
                logf = None

        if r.get("host_timeout"):
            u.warn("%s did not answer within about 5 minutes." % h["name"])
            u.hint("The script may still run. The result will be in the host's Activity: %s" % self.cfg.host_url(h["id"]))
            if msg:
                u.hint("Fleet: " + msg)
            return 4

        self.rule("output")
        if output:
            sys.stdout.write(render.diag_color(output.rstrip("\n")) + "\n\n")
            sys.stdout.flush()
        else:
            u.dim("(no output)")
        self.rule()
        if len(output) >= 10000:
            u.dim("Fleet keeps only the last 10,000 characters of output.")
        took = " in %s" % duration(secs)
        broken = False
        results = [line for line in output.split("\n") if re.match(r"^RESULT: (PASS|FAIL)", line)]
        if results:
            result = results[-1]
            if result.startswith("RESULT: PASS"):
                clean = re.match(r"^RESULT: PASS +[0-9]+ pass, [0-9]+ fail, [0-9]+ warn", result) and not re.search(
                    r"FullyQualifiedErrorId|^At line:[0-9]+ char:|script\.ps1:[0-9]+ char:", output, re.M)
                if clean:
                    u.ok("All checks passed%s %s%s %s%s" % (took, u.D, u.S["sep"], result[len("RESULT: PASS  "):], u.R))
                else:
                    u._e("%s%s%s %s%s" % (u.RED, u.S["err"], u.R + u.B,
                                          "Diagnostic script broke: PowerShell errors in the output or no counts on the RESULT line", u.R))
                    u.hint("Read the output above; the checks are not trustworthy until the script runs clean.")
                    broken = True
            else:
                u._e("%s%s%s %s%s" % (u.RED, u.S["err"], u.R + u.B, "Checks failed" + result[len("RESULT: FAIL"):], u.R))
        elif code == 0:
            u.ok("Finished%s %s%s exit code 0%s" % (took, u.D, u.S["sep"], u.R))
        elif code is None:
            u.error("Fleet returned no exit code.", msg)
        else:
            u._e("%s%s%s Script exited with code %s%s" % (u.RED, u.S["err"], u.R + u.B, code, u.R))
            if msg:
                u.hint("Fleet: " + msg)
        if logf:
            u.dim("  Saved: %s" % logf)
        return 0 if (not broken and code == 0) else 1

    # ======================================================================== refetch
    def c_refetch(self, args):
        ident, wait = "", True
        for a in args:
            if a == "--no-wait":
                wait = False
            elif a.startswith("-"):
                self.bad_option(a)
            elif ident:
                self.ui.usage_die("One host at a time.", "Run: deckhand refetch --help")
            else:
                ident = a
        if not ident:
            self.ui.usage_die("Which host?", "deckhand refetch <host>")
        h = self.resolve(ident)
        try:
            self.fleet.post("/api/v1/fleet/hosts/%s/refetch" % h["id"], "Asking %s to refetch" % h["name"], timeout=30,
                            label="Asking %s for fresh data" % h["name"])
        except FleetError as e:
            self.fail(e)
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
                st, body = self.fleet.call("GET", "/api/v1/fleet/hosts/%s" % h["id"], timeout=30)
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
        ident, pkg, list_, wait, tmin, js = "", "", False, True, "15", False
        i = 0
        while i < len(args):
            a = args[i]
            if a in ("--list", "-l"):
                list_ = True
            elif a == "--json":
                js = True
            elif a == "--no-wait":
                wait = False
            elif a == "--timeout":
                tmin = self.need_val(a, args, i)
                i += 1
            elif a.startswith("-"):
                self.bad_option(a)
            elif not ident:
                ident = a
            else:
                pkg = a if not pkg else pkg + " " + a
            i += 1
        if not tmin.isdigit() or tmin == "0":
            self.ui.usage_die("--timeout takes minutes, for example 15.", "Run: deckhand install --help")
        if js and pkg:
            self.ui.usage_die("--json goes with --list, not with an install.", "Run: deckhand install --help")
        if not ident:
            self.ui.usage_die("Which host?", "deckhand install <host> <package>   or   deckhand install <host> --list")
        u = self.ui
        h = self.resolve(ident)
        sw_path = "/api/v1/fleet/hosts/%s/software?available_for_install=true&per_page=500" % h["id"]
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
        try:
            self.fleet.post("/api/v1/fleet/hosts/%s/software/%s/install" % (h["id"], tid), "Installing %s on %s" % (name, h["name"]),
                            label="Asking Fleet to install %s" % name)
        except FleetError as e:
            self.fail(e)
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
        s, b = (0, None) if uuid == "-" else self.fleet.call("GET", "/api/v1/fleet/software/install/%s/results" % uuid, timeout=30,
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

    # ======================================================================== diag
    def diag_rows(self):
        d = Path(self.cfg.diag_dir)
        rows = []
        if not d.is_dir():
            return rows
        files = sorted(d.glob("*.ps1")) + sorted(d.glob("*.sh"))
        for f in files:
            if not f.is_file():
                continue
            short = re.sub(r"^(Get|Test|Invoke)-", "", f.stem)
            try:
                text = f.read_text(encoding="utf-8-sig", errors="replace")
            except OSError:
                continue
            first = re.sub(r"^#\s*", "", (text.split("\n") or [""])[0])
            desc = first.split(" - ", 1)[1] if " - " in first else ""
            ro = re.search("read-only", text, re.I) and not re.search(r"Set-Content|WriteAllText|Remove-Item|Copy-Item", text, re.I)
            rows.append((str(f), short, desc or "-", "read-only" if ro else "changes PC"))
        return rows

    def c_diag(self, args):
        ident, name, list_ = "", "", False
        for a in args:
            if a in ("--list", "-l"):
                list_ = True
            elif a.startswith("-"):
                self.bad_option(a)
            elif not ident:
                ident = a
            elif not name:
                name = a
            else:
                self.ui.usage_die("Too many arguments.", "Run: deckhand diag --help")
        rows = self.diag_rows()
        if not rows:
            self.ui.die("No diagnostic scripts in %s." % self.cfg.diag_dir, "Put .ps1 files there, or set diag_dir / DECKHAND_DIAG_DIR.")
        if list_ or not ident:
            if not list_ and not ident:
                self.ui.usage_die("Which host?", "deckhand diag <host> [name]   or   deckhand diag --list")
            render.table(["Name", "Kind", "What it does"], [[r[1], r[3], r[2]] for r in rows])
            return 0
        if name:
            match = [r for r in rows if name.lower() in os.path.basename(r[0]).lower()]
            if not match:
                self.ui.die("No diagnostic matches '%s'." % name, "See them: deckhand diag --list")
            if len(match) > 1:
                self.ui.error("'%s' matches %d diagnostics:" % (name, len(match)))
                for r in match:
                    self.ui._e("    %s  (%s)" % (r[1], r[3]))
                self.ui.hint("Use more of the name.")
                raise Abort(2)
            row = match[0]
        else:
            row = self.pick("Which diagnostic?", rows, lambda r: "%-14s %s" % (r[1], r[2]))
        desc = row[2]
        if row[3] == "changes PC":
            desc += "  %s(changes the PC)%s" % (self.ui.YEL, self.ui.R)
        return self.run_on_host(ident, row[0], "", True, desc)
