"""deckhand run (also: diag): one script on one host or many, always after a card. A script that
passes the read-only check runs without a question; every other one asks [y/N] (runguard.py)."""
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
from ..api import Fleet, FleetError, error_reason
from ..ui import duration
from .hosts import _duration
from .runguard import RunGuard, kind_text
from .runscripts import ScriptChooser
from ..change import Change
from .targets import MAX_HOSTS, Targets, names as _names, split_names  # noqa: F401 - MAX_HOSTS kept for callers

PARALLEL = 8        # runs at a time on several hosts (--parallel)
BUSY_RETRY_S = 60   # --wait-busy: one try a minute
MAX_WAIT_BUSY = 2 * 3600
MAX_PARALLEL = 20
SHOW_HOSTS = 15     # hosts listed on the confirmation card
NOT_ASKED = "not asked: the script passed the read-only check"
ASKED = "asked first: yes"


class RunCommands(RunGuard, ScriptChooser, Targets):
    # ======================================================================== run (also: diag)
    def c_run(self, args):
        """deckhand run <host> [name|file]: one command for every script. A real file path runs that file;
        anything else is a name matched (scriptmatch: exact, main script, read-only, last pick) against the diag folder and the host's fleet
        library. No name, or several matches: pick from a list. --saved keeps to the fleet library.
        Several hosts (A,B or A B C <script>, --label, --hosts-file): one card, one y/N (none when read-only), run in parallel."""
        opts, pos = self.parse(args)
        saved, log, list_ = opts.get("--saved", ""), not opts.get("--no-log"), opts.get("--list")
        yes = bool(opts.get("--yes"))
        self.dry = bool(opts.get("--dry-run"))
        self.wait_busy = 0
        if opts.get("--wait-busy"):
            self.wait_busy = _duration(opts["--wait-busy"]) or 0
            if not 60 <= self.wait_busy <= MAX_WAIT_BUSY:
                self.ui.usage_die("--wait-busy takes a time from 1m to 2h, like 30m.", "Run: deckhand run --help")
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
        idents = split_names(hostw)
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

    def _shown(self, file):
        home = str(Path.home())
        if file and os.path.abspath(file).startswith(home + os.sep):
            return "~" + os.path.abspath(file)[len(home):]
        return file

    def run_on_host(self, h, file, saved, log, desc="", yes=False):
        """Runs a file or a saved script (by its exact library name) on host h, after the card and [y/N]
        (no [y/N] when it passed the read-only check; yes = refuse one that did not)."""
        u = self.ui
        if file:
            text, kind = self.script_text(file, [h])
            label = os.path.basename(file)
        else:
            text, label, kind = "", saved, "saved script in %s" % h["team"]
        why, pinned = self.check_read_only(label, text, saved, [h], yes)

        ch = Change("run", label, "Run %s on %s" % (label, h["name"]), [h], "Run it on %s now?" % h["name"], yes=not why,
                    undo="only by hand: deckhand can't undo what a script did", check="the output below; later: deckhand logs %s" % h["name"])
        ch.kv("Host", self.host_card_line())
        ch.kv("Script", "%s  %s%s%s" % (self._shown(file) or saved, u.D, kind, u.R))
        if desc:
            ch.kv("Does", desc)
        ch.kv("Kind", kind_text(why))
        ch.kv("Runs as", "SYSTEM" if h["platform"] == "windows" else "root")
        if h["status"] != "online":
            ch.warn("%s is %s. Fleet may refuse, or the run may time out." % (h["name"], h["status"]))

        def act():
            t0 = time.time()
            try:
                r = self._post_when_free(h, text, saved, pinned)
            except FleetError as e:
                ch.done(h, "Fleet refused: %s" % (e.reason or e.status))
                if busy(e.status, e.reason):
                    u.hint("Wait for it: add --wait-busy 30m (deckhand retries each minute).")
                if saved and e.status == 404:
                    self.ui.die("Running %s: not found (404)." % saved,
                                "No script named '%s' in %s. List them: deckhand scripts --fleet \"%s\"" % (saved, h["team"], h["team"]))
                self.fail(e)
            except KeyboardInterrupt:
                ch.done(h, "sent, then cancelled (Ctrl+C); it may still run")
                u.warn("Cancelled. The script may still run. Check the host's Activity in Fleet: %s" % self.cfg.host_url(h["id"]))
                return 130
            rc, result, logf = self.show_result(h, label, r, int(time.time() - t0), log, note=ASKED if why else NOT_ASKED)
            ch.done(h, result, logf)
            return rc
        return self.apply_change(ch, act)

    def _post_when_free(self, h, text, saved, pinned=None):
        """POST the run; with --wait-busy, a busy host is asked again each minute until the time is up."""
        u = self.ui
        deadline = time.time() + getattr(self, "wait_busy", 0)
        while True:
            try:
                return self.fleet.request("POST", E.SCRIPT_RUN_SYNC, "Running the script on %s" % h["name"], body=_run_body(h, text, saved, pinned),
                                          timeout=330, label="Running on %s %s(Fleet waits up to 5 min)%s" % (h["name"], u.D, u.R))
            except FleetError as e:
                if not (busy(e.status, e.reason) and time.time() + BUSY_RETRY_S < deadline):
                    raise
                left = int((deadline - time.time()) // 60)
                u.info("%s is still running another script. Trying again in a minute (%d min left; Ctrl+C stops)." % (h["name"], left))
                u.spin("Waiting for %s" % h["name"], time.sleep, BUSY_RETRY_S)

    def run_on_hosts(self, hosts, file, saved, log, desc="", skipped=(), par=PARALLEL, yes=False):
        """Runs one script on several hosts: one card listing them all, one [y/N] (none when read-only), then up to par runs
        at a time. Each host's output is printed (and logged) as it finishes, then a summary.
        Exit 0 = every host exited 0; 4 = the only problem was hosts that didn't answer in time; else 1."""
        u, n = self.ui, len(hosts)
        if file:
            text, kind = self.script_text(file, hosts)
            label = os.path.basename(file)
        else:
            fleets = sorted({h["team"] for h in hosts})
            text, label, kind = "", saved, "saved script in %s" % ", ".join(fleets)
        why, pinned = self.check_read_only(label, text, saved, hosts, yes)

        ch = Change("run", label, "Run %s on %d hosts" % (label, n), hosts, "Run it on these %d hosts now?" % n, yes=not why,
                    undo="only by hand: deckhand can't undo what a script did", check="the summary below; later: deckhand logs <host>")
        ch.kv("Script", "%s  %s%s%s" % (self._shown(file) or saved, u.D, kind, u.R))
        if desc:
            ch.kv("Does", desc)
        ch.kv("Kind", kind_text(why))
        ch.kv("Runs as", "SYSTEM" if hosts[0]["platform"] == "windows" else "root")
        ch.kv("Hosts", "%d, %d at a time" % (n, min(par, n)))
        for h in hosts[:SHOW_HOSTS]:
            stat = "%s%s online%s" % (u.GRN, u.S["dot"], u.R) if h["status"] == "online" else "%s%s %s%s" % (u.YEL, u.S["skip"], h["status"], u.R)
            ch.kv("", "%s%-20s%s %s  %sfleet %s%s" % (u.B, h["name"], u.R, stat, u.D, h["team"], u.R))
        if n > SHOW_HOSTS:
            ch.kv("", "%s... and %d more%s" % (u.D, n - SHOW_HOSTS, u.R))
        off = [h for h in hosts if h["status"] != "online"]
        if off:
            ch.warn("%d of %d %s not online (%s). Fleet may refuse, or %s may time out." % (
                len(off), n, "is" if len(off) == 1 else "are", _names(off), "its run" if len(off) == 1 else "their runs"))
            ch.hint("--online-only leaves them out.")
        if skipped:
            ch.info("Left out (not online): %s" % _names(skipped))
        return self.apply_change(ch, lambda: self._run_many(ch, hosts, text, saved, label, log, par, why, pinned))

    def _run_many(self, ch, hosts, text, saved, label, log, par, why, pinned):
        u, n = self.ui, len(hosts)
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
                deadline = t0 + self.wait_busy
                while True:
                    st, body = worker.call("POST", E.SCRIPT_RUN_SYNC, _run_body(h, text, saved, pinned), timeout=330)
                    if not (busy(st, error_reason(body)) and time.time() + BUSY_RETRY_S < deadline):
                        break
                    time.sleep(BUSY_RETRY_S)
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
                    rc, result, logf = self.show_result(h, label, body, secs, log, title=h["name"], note=ASKED if why else NOT_ASKED)
                else:
                    e = worker.explain("Running the script on %s" % h["name"], st, body,
                                       "No script named '%s' in %s." % (saved, h["team"]) if saved else None)
                    self.rule(h["name"])
                    u.error(str(e), *e.hints)
                    rc, result, logf = 1, "Fleet refused: %s" % (e.reason or ("HTTP %03d" % st if st else "no answer")), None
                rows.append((h, rc, result, secs, logf))
                ch.done(h, result, logf)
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
            for h in running:
                ch.done(h, "sent, then cancelled (Ctrl+C); it may still run")
            for h in unsent:
                ch.done(h, "not sent (Ctrl+C)")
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
            u.warn("The start of the output is missing: Fleet keeps only the last 10,000 characters.")
            u.hint("Split the script into parts that each print less: deckhand lint --split %s" % label)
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

def _looks_like_path(s):
    return s.startswith(("~", ".")) or "/" in s or "\\" in s


def _next(q):
    """q.get(), in short waits so Ctrl+C gets through on Windows too."""
    while True:
        try:
            return q.get(timeout=0.25)
        except queue.Empty:
            pass


def busy(status, reason):
    """Fleet's answer when another script is still running on the host (HTTP 409, fleet-v5.0.0
    server/service/scripts.go: RunScriptAlreadyRunningErrMsg)."""
    return status == 409 and "already running" in (reason or "").lower()


def _run_body(h, text, saved, pinned=None):
    """A read-only library script goes as the text that passed the check (pinned, per
    fleet id), not by name, so Fleet can't run a copy edited after the check."""
    if saved and pinned and h["team_id"] in pinned:
        return {"host_id": h["id"], "script_contents": pinned[h["team_id"]]}
    if saved:
        return {"host_id": h["id"], "script_name": saved, "fleet_id": h["team_id"]}
    return {"host_id": h["id"], "script_contents": text}
