"""The support desk's background runs (`deckhand serve`): each action on a PC runs in a thread so the
page can show its steps while it waits. The desk's config, roles, search and glance are in support.py."""
from __future__ import annotations

import json
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

from . import endpoints as E
from .api import Fleet, FleetError, fleet_id_of, fleet_name_of, host_name, renamed
from .support import summarize_rows, summarize_script


class Jobs:
    """Runs actions in the background so the page can show progress. One dict per job."""

    def __init__(self, fleet: Fleet, log_dir=None, sleep=time.sleep, poll_s=5, max_s=900):
        self.fleet, self.log_dir, self.sleep, self.poll_s, self.max_s = fleet, log_dir, sleep, poll_s, max_s
        self.jobs = {}
        self.lock = threading.Lock()
        self._queries = {}

    def get(self, jid):
        with self.lock:
            j = self.jobs.get(jid)
            return dict(j, steps=list(j["steps"]), lines=list(j["lines"])) if j else None

    def _set(self, j, **kw):
        with self.lock:
            j.update(kw)

    def _step(self, j, text):
        with self.lock:
            j["steps"].append(text)

    def start(self, action, h, who, wait=False):
        j = {"id": uuid.uuid4().hex[:12], "action": action["id"], "title": action["title"], "host": host_name(h), "host_id": h["id"],
             "state": "running", "steps": [], "lines": [], "raw": "", "via": "", "started": time.time(), "secs": 0}
        with self.lock:
            self.jobs[j["id"]] = j
        t = threading.Thread(target=self._run, args=(j, action, h, who), daemon=True)
        t.start()
        if wait:
            t.join()
        return j["id"]

    def _run(self, j, a, h, who):
        try:
            getattr(self, "_do_" + a["kind"])(j, a, h)
            if j["state"] == "running":
                self._set(j, state="done")
        except FleetError as e:
            self._set(j, state="failed", lines=[["bad", str(e)]] + [["info", x] for x in e.hints])
        except Exception as e:  # noqa: BLE001 - shown on the page, never swallowed
            self._set(j, state="failed", lines=[["bad", "deckhand hit an error: %s" % e]])
        self._set(j, secs=int(time.time() - j["started"]))
        self._log(j, a, who)

    def _log(self, j, a, who):
        if not self.log_dir:
            return
        try:
            d = Path(self.log_dir)
            d.mkdir(parents=True, exist_ok=True)
            with open(d / ("support-%s.log" % datetime.now().strftime("%Y%m")), "a", encoding="utf-8") as f:
                f.write(json.dumps({"at": datetime.now().isoformat(timespec="seconds"), "who": who, "host": j["host"], "host_id": j["host_id"],
                                    "action": a["id"], "kind": a["kind"], "target": a["target"], "state": j["state"], "secs": j["secs"]}) + "\n")
        except OSError:
            pass

    # --- kinds -------------------------------------------------------------------
    def _do_refetch(self, j, a, h):
        self.fleet.post(E.host_refetch(h["id"]), "Asking %s to refetch" % host_name(h), timeout=30)
        msg = "Asked the PC for fresh details. They usually arrive within a minute." if h.get("status") == "online" else \
              "The PC is %s. It sends fresh details when it is back online." % (h.get("status") or "offline")
        self._set(j, lines=[["ok", msg]], via="Refetch")

    def _do_script(self, j, a, h):
        self._step(j, "Running %s (Fleet waits up to 5 minutes)" % a["target"])
        body = {"host_id": h["id"], "script_name": a["target"], "fleet_id": fleet_id_of(h)}
        try:
            r = self.fleet.request("POST", E.SCRIPT_RUN_SYNC, "Running %s" % a["target"], body=body, timeout=330) or {}
        except FleetError as e:
            if e.status == 404:
                raise FleetError("%s is not in %s's script library." % (a["target"], fleet_name_of(h)),
                                 ["Add it to that fleet in the gitops repo, or fix the name in the support file."], e.status) from e
            raise
        out, code = r.get("output") or "", r.get("exit_code")
        if r.get("host_timeout"):
            self._set(j, state="failed", raw=out, via=a["target"], lines=[["warn", "The PC did not answer within 5 minutes. The script may still run; check the host's activity in Fleet."]])
            return
        self._set(j, raw=out, via=a["target"], lines=summarize_script(out, code), state="done" if code == 0 else "failed")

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
        r = self.fleet.post(E.report_run(qid), "Running %s" % a["target"], body={"host_ids": [h["id"]]}, timeout=90) or {}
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
        want = name.lower()
        names = lambda t: {(t.get("display_name") or "").lower(), (t.get("name") or "").lower()} - {""}
        pick = [t for t in titles if want in names(t)] or [t for t in titles if any(want in n for n in names(t))]
        if not pick:
            raise FleetError("Fleet offers no package called '%s' to %s." % (name, host_name(h)),
                             ["The package must be in the host's fleet (%s)." % (fleet_name_of(h))])
        if len(pick) > 1:
            raise FleetError("'%s' matches several packages: %s" % (name, ", ".join(sorted(t.get("name") or "?" for t in pick))),
                             ["Use the full package name in the support file."])
        return path, pick[0]

    def _wait(self, j, path, tid, done, label):
        """Polls the host's software list until the title's status is in `done`.
        Returns (True, status) or (False, None) after max_s."""
        t0 = time.time()
        while time.time() - t0 < self.max_s:
            self.sleep(self.poll_s)
            for x in (self.fleet.get(path, label) or {}).get("software") or []:
                if x.get("id") == tid and x.get("status") in done:
                    return True, x.get("status")
        return False, None

    def _do_software(self, j, a, h):
        if h.get("status") != "online":
            raise FleetError("%s is %s. Software only installs while the PC is online." % (host_name(h), h.get("status") or "offline"))
        path, t = self._title(h, a["target"])
        tid, name = t["id"], t.get("display_name") or t.get("name") or a["target"]
        if a["do"] == "reinstall" and t.get("status") == "installed":
            self._step(j, "Removing %s" % name)
            self.fleet.post(E.host_software_uninstall(h["id"], tid), "Removing %s" % name)
            ok, st = self._wait(j, path, tid, {None, "failed_uninstall"}, "Checking the removal")
            if not ok:
                raise FleetError("Removing %s did not finish in %d minutes. Nothing was reinstalled." % (name, self.max_s // 60))
            if st == "failed_uninstall":
                raise FleetError("Removing %s failed. Nothing was reinstalled." % name, ["See the host's activity in Fleet for the uninstall output."])
        self._step(j, "Installing %s" % name)
        self.fleet.post(E.host_software_install(h["id"], tid), "Installing %s" % name)
        _, st = self._wait(j, path, tid, {"installed", "failed_install"}, "Checking the install")
        if st == "installed":
            self._set(j, via="Package: " + name, lines=[["ok", "%s installed" % name], ["info", "Refresh in a minute to see the area update."]])
        elif st == "failed_install":
            self._set(j, state="failed", via="Package: " + name, lines=[["bad", "%s failed to install" % name], ["info", "See the host's activity in Fleet for the install output."]])
        else:
            self._set(j, state="failed", via="Package: " + name, lines=[["warn", "Still not finished after %d minutes. Check the host in Fleet." % (self.max_s // 60)]])
