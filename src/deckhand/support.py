"""The support desk behind `deckhand serve`: the curated list, who sees what, search, and what a run says.
The at-a-glance view is glance.py (rules) and words.py (sentences).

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
  script:   a saved script from the host's fleet               (asks first if `asks_first` is set, or if
            the script does not pass the read-only check of readonly.py)
  software: install or reinstall a package the host can install (always asks first)
  refetch:  built in; ask the host for fresh details now
`aliases:` on an area or an action adds words a page's search can find it by.
`policy_groups:` sorts the policies on the About part; `hints:` adds a line when several areas need a look together.
`page:` names the folder of a team's own page, next to this file (desklook.py).
Anything listed under `never:` is refused at load time, even if someone adds it above.
"""
from __future__ import annotations

import re
from pathlib import Path

import yaml

from . import endpoints as E
from . import readonly
from .api import Fleet, FleetError, fleet_id_of, fleet_name_of, host_name

TIERS = ["help-desk", "it-support", "engineer"]
TIER_NAMES = {"help-desk": "Help Desk", "it-support": "IT Support", "engineer": "IT Support Engineer"}
ROLE_TIER = {"observer": 0, "observer_plus": 1, "technician": 2, "maintainer": 2, "admin": 2}
ICONS = {"user", "disk", "clock", "net", "drive", "bolt", "pulse", "shield", "list", "refresh", "tray", "power", "lock", "box"}
BUILTINS = {"disk", "uptime", "user", "encryption"}
LEVELS = {"info", "warn", "bad"}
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


def _policy_groups(v):
    """[{name, match: [patterns], count}] from `Name: [patterns]` or `Name: {match: [patterns], count: false}`."""
    if v is None:
        return []
    if not isinstance(v, dict):
        raise SupportError("policy_groups must be group names, each with its policy name patterns.")
    out = []
    for name, g in v.items():
        where = "policy group '%s'" % name
        d = g if isinstance(g, dict) else {"match": g}
        if set(d) - {"match", "count"} or not isinstance(d.get("count", True), bool):
            raise SupportError("%s may only hold match: (name patterns) and count: (true or false)." % where)
        match = _list(d.get("match"), where + " match")
        if not match:
            raise SupportError("%s needs at least one name pattern, like \"Security - *\"." % where)
        out.append({"name": str(name), "match": match, "count": d.get("count", True)})
    return out


def _hints(v, areas):
    """[{areas: [ids], say}]: a line for when every one of these areas needs a look."""
    if v is not None and not isinstance(v, list):
        raise SupportError("hints must be a list, each with areas: and say:.")
    out = []
    for n, x in enumerate(v or [], 1):
        if not isinstance(x, dict) or set(x) != {"areas", "say"} or not isinstance(x["say"], str) or not _list(x["areas"], "hint #%d areas" % n):
            raise SupportError("hint #%d needs areas: (a list of area ids) and say: (one sentence)." % n)
        ids = _list(x["areas"], "hint #%d areas" % n)
        lost = [i for i in ids if i not in areas]
        if lost:
            raise SupportError("hint #%d names area '%s', which is not under areas:." % (n, lost[0]))
        out.append({"areas": ids, "say": x["say"]})
    return out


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
    unknown = sorted(set(data) - {"title", "email_domain", "refetch", "areas", "actions", "never", "page", "policy_groups", "hints"})
    if unknown:
        raise SupportError("%s has unknown key(s): %s" % (p, ", ".join(unknown)))
    page = data.get("page") or ""
    if not isinstance(page, str):
        raise SupportError("%s: page must be the folder of your team's page, like ./page." % p)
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
        bad = sorted(set(a) - {"id", "title", "about", "icon", "who", "report", "script", "software", "do", "asks_first", "aliases"})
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
                        "who": who, "kind": kind, "target": target, "do": do, "asks_first": str(asks), "aliases": _list(a.get("aliases"), where + " aliases")}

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
        bad = sorted(set(ar) - {"id", "name", "icon", "ok", "builtin", "problems", "checks", "fix", "warn_below", "bad_below", "warn_days", "bad_days", "aliases", "healthy"})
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
                raise SupportError("%s: level must be info, warn or bad." % pw)
            problems.append({"label": pr.get("label"), "policy": pr.get("policy"), "say": str(pr["say"]),
                             "detail": str(pr.get("detail") or ""), "level": pr.get("level", "bad"), "check": str(pr.get("check") or ""),
                             "fix": _list(pr.get("fix"), pw + " fix")})
        checks, fix = _list(ar.get("checks"), where + " checks"), _list(ar.get("fix"), where + " fix")
        for ref in checks + fix + [f for pr in problems for f in pr["fix"]]:
            if ref not in actions and ref != REFETCH:
                raise SupportError("%s uses action '%s', which is not under actions:." % (where, ref))
        healthy = ar.get("healthy") or ""
        if not isinstance(healthy, str) or (healthy and (ar.get("builtin") or not problems)):
            raise SupportError("%s: healthy must be one Fleet label, on an area with problems and no builtin." % where)
        areas.append({"id": str(ar["id"]), "name": str(ar["name"]), "icon": icon, "ok": str(ar.get("ok") or "OK"),
                      "builtin": ar.get("builtin"), "problems": problems, "healthy": healthy, "checks": checks, "fix": fix,
                      "aliases": _list(ar.get("aliases"), where + " aliases"),
                      "warn_below": float(ar.get("warn_below", 20)), "bad_below": float(ar.get("bad_below", 10)),
                      "warn_days": float(ar.get("warn_days", 14)), "bad_days": float(ar.get("bad_days", 30))})
    if not areas:
        raise SupportError("%s has no areas:. Add at least one." % p)
    return {"path": str(p), "page": str(p.parent / Path(page).expanduser()) if page else "", "title": str(data.get("title") or "Support Desk"), "email_domain": str(data.get("email_domain") or ""),
            "refetch": refetch_who, "areas": areas, "actions": actions,
            "policy_groups": _policy_groups(data.get("policy_groups")), "hints": _hints(data.get("hints"), {ar["id"] for ar in areas})}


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
                     "icon": "refresh", "who": sup["refetch"], "kind": "refetch", "target": "", "do": "", "asks_first": "", "aliases": []})
    return {a["id"]: a for a in acts}


def public(a):
    return {"id": a["id"], "title": a["title"], "about": a["about"], "icon": a["icon"], "kind": a["kind"],
            "changes": needs_ok(a), "asks_first": a["asks_first"], "aliases": a["aliases"]}


# ============================================================================ does it ask first?
def needs_ok(a):
    """The support file itself says this one changes the PC."""
    return bool(a["asks_first"]) or a["kind"] == "software"


def _may_change(reasons):
    more = len(reasons) - 3
    return "This script may change the PC (%s%s)." % ("; ".join(reasons[:3]), "; and %d more" % more if more > 0 else "")


def why_ask(fleet: Fleet, a, h):
    """For a script without asks_first: "" when the copy in the host's fleet passes the same read-only
    check as `run`, else the sentence to confirm. Read fresh for every run, so an edit in Fleet
    counts at once. A script that can't be read asks first; it is never taken as read-only."""
    tid = fleet_id_of(h)
    try:
        rows = (fleet.get(E.scripts(tid), "Listing scripts in %s" % fleet_name_of(h)) or {}).get("scripts") or []
        sid = next((s.get("id") for s in rows if s.get("name") == a["target"]), None)
        text = fleet.get(E.script_contents(sid), "Reading %s" % a["target"]) if sid is not None else None
    except FleetError as e:
        return "deckhand could not read this script to check that it only reads, so it may change the PC. (%s)" % e
    if sid is None:
        raise FleetError("%s is not in %s's script library." % (a["target"], fleet_name_of(h)),
                         ["Add it to that fleet in the gitops repo, or fix the name in the support file."], 404)
    if not isinstance(text, str):
        return "Fleet did not send this script as text, so deckhand could not check that it only reads. It may change the PC."
    ok, reasons = readonly.check(text, readonly.kind_of(a["target"]))
    return "" if ok else _may_change(reasons)


def warnings(sup, repo):
    """What `serve --check` warns about, as [(what, why)]. Offline: scripts are read from the gitops
    repo clone, so the copy in Fleet may differ; the run itself checks Fleet's copy."""
    out, files = [], {}
    wanted = {a["target"] for a in sup["actions"].values() if a["kind"] == "script" and not a["asks_first"]}
    if wanted and Path(repo).is_dir():
        for p in sorted(Path(repo).rglob("*")):
            if p.name in wanted and ".git" not in p.parts and p.is_file():
                files.setdefault(p.name, []).append(p)
    for a in sup["actions"].values():
        if a["kind"] != "report" and TIERS.index(a["who"]) < TIERS.index("engineer"):
            out.append((a["title"], "is on the %s list, but Fleet refuses scripts and installs for that role. Use who: engineer." % TIER_NAMES[a["who"]]))
        if a["target"] not in wanted or a["kind"] != "script" or a["asks_first"]:
            continue
        if a["target"] not in files:
            out.append((a["title"], "was not checked: %s is not in %s. The desk checks Fleet's copy when it runs." % (a["target"], repo)))
            continue
        for p in files[a["target"]]:
            try:
                ok, reasons = readonly.check(p.read_text(encoding="utf-8-sig"), readonly.kind_of(p.name))
            except (OSError, UnicodeDecodeError) as e:
                ok, reasons = False, ["can't be read: %s" % e]
            if not ok:
                out.append((a["title"], "has no asks_first, but will ask first. %s" % _may_change(reasons)))
                break
    return out


# ============================================================================ search
def search(fleet: Fleet, sup, q):
    q = (q or "").strip()
    if len(q) < 2:
        return []
    hosts = (fleet.get(E.hosts(12, query=q), "Searching hosts") or {}).get("hosts") or []
    if not hosts and "@" not in q and sup.get("email_domain") and re.match(r"^[A-Za-z0-9._-]+$", q):
        hosts = (fleet.get(E.hosts(12, query=q + "@" + sup["email_domain"]), "Searching hosts") or {}).get("hosts") or []
    return [{"id": h["id"], "name": host_name(h), "serial": h.get("hardware_serial") or "", "user": user_email(h),
             "online": h.get("status") == "online", "status": h.get("status") or "", "team": fleet_name_of(h),
             "platform": h.get("platform") or "", "model": h.get("hardware_model") or "", "seen": h.get("seen_time") or ""} for h in hosts]


def user_email(h):
    for m in h.get("device_mapping") or []:
        if m.get("email"):
            return m["email"]
    return ""


# ============================================================================ one host
def load_host(fleet: Fleet, host_id):
    h = (fleet.get(E.host(host_id), "Loading the host") or {}).get("host") or {}
    if not h.get("id"):
        raise FleetError("Fleet's answer for host %s was not what deckhand expected." % host_id)
    st, body = fleet.call("GET", E.host_device_mapping(host_id))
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
