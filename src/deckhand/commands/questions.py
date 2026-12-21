"""Questions for PCs, all read-only: ask (live queries), software (who has what), csp (Windows policy values).

None of these change a PC, so none of them ask y/N. Live queries need the Observer+ role or higher.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

from .. import endpoints as E
from .. import render
from .. import questions as Q
from ..api import Fleet, FleetError, fleet_id_of, host_name, renamed

MAX_LABEL_HOSTS = 50   # live questions to a label go one PC at a time: keep it to a sensible group
PARALLEL = 5


def _columns(rows):
    cols = []
    for r in rows:
        for k in r:
            if k not in cols:
                cols.append(k)
    return cols


class QuestionCommands:
    # ======================================================================== ask
    def c_ask(self, args):
        opts, pos = self.parse(args)
        try:
            qs = Q.load(self.cfg.questions_file)
        except Q.QuestionError as e:
            self.ui.die(str(e), "Fix the file named by the questions_file setting.")
        if opts.get("--list"):
            rows = [[n, q.get("about", ""), ", ".join(k for k in ("all", "windows", "darwin", "linux") if k in q)] for n, q in sorted(qs.items())]
            self.emit(["Question", "About", "Platforms"], rows, opts, footer="deckhand ask <host> <question>   or   any SELECT ...")
            return 0
        label, report = opts.get("--label"), opts.get("--report")
        if label:
            if len(pos) > 1 and not Q.looks_like_sql(" ".join(pos)):
                self.ui.usage_die("With --label, give one question (no host).", "Example: deckhand ask --label Pilot uptime")
            text = " ".join(pos)
        else:
            if not pos:
                self.ui.usage_die("Which host, and what question?", "Example: deckhand ask PC-0001 uptime   (deckhand ask --list)")
            text = " ".join(pos[1:])
        if not report and not text:
            self.ui.usage_die("What question? A saved one or SQL.", "See the saved ones: deckhand ask --list")
        if report and text:
            self.ui.usage_die("Give --report or a question, not both.")
        if not report and not Q.looks_like_sql(text) and text not in qs:
            import difflib
            close = difflib.get_close_matches(text, list(qs), 3, 0.5)
            self.ui.die("No saved question named '%s'." % text,
                        ("Did you mean: %s" % ", ".join(close)) if close else "", "See them all: deckhand ask --list",
                        "Or ask in SQL: deckhand ask <host> \"SELECT ...\"")
        if label:
            return self._ask_label(label, text, report, qs, opts)
        h = self.resolve(pos[0])
        if report:
            return self._ask_report([h], report, opts)
        sql = text if Q.looks_like_sql(text) else Q.sql_for(qs[text], h["platform"])
        if not sql:
            self.ui.die("'%s' has no SQL for %s (%s)." % (text, h["name"], h["platform"]), "See which platforms each question covers: deckhand ask --list")
        r = self._live(self.fleet, h["id"], sql, h["name"])
        if r.get("status") == "offline" or (r.get("rows") is None and not r.get("error")):
            self.ui.warn("%s is offline, so it can't answer now. Last seen: see deckhand host %s" % (h["name"], h["name"]))
            return 4
        if r.get("error"):
            self.ui.die("%s answered with an error: %s" % (h["name"], r["error"]), "Check the SQL, or the table on that platform: https://fleetdm.com/tables")
        rows = r.get("rows") or []
        if not rows:
            self.ui.info("%s answered: no rows." % h["name"])
            if opts.get("--json"):
                self.out("[]")
            return 0
        cols = _columns(rows)
        self.emit(cols, [[x.get(c) for c in cols] for x in rows], opts, raw=rows,
                  footer="%s %s %d row%s" % (h["name"], self.ui.S["sep"], len(rows), "" if len(rows) == 1 else "s"))
        return 0

    def _live(self, fleet, host_id, sql, name):
        try:
            return fleet.post(E.host_live_query(host_id), "Asking %s" % name, body={"query": sql}, timeout=90,
                              label="Asking %s (up to ~25 s)" % name) or {}
        except FleetError as e:
            if fleet.ui is None:
                return {"error": str(e)}
            self.fail(e)

    def _label_hosts(self, label):
        lab = self.find_label(label)
        return lab["name"], self.get_all(lambda pg, n: E.label_hosts(lab["id"], pg, n), "hosts", "Listing hosts in %s" % lab["name"],
                                         label="Loading %s" % lab["name"])

    def _ask_label(self, label, text, report, qs, opts):
        lname, hosts = self._label_hosts(label)
        online = [h for h in hosts if h.get("status") == "online"]
        offline = len(hosts) - len(online)
        if not online:
            self.ui.warn("No PC in %s is online right now (%d offline)." % (lname, offline))
            return 4
        if report:
            return self._ask_report([{"id": h["id"], "name": host_name(h)} for h in online], report, opts, offline)
        if len(online) > MAX_LABEL_HOSTS:
            self.ui.die("%s has %d PCs online; deckhand asks at most %d at once." % (lname, len(online), MAX_LABEL_HOSTS),
                        "Use a smaller label, or save the question as a Fleet report and use --report (one request for all).")
        worker = Fleet(self.cfg, None, token=self.fleet.token())
        worker._major = self.fleet.server_major()

        def one(h):
            sql = text if Q.looks_like_sql(text) else Q.sql_for(qs[text], h.get("platform") or "")
            if not sql:
                return h, {"error": "no SQL for %s" % (h.get("platform") or "this platform")}
            return h, self._live(worker, h["id"], sql, host_name(h))

        with ThreadPoolExecutor(PARALLEL) as pool:
            results = self.ui.spin("Asking %d PCs in %s" % (len(online), lname), lambda: list(pool.map(one, online)))
        return self._show_many([(host_name(h), r.get("rows"), r.get("error")) for h, r in results], opts, offline)

    def _ask_report(self, hosts, name, opts, offline=0):
        reps = renamed(self.get(E.reports(), "Listing reports"), "reports", "queries", [])
        fids = sorted({fleet_id_of(h.get("json") or {}) for h in hosts} - {0})
        for fid in fids:
            reps += renamed(self.get(E.reports(fid), "Listing reports"), "reports", "queries", [])
        rep = self.pick_named(list({r["id"]: r for r in reps if r.get("id") is not None}.values()), name, "report",
                              "Reports here: " + (", ".join(sorted({r.get("name", "?") for r in reps}))[:400] or "none"))
        name = rep["name"]
        body = self.fleet.post(E.report_run(rep["id"]), "Running %s" % name, body={"host_ids": [h["id"] for h in hosts]}, timeout=120,
                               label="Running %s on %d PC%s" % (name, len(hosts), "" if len(hosts) == 1 else "s")) or {}
        names = {h["id"]: h.get("name") or "?" for h in hosts}
        out = []
        for res in body.get("results") or []:
            hid = res.get("host_id") or (res.get("host") or {}).get("id")
            out.append((names.get(hid, (res.get("host") or {}).get("display_name") or str(hid)), res.get("rows"), res.get("error")))
        missing = (body.get("targeted_host_count") or len(hosts)) - (body.get("responded_host_count") or len(out))
        return self._show_many(out, opts, offline, no_answer=max(0, missing))

    def _show_many(self, results, opts, offline=0, no_answer=0):
        rows, errs, answered = [], [], 0
        for name, rs, err in results:
            if err:
                errs.append((name, err))
            elif rs is None:
                no_answer += 1
            else:
                answered += 1
                for r in rs:
                    rows.append(dict({"host": name}, **r))
        cols = _columns(rows) or ["host"]
        foot = "%d answered" % answered + ("  %d no answer" % no_answer if no_answer else "") + \
               ("  %d offline" % offline if offline else "") + ("  %d errors" % len(errs) if errs else "")
        if rows:
            self.emit(cols, [[r.get(c) for c in cols] for r in rows], opts, raw=rows, footer=foot)
        else:
            self.ui.info("No rows came back (%s)." % foot)
            if opts.get("--json"):
                self.out("[]")
        for name, err in errs[:10]:
            self.ui.warn("%s: %s" % (name, err))
        if errs and not answered:
            return 1
        return 4 if not answered else 0  # 4 = nobody answered in time, like a single offline host

    # ======================================================================== software
    def c_software(self, args):
        opts, pos = self.parse(args)
        name = " ".join(pos).strip()
        if not name:
            self.ui.usage_die("Which app?", "Example: deckhand software chrome")
        fid, fname = (None, "all fleets")
        if opts.get("--fleet"):
            fid, fname = self.fleet.find_team(opts["--fleet"])
        titles = self.get(E.software_titles(fid, query=name, per_page=50), "Searching software",
                          label="Looking for %s" % name).get("software_titles") or []
        exact = [t for t in titles if (t.get("name") or "").lower() == name.lower()]
        pick = exact if len(exact) == 1 else titles if len(titles) == 1 else []
        if not pick:
            if not titles:
                self.ui.die("No software named like '%s' in %s." % (name, fname), "Try part of the name: deckhand software %s" % name.split()[0])
            self.ui.error("'%s' matches %d apps. Say which:" % (name, len(titles)))
            self.emit(["App", "Source", "PCs"], [[t.get("name"), t.get("source"), t.get("hosts_count")] for t in titles], {})
            return 2
        t = pick[0]
        if opts.get("--missing"):
            return self._software_missing(t, fid, fname, opts)
        versions = t.get("versions") or []
        if not opts.get("--hosts") and versions and any(v.get("hosts_count") is None for v in versions):
            # The search answer has no per-version counts; the title's own page has them all (one call,
            # instead of one count per version). Fleet refreshes these counts about hourly.
            one = (self.get(E.software_title(t["id"], fid), "Reading %s" % t["name"],
                            label="Reading %s versions" % t["name"]) or {}).get("software_title") or {}
            versions = one.get("versions") or versions
        if opts.get("--vulnerable"):
            versions = [v for v in versions if v.get("vulnerabilities")]
        rows = []
        for v in sorted(versions, key=lambda v: _vkey(v.get("version")), reverse=True):
            vulns = v.get("vulnerabilities") or []
            if opts.get("--hosts"):
                hosts = self._all_hosts(fid, [("software_version_id", v["id"])], "PCs on %s %s" % (t["name"], v.get("version")))
                for h in hosts:
                    rows.append([v.get("version"), host_name(h), h.get("status"), _user(h), len(vulns) or "-"])
            else:   # Fleet sends each version's count with the title; ask only when it didn't
                n = v.get("hosts_count")
                if n is None:
                    n = self.get(E.hosts_count(fid, [("software_version_id", v["id"])]), "Counting PCs",
                                 label="Counting PCs on %s" % v.get("version")).get("count")
                rows.append([v.get("version"), n, len(vulns) or "-", ", ".join(x.get("cve", x) if isinstance(x, dict) else str(x) for x in vulns[:3])])
        foot = "%s %s %s PCs in %s" % (t["name"], self.ui.S["sep"], t.get("hosts_count", "?"), fname)
        if opts.get("--hosts"):
            self.emit(["Version", "PC", "Status", "User", "Vulns"], rows, opts, footer=foot, raw=None)
        else:
            self.emit(["Version", "PCs", "Vulns", "CVEs (first 3)"], rows, opts, footer=foot)
        return 0

    def _software_missing(self, t, fid, fname, opts):
        plat = {"programs": "windows", "apps": "darwin", "deb_packages": "linux", "rpm_packages": "linux"}.get(t.get("source") or "")
        have = {h["id"] for h in self._all_hosts(fid, [("software_title_id", t["id"])], "PCs with %s" % t["name"])}
        everyone = self._all_hosts(fid, [], "PCs in %s" % fname)
        same = [h for h in everyone if not plat or h.get("platform") == plat or
                (plat == "linux" and h.get("platform") not in ("windows", "darwin", "ios", "ipados", "android", "chrome"))]
        miss = [h for h in same if h["id"] not in have]
        rows = [[host_name(h), h.get("platform"), h.get("status"), _user(h)] for h in sorted(miss, key=host_name)]
        self.emit(["PC", "Platform", "Status", "User"], rows, opts,
                  footer="%d of %d %sPCs in %s don't have %s" % (len(miss), len(same), (plat + " ") if plat else "", fname, t["name"]))
        return 0

    def _all_hosts(self, fid, extra, what):
        return self.get_all(lambda pg, n: E.hosts(n, fleet_id=fid, extra=extra, page=pg), "hosts", "Listing hosts", label="Loading %s" % what)

    # ======================================================================== csp
    def c_csp(self, args):
        opts, pos = self.parse(args, max_pos=2)
        if len(pos) < 2:
            self.ui.usage_die("Which host, and which CSP path?", "Example: deckhand csp PC-0001 ./Device/Vendor/MSFT/Policy/Result/System/AllowTelemetry")
        path = pos[1]
        if not CSP_PATH.match(path):
            self.ui.usage_die("That doesn't look like a device CSP path: %s" % path,
                              "It starts with ./Device/Vendor/MSFT/ (or ./Vendor/MSFT/) and has only letters, digits and . _ - / %")
        h = self.resolve(pos[0])
        if h["platform"] != "windows":
            self.ui.die("%s is %s; CSPs are Windows only." % (h["name"], h["platform"]))
        sync = "<SyncBody><Get><CmdID>1</CmdID><Item><Target><LocURI>%s</LocURI></Target></Item></Get></SyncBody>" % path
        sql = "SELECT enrollment_status, mdm_command_output, raw_mdm_command_output FROM mdm_bridge WHERE mdm_command_input = '%s'" % sync
        r = self._live(self.fleet, h["id"], sql, h["name"])
        if r.get("status") == "offline" or (r.get("rows") is None and not r.get("error")):
            self.ui.warn("%s is offline, so it can't answer now." % h["name"])
            return 4
        if r.get("error"):
            self.ui.die("%s answered with an error: %s" % (h["name"], r["error"]))
        row = (r.get("rows") or [{}])[0]
        status, value = _syncml_status(row.get("raw_mdm_command_output") or "")
        value = row.get("mdm_command_output") if row.get("mdm_command_output") not in (None, "") else value
        rc = 0 if status == "200" else 1
        if opts.get("--json"):
            import json
            self.out(json.dumps({"host": h["name"], "path": path, "status": status, "value": value, "enrollment": row.get("enrollment_status")}))
            return rc
        if not status:   # no SyncML status to go by: say so, never a quiet "(no value)"
            raw = (row.get("raw_mdm_command_output") or "").strip()
            self.ui.die("%s answered, but deckhand could not read a status for this Get from its MDM answer." % h["name"],
                        "MDM enrollment on the PC: %s" % (row.get("enrollment_status") or "unknown"),
                        "Raw answer: %s" % (raw[:300] if raw else "(empty)"),
                        "If the PC is not MDM-enrolled, mdm_bridge can't read CSPs.")
        u = self.ui
        u.kv("PC", h["name"])
        u.kv("CSP", path)
        u.kv("MDM", row.get("enrollment_status") or "-")
        u.kv("Status", "%s %s" % (status or "-", STATUS_TEXT.get(status, "")))
        self.out(value if value not in (None, "") else "(no value)")
        return rc


CSP_PATH = re.compile(r"^\./(Device/)?Vendor/MSFT/[A-Za-z0-9._%/-]+$")
STATUS_TEXT = {"200": "(OK)", "404": "(not set, or not found on this PC)", "405": "(not allowed)", "500": "(the PC reported an error)",
               "401": "(not authorized)", "425": "(not allowed for this scope)"}


def _syncml_status(raw):
    """(status code of the Get, value) from mdm_bridge's raw SyncML answer."""
    if not raw:
        return None, None
    try:
        root = ET.fromstring(re.sub(r'\sxmlns="[^"]+"', "", raw, count=0))
    except ET.ParseError:
        return None, None
    status = None
    for st in root.iter("Status"):
        if (st.findtext("Cmd") or "") == "Get":
            status = (st.findtext("Data") or "").strip()
    value = None
    for item in root.iter("Item"):
        if item.find("Data") is not None:
            value = item.findtext("Data")
    return status, value


def _user(h):
    return render.user_of(h) or "-"


def _vkey(v):
    """Sort key for version strings: numbers compare as numbers, text after numbers."""
    return [(0, int(x), "") if x.isdigit() else (1, 0, x) for x in re.split(r"[.\-+ ]", str(v or ""))]
