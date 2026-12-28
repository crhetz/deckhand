"""One host at a glance: the rules that decide what needs a look, as codes and facts.

No sentences here. Everything a person reads is either from the support file or a Say (a code plus
values), which words.py turns into text. A fact is [label, value] or [label, value, {"s": state}].

States: ok (Fleet says it is fine), warn and bad (needs a look), none (Fleet does not say, so no page may
show it as fine). A fact has a state only when it was checked.
"""
from __future__ import annotations

from datetime import datetime, timezone
from fnmatch import fnmatch
from typing import NamedTuple

from . import render
from .api import fleet_id_of, fleet_name_of, host_name, os_text
from .support import REFETCH, TIER_NAMES, TIERS, public, visible

RANK = {"none": 0, "ok": 0, "warn": 1, "bad": 2}
STATE = {"info": "none", "warn": "warn", "bad": "bad"}   # a problem's level in the support file -> its state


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


def iso(value):
    """The same time in one form for a page to write out, or "" for never."""
    t = when(value)
    return t.isoformat() if t else ""


def ago(value, now=None):
    t = when(value)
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
        return "none", T("user.none"), T("user.none_line"), []
    emails = [m.get("email") for m in mapping if m.get("email") and m.get("email") != u]
    return "ok", u.split("@")[0], u, [[T("f.user"), e] for e in ([u] + emails)[:3]]


def _encryption(ar, h, mapping, now):
    on = h.get("disk_encryption_enabled")
    if on is None:
        return "warn", T("unknown"), T("enc.none"), []
    k = "on" if on else "off"
    return "ok" if on else "bad", T("enc.%s" % k), T("enc.%s_line" % k), [[T("f.encryption"), T(k)]]


def _number(ar, h):
    """The plain numbers behind disk and uptime, with the support file's limits, for a page that draws them."""
    if ar["builtin"] == "disk":
        free, pct = _num(h.get("gigs_disk_space_available")), _num(h.get("percent_disk_space_available"))
        if free is not None and pct is not None:
            return {"kind": "disk", "free": free, "pct": pct, "total": _num(h.get("gigs_total_disk_space")), "warn": ar["warn_below"], "bad": ar["bad_below"]}
    if ar["builtin"] == "uptime":
        days = uptime_days(h)
        if days is not None:
            return {"kind": "uptime", "days": days, "last": iso(h.get("last_restarted_at")), "warn": ar["warn_days"], "bad": ar["bad_days"]}
    return None


BUILTIN = {"disk": _disk, "uptime": _uptime, "user": _signed_in, "encryption": _encryption}


# ============================================================================ person and about
def _full_name(h, facts):
    name = render.full_name_of(h)
    return ([[T("f.name"), name]] if name else []) + facts


def _person(h, mapping):
    s, val, ln, facts = _signed_in(None, h, mapping, None)
    return dict(_part("person", T("person"), "user", s, val, ln, facts), more=_full_name(h, []))


def _policies(h, groups):
    """The policies by group: {total, failing, groups: [{name, count, total, fail: [names], pass: [names]}]}, or None when
    Fleet sent none. The first group whose pattern fits takes a policy. With groups in the support file the
    rest is "Other" and not counted; without any, all are one group that counts."""
    if h.get("policies") is None:
        return None
    known = groups or [{"name": T("policies"), "match": ["*"], "count": True}]
    out = [{"name": g["name"], "count": g["count"], "total": 0, "fail": [], "pass": []} for g in [*known, {"name": T("policies.other"), "count": False}]]
    for p in sorted(h["policies"], key=lambda p: (p.get("name") or "").lower()):
        name = p.get("name") or "?"
        at = next((i for i, g in enumerate(known) if any(fnmatch(name.lower(), m.lower()) for m in g["match"])), len(known))
        out[at]["total"] += 1
        if p.get("response") in ("fail", "pass"):
            out[at][p["response"]].append(name)
    out = [g for g in out if g["total"]]
    return {"total": sum(g["total"] for g in out), "failing": sum(len(g["fail"]) for g in out), "groups": out}


def _apps(h):
    """[[name, version]] of what Fleet found installed, each once."""
    rows = h.get("software") if isinstance(h.get("software"), list) else []
    return [list(x) for x in sorted({(s.get("display_name") or s["name"], s.get("version") or "") for s in rows if s.get("name")}, key=lambda x: (x[0].lower(), x[1]))]


def _about(h, now, groups=()):
    unknown = T("not_reported")
    mem = _num(h.get("memory"))
    battery = next((b.get("health") for b in h.get("batteries") or [] if b.get("health")), None)
    policies = h.get("policies")
    failing = sorted(p.get("name") or "?" for p in policies or [] if p.get("response") == "fail")
    by_group = _policies(h, groups)
    counted = [n for g in (by_group or {"groups": []})["groups"] if g["count"] for n in g["fail"]]
    failing = counted + [n for n in failing if n not in counted]   # the ones that mark the PC come first
    s = "warn" if counted else "ok" if any(p.get("response") in ("pass", "fail") for p in policies or []) else "none"
    fails = unknown if policies is None else T("list", names=", ".join(failing[:3]), n=len(failing) - 3) if len(failing) > 3 else ", ".join(failing) or T("none")
    facts = [[T("f.serial"), h.get("hardware_serial") or unknown], [T("f.model"), h.get("hardware_model") or unknown],
             [T("f.os"), os_text(h) or unknown], [T("f.build"), h.get("build") or unknown],
             [T("f.ip"), h.get("primary_ip") or unknown], [T("f.mac"), h.get("primary_mac") or unknown],
             [T("f.memory"), T("gb", v=mem / 2**30) if mem else unknown]]
    if battery:   # a desktop has none
        facts.append([T("f.battery"), battery])
    if isinstance(h.get("software"), list):
        facts.append([T("f.apps"), str(len(h["software"]))])
    facts += [[T("f.failing"), fails, {"s": s}],
              [T("f.fleet"), fleet_name_of(h)], [T("f.seen"), ago(h.get("seen_time"), now)], [T("f.fresh"), ago(h.get("detail_updated_at"), now)]]
    return dict(_part("about", T("about"), "box", s, h.get("hardware_model") or host_name(h), T("about.line", fleet=fleet_name_of(h)), facts),
                policies=by_group, apps=_apps(h))


def _line(h, up, now):
    """The plain device line under the search: online, system, model, uptime. up: the support file's uptime area."""
    online = h.get("status") == "online"
    if not when(h.get("detail_updated_at")):   # enrolled, but its details never came: say so instead of leaving gaps
        out = [{"k": "online", "v": T("unconfirmed"), "s": "none"}] if online else [{"k": "online", "v": T("offline", ago=ago(h.get("seen_time"), now)), "s": "warn"}]
        out += [{"k": "os", "v": os_text(h), "s": "ok"}] if os_text(h) else []
        return out + [{"k": "model", "v": h.get("hardware_model") or T("no_model"), "s": "ok"}, {"k": "uptime", "v": T("no_uptime"), "s": "none", "ring": 0}]
    out = [{"k": "online", "v": T("online") if online else T("offline", ago=ago(h.get("seen_time"), now)), "s": "ok" if online else "warn"}]
    out += [{"k": k, "v": v, "s": "ok"} for k, v in (("os", os_text(h)), ("model", h.get("hardware_model"))) if v]
    days = uptime_days(h)
    if days is not None:
        state = "bad" if up and days >= up["bad_days"] else "warn" if up and days >= up["warn_days"] else "ok"
        out.append({"k": "uptime", "v": T("uptime.days", n=int(days)) if days >= 1 else T("uptime.h", n=int(days * 24)),
                    "note": T("uptime.aim", days=up["warn_days"]) if up else "", "s": state, "ring": min(days / 30, 1)})
    return out


def _part(pid, name, icon, s, val, ln, facts):
    return {"id": pid, "name": name, "icon": icon, "s": s, "val": val, "ln": ln, "facts": facts, "more": [],
            "checks": [], "fixes": [], "more_fixes": [], "needs_engineer": False, "aliases": [], "num": None}


# ============================================================================ the whole view
def _checked(problems, hit, labels, answers, confirmed):
    """What was checked, in the file's order. A problem with `check:` reads as that check with Yes or No.
    Problems go from the most basic up, so the checks before the one that matched passed, and those after
    it were not reached. Without a match, Yes needs the area's `healthy:` label (confirmed)."""
    rows, at = [], problems.index(hit) if hit else len(problems)
    for i, pr in enumerate(problems):
        there = pr["label"] in labels if pr["label"] else answers.get(pr["policy"]) == "fail"
        if there:
            s = STATE[pr["level"]]
            rows.append([pr["check"] or pr["say"], T("no" if pr["check"] else "failing" if pr["policy"] else "found"), {"s": s}])
        elif pr["policy"]:
            passed = answers.get(pr["policy"]) == "pass"
            rows.append([pr["check"] or pr["say"], T(("yes" if pr["check"] else "passing") if passed else "not_run"), {"s": "ok" if passed else "none"}])
        elif not pr["check"]:
            rows.append([pr["say"], T("not_found")])
        elif i < at and (hit or confirmed):
            rows.append([pr["check"], T("yes"), {"s": "ok"}])
        else:
            rows.append([pr["check"], T("not_checked"), {"s": "none"}])
    return rows


def _area(ar, h, mapping, vis, now):
    """One area of the support file, and the ids of the fixes it calls for."""
    labels = {(lb.get("name") or "") for lb in h.get("labels") or []}
    answers = {(p.get("name") or ""): p.get("response") for p in h.get("policies") or []}
    hit = next((pr for pr in ar["problems"] if (pr["label"] and pr["label"] in labels)
                or (pr["policy"] and answers.get(pr["policy"]) == "fail")), None)
    more = []
    num = None
    if ar["builtin"]:
        num = _number(ar, h)
        s, val, ln, facts = BUILTIN[ar["builtin"]](ar, h, mapping, now)
        if hit and RANK[STATE[hit["level"]]] >= RANK[s]:
            s, val, ln = STATE[hit["level"]], hit["say"], hit["detail"] or ln
        elif RANK[s] and facts:
            facts = [facts[0] + [{"s": s}]] + facts[1:]
        if ar["builtin"] == "user":
            more = _full_name(h, [])
    else:
        confirmed = ar["healthy"] in labels
        if hit:
            s, val, ln = STATE[hit["level"]], hit["say"], hit["detail"]
        elif ar["healthy"] and not confirmed:
            s, val, ln = "none", T("unconfirmed"), T("unconfirmed.line")
        else:
            s, val, ln = "ok", ar["ok"], T("checks.passed" if confirmed else "checks.fine", n=len(ar["problems"]))
        facts = _checked(ar["problems"], hit, labels, answers, confirmed)
    want = hit["fix"] if hit else (ar["fix"] if RANK[s] else [])
    fixes = [f for f in want if f in vis]
    every = dict.fromkeys(f for f in ar["fix"] + [x for pr in ar["problems"] for x in pr["fix"]] if f in vis)
    return dict(_part(ar["id"], ar["name"], ar["icon"], s, val, ln, facts), more=more, aliases=ar["aliases"],
                checks=[c for c in ar["checks"] if c in vis], fixes=fixes, more_fixes=[f for f in every if f not in fixes],
                needs_engineer=bool(want) and not fixes, num=num)


def _unconfirmed(part):
    """A part of a device that never sent its details: nothing on it is fine, and nothing is wrong either."""
    return dict(part, s="none", facts=[[*f[:2], {"s": "none"}] if len(f) > 2 else f for f in part["facts"]],
                **({} if part["id"] in ("about", "person") else {"val": T("unconfirmed"), "ln": T("no_details"), "fixes": [], "needs_engineer": False}))


def read(sup, h, mapping, tier, now=None) -> dict:
    """The view for one host. `areas` is the support file's list; `extra` adds what every PC has (the
    person, unless an area already shows them, and about), with the actions no area names."""
    now = now or datetime.now(timezone.utc)
    vis = visible(sup, tier)
    areas = [_area(ar, h, mapping, vis, now) for ar in sup["areas"]]
    about = _about(h, now, sup["policy_groups"])
    person = [] if any(ar["builtin"] == "user" for ar in sup["areas"]) else [_person(h, mapping)]
    confirmed = when(h.get("detail_updated_at")) is not None
    if not confirmed:
        areas, person, about = [_unconfirmed(a) for a in areas], [_unconfirmed(p) for p in person], _unconfirmed(about)
    issues = [{"area": a["id"], "s": a["s"], "say": a["val"], "detail": a["ln"], "fixes": a["fixes"], "needs_engineer": a["needs_engineer"]}
              for a in areas if RANK[a["s"]]]
    issues.sort(key=lambda i: i["s"] != "bad")
    by_id = {a["id"]: a for a in areas}
    suggested = list(dict.fromkeys(c for i in issues for c in by_id[i["area"]]["checks"]))
    fix_ids = {f for a in areas for f in a["fixes"] + a["more_fixes"]}
    menu = [a["id"] for a in vis.values() if a["id"] not in fix_ids and a["kind"] != "refetch"]
    named = fix_ids | {c for a in areas for c in a["checks"]}
    about["checks"] = [i for i in vis if i not in named]
    up = next((ar for ar in sup["areas"] if ar["builtin"] == "uptime"), None)
    return {
        "host": {"id": h["id"], "name": host_name(h), "serial": h.get("hardware_serial") or "", "model": h.get("hardware_model") or "",
                 "os": os_text(h), "platform": h.get("platform") or "", "online": h.get("status") == "online",
                 "status": h.get("status") or "", "seen": ago(h.get("seen_time"), now), "team": fleet_name_of(h),
                 "team_id": fleet_id_of(h), "user": user_of(h, mapping), "full_name": render.full_name_of(h),
                 "uptime_days": uptime_days(h), "confirmed": confirmed, "seen_at": iso(h.get("seen_time")),
                 "detail_at": iso(h.get("detail_updated_at")), "enrolled_at": iso(h.get("last_enrolled_at"))},
        "line": _line(h, up, now),
        "fresh": ago(h.get("detail_updated_at"), now),
        "tier": tier, "tier_name": TIER_NAMES[TIERS[tier]] if tier >= 0 else T("no_access"),
        "areas": areas, "issues": issues,
        "extra": person + [about],
        "hints": [x["say"] for x in sup["hints"] if all(RANK[by_id[i]["s"]] for i in x["areas"])],
        "suggested": suggested[:3] + [m for m in menu if m not in suggested][:max(0, 3 - len(suggested))],
        "menu": menu, "refetch": REFETCH in vis,
        "actions": {k: public(a) for k, a in vis.items()},
    }
