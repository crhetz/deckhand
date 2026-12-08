"""The support desk behind `deckhand serve`: the curated list, the at-a-glance view, and runs.

Everything the desk can show or run comes from one support file (the `support_file`
setting, YAML). Anything not in it never appears. Each action names the lowest tier that
sees it:
  help-desk   Fleet observer
  it-support  Fleet observer+
  engineer    Fleet technician, maintainer or admin
The tier comes from the person's own Fleet role for the host's fleet (GET /me), so nobody
picks their own. Fleet still checks every call against the same token: the list hides,
Fleet enforces.

Action kinds:
  report:   a saved report (query) run live on the one host   (read only)
  script:   a saved script from the host's fleet               (asks first if `asks_first` is set)
  software: install or reinstall a package the host can install (always asks first)
  refetch:  built in; ask the host for fresh details now
Anything listed under `never:` is refused at load time, even if someone adds it above.
"""
from __future__ import annotations

import json
import re
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import yaml

from .api import Fleet, FleetError, fleet_id_of, fleet_name_of, host_name, os_text, quote, renamed

TIERS = ["help-desk", "it-support", "engineer"]
TIER_NAMES = {"help-desk": "Help Desk", "it-support": "IT Support", "engineer": "IT Support Engineer"}
ROLE_TIER = {"observer": 0, "observer_plus": 1, "technician": 2, "maintainer": 2, "admin": 2}
ICONS = {"user", "disk", "clock", "net", "drive", "bolt", "pulse", "shield", "list", "refresh", "tray", "power", "lock", "box"}
BUILTINS = {"disk", "uptime", "user", "encryption"}
LEVELS = {"warn", "bad"}
REFETCH = "refetch"


class SupportError(Exception):
    def __init__(self, message, hints=()):
        super().__init__(message)
        self.hints = [h for h in hints if h]


# ============================================================================ the file
def _list(v, where):
    if v is None:
        return []
    if isinstance(v, str):
        return [v]
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        raise SupportError("%s must be a list of names." % where)
    return v


def load(path) -> dict:
    """Reads and checks the support file. Any mistake is an error naming the line's item."""
    p = Path(path)
    if not p.is_file():
        raise SupportError("No support file at %s." % p,
                           ["Start from the example: deckhand serve --example > %s" % p,
                            "Or point the \"support_file\" setting at your team's copy."])
    try:
        data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as e:
        raise SupportError("%s is not valid YAML: %s" % (p, e)) from e
    if not isinstance(data, dict):
        raise SupportError("%s must hold areas: and actions:." % p)
    unknown = sorted(set(data) - {"title", "email_domain", "refetch", "areas", "actions", "never"})
    if unknown:
        raise SupportError("%s has unknown key(s): %s" % (p, ", ".join(unknown)))
    never = [n.lower() for n in _list(data.get("never"), "never")]

    actions = {}
    for n, a in enumerate(data.get("actions") or [], 1):
        where = "actions #%d" % n
        if not isinstance(a, dict) or not a.get("id"):
            raise SupportError("%s needs an id." % where)
        aid = str(a["id"])
        where = "action '%s'" % aid
        if aid in actions or aid == REFETCH:
            raise SupportError("%s is listed twice (or uses the built-in name refetch)." % where)
        bad = sorted(set(a) - {"id", "title", "about", "icon", "who", "report", "script", "software", "do", "asks_first"})
        if bad:
            raise SupportError("%s has unknown key(s): %s" % (where, ", ".join(bad)))
        kinds = [k for k in ("report", "script", "software") if a.get(k)]
        if len(kinds) != 1:
            raise SupportError("%s needs exactly one of report:, script: or software:." % where)
        kind = kinds[0]
        who = a.get("who", "engineer")
        if who not in TIERS:
            raise SupportError("%s: who must be one of %s (got %r)." % (where, ", ".join(TIERS), who))
        target = str(a[kind])
        if target.lower() in never:
            raise SupportError("%s runs %s, which is on the never list." % (where, target))
        do = a.get("do", "install")
        if kind == "software" and do not in ("install", "reinstall"):
            raise SupportError("%s: do must be install or reinstall." % where)
        asks = a.get("asks_first") or ""
        if kind == "software" and not asks:
            raise SupportError("%s changes the PC, so it needs asks_first: (one sentence saying what happens)." % where)
        if kind == "report" and asks:
            raise SupportError("%s is a report; reports only read, so asks_first does not apply." % where)
        icon = a.get("icon") or {"report": "pulse", "script": "list", "software": "refresh"}[kind]
        if icon not in ICONS:
            raise SupportError("%s: icon must be one of %s." % (where, ", ".join(sorted(ICONS))))
        actions[aid] = {"id": aid, "title": str(a.get("title") or target), "about": str(a.get("about") or ""), "icon": icon,
                        "who": who, "kind": kind, "target": target, "do": do, "asks_first": str(asks)}

    refetch_who = data.get("refetch", "it-support")
    if refetch_who not in TIERS + ["off"]:
        raise SupportError("refetch: must be one of %s or off." % ", ".join(TIERS))

    areas, seen = [], set()
    for n, ar in enumerate(data.get("areas") or [], 1):
        where = "areas #%d" % n
        if not isinstance(ar, dict) or not ar.get("id") or not ar.get("name"):
            raise SupportError("%s needs an id and a name." % where)
        where = "area '%s'" % ar["id"]
        if ar["id"] in seen:
            raise SupportError("%s is listed twice." % where)
        seen.add(ar["id"])
        bad = sorted(set(ar) - {"id", "name", "icon", "ok", "builtin", "problems", "checks", "fix", "warn_below", "bad_below", "warn_days", "bad_days"})
        if bad:
            raise SupportError("%s has unknown key(s): %s" % (where, ", ".join(bad)))
        if ar.get("builtin") and ar["builtin"] not in BUILTINS:
            raise SupportError("%s: builtin must be one of %s." % (where, ", ".join(sorted(BUILTINS))))
        icon = ar.get("icon", "box")
        if icon not in ICONS:
            raise SupportError("%s: icon must be one of %s." % (where, ", ".join(sorted(ICONS))))
        problems = []
        for m, pr in enumerate(ar.get("problems") or [], 1):
            pw = "%s problem #%d" % (where, m)
            if not isinstance(pr, dict) or bool(pr.get("label")) == bool(pr.get("policy")) or not pr.get("say"):
                raise SupportError("%s needs say: and exactly one of label: or policy:." % pw)
            if pr.get("level", "bad") not in LEVELS:
                raise SupportError("%s: level must be warn or bad." % pw)
            problems.append({"label": pr.get("label"), "policy": pr.get("policy"), "say": str(pr["say"]),
                             "detail": str(pr.get("detail") or ""), "level": pr.get("level", "bad"),
                             "fix": _list(pr.get("fix"), pw + " fix")})
        checks, fix = _list(ar.get("checks"), where + " checks"), _list(ar.get("fix"), where + " fix")
        for ref in checks + fix + [f for pr in problems for f in pr["fix"]]:
            if ref not in actions and ref != REFETCH:
                raise SupportError("%s uses action '%s', which is not under actions:." % (where, ref))
        areas.append({"id": str(ar["id"]), "name": str(ar["name"]), "icon": icon, "ok": str(ar.get("ok") or "OK"),
                      "builtin": ar.get("builtin"), "problems": problems, "checks": checks, "fix": fix,
                      "warn_below": float(ar.get("warn_below", 20)), "bad_below": float(ar.get("bad_below", 10)),
                      "warn_days": float(ar.get("warn_days", 14)), "bad_days": float(ar.get("bad_days", 30))})
    if not areas:
        raise SupportError("%s has no areas:. Add at least one." % p)
    return {"path": str(p), "title": str(data.get("title") or "Support Desk"), "email_domain": str(data.get("email_domain") or ""),
            "refetch": refetch_who, "areas": areas, "actions": actions}


EXAMPLE = Path(__file__).resolve().parent / "data" / "support.example.yml"


# ============================================================================ who is asking
def my_role(me: dict, team_id) -> int:
    """The person's tier for one fleet: -1 = none. Global role wins, else the fleet's role."""
    u = (me or {}).get("user") or me or {}
    if u.get("global_role"):
        return ROLE_TIER.get(u["global_role"], -1)
    for t in u.get("fleets") or u.get("teams") or []:
        if t.get("id") == team_id:
            return ROLE_TIER.get(t.get("role"), -1)
    return -1


def best_role(me: dict) -> int:
    u = (me or {}).get("user") or me or {}
    if u.get("global_role"):
        return ROLE_TIER.get(u["global_role"], -1)
    return max([ROLE_TIER.get(t.get("role"), -1) for t in u.get("fleets") or u.get("teams") or []] or [-1])


def visible(sup, tier):
    acts = [a for a in sup["actions"].values() if TIERS.index(a["who"]) <= tier]
    if sup["refetch"] != "off" and TIERS.index(sup["refetch"]) <= tier:
        acts.append({"id": REFETCH, "title": "Refresh host details", "about": "Ask the PC to send fresh details to Fleet now.",
                     "icon": "refresh", "who": sup["refetch"], "kind": "refetch", "target": "", "do": "", "asks_first": ""})
    return {a["id"]: a for a in acts}


def public(a):
    return {"id": a["id"], "title": a["title"], "about": a["about"], "icon": a["icon"], "kind": a["kind"],
            "changes": bool(a["asks_first"]) or a["kind"] == "software", "asks_first": a["asks_first"]}


# ============================================================================ search
def search(fleet: Fleet, sup, q):
    q = (q or "").strip()
    if len(q) < 2:
        return []
    path = "/api/v1/fleet/hosts?per_page=12&device_mapping=true&query="
    hosts = (fleet.get(path + quote(q), "Searching hosts") or {}).get("hosts") or []
    if not hosts and "@" not in q and sup.get("email_domain") and re.match(r"^[A-Za-z0-9._-]+$", q):
        hosts = (fleet.get(path + quote(q + "@" + sup["email_domain"]), "Searching hosts") or {}).get("hosts") or []
    return [{"id": h["id"], "name": host_name(h), "serial": h.get("hardware_serial") or "", "user": user_email(h),
             "online": h.get("status") == "online", "status": h.get("status") or "", "team": fleet_name_of(h),
             "platform": h.get("platform") or ""} for h in hosts]


def user_email(h):
    for m in h.get("device_mapping") or []:
        if m.get("email"):
            return m["email"]
    return ""


# ============================================================================ at a glance
def ago(iso, now=None):
    if not iso:
        return "never"
    try:
        t = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return "?"
    s = max(0, int(((now or datetime.now(timezone.utc)) - t).total_seconds()))
    if s < 90:
        return "just now"
    if s < 3600:
        return "%d min ago" % (s // 60)
    if s < 86400 * 2:
        return "%d h ago" % (s // 3600)
    return "%d days ago" % (s // 86400)


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _builtin(ar, h, mapping, now):
    b = ar["builtin"]
    if b == "disk":
        free, pct, total = _num(h.get("gigs_disk_space_available")), _num(h.get("percent_disk_space_available")), _num(h.get("gigs_total_disk_space"))
        if free is None or pct is None:
            return "warn", "Unknown", "Fleet has no disk size for this PC yet", []
        s = "bad" if pct < ar["bad_below"] else "warn" if pct < ar["warn_below"] else "ok"
        facts = [["Free", "%.1f GB" % free], ["Free %", "%.0f%%" % pct]] + ([["Size", "%.0f GB" % total]] if total else [])
        return s, "%.0f GB free" % free, "%.0f%% free%s" % (pct, " of %.0f GB" % total if total else ""), facts
    if b == "uptime":
        ns = _num(h.get("uptime"))
        if ns is None or ns <= 0:
            return "warn", "Unknown", "Fleet has no uptime for this PC yet", []
        days = ns / 1e9 / 86400
        s = "bad" if days >= ar["bad_days"] else "warn" if days >= ar["warn_days"] else "ok"
        val = "Up %d day%s" % (int(days), "" if int(days) == 1 else "s") if days >= 1 else "Up %d h" % int(ns / 1e9 / 3600)
        facts = [["Last restart", (h.get("last_restarted_at") or "?")[:16].replace("T", " ")], ["Uptime", "%.1f days" % days]]
        return s, val, "Restarted %s" % ago(h.get("last_restarted_at"), now) if h.get("last_restarted_at") else "", facts
    if b == "user":
        emails = [m.get("email") for m in mapping if m.get("email")]
        if not emails:
            return "ok", "No user", "Fleet has no signed-in user for this PC", []
        return "ok", emails[0].split("@")[0], emails[0], [["User", e] for e in emails[:3]]
    if b == "encryption":
        on = h.get("disk_encryption_enabled")
        if on is None:
            return "warn", "Unknown", "Fleet has not reported disk encryption", []
        return ("ok", "Encrypted", "Disk encryption is on", [["Disk encryption", "On"]]) if on else \
               ("bad", "Not encrypted", "Disk encryption is off", [["Disk encryption", "Off"]])
    raise SupportError("Unknown builtin %s" % b)


def glance(sup, h, mapping, tier, now=None) -> dict:
    """The at-a-glance view for one host, as plain data for the page."""
    now = now or datetime.now(timezone.utc)
    vis = visible(sup, tier)
    labels = {(lb.get("name") or "") for lb in h.get("labels") or []}
    failing = {(p.get("name") or "") for p in h.get("policies") or [] if p.get("response") == "fail"}
    policies = {(p.get("name") or "") for p in h.get("policies") or []}
    areas, issues = [], []
    for ar in sup["areas"]:
        s, val, ln, facts, hit = "ok", ar["ok"], "", [], None
        for pr in ar["problems"]:
            if (pr["label"] and pr["label"] in labels) or (pr["policy"] and pr["policy"] in failing):
                hit = pr
                break
        if ar["builtin"]:
            s, val, ln, facts = _builtin(ar, h, mapping, now)
        if hit:
            if not ar["builtin"] or {"warn": 1, "bad": 2}[hit["level"]] >= {"ok": 0, "warn": 1, "bad": 2}[s]:
                s, val, ln = hit["level"], hit["say"], hit["detail"] or ln
        if not ar["builtin"]:
            # what was checked: matched problem first, then the rest, at most four rows
            rows = []
            for pr in ar["problems"]:
                name = pr["label"] or pr["policy"]
                if pr["label"]:
                    st = "Yes" if name in labels else "No"
                else:
                    st = "Failing" if name in failing else ("Passing" if name in policies else "Not run")
                rows.append((pr is hit, [pr["say"], st]))
            facts = [r for _, r in sorted(rows, key=lambda x: not x[0])][:4]
            if not ln:
                ln = "%d check%s, nothing found" % (len(ar["problems"]), "" if len(ar["problems"]) == 1 else "s") if s == "ok" else ""
        fix_ids = hit["fix"] if hit else (ar["fix"] if s != "ok" else [])
        fixes = [f for f in fix_ids if f in vis]
        all_fix = [f for f in (ar["fix"] + [x for pr in ar["problems"] for x in pr["fix"]]) if f in vis]
        checks = [c for c in ar["checks"] if c in vis]
        areas.append({"id": ar["id"], "name": ar["name"], "icon": ar["icon"], "s": s, "val": val, "ln": ln, "facts": facts,
                      "checks": checks, "fixes": fixes, "more_fixes": [f for f in dict.fromkeys(all_fix) if f not in fixes]})
        if s != "ok":
            needs = bool(fix_ids) and not fixes
            issues.append({"area": ar["id"], "s": s, "say": val, "detail": ln, "fixes": fixes, "needs_engineer": needs})
    issues.sort(key=lambda i: i["s"] != "bad")
    suggested = []
    for i in issues:
        for c in next(a for a in areas if a["id"] == i["area"])["checks"]:
            if c not in suggested:
                suggested.append(c)
    fix_ids = {f for a in areas for f in a["fixes"] + a["more_fixes"]}
    menu = [a["id"] for a in vis.values() if a["id"] not in fix_ids and a["kind"] != "refetch"]
    return {
        "host": {"id": h["id"], "name": host_name(h), "serial": h.get("hardware_serial") or "", "model": h.get("hardware_model") or "",
                 "os": os_text(h), "platform": h.get("platform") or "", "online": h.get("status") == "online",
                 "status": h.get("status") or "", "seen": ago(h.get("seen_time"), now), "team": fleet_name_of(h),
                 "team_id": fleet_id_of(h), "user": next((m.get("email") for m in mapping if m.get("email")), "")},
        "fresh": ago(h.get("detail_updated_at"), now),
        "tier": tier, "tier_name": TIER_NAMES[TIERS[tier]] if tier >= 0 else "No access",
        "areas": areas, "issues": issues,
        "suggested": suggested[:3] + [m for m in menu if m not in suggested][:max(0, 3 - len(suggested))],
        "menu": menu, "refetch": REFETCH in vis,
        "actions": {k: public(a) for k, a in vis.items()},
    }


def load_host(fleet: Fleet, host_id):
    h = (fleet.get("/api/v1/fleet/hosts/%d" % host_id, "Loading the host") or {}).get("host") or {}
    if not h.get("id"):
        raise FleetError("Fleet's answer for host %s was not what deckhand expected." % host_id)
    st, body = fleet.call("GET", "/api/v1/fleet/hosts/%d/device_mapping" % host_id)
    mapping = (body or {}).get("device_mapping") or [] if 200 <= st < 300 and isinstance(body, dict) else []
    return h, mapping


# ============================================================================ runs
DIAG = re.compile(r"^\s*(PASS|FAIL|WARN|INFO)\s+(.*\S)")


def summarize_script(output, code):
    lines = []
    for raw in (output or "").splitlines():
        m = DIAG.match(raw)
        if m:
            lines.append([{"PASS": "ok", "FAIL": "bad", "WARN": "warn", "INFO": "info"}[m.group(1)], re.sub(r"\s{2,}", "  ", m.group(2))])
    fails = [x for x in lines if x[0] in ("bad", "warn")]
    if lines:
        lines = fails[:8] or lines[:6]
        res = [r for r in (output or "").splitlines() if r.startswith("RESULT:")]
        if res:
            lines.insert(0, ["ok" if res[-1].startswith("RESULT: PASS") else "bad", res[-1][len("RESULT: "):].strip()])
        return lines
    tail = [x.strip() for x in (output or "").splitlines() if x.strip()][-5:]
    return [["ok" if code == 0 else "bad", "Exit code %s" % ("?" if code is None else code)]] + [["info", t] for t in tail]


def summarize_rows(rows):
    if not rows:
        return [["ok", "No rows: nothing to report"]]
    out = []
    for r in rows[:6]:
        out.append(["info", ",  ".join("%s: %s" % (k, v) for k, v in r.items() if v not in (None, ""))[:220]])
    if len(rows) > 6:
        out.append(["info", "and %d more rows" % (len(rows) - 6)])
    return out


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
        self.fleet.post("/api/v1/fleet/hosts/%d/refetch" % h["id"], "Asking %s to refetch" % host_name(h), timeout=30)
        msg = "Asked the PC for fresh details. They usually arrive within a minute." if h.get("status") == "online" else \
              "The PC is %s. It sends fresh details when it is back online." % (h.get("status") or "offline")
        self._set(j, lines=[["ok", msg]], via="Refetch")

    def _do_script(self, j, a, h):
        self._step(j, "Running %s (Fleet waits up to 5 minutes)" % a["target"])
        body = {"host_id": h["id"], "script_name": a["target"], "fleet_id": fleet_id_of(h)}
        try:
            r = self.fleet.request("POST", "/api/v1/fleet/scripts/run/sync", "Running %s" % a["target"], body=body, timeout=330) or {}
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
            for path in (["/api/v1/fleet/reports?per_page=1000&fleet_id=%d" % team_id] if team_id else []) + ["/api/v1/fleet/reports?per_page=1000"]:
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
        r = self.fleet.post("/api/v1/fleet/reports/%d/run" % qid, "Running %s" % a["target"], body={"host_ids": [h["id"]]}, timeout=90) or {}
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
        path = "/api/v1/fleet/hosts/%d/software?available_for_install=true&per_page=500" % h["id"]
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
            self.fleet.post("/api/v1/fleet/hosts/%d/software/%d/uninstall" % (h["id"], tid), "Removing %s" % name)
            ok, st = self._wait(j, path, tid, {None, "failed_uninstall"}, "Checking the removal")
            if not ok:
                raise FleetError("Removing %s did not finish in %d minutes. Nothing was reinstalled." % (name, self.max_s // 60))
            if st == "failed_uninstall":
                raise FleetError("Removing %s failed. Nothing was reinstalled." % name, ["See the host's activity in Fleet for the uninstall output."])
        self._step(j, "Installing %s" % name)
        self.fleet.post("/api/v1/fleet/hosts/%d/software/%d/install" % (h["id"], tid), "Installing %s" % name)
        _, st = self._wait(j, path, tid, {"installed", "failed_install"}, "Checking the install")
        if st == "installed":
            self._set(j, via="Package: " + name, lines=[["ok", "%s installed" % name], ["info", "Refresh in a minute to see the area update."]])
        elif st == "failed_install":
            self._set(j, state="failed", via="Package: " + name, lines=[["bad", "%s failed to install" % name], ["info", "See the host's activity in Fleet for the install output."]])
        else:
            self._set(j, state="failed", via="Package: " + name, lines=[["warn", "Still not finished after %d minutes. Check the host in Fleet." % (self.max_s // 60)]])
