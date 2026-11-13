"""`deckhand dex`: the DEX dashboard, filled with live data from Fleet.

Reads the fleet's "DEX - Windows device experience" report (one row per PC, with
dex_status / reasons / unknown worked out by the report itself), the app-crash report and
the DEX policies, then writes one self-contained HTML page (data/dex.html with the data
inlined) and opens it. Nothing on any PC changes, so there is no prompt.

Trends: Fleet keeps only the latest report row per PC, so each run adds today's totals to
history-<fleet>.json next to the page; the sparklines grow one point per day you run it.
"""
from __future__ import annotations

import base64
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from .api import Fleet, FleetError

PKG = Path(__file__).resolve().parent
REPORT = "DEX - Windows device experience"
CRASH_REPORT = "DEX - Windows app crashes (7 days)"
TEXT_COLS = {"dex_status", "reasons", "unknown", "top_memory_process", "os_release", "os_build", "model"}
HISTORY_DAYS = 60
LOGO_TYPES = {".png": "image/png", ".svg": "image/svg+xml", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}


def num(v):
    """Report columns arrive as text. '' and NULL stay None (never counted as 0)."""
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return int(f) if f.is_integer() else round(f, 1)


def find_report(fleet: Fleet, team_id, name):
    """The report's id in this fleet. A missing report is an error with the names that do exist."""
    path = "/api/v1/fleet/queries?per_page=1000" + ("&team_id=%d" % team_id if team_id else "")
    qs = (fleet.get(path, "Listing reports", label="Looking for report %s" % name) or {}).get("queries") or []
    hit = [q for q in qs if q.get("name") == name]
    if not hit:
        dex = sorted(q.get("name", "") for q in qs if "DEX" in q.get("name", ""))
        raise FleetError("This fleet has no report named '%s'." % name,
                         ["DEX reports here: " + (", ".join(dex) if dex else "none"),
                          "Add the DEX reports to this fleet in your gitops repo."])
    return hit[0]["id"]


def report_rows(fleet: Fleet, qid, label):
    body = fleet.get("/api/v1/fleet/queries/%d/report" % qid, "Reading %s" % label, label="Reading %s" % label) or {}
    return body.get("results") or []


def minutes_since(iso, now):
    if not iso:
        return None
    try:
        t = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return None
    return max(0, int((now - t).total_seconds() // 60))


def user_of(h):
    for m in h.get("device_mapping") or []:
        if m.get("email"):
            return m["email"].split("@")[0]
    return ""


def build_hosts(rows, hosts, now):
    by_id = {h["id"]: h for h in hosts}
    out = []
    for r in rows:
        c = r.get("columns") or {}
        h = by_id.get(r.get("host_id"), {})
        d = {"id": r.get("host_id"), "host": r.get("host_name") or h.get("display_name") or "?",
             "user": user_of(h), "dex_status": c.get("dex_status") or "incomplete",
             "reason_codes": (c.get("reasons") or "").split(), "unknown_codes": (c.get("unknown") or "").split(),
             "last_seen_min": minutes_since(h.get("seen_time"), now),
             "report_age_min": minutes_since(r.get("last_fetched"), now)}
        for k, v in c.items():
            if k not in ("dex_status", "reasons", "unknown", "dex_schema"):
                d[k] = (v or None) if k in TEXT_COLS else num(v)
        d["model"] = d.get("model") or h.get("hardware_model") or ""
        d["app_crashes_7d"] = d.get("app_crashes_7d") or 0
        out.append(d)
    return out


def top_apps(rows, limit=8):
    """Adds up each PC's top-10 crashing apps (the report's `apps` JSON) across the fleet."""
    agg = {}
    for r in rows:
        try:
            apps = json.loads((r.get("columns") or {}).get("apps") or "[]")
        except ValueError:
            continue
        for a in apps if isinstance(apps, list) else []:
            name = a.get("app") or "unknown"
            e = agg.setdefault(name, {"app": name, "crashes": 0, "hosts": 0, "module": "", "version": ""})
            e["crashes"] += num(a.get("crashes")) or 0
            e["hosts"] += 1
            e["module"] = e["module"] or a.get("module") or ""
            e["version"] = max(e["version"], a.get("version") or "")
    return sorted(agg.values(), key=lambda e: -e["crashes"])[:limit]


def dex_policies(fleet: Fleet, team_id):
    if not team_id:
        return None
    body = fleet.get("/api/v1/fleet/teams/%d/policies" % team_id, "Reading policies", label="Reading DEX policies") or {}
    ps = (body.get("policies") or []) + (body.get("inherited_policies") or [])
    return [{"name": p["name"], "failing": p.get("failing_host_count") or 0} for p in ps if p.get("name", "").startswith("DEX")]


def update_history(path: Path, today: str, na: int, crashes: int):
    try:
        hist = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except (OSError, ValueError):
        hist = {}  # a damaged history only costs the sparklines; say so in the page via fewer points
    hist[today] = {"needs_attention": na, "crashes": crashes}
    days = sorted(hist)[-HISTORY_DAYS:]
    hist = {d: hist[d] for d in days}
    path.write_text(json.dumps(hist, indent=1), encoding="utf-8")
    last = days[-14:]
    return {"dates": last, "needs_attention": [hist[d]["needs_attention"] for d in last], "crashes": [hist[d]["crashes"] for d in last]}


def logo_data(setting):
    """'none' -> no logo. Anything else is a path to an image.
    A missing or odd file is an error, never a quiet no-logo."""
    s = (setting or "none").strip()
    if s.lower() in ("none", "off", "no", ""):
        return None
    p = Path(os.path.expanduser(s))
    mime = LOGO_TYPES.get(p.suffix.lower())
    if not p.is_file():
        raise FleetError("Logo file not found: %s" % p, ["Use \"none\" or the path to a .png/.svg/.jpg."])
    if not mime:
        raise FleetError("Logo must be .png, .svg, .jpg or .webp: %s" % p)
    if p.stat().st_size > 2_000_000:
        raise FleetError("Logo is over 2 MB: %s" % p, ["Use a smaller image; it is embedded in the page."])
    return "data:%s;base64,%s" % (mime, base64.b64encode(p.read_bytes()).decode())


def render(data) -> str:
    tpl = (PKG / "data" / "dex.html").read_text(encoding="utf-8")
    # </ in the JSON would end the <script>; escape it.
    blob = json.dumps(data, separators=(",", ":")).replace("</", "<\\/")
    return tpl.replace("/*DATA*/", blob, 1)


def collect(fleet: Fleet, team_id, team_name, logo, history_file: Path, now=None):
    now = now or datetime.now(timezone.utc)
    qid = find_report(fleet, team_id, REPORT)
    rows = report_rows(fleet, qid, REPORT)
    if not rows:
        raise FleetError("The report '%s' has no results in %s yet." % (REPORT, team_name),
                         ["Fleet fills it as PCs run it (hourly). Check back later, or look at the report in Fleet."])
    tq = "&team_id=%d" % team_id if team_id else ""
    hosts = (fleet.get("/api/v1/fleet/hosts?per_page=1000&device_mapping=true" + tq,
                       "Listing hosts", label="Listing %s PCs" % team_name) or {}).get("hosts") or []
    hosts = [h for h in hosts if h.get("platform") == "windows"]
    try:
        apps = top_apps(report_rows(fleet, find_report(fleet, team_id, CRASH_REPORT), CRASH_REPORT))
    except FleetError as e:  # the crash report is optional, but its absence is shown, not hidden
        apps, apps_note = [], str(e)
    else:
        apps_note = None
    hs = build_hosts(rows, hosts, now)
    na = sum(1 for h in hs if h["dex_status"] == "needs_attention")
    trend = update_history(history_file, now.astimezone().date().isoformat(),
                           na, sum(h["app_crashes_7d"] for h in hs))
    return {"source": "live", "generated": now.isoformat(), "fleet": team_name, "fleet_url": fleet.cfg.fleet_url,
            "report": REPORT, "team_hosts": len(hosts), "hosts": hs, "apps": apps, "apps_note": apps_note,
            "policies": dex_policies(fleet, team_id), "trend": trend, "logo": logo}


def safe_name(s):
    return re.sub(r"[^A-Za-z0-9._-]+", "-", s).strip("-") or "fleet"

