"""`deckhand serve --check --live`: does Fleet have every script, report and package, and every policy and
label, that the support file names? Reads only. The names are matched the way a run matches them
(supportjobs.py) and the page (glance.py) match them: packages by their full name in any case (swtitle.py),
everything else exactly, capitals included."""
from __future__ import annotations

from . import endpoints as E
from . import swtitle
from .api import Fleet, renamed


def _names(rows, *keys):
    return {r.get(k) for r in rows for k in keys if r.get(k)}


def _package(name, titles):
    """"" when exactly one package has this name; else why not."""
    n = len(swtitle.named(titles, name))
    return "" if n == 1 else "missing" if not n else "%d packages have this name" % n


def live(fleet: Fleet, sup):
    """[(level, what, why)]: "bad" = no fleet has it, or the name fits several; "warn" = some fleets lack
    it, so the item fails for PCs there; "info" = a fleet with none of the items. A list Fleet won't give is an error, never "missing"."""
    acts = list(sup["actions"].values())
    kinds = {a["kind"] for a in acts}
    problems = [(ar["name"], pr) for ar in sup["areas"] for pr in ar["problems"]]
    fleets = [(t["id"], t.get("name") or "?") for t in fleet.list_fleets()]
    out, lacks, odd = [], {a["id"]: [] for a in acts}, {a["id"]: [] for a in acts}
    policies, near = set(), {a["id"]: set() for a in acts}
    everywhere = _names(renamed(fleet.get(E.reports(), "Listing reports") or {}, "reports", "queries", []), "name") if "report" in kinds else set()
    for tid, tname in fleets:
        have = {}
        if "script" in kinds:
            have["script"] = _names((fleet.get(E.scripts(tid), "Listing scripts in %s" % tname) or {}).get("scripts") or [], "name")
        if "report" in kinds:
            have["report"] = everywhere | _names(renamed(fleet.get(E.reports(tid), "Listing reports in %s" % tname) or {}, "reports", "queries", []), "name")
        if "software" in kinds:
            titles = (fleet.get(E.software_titles(tid, installable=True), "Listing packages in %s" % tname) or {}).get("software_titles") or []
        for a in acts:
            why = _package(a["target"], titles) if a["kind"] == "software" else "" if a["target"] in have[a["kind"]] else "missing"
            if why == "missing":
                lacks[a["id"]].append(tname)
                if a["kind"] == "software":
                    near[a["id"]].update(swtitle.similar(titles, a["target"]))
            elif why:
                odd[a["id"]].append("%s in %s" % (why, tname))
        if any(pr["policy"] for _, pr in problems):
            policies |= {p.get("name") for p in fleet.fleet_policies(tid)}
    # a fleet with none of them (phones, say) is one line, not one per item
    none = [n for _, n in fleets if all(n in lacks[a["id"]] for a in acts)] if len(acts) > 1 else []
    if len(none) == len(fleets):
        none = []
    if none:
        out.append(("info", ", ".join(none), "has none of these items, so every one fails for PCs there" if len(none) == 1 else
                    "have none of these items, so every one fails for PCs there"))
    for a in acts:
        what = "%s: %s %s" % (a["title"], {"software": "package"}.get(a["kind"], a["kind"]), a["target"])
        if odd[a["id"]]:
            out.append(("bad", what, "%s; give one of them another name in Fleet" % ", ".join(odd[a["id"]])))
        if fleets and len(lacks[a["id"]]) == len(fleets):
            out.append(("bad", what, "is in no fleet%s" % ("; the full name is needed, and close are: %s" % ", ".join(sorted(near[a["id"]])[:5]) if near[a["id"]] else "")))
        elif set(lacks[a["id"]]) - set(none):
            out.append(("warn", what, "is not in: %s" % ", ".join(n for n in lacks[a["id"]] if n not in none)))
    labels = {x.get("name") for x in (fleet.get(E.LABELS, "Listing labels") or {}).get("labels") or []} if any(
        pr["label"] for _, pr in problems) or any(ar["healthy"] for ar in sup["areas"]) else set()
    for ar in sup["areas"]:
        if ar["healthy"] and ar["healthy"] not in labels:
            out.append(("bad", "%s: label %s" % (ar["name"], ar["healthy"]), "does not exist, so the area never shows \"%s\"" % ar["ok"]))
    for area, pr in problems:
        kind = "policy" if pr["policy"] else "label"
        if pr[kind] not in (policies if pr["policy"] else labels):
            out.append(("bad", "%s: %s %s" % (area, kind, pr[kind]), "does not exist, so the area never shows \"%s\"" % pr["say"]))
    return out, len(fleets)
