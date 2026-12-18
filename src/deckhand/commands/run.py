"""deckhand run (also: diag): one script on one host or many, always after a card and one [y/N]
(--yes skips only the y/N, and only for a script that passes the read-only check)."""
from __future__ import annotations

import os
import queue
import re
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

from .. import render
from .. import endpoints as E
from .. import readonly
from .. import scriptmatch
from ..api import Fleet, FleetError
from ..ui import duration, is_terminal, size
from .base import host_info
from .runguard import RunGuard

PARALLEL = 8        # runs at a time on several hosts (--parallel)
MAX_PARALLEL = 20
MAX_HOSTS = 50      # one run reaches at most this many hosts; bigger groups belong in Fleet's batch run
SHOW_HOSTS = 15     # hosts listed on the confirmation card
SKIPPED_NOTE = "confirmation skipped (--yes): the script passed the read-only check"


class RunCommands(RunGuard):
    # ======================================================================== run (also: diag)
    def c_run(self, args):
        """deckhand run <host> [name|file]: one command for every script. A real file path runs that file;
        anything else is a name matched (scriptmatch: exact, main script, read-only, last pick) against the diag folder and the host's fleet
        library. No name, or several matches: pick from a list. --saved keeps to the fleet library.
        Several hosts (A,B or A B C <script>, --label, --hosts-file): one card, one y/N, run in parallel."""
        opts, pos = self.parse(args)
        saved, log, list_ = opts.get("--saved", ""), not opts.get("--no-log"), opts.get("--list")
        yes = bool(opts.get("--yes"))
        label, hfile, online_only = opts.get("--label", ""), opts.get("--hosts-file", ""), opts.get("--online-only")
        par = int(opts.get("--parallel", str(PARALLEL)))
        if not 1 <= par <= MAX_PARALLEL:
            self.ui.usage_die("--parallel is 1 to %d." % MAX_PARALLEL, "Run: deckhand run --help")
        group = bool(label or hfile)
        # Which words are hosts and which is the script: the last word is the script when there are
        # 2+ words (1+ with --label/--hosts-file). With --saved every word is a host.
        if saved or list_:
            hostw, want = (pos, "") if saved else (pos[:1], " ".join(pos[1:]))
        elif group:
            hostw, want = pos[:-1], (pos[-1] if pos else "")
        else:
            hostw, want = pos[:-1] if len(pos) > 1 else pos, (pos[-1] if len(pos) > 1 else "")
        idents = [w.strip() for x in hostw for w in x.split(",") if w.strip()]
        if want and saved:
            self.ui.usage_die("Give a script name or --saved, not both.", "Run: deckhand run --help")
        want = want or saved
        if list_:
            if want or group or len(idents) > 1 or yes:
                self.ui.usage_die("--list shows them all for one host (or none); drop the script name%s." % (" and --yes" if yes else ""),
                                  "Run: deckhand run --help")
            return self.list_scripts(idents[0] if idents else "")
        if not idents and not group:
            self.ui.usage_die("Which host?", "deckhand run <host> [script]   or   deckhand run --list")
        if (online_only or opts.get("--parallel")) and not group and len(idents) == 1:
            self.ui.usage_die("--online-only and --parallel are for several hosts.", "Run: deckhand run --help")
        is_file = want and not saved and (os.path.isfile(want) or _looks_like_path(want))
        if is_file and not os.path.isfile(want):
            self.ui.die("No file %s" % want, "A name without a folder is looked up in %s and the fleet library." % self.cfg.diag_dir)

        if not group and len(idents) == 1:   # one host: the classic run
            h = self.resolve(idents[0])
            if is_file:
                return self.run_on_host(h, want, "", log, yes=yes)
            it = self.choose_script([h], want, saved)
            return self.run_on_host(h, it.get("path", ""), "" if it.get("path") else it["name"], log, it.get("does", ""), yes)

        hosts, skipped = self.gather_hosts(idents, label, hfile, online_only)
        if not hosts:
            self.ui.warn("None of the %d host%s is online right now." % (len(skipped), "" if len(skipped) == 1 else "s"))
            return 4
        if is_file:
            return self.run_on_hosts(hosts, want, "", log, skipped=skipped, par=par, yes=yes)
        it = self.choose_script(hosts, want, saved)
        return self.run_on_hosts(hosts, it.get("path", ""), "" if it.get("path") else it["name"], log,
                                 it.get("does", ""), skipped, par, yes)

    def gather_hosts(self, idents, label, hfile, online_only):
        """Hosts named on the command line, in a label and in a hosts file, each found exactly
        (an ambiguous name stops the whole run), duplicates dropped. Returns (hosts, skipped offline)."""
        hosts = [self.resolve(i) for i in idents]
        if hfile:
            try:
                lines = Path(os.path.expanduser(hfile)).read_text(encoding="utf-8-sig").splitlines()
            except OSError as e:
                self.ui.die("Could not read %s: %s" % (hfile, e.strerror or e))
            names = [ln.split("#", 1)[0].strip() for ln in lines]
            names = [n for n in names if n]
            if not names:
                self.ui.die("%s lists no hosts." % hfile, "One host name or serial per line; # starts a comment.")
            distinct = {n.lower() for n in names} | {i.lower() for i in idents}
            if len(distinct) > MAX_HOSTS:   # say so before looking up every line, one Fleet call each
                self.ui.die("%s and the command line name %d hosts; deckhand runs a script on at most %d at once." % (hfile, len(distinct), MAX_HOSTS),
                            "Split the file, or use Fleet's batch run (Scripts page) for a whole fleet.")
            hosts += [self.resolve(n) for n in names]
        if label:
            lab = self.find_label(label)
            rows = self.get(E.label_hosts(lab["id"]), "Listing hosts in %s" % lab["name"],
                            label="Loading hosts in %s" % lab["name"]).get("hosts") or []
            if not rows:
                self.ui.die("%s has no hosts." % lab["name"], "See it: deckhand labels \"%s\"" % lab["name"])
            hosts += [host_info(r) for r in rows if r.get("id")]
        seen, uniq = set(), []
        for h in hosts:
            if h["id"] not in seen:
                seen.add(h["id"])
                uniq.append(h)
        skipped = [h for h in uniq if h["status"] != "online"] if online_only else []
        uniq = [h for h in uniq if h not in skipped]
        if len(uniq) > MAX_HOSTS:
            self.ui.die("That is %d hosts; deckhand runs a script on at most %d at once." % (len(uniq), MAX_HOSTS),
                        "Use a smaller label or list, or --online-only. For a whole fleet, use Fleet's batch run (Scripts page).")
        kinds = {_os_kind(h) for h in uniq}
        if len(kinds) > 1:
            self.ui.die("These hosts mix Windows and Mac/Linux; one script can't run on both.",
                        "Windows: %s" % _names([h for h in uniq if _os_kind(h) == "windows"]),
                        "Mac/Linux: %s" % _names([h for h in uniq if _os_kind(h) != "windows"]),
                        "Run them in two goes.")
        return uniq, skipped

    def choose_script(self, hosts, want, saved):
        """The script to run on these hosts (all one platform): a name matched in the diag folder and
        the hosts' fleet libraries, or picked from a list. A library script must be in every host's
        fleet; when it isn't, the hosts that can't run it are named and nothing runs."""
        h, many = hosts[0], len(hosts) > 1
        fleets = sorted({x["team"] for x in hosts})
        where = "%s's library" % fleets[0] if len(fleets) == 1 else "the libraries of %s" % ", ".join(fleets)
        items = self.script_items(hosts, diag=not saved)
        if saved and not items:
            self.ui.die("No saved scripts for %s in %s." % (h["platform"], where), "See them: deckhand scripts --fleet \"%s\"" % fleets[0])
        if not items:
            self.ui.die("No scripts for %s: none in %s and none in %s." % (h["platform"], self.cfg.diag_dir, where),
                        "Put .ps1 or .sh files in the diag folder (diag_dir / DECKHAND_DIAG_DIR), or give a file path.")
        first = "deckhand run %s" % (h["name"] if not many else "%s,..." % h["name"])
        if want:
            it = self.match_script(items, want, h["name"])
        else:
            it = self.pick("Which script?", items, _script_line,
                           usage=("Which script?", "%s <name>   or   deckhand run %s --list" % (first, h["name"])))
        if it["from"] == "diag":
            desc = it["desc"] if it["desc"] != "-" else ""
            if it["kind"] == "changes PC":
                desc = (desc + "  " if desc else "") + "%s(changes the PC)%s" % (self.ui.YEL, self.ui.R)
            return {"path": it["path"], "does": desc}
        lacking = [x for x in hosts if x["team"] not in it["fleets"]]
        if lacking:
            self.ui.die("%s is not in the library of every host's fleet; nothing ran." % it["name"],
                        "Missing for: %s" % ", ".join("%s (%s)" % (x["name"], x["team"]) for x in lacking),
                        "Run those separately, or add the script to their fleet.")
        return {"name": it["name"]}

    def match_script(self, items, want, host):
        """One script for a name (scriptmatch rules), or a list best first; a pick from the list is
        remembered for the next time the same name matches several."""
        hits = scriptmatch.matches(items, want)
        if not hits:
            close = scriptmatch.suggest(items, want)
            self.ui.die("No script matches '%s'." % want,
                        ("Did you mean: %s" % ", ".join(close)) if close else "See them: deckhand run %s --list" % host,
                        "The last word is the script. Several hosts and no script? Join them with commas: deckhand run %s,%s"
                        % (host, want))
        picks = scriptmatch.Picks(self.cfg.cache_dir)
        it, why = scriptmatch.choose(hits, want, picks.get(want))
        if it:
            others = [x["name"] for x in hits if x is not it]
            if others:
                self.ui.info("'%s' -> %s  %s(%s; also matches %s)%s" % (want, it["name"], self.ui.D, why, ", ".join(others[:4])
                                                                     + (", ..." if len(others) > 4 else ""), self.ui.R))
                self.ui.hint("For another one, give more of its name: deckhand run %s %s" % (host, self.short_name(items, others[0])))
            return it
        hits = scriptmatch.ordered(hits, want)
        if not is_terminal(self.ui.stdin):
            names = [x["name"] for x in hits]
            self.ui.die("'%s' matches more than one script (%d): %s%s" % (want, len(names), ", ".join(names[:8]), ", ..." if len(names) > 8 else ""),
                        "Use more of the name.")
        self.ui.info("'%s' matches %d of them:" % (want, len(hits)))
        it = self.pick("Which script?", hits, _script_line, default=1)
        picks.put(want, it["name"])
        return it

    @staticmethod
    def short_name(items, name):
        """The shortest thing to type that picks name: without its verb if that is enough, else its full stem."""
        for cand in (_short(name), re.sub(r"\.(ps1|sh)$", "", name, flags=re.I)):
            it, _ = scriptmatch.choose(scriptmatch.matches(items, cand), cand)
            if it and it["name"] == name:
                return cand
        return name

    def script_items(self, hosts=None, diag=True):
        """What deckhand run can run: the diag folder and the fleet libraries (the hosts' fleets, or the
        default fleet with no host), as dicts with name, from, kind, desc (path for diag files, fleets for
        library scripts). With hosts, only scripts for their platform (.ps1 on Windows, .sh elsewhere)."""
        if isinstance(hosts, dict):
            hosts = [hosts]
        items = []
        if diag:
            items += [{"name": os.path.basename(r[0]), "path": r[0], "from": "diag", "kind": r[3], "desc": r[2]} for r in self.diag_rows()]
        if hosts:
            teams = list({x["team_id"]: x["team"] for x in hosts}.items())
        elif self.cfg.default_fleet:
            teams = [self.fleet.find_team(self.cfg.default_fleet)]
        else:
            teams = []
        lib = {}
        for tid, tname in teams:
            body = self.get(E.scripts(tid), "Listing scripts in %s" % tname, label="Loading scripts in %s" % tname)
            for s in body.get("scripts") or []:
                if s.get("name"):
                    lib.setdefault(s["name"], []).append(tname)
        items += [{"name": n, "from": "fleet", "kind": "-", "desc": "%s library" % ", ".join(t), "fleets": t} for n, t in lib.items()]
        if hosts:
            ext = ".ps1" if hosts[0]["platform"] == "windows" else ".sh"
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

    def script_text(self, file, hosts):
        """Checks a script file before the card: right kind for every host, not empty, UTF-8 text, and
        within Fleet's 10,000-character limit for ad-hoc scripts. Returns (text, size)."""
        u, base = self.ui, os.path.basename(file)
        if not file.endswith((".ps1", ".sh")):
            u.die("Fleet runs .ps1 (Windows) and .sh (Mac/Linux) scripts, not %s." % base)
        want_win = file.endswith(".ps1")
        wrong = [h for h in hosts if (h["platform"] == "windows") != want_win]
        if wrong and len(hosts) == 1:
            h = wrong[0]
            if want_win:
                u.die("%s is %s; a .ps1 script needs a Windows host." % (h["name"], h["platform"]))
            u.die("%s is Windows; a .sh script needs a Mac or Linux host." % h["name"])
        if wrong:
            u.die("A %s script needs %s hosts; these are not: %s" % (
                ".ps1" if want_win else ".sh", "Windows" if want_win else "Mac or Linux",
                ", ".join("%s (%s)" % (h["name"], h["platform"]) for h in wrong)), "Nothing ran.")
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
        return text, size(nbytes)

    def _shown(self, file):
        home = str(Path.home())
        if file and os.path.abspath(file).startswith(home + os.sep):
            return "~" + os.path.abspath(file)[len(home):]
        return file

    def run_on_host(self, h, file, saved, log, desc="", yes=False):
        """Runs a file or a saved script (by its exact library name) on host h, after the card and [y/N]
        (with yes: after the card, once the script passed the read-only check)."""
        u = self.ui
        if file:
            text, kind = self.script_text(file, [h])
            label = os.path.basename(file)
        else:
            text, label, kind = "", saved, "saved script in %s" % h["team"]
        if yes:
            self.must_be_read_only(label, text, saved, [h])

        u_quiet, u.quiet = u.quiet, False  # the confirmation card always shows, even with -q: it is the safety check
        u._e("")
        u.header("Run %s on %s" % (label, h["name"]))
        u.kv("Host", self.host_card_line())
        u.kv("Script", "%s  %s%s%s" % (self._shown(file) or saved, u.D, kind, u.R))
        if desc:
            u.kv("Does", desc)
        u.kv("Runs as", "SYSTEM" if h["platform"] == "windows" else "root")
        if h["status"] != "online":
            u.warn("%s is %s. Fleet may refuse, or the run may time out." % (h["name"], h["status"]))
        u.err.write("\n")
        ok = self.go_ahead("Run it on %s now?" % h["name"], yes)
        u.quiet = u_quiet
        if not ok:
            u.info("Stopped. Nothing ran.")
            return 0

        t0 = time.time()
        try:
            r = self.fleet.request("POST", E.SCRIPT_RUN_SYNC, "Running the script on %s" % h["name"], body=_run_body(h, text, saved),
                                   timeout=330, label="Running on %s %s(Fleet waits up to 5 min)%s" % (h["name"], u.D, u.R))
        except FleetError as e:
            if saved and e.status == 404:
                self.ui.die("Running %s: not found (404)." % saved,
                            "No script named '%s' in %s. List them: deckhand scripts --fleet \"%s\"" % (saved, h["team"], h["team"]))
            self.fail(e)
        except KeyboardInterrupt:
            u.warn("Cancelled. The script may still run. Check the host's Activity in Fleet: %s" % self.cfg.host_url(h["id"]))
            return 130
        return self.show_result(h, label, r, int(time.time() - t0), log, note=SKIPPED_NOTE if yes else "")[0]

    def run_on_hosts(self, hosts, file, saved, log, desc="", skipped=(), par=PARALLEL, yes=False):
        """Runs one script on several hosts: one card listing them all, one [y/N], then up to par runs
        at a time. Each host's output is printed (and logged) as it finishes, then a summary.
        Exit 0 = every host exited 0; 4 = the only problem was hosts that didn't answer in time; else 1."""
        u, n = self.ui, len(hosts)
        if file:
            text, kind = self.script_text(file, hosts)
            label = os.path.basename(file)
        else:
            fleets = sorted({h["team"] for h in hosts})
            text, label, kind = "", saved, "saved script in %s" % ", ".join(fleets)
        if yes:
            self.must_be_read_only(label, text, saved, hosts)

        u_quiet, u.quiet = u.quiet, False
        u._e("")
        u.header("Run %s on %d hosts" % (label, n))
        u.kv("Script", "%s  %s%s%s" % (self._shown(file) or saved, u.D, kind, u.R))
        if desc:
            u.kv("Does", desc)
        u.kv("Runs as", "SYSTEM" if hosts[0]["platform"] == "windows" else "root")
        u.kv("Hosts", "%d, %d at a time" % (n, min(par, n)))
        for h in hosts[:SHOW_HOSTS]:
            stat = "%s%s online%s" % (u.GRN, u.S["dot"], u.R) if h["status"] == "online" else "%s%s %s%s" % (u.YEL, u.S["skip"], h["status"], u.R)
            u.kv("", "%s%-20s%s %s  %sfleet %s%s" % (u.B, h["name"], u.R, stat, u.D, h["team"], u.R))
        if n > SHOW_HOSTS:
            u.kv("", "%s... and %d more%s" % (u.D, n - SHOW_HOSTS, u.R))
        off = [h for h in hosts if h["status"] != "online"]
        if off:
            u.warn("%d of %d %s not online (%s). Fleet may refuse, or %s may time out." % (
                len(off), n, "is" if len(off) == 1 else "are", _names(off), "its run" if len(off) == 1 else "their runs"))
            u.hint("--online-only leaves them out.")
        if skipped:
            u.info("Left out (not online): %s" % _names(skipped))
        u.err.write("\n")
        ok = self.go_ahead("Run it on these %d hosts now?" % n, yes)
        u.quiet = u_quiet
        if not ok:
            u.info("Stopped. Nothing ran.")
            return 0

        worker = Fleet(self.cfg, None, token=self.fleet.token())   # no spinner per thread; the main thread shows one
        todo, done_q, lock, started = queue.Queue(), queue.Queue(), threading.Lock(), set()
        for h in hosts:
            todo.put(h)

        def work():
            while True:
                try:
                    h = todo.get_nowait()
                except queue.Empty:
                    return
                with lock:
                    started.add(h["id"])
                t0 = time.time()
                st, body = worker.call("POST", E.SCRIPT_RUN_SYNC, _run_body(h, text, saved), timeout=330)
                done_q.put((h, st, body, int(time.time() - t0)))

        for _ in range(min(par, n)):
            threading.Thread(target=work, daemon=True).start()   # daemon: Ctrl+C never waits 5 min for a thread
        rows, finished = [], set()
        try:
            while len(rows) < n:
                h, st, body, secs = u.spin("Running %s on %d hosts %s(%d done; Fleet waits up to 5 min per host)%s" % (
                    label, n, u.D, len(rows), u.R), _next, done_q)
                finished.add(h["id"])
                if 200 <= st < 300:
                    rc, result, logf = self.show_result(h, label, body, secs, log, title=h["name"], note=SKIPPED_NOTE if yes else "")
                else:
                    e = worker.explain("Running the script on %s" % h["name"], st, body,
                                       "No script named '%s' in %s." % (saved, h["team"]) if saved else None)
                    self.rule(h["name"])
                    u.error(str(e), *e.hints)
                    rc, result, logf = 1, "Fleet refused: %s" % (e.reason or ("HTTP %03d" % st if st else "no answer")), None
                rows.append((h, rc, result, secs, logf))
        except KeyboardInterrupt:
            while True:
                try:
                    todo.get_nowait()
                except queue.Empty:
                    break
            with lock:
                running = [h for h in hosts if h["id"] in started and h["id"] not in finished]
                unsent = [h for h in hosts if h["id"] not in started]
            u.warn("Cancelled. Stopped waiting.")
            if running:
                u.hint("Sent, still running (check each host's Activity in Fleet): %s" % _names(running, 20))
            if unsent:
                u.hint("Not sent: %s" % _names(unsent, 20))
            if rows:
                self.summary(rows, n)
            return 130
        return self.summary(rows, n)

    def summary(self, rows, n):
        u = self.ui
        good = sum(1 for r in rows if r[1] == 0)
        late = sum(1 for r in rows if r[1] == 4)
        self.rule("summary")
        render.table(["Host", "Result", "Took", "Log"], [[h["name"], res, duration(s), f.name if f else "-"] for h, _, res, s, f in
                                                           sorted(rows, key=lambda r: (r[1] == 0, r[0]["name"].lower()))])
        if good == n:
            u.ok("All %d hosts finished cleanly." % n)
            return 0
        u._e("%s%s%s %d of %d hosts did not finish cleanly%s" % (u.RED, u.S["err"], u.R + u.B, n - good, n, u.R))
        return 4 if good + late == n else 1

    def show_result(self, h, label, r, secs, log, title="", note=""):
        """Saves the log, prints the output and the verdict for one host. Returns (exit code, short result)."""
        u = self.ui
        r = r if isinstance(r, dict) else {}
        output = r.get("output") or ""
        code = r.get("exit_code")
        msg = (r.get("message") or "").replace("\n", " ")

        logf = self.log_file("run", h["name"]) if log else None
        if logf:
            try:
                logf.write_text("# %s on %s (id %s, fleet %s) at %s\n%s# exit code %s, execution %s\n\n%s\n" % (
                    label, h["name"], h["id"], h["team"], datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "# %s\n" % note if note else "", "-" if code is None else code, r.get("execution_id") or "-", output),
                    encoding="utf-8")
            except OSError:
                logf = None

        if r.get("host_timeout"):
            if title:
                self.rule(title)
            u.warn("%s did not answer within about 5 minutes." % h["name"])
            u.hint("The script may still run. The result will be in the host's Activity: %s" % self.cfg.host_url(h["id"]))
            if msg:
                u.hint("Fleet: " + msg)
            return 4, "no answer in 5 min", logf

        self.rule("%s output" % title if title else "output")
        if output:
            sys.stdout.write(render.diag_color(output.rstrip("\n")) + "\n\n")
            sys.stdout.flush()
        else:
            u.dim("(no output)")
        self.rule()
        if len(output) >= 10000:
            u.dim("Fleet keeps only the last 10,000 characters of output.")
        took = " in %s" % duration(secs)
        who = "%s: " % h["name"] if title else ""
        broken = failed = False
        results = [line for line in output.split("\n") if re.match(r"^RESULT: (PASS|FAIL)", line)]
        if results:
            result = results[-1]
            if result.startswith("RESULT: PASS"):
                clean = re.match(r"^RESULT: PASS +[0-9]+ pass, [0-9]+ fail, [0-9]+ warn", result) and not re.search(
                    r"FullyQualifiedErrorId|^At line:[0-9]+ char:|script\.ps1:[0-9]+ char:", output, re.M)
                if clean:
                    u.ok("%sAll checks passed%s %s%s %s%s" % (who, took, u.D, u.S["sep"], result[len("RESULT: PASS  "):], u.R))
                    short = "checks passed"
                else:
                    u._e("%s%s%s %s%s%s" % (u.RED, u.S["err"], u.R + u.B, who,
                                            "Diagnostic script broke: PowerShell errors in the output or no counts on the RESULT line", u.R))
                    u.hint("Read the output above; the checks are not trustworthy until the script runs clean.")
                    broken, short = True, "script broke"
            else:
                u._e("%s%s%s %s%s%s" % (u.RED, u.S["err"], u.R + u.B, who, "Checks failed" + result[len("RESULT: FAIL"):], u.R))
                failed, short = True, "checks failed"
                if code == 0:
                    u.hint("The script exited 0 but its RESULT line says FAIL; deckhand counts it as failed.")
        elif code == 0:
            u.ok("%sFinished%s %s%s exit code 0%s" % (who, took, u.D, u.S["sep"], u.R))
            short = "exit 0"
        elif code is None:
            u.error("%sFleet returned no exit code." % who, msg)
            short = "no exit code"
        else:
            u._e("%s%s%s %sScript exited with code %s%s" % (u.RED, u.S["err"], u.R + u.B, who, code, u.R))
            if msg:
                u.hint("Fleet: " + msg)
            short = "exit %s" % code
        if logf:
            u.dim("  Saved: %s" % logf)
        return (0 if (not broken and not failed and code == 0) else 1), short, logf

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
            ro = readonly.check(text, readonly.kind_of(f.name))[0]
            rows.append((str(f), short, desc or "-", "read-only" if ro else "changes PC"))
        return rows


def _looks_like_path(s):
    return s.startswith(("~", ".")) or "/" in s or "\\" in s


def _next(q):
    """q.get(), in short waits so Ctrl+C gets through on Windows too."""
    while True:
        try:
            return q.get(timeout=0.25)
        except queue.Empty:
            pass


def _run_body(h, text, saved):
    if saved:
        return {"host_id": h["id"], "script_name": saved, "fleet_id": h["team_id"]}
    return {"host_id": h["id"], "script_contents": text}


def _os_kind(h):
    return "windows" if h["platform"] == "windows" else "unix"


def _names(hosts, most=8):
    names = [h["name"] for h in hosts]
    return ", ".join(names[:most]) + (", and %d more" % (len(names) - most) if len(names) > most else "")


def _script_line(x):
    tag = "diag" if x["from"] == "diag" else "fleet"
    kind = x["kind"] if x["kind"] != "-" else ""
    desc = x["desc"] if x["desc"] != "-" else ""
    return "%-34s %-6s %-10s %s" % (x["name"], tag, kind, desc)


def _short(name):
    """The name without its verb and extension: what to type to get it."""
    return re.sub(r"^(Get|Test|Invoke|Show)-", "", re.sub(r"\.(ps1|sh)$", "", name, flags=re.I))
