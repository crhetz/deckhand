"""deckhand: admin tools for Fleet, one command (macOS and Windows).

A port of the bash deckhand 1.2.x: same commands, options, prompts, output and exit codes.
Results go to stdout, messages to stderr. Anything that changes a PC shows a card and asks
[y/N] first (Enter = no, no terminal = refuse); there is no way to skip that.
Exit codes: 0 ok, 1 failed, 2 usage error, 4 host did not answer in time, 130 Ctrl-C.
"""
from __future__ import annotations

import difflib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from . import __version__, browser, config, render, secrets
from .api import Fleet, FleetError, host_name, quote
from .ui import UI, Abort, duration, is_terminal, size

COMMANDS = ["host", "hosts", "tui", "open", "refetch", "dex", "run", "install", "diag", "scripts", "labels", "ship", "push",
            "preflight", "check", "sync", "tidy", "upload", "login", "doctor", "completion", "version", "help"]
ALIASES = {"h": "help", "ls": "hosts", "label": "labels", "script": "scripts", "dr": "doctor"}
PKG = Path(__file__).resolve().parent


class App:
    def __init__(self, ui: UI, cfg: config.Config):
        self.ui, self.cfg = ui, cfg
        self.fleet = Fleet(cfg, ui)
        render.setup(ui.color_out, ui.utf8, cfg.fleet_url)
        self.host = None  # set by resolve()

    # --- helpers -------------------------------------------------------------------
    def out(self, s=""):
        sys.stdout.write(s + "\n")
        sys.stdout.flush()

    def need_val(self, flag, args, i):
        if i + 1 >= len(args) or not args[i + 1] or args[i + 1].startswith("-"):
            self.ui.usage_die("%s needs a value." % flag, "Run: deckhand %s --help" % self.cmd)
        return args[i + 1]

    def bad_option(self, a):
        self.ui.usage_die("Unknown option %s" % a, "Run: deckhand %s --help" % self.cmd)

    def fail(self, e: FleetError):
        self.ui.die(str(e), *e.hints)

    def get(self, path, what, label=None, **kw):
        try:
            return self.fleet.get(path, what, label=label, **kw) or {}
        except FleetError as e:
            self.fail(e)

    def resolve(self, ident):
        """Finds one host or stops with a clear message (several matches are listed, never guessed)."""
        if not ident:
            self.ui.usage_die("Which host? Give a hostname or serial number.", "Run: deckhand %s --help" % self.cmd)
        try:
            h, note, many = self.fleet.resolve_host(ident)
        except FleetError as e:
            self.fail(e)
        if many:
            self.ui.error("'%s' is not an exact name or serial, and %d hosts match it:" % (ident, len(many)))
            saved = sys.stdout
            sys.stdout = sys.stderr
            try:
                render.COLOR = self.ui.color_err
                render.cmd_hosts_table({"hosts": many})
            finally:
                sys.stdout = saved
                render.COLOR = self.ui.color_out
            self.ui.hint("Use the full NAME or SERIAL from the list.")
            raise Abort(1)
        if not h.get("id"):
            self.ui.die("Fleet's answer for %s was not what deckhand expected." % ident, "Run with -v and check %s" % self.cfg.fleet_url)
        if note:
            self.ui.info(note)
        self.host = {"json": h, "id": h["id"], "name": host_name(h), "team_id": render.team_id(h), "team": render.team_name(h),
                     "status": h.get("status") or "-", "platform": h.get("platform") or "-"}
        self.cache_hosts([self.host["name"]])
        return self.host

    def cache_hosts(self, names):
        """Remembers host names for shell completion (names only)."""
        try:
            d = Path(self.cfg.cache_dir)
            d.mkdir(parents=True, exist_ok=True)
            f = d / "hosts"
            have = set(f.read_text().split("\n")) if f.is_file() else set()
            (d / "hosts.tmp").write_text("\n".join(sorted((have | set(names)) - {""})) + "\n")
            os.replace(d / "hosts.tmp", f)
        except OSError:
            pass

    def host_card_line(self):
        h, u = self.host, self.ui
        stat = "%s%s online%s" % (u.GRN, u.S["dot"], u.R) if h["status"] == "online" else "%s%s %s%s" % (u.YEL, u.S["skip"], h["status"], u.R)
        return "%s%s%s  %s  %sfleet %s %s id %s%s" % (u.B, h["name"], u.R, stat, u.D, h["team"], u.S["sep"], h["id"], u.R)

    def rule(self, title=""):
        u = self.ui
        cols = min(_cols(), 100)
        n = max(4, cols - len(title) - 4) if title else cols
        line = u.S["rule"] * n
        if title:
            u._e("%s%s%s %s %s%s" % (u.D, u.S["rule"] * 2, u.R, title, u.D + line, u.R))
        else:
            u._e("%s%s%s" % (u.D, line, u.R))

    def log_file(self, prefix, name):
        d = Path(self.cfg.log_dir)
        try:
            d.mkdir(parents=True, exist_ok=True)
        except OSError:
            return None
        return d / ("%s-%s-%s.txt" % (prefix, re.sub(r"[^A-Za-z0-9._-]", "_", name), datetime.now().strftime("%Y%m%d-%H%M%S")))

    # ======================================================================== host
    def c_host(self, args):
        ident, js, all_ = "", False, False
        for a in args:
            if a == "--json":
                js = True
            elif a == "--all":
                all_ = True
            elif a.startswith("-"):
                self.bad_option(a)
            elif ident:
                self.ui.usage_die("One host at a time.", "Run: deckhand host --help")
            else:
                ident = a
        if not ident:
            self.ui.usage_die("Which host? Give a hostname or serial number.", "Example: deckhand host PC-0001")
        h = self.resolve(ident)
        if js:
            self.out(json.dumps({"host": h["json"]}))
            return 0
        render.cmd_host_card({"host": h["json"]}, ["--all"] if all_ else [])
        return 0

    # ======================================================================== hosts
    def c_hosts(self, args):
        q, fleet, status, limit, js, label = "", "", "", "50", False, ""
        i = 0
        while i < len(args):
            a = args[i]
            if a in ("--fleet", "--status", "--label", "--limit"):
                val = self.need_val(a, args, i)
                i += 1
                if a == "--fleet":
                    fleet = val
                elif a == "--status":
                    status = val
                elif a == "--label":
                    label = val
                else:
                    limit = val
            elif a == "--json":
                js = True
            elif a.startswith("-"):
                self.bad_option(a)
            else:
                q = a if not q else q + " " + a
            i += 1
        if not limit.isdigit():
            self.ui.usage_die("--limit takes a number.", "Run: deckhand hosts --help")
        if status not in ("", "online", "offline"):
            self.ui.usage_die("--status is online or offline.", "Run: deckhand hosts --help")
        if label:
            return self.label_hosts(label, js)
        path = "/api/v1/fleet/hosts?per_page=%s&device_mapping=true&order_key=display_name" % limit
        if q:
            path += "&query=" + quote(q)
        if status:
            path += "&status=" + status
        team_name = ""
        if fleet:
            try:
                tid, team_name = self.fleet.find_team(fleet)
            except FleetError as e:
                self.fail(e)
            path += "&team_id=%s" % tid
        body = self.get(path, "Searching hosts", label="Searching hosts" + (" for " + q if q else ""))
        if js:
            self.out(json.dumps(body))
            return 0
        what = ("matching '%s' " % q if q else "") + ("in %s " % team_name if fleet else "") + ("(%s)" % status if status else "")
        self.show_hosts(body, int(limit), what.rstrip())
        return 0

    def show_hosts(self, body, limit, what):
        hosts = body.get("hosts") or []
        if not hosts:
            self.ui.info("No hosts %s." % (what or "found"))
            return
        self.cache_hosts([host_name(h) for h in hosts])
        render.cmd_hosts_table(body)
        if sys.stdout.isatty():
            n = len(hosts)
            if n >= limit:
                self.ui.dim("  Showing the first %d%s. More with --limit." % (n, " " + what if what else ""))
            else:
                self.ui.dim("  %d host%s%s" % (n, "" if n == 1 else "s", " " + what if what else ""))

    # ======================================================================== open
    def c_open(self, args):
        url = self.cfg.fleet_url + "/dashboard"
        shown = None
        if args and args[0] == "--url":
            url = self.need_val("--url", args, 0)
        elif args:
            h = self.resolve(args[0])
            url, shown = self.cfg.host_url(h["id"]), h["name"]
        try:
            browser.open_url(url, self.cfg.browser)
        except browser.BrowserError as e:
            self.ui.die("%s, so the link was not opened." % e, "Open it yourself: %s" % url,
                        "Or set another browser: \"browser\" in %s, or DECKHAND_BROWSER" % config.config_path())
        self.ui.ok("Opened %s in %s  %s%s%s" % (shown or url, self.cfg.browser, self.ui.D, url, self.ui.R))
        return 0

    # ======================================================================== dex
    def c_dex(self, args):
        from . import dex
        fleet_name, logo, out, open_it = self.cfg.default_fleet, self.cfg.logo, "", True
        i = 0
        while i < len(args):
            a = args[i]
            if a == "--fleet":
                fleet_name = self.need_val(a, args, i)
                i += 1
            elif a == "--logo":
                logo = self.need_val(a, args, i)
                i += 1
            elif a == "--out":
                out = self.need_val(a, args, i)
                i += 1
            elif a == "--no-open":
                open_it = False
            else:
                self.bad_option(a) if a.startswith("-") else self.ui.usage_die("Unexpected '%s'." % a, "Run: deckhand dex --help")
            i += 1
        if not fleet_name:
            self.ui.usage_die("Which fleet?", "deckhand dex --fleet <name>, or set \"default_fleet\" in %s" % config.config_path())
        try:
            logo_uri = dex.logo_data(logo)
            team_id, team_name = self.fleet.find_team(fleet_name)
            folder = Path(self.cfg.cache_dir) / "dex"
            folder.mkdir(parents=True, exist_ok=True)
            data = dex.collect(self.fleet, team_id, team_name, logo_uri, folder / ("history-%s.json" % dex.safe_name(team_name)))
        except FleetError as e:
            self.fail(e)
        page = Path(os.path.expanduser(out)) if out else folder / ("%s.html" % dex.safe_name(team_name))
        page.parent.mkdir(parents=True, exist_ok=True)
        page.write_text(dex.render(data), encoding="utf-8")
        hs = data["hosts"]
        na = sum(1 for h in hs if h["dex_status"] == "needs_attention")
        inc = sum(1 for h in hs if h["dex_status"] == "incomplete")
        self.ui.ok("%d of %d PCs need attention, %d incomplete  %s(%s)%s" % (na, len(hs), inc, self.ui.D, team_name, self.ui.R))
        if data.get("apps_note"):
            self.ui.info("No app-crash list: %s" % data["apps_note"])
        self.out(str(page))
        if open_it:
            try:
                browser.open_url(page.resolve().as_uri(), self.cfg.browser)
            except browser.BrowserError as e:
                self.ui.die("%s, so the page was not opened." % e, "Open it yourself: %s" % page,
                            "Or set another browser: \"browser\" in %s, or DECKHAND_BROWSER" % config.config_path())
        return 0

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
            body["script_name"], body["team_id"] = saved, h["team_id"]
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

    def pick(self, q, items, label):
        u = self.ui
        for n, it in enumerate(items, 1):
            u._e("  %s%2d%s  %s" % (u.CYN, n, u.R, label(it)))
        if not is_terminal(u.stdin):
            u.die("Pick needs a terminal.", "Pass the name on the command line.")
        u.err.write("%s?%s %s %s[1-%d]%s " % (u.CYN + u.B, u.R, q, u.D, len(items), u.R))
        u.err.flush()
        a = u.stdin.readline().strip()
        if not a.isdigit() or not 1 <= int(a) <= len(items):
            u.usage_die("No diagnostic picked.", "Run: deckhand diag --help")
        return items[int(a) - 1]

    # ======================================================================== scripts
    def c_scripts(self, args):
        fleet, js, host, fleet_set = self.cfg.default_fleet, False, "", False
        i = 0
        while i < len(args):
            a = args[i]
            if a == "--fleet":
                fleet, fleet_set = self.need_val(a, args, i), True
                i += 1
            elif a == "--host":
                host = self.need_val(a, args, i)
                i += 1
            elif a == "--json":
                js = True
            else:
                self.ui.usage_die("Unknown argument %s" % a, "Run: deckhand scripts --help")
            i += 1
        if host:
            if fleet_set:
                self.ui.usage_die("Give --host or --fleet, not both.", "A host's scripts come from its own fleet.")
            h = self.resolve(host)
            body = self.get("/api/v1/fleet/hosts/%s/scripts?per_page=500" % h["id"], "Listing scripts for %s" % h["name"],
                            label="Loading scripts for %s" % h["name"])
            if js:
                self.out(json.dumps(body))
                return 0
            self.ui.header("Scripts %s can run  %s(fleet %s)%s" % (h["name"], self.ui.D, h["team"], self.ui.R))
            render.cmd_host_scripts_table(body)
            return 0
        if not fleet:
            self.ui.usage_die("Which fleet?", "deckhand scripts --fleet <name>, or set \"default_fleet\" in %s" % config.config_path())
        try:
            tid, tname = self.fleet.find_team(fleet)
        except FleetError as e:
            self.fail(e)
        body = self.get("/api/v1/fleet/scripts?team_id=%s&per_page=500" % tid, "Listing scripts", label="Loading scripts in %s" % tname)
        if js:
            self.out(json.dumps(body))
            return 0
        self.ui.header("Scripts in %s" % tname)
        render.cmd_scripts_table(body)
        return 0

    # ======================================================================== labels
    def c_labels(self, args):
        name, all_, js = "", False, False
        for a in args:
            if a == "--all":
                all_ = True
            elif a == "--json":
                js = True
            elif a.startswith("-"):
                self.bad_option(a)
            else:
                name = a if not name else name + " " + a
        if name:
            return self.label_hosts(name, js)
        body = self.get("/api/v1/fleet/labels", "Listing labels", label="Loading labels")
        if js:
            self.out(json.dumps(body))
            return 0
        render.cmd_labels_table(body, ["--all"] if all_ else [])
        return 0

    def label_hosts(self, name, js):
        body = self.get("/api/v1/fleet/labels", "Listing labels", label="Finding label %s" % name)
        labels = body.get("labels") or []
        want = name.lower()
        pick = [l for l in labels if (l.get("name") or "").lower() == want] or [l for l in labels if want in (l.get("name") or "").lower()]
        if not pick:
            self.ui.die("No label matches '%s'." % name, "See them all: deckhand labels")
        if len(pick) > 1:
            self.ui.die("'%s' matches several labels: %s" % (name, ", ".join(sorted(l.get("name", "?") for l in pick))), "Use the full name in quotes.")
        lid, lname = pick[0]["id"], pick[0]["name"]
        body = self.get("/api/v1/fleet/labels/%s/hosts?per_page=500&device_mapping=true" % lid, "Listing hosts in %s" % lname,
                        label="Loading hosts in %s" % lname)
        if js:
            self.out(json.dumps(body))
            return 0
        self.ui.header("Hosts in %s" % lname)
        self.show_hosts(body, 500, "in %s" % lname)
        return 0

    # ======================================================================== gitops repo
    def c_ship(self, args):
        from . import gitops
        want, title, here, list_, all_ps = "", "", False, False, False
        for a in args:
            if a == "--here":
                here = True
            elif a in ("--list", "-l"):
                list_ = True
            elif a == "--all-ps":
                all_ps = True
            elif a.startswith("-"):
                self.bad_option(a)
            elif here and not title:
                title = a
            elif not want:
                want = a
            elif not title:
                title = a
            else:
                self.ui.usage_die("Too many arguments.", "Run: deckhand ship --help")
        if list_:
            return gitops.list_ready(self)
        if here:
            return gitops.push(self, title or want, all_ps)
        return gitops.ship(self, want, title or None, all_ps)

    def c_push(self, args):
        from . import gitops
        all_ps = "--all-ps" in args
        rest = [a for a in args if a != "--all-ps"]
        for a in rest:
            if a.startswith("-"):
                self.bad_option(a)
        if len(rest) > 1:
            self.ui.usage_die("Put the title in quotes.", "deckhand push \"Fix label description\"")
        return gitops.push(self, rest[0] if rest else "", all_ps)

    def c_preflight(self, args):
        from . import gitops
        for a in args:
            if a != "--all-ps":
                self.bad_option(a)
        repo = Path(self.cfg.repo)
        if not (repo / ".git").exists():
            self.ui.die("%s is not a git clone." % repo)
        return 0 if gitops.preflight(self, repo, "--all-ps" in args) else 1

    def c_sync(self, args):
        from . import gitops
        if args:
            self.ui.usage_die("deckhand sync takes no arguments.", "Run: deckhand sync --help")
        return gitops.sync(self)

    def c_upload(self, args):
        from . import upload
        if len(args) != 1 or args[0].startswith("-"):
            self.ui.usage_die("Which installer file?", "deckhand upload ~/Downloads/App-1.2.3.msi")
        return upload.upload(self, args[0])

    def c_check(self, args):
        if not self.cfg.check_script:
            self.ui.die("No check_script set.", "Set \"check_script\" in %s to the repo's check script (e.g. ci/check.py), or run: deckhand preflight" % config.config_path())
        chk = Path(self.cfg.repo) / self.cfg.check_script
        if not chk.is_file():
            self.ui.die("%s is not there." % chk, "Fix \"check_script\" in %s, or run: deckhand preflight" % config.config_path())
        return subprocess.call([sys.executable, str(chk), *args])

    def c_tidy(self, args):
        from . import tidy
        apply = False
        for a in args:
            if a == "--apply":
                apply = True
            else:
                self.ui.usage_die("Unknown argument %s" % a, "deckhand tidy [--apply]")
        root = os.environ.get("DECKHAND_ROOT", str(Path(self.cfg.repo).parent))
        rc, plan = tidy.report(root, Path(self.cfg.repo).name)
        if not apply:
            return rc
        nm = sum("move" in i for i in plan)
        nb = sum("branch" in i for i in plan)
        if not nm and not nb:
            self.ui.ok("Nothing to tidy.")
            return rc
        if nm and nb:
            q = "Move %d item(s) to %s and delete %d merged local branch(es)?" % (nm, tidy.trash_name(), nb)
        elif nm:
            q = "Move %d item(s) to %s?" % (nm, tidy.trash_name())
        else:
            q = "Delete %d merged local branch(es)?" % nb
        self.ui.err.write("\n")
        if not self.ui.confirm(q):
            self.ui.info("Stopped. Nothing was changed.")
            return 0
        rc = tidy.apply(root, plan)
        if rc:
            self.ui.die("Some items were not tidied (see FAIL lines above).")
        return 0

    # ======================================================================== tui
    def c_tui(self, args):
        for a in args:
            self.ui.usage_die("Unknown argument %s" % a, "Textual comes with the [tui] extra now; see: deckhand tui --help")
        try:
            import textual  # noqa: F401
        except ImportError:
            self.ui.die("deckhand tui needs Textual, which is not installed.",
                        "Install it with deckhand:  pipx install --force \"deckhand[tui] @ git+<repo url>\"",
                        "Or into this Python:  %s -m pip install textual" % sys.executable)
        if not (is_terminal(sys.stdin) and is_terminal(sys.stdout)):
            self.ui.die("deckhand tui needs a terminal window.", "Run it in Terminal, not in a pipe or script.")
        from . import tui
        return tui.main(self.cfg)

    # ======================================================================== login
    def c_login(self, args):
        import getpass
        if args:
            self.ui.usage_die("deckhand login takes no arguments.", "It asks for the token, so it never lands in your shell history.")
        u = self.ui
        if sys.platform not in ("darwin", "win32"):
            u.die("deckhand login saves to Keychain (macOS) or Credential Manager (Windows); this system has neither.",
                  "Set FLEET_API_TOKEN in your shell instead.")
        u.header("Save your Fleet API token")
        u.dim("  Get one in Fleet: avatar %s My account %s Get API token" % (u.S["menu"], u.S["menu"]))
        u.dim("  It is saved in %s and never shown." % secrets.store_name())
        if not is_terminal(sys.stdin):
            u.die("deckhand login needs a terminal to ask for the token.", "Run it from a terminal window.")
        tok = getpass.getpass("Paste the token (hidden): ").strip()
        if not tok:
            u.die("No token given. Nothing was saved.")
        test = Fleet(self.cfg, u, token=tok)
        try:
            me = test.get("/api/v1/fleet/me", "Checking the token", label="Checking the token with Fleet") or {}
        except FleetError as e:
            u.die("%s Nothing was saved." % e, *e.hints)
        try:
            where = secrets.save_token(tok)
        except secrets.SecretError as e:
            u.die(str(e))
        usr = (me.get("user") or {})
        u.ok("Saved in %s. Signed in to Fleet as %s." % (where, usr.get("name") or usr.get("email") or "?"))
        if os.environ.get("FLEET_API_TOKEN"):
            u.warn("FLEET_API_TOKEN is set in this shell, and it wins over the saved token. Unset it to use the saved one.")
        return 0

    # ======================================================================== doctor
    def c_doctor(self, args):
        u = self.ui
        fails = warns = 0
        u.header("deckhand doctor")
        u.dim("  Fleet: %s" % self.cfg.fleet_url)
        u._e("\n%sFleet%s" % (u.B, u.R))
        tok, src = secrets.load_token()
        if not self.cfg.fleet_url:
            u.check("fail", "Fleet URL", "not set: add \"fleet_url\" to %s" % config.config_path())
            fails += 1
        elif tok:
            u.check("ok", "API token", "from %s" % src)
            s, b = self.fleet.call("GET", "/api/v1/fleet/version", timeout=20, label="Checking Fleet")
            if 200 <= s < 300:
                u.check("ok", "Fleet reachable", "version %s" % ((b or {}).get("version") or "?"))
                s2, b2 = self.fleet.call("GET", "/api/v1/fleet/me", timeout=20, label="Checking your user")
                if 200 <= s2 < 300:
                    usr = (b2 or {}).get("user") or {}
                    role = usr.get("global_role") or ", ".join("%s on %s" % (t.get("role"), t.get("name")) for t in usr.get("teams") or []) or "no role"
                    u.check("ok", "Signed in as", "%s (%s)" % (usr.get("name") or usr.get("email") or "?", role))
                else:
                    u.check("warn", "Your user", "could not read /me (HTTP %03d)" % s2)
                    warns += 1
                if not self.cfg.default_fleet:
                    u.check("skip", "default fleet", "not set (commands then need --fleet)")
                else:
                    try:
                        self.fleet.find_team(self.cfg.default_fleet)
                        u.check("ok", "%s fleet" % self.cfg.default_fleet, "found")
                    except FleetError:
                        u.check("warn", "%s fleet" % self.cfg.default_fleet, "not visible to this token")
                        warns += 1
            else:
                if s == 401:
                    u.check("fail", "Fleet access", "token rejected (401): run deckhand login with a new token")
                elif s == 0:
                    u.check("fail", "Fleet access", "no answer (network / VPN / proxy?)")
                else:
                    from .api import error_reason
                    u.check("fail", "Fleet access", "HTTP %03d %s" % (s, error_reason(b)))
                fails += 1
        else:
            u.check("fail", "API token", "none: run deckhand login")
            fails += 1

        u._e("\n%sSettings%s" % (u.B, u.R))
        cp = config.config_path()
        u.check("ok", "config file", str(cp) if cp.is_file() else "none (using defaults): %s" % cp)
        u.check("ok", "browser", "%s%s" % (self.cfg.browser, "" if self.cfg.source["browser"] == "default" else "  from " + self.cfg.source["browser"]))
        try:
            browser.find(self.cfg.browser)
        except browser.BrowserError as e:
            u.check("warn", "browser found", str(e))
            warns += 1

        u._e("\n%sLocal tools%s" % (u.B, u.R))
        u.check("ok", "python", "%d.%d.%d (%s)" % (sys.version_info[:3] + (sys.executable,)))
        from .gitops import find_bash
        bash = find_bash()
        if bash:
            v = subprocess.run([bash, "-c", "echo $BASH_VERSION"], capture_output=True, text=True).stdout.strip()
            u.check("ok", "bash", v or "?")
        else:
            u.check("skip", "bash", "only for older staging folders with apply.sh: winget install Git.Git")
        git = shutil.which("git")
        if git:
            v = subprocess.run([git, "--version"], capture_output=True, text=True).stdout.split()
            u.check("ok", "git", v[2] if len(v) > 2 else "?")
        else:
            u.check("warn", "git", "needed for ship, push, preflight, sync: " + (
                "xcode-select --install" if sys.platform == "darwin" else "winget install Git.Git"))
            warns += 1
        repo = Path(self.cfg.repo)
        if (repo / ".git").exists() and git:
            br = subprocess.run([git, "-C", str(repo), "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True, text=True).stdout.strip()
            dirty = len([x for x in subprocess.run([git, "-C", str(repo), "status", "--porcelain"], capture_output=True, text=True).stdout.split("\n") if x])
            if dirty:
                u.check("warn", "gitops clone", "on %s, %d uncommitted change(s)" % (br, dirty))
                warns += 1
            else:
                u.check("ok", "gitops clone", "on %s, clean" % br)
        else:
            u.check("skip", "gitops clone", "not at %s (only ship, push, preflight, check need it)" % repo)
        try:
            import yaml  # noqa: F401
            u.check("ok", "PyYAML", "for pre-flight repo checks")
        except ImportError:
            u.check("fail", "PyYAML", "missing: reinstall with pipx (it comes with deckhand)")
            fails += 1
        fctl = sorted(Path(self.cfg.tools_dir).glob("bin/fleetctl-*/fleetctl*"))
        if self.cfg.fleetctl:
            if Path(self.cfg.fleetctl).is_file():
                u.check("ok", "fleetctl", "%s (fleetctl setting)" % self.cfg.fleetctl)
            else:
                u.check("fail", "fleetctl", "the fleetctl setting points at %s, which is not there" % self.cfg.fleetctl)
                fails += 1
        elif fctl:
            u.check("ok", "fleetctl", "%s (downloaded by preflight)" % fctl[-1].parent.name.replace("fleetctl-", ""))
        else:
            u.check("skip", "fleetctl", "preflight downloads it on first run")
        pwsh = shutil.which("pwsh")
        if pwsh:
            v = subprocess.run([pwsh, "-NoProfile", "-c", "$PSVersionTable.PSVersion.ToString()"], capture_output=True, text=True).stdout.strip()
            u.check("ok", "pwsh", v)
        else:
            u.check("warn", "pwsh", "PowerShell lint is SKIPPED: " + ("brew install powershell" if sys.platform == "darwin" else "winget install Microsoft.PowerShell"))
            warns += 1
        gh = shutil.which("gh")
        if gh:
            v = subprocess.run([gh, "--version"], capture_output=True, text=True).stdout.split()
            u.check("ok", "gh", v[2] if len(v) > 2 else "?")
        else:
            u.check("skip", "gh (optional)", "PRs open in the browser instead")
        n = len(self.diag_rows())
        if n:
            u.check("ok", "diagnostics", "%d in %s" % (n, self.cfg.diag_dir))
        else:
            u.check("skip", "diagnostics", "none in %s" % self.cfg.diag_dir)
        if os.environ.get("NO_COLOR"):
            u.check("skip", "color", "off (NO_COLOR is set)")

        u._e("")
        if not fails and not warns:
            u.ok("%sEverything looks good.%s" % (u.B, u.R))
        elif not fails:
            u._e("%s%s%s Ready, with %d warning(s) above." % (u.YEL, u.S["warn"], u.R, warns))
        else:
            u._e("%s%s%s %d problem(s) to fix above." % (u.RED, u.S["err"], u.R, fails))
            return 1
        return 0

    # ======================================================================== completion / version
    def c_completion(self, args):
        files = {"zsh": "_deckhand", "bash": "deckhand.bash", "powershell": "deckhand.ps1"}
        if not args or args[0] not in files:
            self.ui.usage_die("Say which shell: zsh, bash or powershell.", "Run: deckhand completion --help")
        sys.stdout.write((PKG / "completions" / files[args[0]]).read_text(encoding="utf-8"))
        return 0

    def c_version(self, args):
        self.out("deckhand %s" % __version__)
        tok, _ = secrets.load_token()
        if tok:
            s, b = self.fleet.call("GET", "/api/v1/fleet/version", timeout=15, label="Asking Fleet")
            if 200 <= s < 300:
                self.out("Fleet     %s  %s(%s)%s" % ((b or {}).get("version") or "?", self.ui.D, self.cfg.fleet_url, self.ui.R))
        return 0

    def c_help(self, args):
        from .helptext import show
        if args:
            if args[0] in COMMANDS:
                show(self, args[0])
                return 0
            self.ui.usage_die("No help for '%s'." % args[0], "See all commands: deckhand --help")
        show(self, "help")
        return 0


def _cols():
    try:
        return int(os.environ.get("COLUMNS") or shutil.get_terminal_size((80, 24)).columns)
    except ValueError:
        return 80


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    opts = {"quiet": False, "verbose": False, "no_color": False, "ascii_only": False}
    cmd, rest = "", []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("-q", "--quiet"):
            opts["quiet"] = True
        elif a in ("-v", "--verbose"):
            opts["verbose"] = True
        elif a in ("--no-color", "--no-colour"):
            opts["no_color"] = True
        elif a == "--ascii":
            opts["ascii_only"] = True
        elif a == "--version" and not cmd:
            cmd = "version"
        elif a == "--":
            rest.extend(argv[i + 1:])
            break
        elif not cmd and not a.startswith("-"):
            cmd = a
        else:
            rest.append(a)
        i += 1
    ui = UI(**opts)
    if not cmd and (not rest or "-h" in rest or "--help" in rest):
        cmd = "help"
        rest = [r for r in rest if r not in ("-h", "--help")]
    try:
        cfg = config.load()
    except config.ConfigError as e:
        ui.error(str(e), "Fix the file, or move it away to use the defaults: %s" % config.config_path())
        return 1
    cmd = ALIASES.get(cmd, cmd)
    if cmd not in COMMANDS:
        guess = difflib.get_close_matches(cmd, COMMANDS, 1, 0.5)
        hint = "Did you mean: deckhand %s" % guess[0] if guess else ""
        if not guess and re.match(r"^[A-Za-z0-9][A-Za-z0-9-]{3,}$", cmd) and any(c.isdigit() for c in cmd):
            hint = "Looking up a host? deckhand host %s" % cmd
        ui.error("Unknown command '%s'." % cmd, hint, "See all commands: deckhand --help")
        return 2
    app = App(ui, cfg)
    app.cmd = cmd
    try:
        if "-h" in rest or "--help" in rest:
            from .helptext import show
            show(app, cmd)
            return 0
        return getattr(app, "c_" + cmd)(rest) or 0
    except Abort as e:
        return e.code
    except FleetError as e:
        ui.error(str(e), *e.hints)
        return 1
    except KeyboardInterrupt:
        if ui.err.isatty():
            ui.err.write("\r\033[K\033[?25h")
        ui._e("%s%s Cancelled.%s" % (ui.YEL, ui.S["warn"], ui.R))
        return 130
    except BrokenPipeError:
        # Reader went away (e.g. `| head -1`): stop quietly, and keep Python's exit-time flush
        # from failing too (that would print 'Exception ignored' and exit 120).
        try:
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        except OSError:
            pass
        return 0


if __name__ == "__main__":
    sys.exit(main())
