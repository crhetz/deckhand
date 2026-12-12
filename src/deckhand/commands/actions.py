"""Commands that change a PC, always after a card and a [y/N]: run (also diag), refetch, install."""
from __future__ import annotations

import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

from .. import render
from .. import endpoints as E
from ..api import FleetError
from ..ui import duration, size


class ActionCommands:
    # ======================================================================== run (also: diag)
    def c_run(self, args):
        """deckhand run <host> [name|file]: one command for every script. A real file path runs that file;
        anything else is a name matched (api.match_name) against the diag folder and the host's fleet
        library. No name, or several matches: pick from a list. --saved keeps to the fleet library."""
        opts, pos = self.parse(args, max_pos=2)
        ident, want = (pos + ["", ""])[:2]
        saved, log, list_ = opts.get("--saved", ""), not opts.get("--no-log"), opts.get("--list")
        if want and saved:
            self.ui.usage_die("Give a script name or --saved, not both.", "Run: deckhand run --help")
        want = want or saved
        if list_:
            if want:
                self.ui.usage_die("--list shows them all; drop the script name.", "Run: deckhand run --help")
            return self.list_scripts(ident)
        if not ident:
            self.ui.usage_die("Which host?", "deckhand run <host> [script]   or   deckhand run --list")
        if want and not saved and (os.path.isfile(want) or _looks_like_path(want)):
            if not os.path.isfile(want):
                self.ui.die("No file %s" % want, "A name without a folder is looked up in %s and the fleet library." % self.cfg.diag_dir)
            return self.run_on_host(self.resolve(ident), want, "", log)
        h = self.resolve(ident)
        items = self.script_items(h, diag=not saved)
        if saved and not items:
            self.ui.die("%s has no saved scripts %s can run." % (h["team"], h["name"]), "See them: deckhand scripts --fleet \"%s\"" % h["team"])
        if not items:
            self.ui.die("No scripts for %s: none in %s and none in %s's library." % (h["platform"], self.cfg.diag_dir, h["team"]),
                        "Put .ps1 or .sh files in the diag folder (diag_dir / DECKHAND_DIAG_DIR), or give a file path.")
        if want:
            it = self.pick_named(items, want, "script", "See them: deckhand run %s --list" % h["name"], choose=_script_line)
        else:
            it = self.pick("Which script?", items, _script_line,
                           usage=("Which script?", "deckhand run %s <name>   or   deckhand run %s --list" % (h["name"], h["name"])))
        if it["from"] == "diag":
            desc = it["desc"] if it["desc"] != "-" else ""
            if it["kind"] == "changes PC":
                desc = (desc + "  " if desc else "") + "%s(changes the PC)%s" % (self.ui.YEL, self.ui.R)
            return self.run_on_host(h, it["path"], "", log, desc)
        return self.run_on_host(h, "", it["name"], log)

    def script_items(self, h=None, diag=True):
        """What deckhand run can run: the diag folder and the fleet library (the host's fleet, or the
        default fleet with no host), as dicts with name, from, kind, desc (and path for diag files).
        With a host, only scripts for its platform (.ps1 on Windows, .sh elsewhere)."""
        items = []
        if diag:
            items += [{"name": os.path.basename(r[0]), "path": r[0], "from": "diag", "kind": r[3], "desc": r[2]} for r in self.diag_rows()]
        if h:
            tid, tname = h["team_id"], h["team"]
        elif self.cfg.default_fleet:
            tid, tname = self.fleet.find_team(self.cfg.default_fleet)
        else:
            tid = tname = None
        if tid is not None:
            body = self.get(E.scripts(tid), "Listing scripts in %s" % tname, label="Loading scripts in %s" % tname)
            items += [{"name": s["name"], "from": "fleet", "kind": "-", "desc": "%s library" % tname}
                      for s in body.get("scripts") or [] if s.get("name")]
        if h:
            ext = ".ps1" if h["platform"] == "windows" else ".sh"
            items = [x for x in items if x["name"].lower().endswith(ext)]
        return items

    def list_scripts(self, ident):
        h = self.resolve(ident) if ident else None
        items = self.script_items(h)
        if not items:
            self.ui.die("No scripts in %s%s." % (self.cfg.diag_dir, " or %s's library" % h["team"] if h else ""),
                        "Put .ps1 or .sh files there (diag_dir / DECKHAND_DIAG_DIR), or set default_fleet to list a fleet library.")
        if h:
            self.ui.header("Scripts %s can run  %s(%s)%s" % (h["name"], self.ui.D, h["platform"], self.ui.R))
        render.table(["Name", "From", "Kind", "What it does"],
                     [[x["name"], "diag folder" if x["from"] == "diag" else "fleet", x["kind"], x["desc"]] for x in items])
        return 0

    def run_on_host(self, h, file, saved, log, desc=""):
        """Runs a file or a saved script (by its exact library name) on host h, after the card and [y/N]."""
        u = self.ui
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
                      "Trim it, or add it as a saved script in the repo and run it by name: deckhand run <host> <name>")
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
            r = self.fleet.request("POST", E.SCRIPT_RUN_SYNC, "Running the script on %s" % h["name"], body=body, timeout=330,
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


def _looks_like_path(s):
    return s.startswith(("~", ".")) or "/" in s or "\\" in s


def _script_line(x):
    tag = "diag" if x["from"] == "diag" else "fleet"
    return "%-34s %-6s %s" % (x["name"], tag, x["desc"])
