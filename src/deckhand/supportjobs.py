"""The support desk's background runs (`deckhand serve`): each action on a PC runs in a thread so the
page can show its steps while it waits. The desk's config, roles, search and glance are in support.py.

A run outlives the window: the server stays up while running() is not empty (serve.py), so a reinstall
that removed an app always gets to ask for the install. One script or software run at a time per PC.
Fleet can't hold both halves of a reinstall itself: it refuses an install while a removal of the same
package is waiting (checked in Fleet 5.0.0), so the desk asks for the install once the removal is done."""
from __future__ import annotations

import json
import threading
import time
import uuid

from . import endpoints as E
from . import change, swtitle
from .api import Fleet, FleetError, fleet_id_of, fleet_name_of, host_name, renamed
from .support import summarize_rows, summarize_script


def delays(first, cap, total):
    """Seconds to wait between polls: starts at first, grows by half each time up to cap, and ends once
    they add up to total. Counted, not clocked, so a support PC that slept does not use up the wait."""
    d, spent = first, 0
    while spent < total:
        yield d
        spent += max(d, 1)
        d = min(d * 1.5, cap)


class Jobs:
    """Runs actions in the background so the page can show progress. One dict per job.
    warn(text) is told when the audit log can't be written."""

    def __init__(self, fleet: Fleet, log_dir=None, sleep=time.sleep, poll_s=5, max_s=900, warn=None, script_max_s=600, again_s=300):
        self.fleet, self.log_dir, self.sleep, self.poll_s, self.max_s = fleet, log_dir, sleep, poll_s, max_s
        self.script_max_s, self.again_s = script_max_s, again_s   # again_s: how long to keep asking for the install after a removal
        self.closed = False
        self.warn = warn or (lambda text: None)
        self.jobs = {}
        self.active = {}   # job id -> job, from start until its last log line is written
        self.lock = threading.Lock()
        self._queries = {}

    def get(self, jid):
        with self.lock:
            j = self.jobs.get(jid)
            return dict(j, steps=list(j["steps"]), at=list(j["at"]), next=list(j["next"]), lines=list(j["lines"])) if j else None

    def _set(self, j, **kw):
        with self.lock:
            j.update(kw)

    def _step(self, j, text, then=()):
        """What the run does now, since when, and what is known to come after it."""
        with self.lock:
            j["steps"].append(text)
            j["at"].append(time.time())
            j["next"] = list(then)

    def running(self):
        """The runs still going, as [{"title", "host", "changes"}]."""
        with self.lock:
            return [{k: j[k] for k in ("title", "host", "changes")} for j in self.active.values()]

    def close_if_idle(self):
        """True when nothing runs, and from then on nothing starts: a click that was still being checked
        when the window closed can't start a run that the stopping desk would cut short."""
        with self.lock:
            self.closed = self.closed or not self.active
            return self.closed

    def active_ids(self):
        with self.lock:
            return set(self.active)

    def start(self, action, h, who, wait=False, changes=False):
        """changes: this run may change the PC. Raises FleetError (409) while another script or software
        run is going on the same PC; reports and refetch may run alongside."""
        j = {"id": uuid.uuid4().hex[:12], "action": action["id"], "title": action["title"], "host": host_name(h), "host_id": h["id"], "serial": h.get("hardware_serial") or "",
             "state": "running", "steps": [], "at": [], "next": [], "lines": [], "raw": "", "via": "", "started": time.time(), "secs": 0,
             "changes": changes, "alone": action["kind"] in ("script", "software"), "log_error": "", "missing": ""}
        with self.lock:
            if self.closed:
                raise FleetError("The support desk is closing, so %s did not start." % j["title"], ["Start it again: deckhand serve"], 503)
            other = next((x for x in self.active.values() if x["alone"] and x["host_id"] == j["host_id"]), None) if j["alone"] else None
            if other:
                raise FleetError("%s is still running on %s, so %s did not start." % (other["title"], j["host"], j["title"]),
                                 ["Wait until it is done, then try again."], 409)
            self.jobs[j["id"]] = self.active[j["id"]] = j
        t = threading.Thread(target=self._run, args=(j, action, h, who), daemon=True)
        t.start()
        if wait:
            t.join()
        return j["id"]

    def _run(self, j, a, h, who):
        try:
            self._log(j, a, who, "started")
            self._do(j, a, h)
            self._log(j, a, who, j["state"])
        finally:
            with self.lock:
                self.active.pop(j["id"], None)

    def _do(self, j, a, h):
        try:
            getattr(self, "_do_" + a["kind"])(j, a, h)
            if j["state"] == "running":
                self._set(j, state="done")
        except FleetError as e:
            self._set(j, state="failed", lines=[["bad", str(e)]] + [["info", x] for x in e.hints])
        except Exception as e:  # noqa: BLE001 - shown on the page, never swallowed
            self._set(j, state="failed", lines=[["bad", "deckhand hit an error: %s" % e]])
        if j["missing"] and j["state"] != "done":   # the first thing to read, whatever went wrong after the removal
            self._set(j, lines=[["bad", j["missing"]]] + j["lines"])
        self._set(j, secs=int(time.time() - j["started"]))

    def _log(self, j, a, who, state):
        """The same audit line as every command-line change (change.py), with via "serve": one when a run
        starts and one when it ends, so a run cut short still leaves a trace."""
        if not self.log_dir:
            return
        ch = change.Change(a["kind"], a["target"], a["title"], [{"id": j["host_id"], "name": j["host"], "serial": j["serial"]}], "", yes=not j["changes"])
        ch.done({"id": j["host_id"]}, "started" if state == "started" else "%s in %ds%s" % (
            state, j["secs"], ". " + j["missing"] if j["missing"] and state != "done" else ""))
        try:
            change.record(self.log_dir, change.entries(ch, who, 0, via="serve", extra={
                "run": j["id"], "state": state, "item": a["id"], "kind": a["kind"], "secs": j["secs"]}))
        except OSError as e:
            if not j["log_error"]:   # once per run
                self._set(j, log_error="The audit log could not be written: %s" % e)
                self.warn("%s on %s: the audit log could not be written: %s" % (j["title"], j["host"], e))

    # --- kinds -------------------------------------------------------------------
    def _do_refetch(self, j, a, h):
        self.fleet.post(E.host_refetch(h["id"]), "Asking %s to refetch" % host_name(h), timeout=30)
        msg = "Asked the PC for fresh details. They usually arrive within a minute." if h.get("status") == "online" else \
              "The PC is %s. It sends fresh details when it is back online." % (h.get("status") or "offline")
        self._set(j, lines=[["ok", msg]], via="Refetch")

    def _do_script(self, j, a, h):
        """Queues the script, then asks for its result, so no Fleet request is held open for minutes."""
        name, target = host_name(h), a["target"]
        if h.get("status") != "online":   # Fleet would queue it and run it whenever the PC is back
            raise FleetError("%s is %s. Scripts only run while the PC is online." % (name, h.get("status") or "offline"))
        self._step(j, "Running %s" % target)
        body = {"host_id": h["id"], "script_name": target, "fleet_id": fleet_id_of(h)}
        try:
            r = self.fleet.post(E.SCRIPT_RUN, "Running %s" % target, body=body) or {}
        except FleetError as e:
            if e.status == 404:
                raise FleetError("%s is not in %s's script library." % (target, fleet_name_of(h)),
                                 ["Add it to that fleet in the gitops repo, or fix the name in the support file."], e.status) from e
            raise
        if not r.get("execution_id"):
            raise FleetError("Fleet took %s but gave no id to follow it by." % target, ["Check the host's activity in Fleet."])
        self._set(j, via=target)
        r = self._script_result(r["execution_id"], target)
        if r is None:
            self._set(j, state="failed", lines=[["warn", "No answer from the PC in %d minutes. The script is still queued and may run later." % (self.script_max_s // 60)],
                                                ["info", "Stop it: deckhand cancel %s" % name]])
            return
        out, code = r.get("output") or "", r["exit_code"]
        lines = summarize_script(out, code)
        if code != 0 and r.get("message"):
            lines.append(["info", r["message"]])
        self._set(j, raw=out, lines=lines, state="done" if code == 0 else "failed")

    def _script_result(self, execution_id, target):
        """The result once the PC has answered, or None after script_max_s."""
        for d in delays(min(self.poll_s, 2), 10, self.script_max_s):
            self.sleep(d)
            try:
                r = self.fleet.get(E.script_result(execution_id), "Reading the result of %s" % target) or {}
            except FleetError as e:
                if e.status in (401, 403):
                    raise
                continue
            if r.get("exit_code") is not None:
                return r
        return None

    def _query_id(self, name, team_id):
        key = (name, team_id)
        if key not in self._queries:
            found = None
            for path in ([E.reports(team_id)] if team_id else []) + [E.reports()]:
                qs = renamed(self.fleet.get(path, "Listing reports"), "reports", "queries", [])
                hit = [q for q in qs if q.get("name") == name]
                if hit:
                    found = hit[0]["id"]
                    break
            if not found:
                raise FleetError("No report named '%s' in this host's fleet or in global reports." % name,
                                 ["Fix the name in the support file, or add the report in the gitops repo."])
            self._queries[key] = found
        return self._queries[key]

    def _do_report(self, j, a, h):
        qid = self._query_id(a["target"], fleet_id_of(h))
        self._step(j, "Asking the PC (live report)")
        try:
            r = self.fleet.post(E.report_run(qid), "Running %s" % a["target"], body={"host_ids": [h["id"]]}, timeout=90) or {}
        except FleetError as e:
            if e.status == 404:   # deleted or replaced in Fleet since: look the name up again next time
                self._queries.pop((a["target"], fleet_id_of(h)), None)
            raise
        res = (r.get("results") or [{}])[0] if r.get("results") else {}
        if res.get("error"):
            self._set(j, state="failed", via="Report: " + a["target"], lines=[["bad", "The PC answered with an error: %s" % res["error"]]])
            return
        if not r.get("responded_host_count") and not res.get("rows"):
            self._set(j, state="failed", via="Report: " + a["target"],
                      lines=[["warn", "The PC did not answer in time. Is it online?"]])
            return
        rows = res.get("rows") or []
        raw = "\n".join(json.dumps(x) for x in rows)
        self._set(j, raw=raw, via="Report: " + a["target"], lines=summarize_rows(rows))

    def _title(self, h, name):
        path = E.host_software(h["id"])
        titles = (self.fleet.get(path, "Listing software for %s" % host_name(h)) or {}).get("software") or []
        pick = swtitle.named(titles, name)
        if len(pick) == 1:
            return path, pick[0]
        if pick:
            raise FleetError("%d packages are called '%s' in %s, so nothing was started." % (len(pick), name, fleet_name_of(h)),
                             ["Give one of them another name in Fleet, then use that name in the support file."])
        near = swtitle.similar(titles, name)
        raise FleetError("Fleet offers no package called '%s' to %s." % (name, host_name(h)),
                         ["Close: %s. The support file needs the full name." % ", ".join(near[:5]) if near else
                          "The package must be in the host's fleet (%s)." % fleet_name_of(h)])

    def _row(self, path, tid, label):
        """The package's row now, or None when Fleet gave no usable answer: the next poll asks again."""
        try:
            body = self.fleet.get(path, label)
        except FleetError as e:
            if e.status in (401, 403):
                raise   # asking again won't help
            return None
        rows = body.get("software") if isinstance(body, dict) else None
        return next((x for x in rows or [] if x.get("id") == tid), None)

    def _wait_removed(self, path, tid, old):
        """"gone", "failed", or "" when the removal did not end within max_s. old: the removal before this one."""
        for d in delays(self.poll_s, 30, self.max_s):
            self.sleep(d)
            t = self._row(path, tid, "Checking the removal")
            if t and swtitle.removal_id(t) not in ("", old) and t.get("status") != "pending_uninstall":
                return "failed" if t.get("status") == "failed_uninstall" else "gone"
        return ""

    def _wait_installed(self, path, tid, old):
        """"installed", "failed", or "" when the install did not end within max_s. old: the install before
        this one. Fleet tries a failed install again by itself (up to 3 times, each with a new id), so it
        only counts as failed when the next look finds the same failure."""
        failed = None
        for d in delays(self.poll_s, 30, self.max_s):
            self.sleep(d)
            t = self._row(path, tid, "Checking the install")
            if not t or swtitle.install_id(t) in ("", old):
                continue
            if t.get("status") == "installed":
                return "installed"
            if t.get("status") == "failed_install":
                if failed == swtitle.install_id(t):
                    return "failed"
                failed = swtitle.install_id(t)
        return ""

    def _install_after_removal(self, h, path, tid, name, old):
        """The app is off the PC now, so a request that fails is made again for again_s."""
        err = None
        for d in delays(self.poll_s, 30, self.again_s):
            try:
                self.fleet.post(E.host_software_install(h["id"], tid), "Installing %s" % name)
                return
            except FleetError as e:
                if e.status in (401, 403):
                    raise
                err = e
            self.sleep(d)
            # the request may have arrived although its answer did not, or a Fleet policy asked for the install first
            t = self._row(path, tid, "Checking the install")
            if t and (t.get("status") == "pending_install" or (t.get("status") == "installed" and swtitle.install_id(t) not in ("", old))):
                return
        raise FleetError("The install could not be asked for: %s" % err, err.hints, err.status)

    def _remove(self, j, h, path, t, name):
        """Takes the app off the PC, or raises. From the request on, j["missing"] says what a run that
        ends badly leaves behind."""
        tid, pc, then = t["id"], host_name(h), ["Installing %s" % name]
        self._step(j, "Removing %s" % name, then)
        unsure = "%s may be missing from %s: its removal was asked for and nothing was installed. Check the host in Fleet; if %s is gone, install it." % (name, pc, name)
        try:
            self.fleet.post(E.host_software_uninstall(h["id"], tid), "Removing %s" % name)
        except FleetError as e:
            if e.status and e.status < 500:
                raise   # Fleet said no: nothing was removed
            self._step(j, "Fleet's answer got lost; checking whether the removal started", then)
        self._set(j, missing=unsure)
        end = self._wait_removed(path, tid, swtitle.removal_id(t))
        if end == "failed":
            self._set(j, missing="")
            raise FleetError("Removing %s failed. Nothing was reinstalled." % name, ["See the host's activity in Fleet for the uninstall output."])
        if not end:
            raise FleetError("Removing %s did not finish in %d minutes." % (name, self.max_s // 60), ["Fleet may still remove it later."])
        self._set(j, missing="%s was removed from %s and is not confirmed back. Check the host in Fleet; if no install is waiting there, install it from this desk or from Fleet." % (name, pc))

    def _do_software(self, j, a, h):
        if h.get("status") != "online":
            raise FleetError("%s is %s. Software only installs while the PC is online." % (host_name(h), h.get("status") or "offline"))
        path, t = self._title(h, a["target"])
        tid, name, old = t["id"], t.get("display_name") or t.get("name") or a["target"], swtitle.install_id(t)
        self._set(j, via="Package: " + name)
        if t.get("status") in ("pending_install", "pending_uninstall"):
            raise FleetError("Fleet already has %s of %s waiting for %s, so nothing was started." % (
                "an install" if t["status"] == "pending_install" else "a removal", name, host_name(h)), ["Try again when it is done. To see or cancel it: deckhand cancel %s" % host_name(h)])
        again = a["do"] == "reinstall"
        if again and not swtitle.can_remove(t):
            raise FleetError("%s has no uninstall script in Fleet, so it can't be reinstalled. Nothing was started." % name,
                             ["Use do: install in the support file, or add an uninstall script to the package."])
        if again and swtitle.on_pc(t):
            self._remove(j, h, path, t, name)
            self._step(j, "Installing %s" % name)
            self._install_after_removal(h, path, tid, name, old)
        else:
            self._step(j, "%s is not on the PC according to Fleet, so nothing to remove. Installing it" % name if again else "Installing %s" % name)
            self.fleet.post(E.host_software_install(h["id"], tid), "Installing %s" % name)
        end = self._wait_installed(path, tid, old)
        if end == "installed":
            self._set(j, lines=[["ok", "%s installed" % name], ["info", "Refresh in a minute to see the area update."]])
        elif end == "failed":
            self._set(j, state="failed", lines=[["bad", "%s failed to install" % name], ["info", "See the host's activity in Fleet for the install output."]])
        else:
            self._set(j, state="failed", lines=[["warn", "Still not finished after %d minutes. Check the host in Fleet." % (self.max_s // 60)]])
