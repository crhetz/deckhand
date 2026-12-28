"""One host at a glance: the rules that decide what needs a look, as codes and facts.

No sentences here. Everything a person reads is either from the support file or a Say (a code plus
values), which words.py turns into text. A fact is [label, value, {"s": state}]; the state is there
only when that fact is the reason its area needs a look.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import NamedTuple

from . import render
from .api import fleet_id_of, fleet_name_of, host_name, os_text
from .support import REFETCH, TIER_NAMES, TIERS, public, visible

RANK = {"ok": 0, "warn": 1, "bad": 2}


class Say(NamedTuple):
    code: str
    args: dict


def T(code, **args):
    return Say(code, args)


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def when(iso):
    """A Fleet time, or None. Fleet sends 0001-01-01 or 2000-01-01 for "never"."""
    try:
        t = datetime.fromisoformat(str(iso or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return t if t.year > 2000 else None


def ago(iso, now=None):
    t = when(iso)
    if t is None:
        return T("ago.never")
    s = max(0, int(((now or datetime.now(timezone.utc)) - t).total_seconds()))
    if s < 90:
        return T("ago.now")
    if s < 3600:
        return T("ago.min", n=s // 60)
    if s < 86400 * 2:
        return T("ago.h", n=s // 3600)
    return T("ago.days", n=s // 86400)


def user_of(h, mapping):
    """render.user_of for a host page plus its separately loaded device mapping."""
    return render.user_of({"end_users": h.get("end_users"), "device_mapping": mapping or h.get("device_mapping")})


def uptime_days(h):
    ns = _num(h.get("uptime"))
    return None if ns is None or ns <= 0 else ns / 1e9 / 86400


# ============================================================================ built-in areas
def _disk(ar, h, mapping, now):
    free, pct = _num(h.get("gigs_disk_space_available")), _num(h.get("percent_disk_space_available"))
    total = _num(h.get("gigs_total_disk_space"))
    if free is None or pct is None:
        return "warn", T("unknown"), T("disk.none"), []
    s = "bad" if pct < ar["bad_below"] else "warn" if pct < ar["warn_below"] else "ok"
    facts = [[T("f.free"), T("gb1", v=free)], [T("f.free_pct"), T("pct", v=pct)]] + ([[T("f.size"), T("gb", v=total)]] if total else [])
    return s, T("disk.free", v=free), T("disk.of", pct=pct, total=total) if total else T("disk.pct", pct=pct), facts


def _uptime(ar, h, mapping, now):
    days = uptime_days(h)
    if days is None:
        return "warn", T("unknown"), T("uptime.none"), []
    s = "bad" if days >= ar["bad_days"] else "warn" if days >= ar["warn_days"] else "ok"
    val = T("uptime.days", n=int(days)) if days >= 1 else T("uptime.h", n=int(days * 24))
    last = h.get("last_restarted_at")
    facts = [[T("f.uptime"), T("days1", v=days)], [T("f.last_restart"), last[:16].replace("T", " ") if last else T("not_reported")]]
    return s, val, T("uptime.restarted", ago=ago(last, now)) if last else "", facts


def _signed_in(ar, h, mapping, now):
    u = user_of(h, mapping)
    if not u:
        return "ok", T("user.none"), T("user.none_line"), []
    emails = [m.get("email") for m in mapping if m.get("email") and m.get("email") != u]
    return "ok", u.split("@")[0], u, [[T("f.user"), e] for e in ([u] + emails)[:3]]


def _encryption(ar, h, mapping, now):
    on = h.get("disk_encryption_enabled")
    if on is None:
        return "warn", T("unknown"), T("enc.none"), []
    k = "on" if on else "off"
    return "ok" if on else "bad", T("enc.%s" % k), T("enc.%s_line" % k), [[T("f.encryption"), T(k)]]


BUILTIN = {"disk": _disk, "uptime": _uptime, "user": _signed_in, "encryption": _encryption}


# ============================================================================ person and about
def _full_name(h, facts):
    name = render.full_name_of(h)
    return ([[T("f.name"), name]] if name else []) + facts


def _person(h, mapping):
    s, val, ln, facts = _signed_in(None, h, mapping, None)
    return dict(_part("person", T("person"), "user", s, val, ln, facts), more=_full_name(h, []))


def _about(h, now):
    unknown = T("not_reported")
    mem = _num(h.get("memory"))
    battery = next((b.get("health") for b in h.get("batteries") or [] if b.get("health")), None)
    failing = sorted(p.get("name") or "?" for p in h.get("policies") or [] if p.get("response") == "fail")
    facts = [[T("f.serial"), h.get("hardware_serial") or unknown], [T("f.model"), h.get("hardware_model") or unknown],
             [T("f.os"), os_text(h) or unknown], [T("f.build"), h.get("build") or unknown],
             [T("f.ip"), h.get("primary_ip") or unknown], [T("f.mac"), h.get("primary_mac") or unknown],
             [T("f.memory"), T("gb", v=mem / 2**30) if mem else unknown]]
    if battery:   # a desktop has none
        facts.append([T("f.battery"), battery])
    if isinstance(h.get("software"), list):
        facts.append([T("f.apps"), str(len(h["software"]))])
    facts += [[T("f.failing"), T("list", names=", ".join(failing[:3]), n=len(failing) - 3) if len(failing) > 3 else ", ".join(failing) or T("none")],
              [T("f.fleet"), fleet_name_of(h)], [T("f.seen"), ago(h.get("seen_time"), now)], [T("f.fresh"), ago(h.get("detail_updated_at"), now)]]
    return _part("about", T("about"), "box", "ok", h.get("hardware_model") or host_name(h), T("about.line", fleet=fleet_name_of(h)), facts)


def _line(h, up, now):
    """The plain device line under the search: online, system, model, uptime. up: the support file's uptime area."""
    online = h.get("status") == "online"
    out = [{"k": "online", "v": T("online") if online else T("offline", ago=ago(h.get("seen_time"), now)), "s": "ok" if online else "warn"}]
    out += [{"k": k, "v": v, "s": "ok"} for k, v in (("os", os_text(h)), ("model", h.get("hardware_model"))) if v]
    days = uptime_days(h)
    if days is not None:
        late = bool(up) and days >= up["warn_days"]
        out.append({"k": "uptime", "v": T("uptime.days", n=int(days)) if days >= 1 else T("uptime.h", n=int(days * 24)),
                    "note": T("uptime.aim", days=up["warn_days"]) if up else "", "s": "warn" if late else "ok", "ring": min(days / 30, 1)})
    return out


def _part(pid, name, icon, s, val, ln, facts):
    return {"id": pid, "name": name, "icon": icon, "s": s, "val": val, "ln": ln, "facts": facts, "more": [],
            "checks": [], "fixes": [], "more_fixes": [], "needs_engineer": False, "aliases": []}


# ============================================================================ the whole view
def _area(ar, h, mapping, vis, now):
    """One area of the support file, and the ids of the fixes it calls for."""
    labels = {(lb.get("name") or "") for lb in h.get("labels") or []}
    answers = {(p.get("name") or ""): p.get("response") for p in h.get("policies") or []}
    hit = next((pr for pr in ar["problems"] if (pr["label"] and pr["label"] in labels)
                or (pr["policy"] and answers.get(pr["policy"]) == "fail")), None)
    more = []
    if ar["builtin"]:
        s, val, ln, facts = BUILTIN[ar["builtin"]](ar, h, mapping, now)
        if hit and RANK[hit["level"]] >= RANK[s]:
            s, val, ln = hit["level"], hit["say"], hit["detail"] or ln
        elif s != "ok" and facts:
            facts = [facts[0] + [{"s": s}]] + facts[1:]
        if ar["builtin"] == "user":
            more = _full_name(h, [])
    else:
        s, val, ln = (hit["level"], hit["say"], hit["detail"]) if hit else ("ok", ar["ok"], T("checks.fine", n=len(ar["problems"])))
        rows = []   # what was checked: the matched problem first, then the rest
        for pr in ar["problems"]:
            st = T("yes" if pr["label"] in labels else "no") if pr["label"] else \
                T({"fail": "failing", "pass": "passing"}.get(answers.get(pr["policy"]), "not_run"))
            rows.append([pr["say"], st, {"s": s}] if pr is hit else [pr["say"], st])
        rows.sort(key=lambda r: len(r) < 3)
        facts, more = rows[:4], rows[4:]
    want = hit["fix"] if hit else (ar["fix"] if s != "ok" else [])
    fixes = [f for f in want if f in vis]
    every = dict.fromkeys(f for f in ar["fix"] + [x for pr in ar["problems"] for x in pr["fix"]] if f in vis)
    return dict(_part(ar["id"], ar["name"], ar["icon"], s, val, ln, facts), more=more, aliases=ar["aliases"],
                checks=[c for c in ar["checks"] if c in vis], fixes=fixes, more_fixes=[f for f in every if f not in fixes],
                needs_engineer=bool(want) and not fixes)


def read(sup, h, mapping, tier, now=None) -> dict:
    """The view for one host. `areas` is the support file's list; `extra` adds what every PC has (the
    person, unless an area already shows them, and about), with the actions no area names."""
    now = now or datetime.now(timezone.utc)
    vis = visible(sup, tier)
    areas = [_area(ar, h, mapping, vis, now) for ar in sup["areas"]]
    issues = [{"area": a["id"], "s": a["s"], "say": a["val"], "detail": a["ln"], "fixes": a["fixes"], "needs_engineer": a["needs_engineer"]}
              for a in areas if a["s"] != "ok"]
    issues.sort(key=lambda i: i["s"] != "bad")
    by_id = {a["id"]: a for a in areas}
    suggested = list(dict.fromkeys(c for i in issues for c in by_id[i["area"]]["checks"]))
    fix_ids = {f for a in areas for f in a["fixes"] + a["more_fixes"]}
    menu = [a["id"] for a in vis.values() if a["id"] not in fix_ids and a["kind"] != "refetch"]
    named = fix_ids | {c for a in areas for c in a["checks"]}
    about = _about(h, now)
    about["checks"] = [i for i in vis if i not in named]
    up = next((ar for ar in sup["areas"] if ar["builtin"] == "uptime"), None)
    return {
        "host": {"id": h["id"], "name": host_name(h), "serial": h.get("hardware_serial") or "", "model": h.get("hardware_model") or "",
                 "os": os_text(h), "platform": h.get("platform") or "", "online": h.get("status") == "online",
                 "status": h.get("status") or "", "seen": ago(h.get("seen_time"), now), "team": fleet_name_of(h),
                 "team_id": fleet_id_of(h), "user": user_of(h, mapping), "full_name": render.full_name_of(h),
                 "uptime_days": uptime_days(h)},
        "line": _line(h, up, now),
        "fresh": ago(h.get("detail_updated_at"), now),
        "tier": tier, "tier_name": TIER_NAMES[TIERS[tier]] if tier >= 0 else T("no_access"),
        "areas": areas, "issues": issues,
        "extra": ([] if any(ar["builtin"] == "user" for ar in sup["areas"]) else [_person(h, mapping)]) + [about],
        "suggested": suggested[:3] + [m for m in menu if m not in suggested][:max(0, 3 - len(suggested))],
        "menu": menu, "refetch": REFETCH in vis,
        "actions": {k: public(a) for k, a in vis.items()},
    }
