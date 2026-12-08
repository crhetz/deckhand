"""Fleet compared with the gitops repo: drift (what differs, by name) and export (a staging folder
from something made in the Fleet UI). Both are read-only for Fleet and for the clone."""
from __future__ import annotations

import json
import re
from pathlib import Path

import yaml

from .. import endpoints as E
from .. import fleetrepo as R
from ..api import fleet_id_of, renamed
from ..gitops.staging import staging_root

PLURAL = {"label": "labels", "report": "reports", "policy": "policies", "script": "scripts"}
SECTION = {"label": "labels", "report": "reports", "policy": "policies", "script": "controls.scripts"}
REPORT_KEYS = ("name", "description", "query", "interval", "platform", "min_osquery_version", "observer_can_run",
               "automations_enabled", "logging", "discard_data")
POLICY_KEYS = ("name", "description", "resolution", "query", "platform", "critical", "calendar_events_enabled")


def slug(name):
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60] or "item"


class _Literal(str):
    pass


class _Dumper(yaml.SafeDumper):
    pass


_Dumper.add_representer(_Literal, lambda d, s: d.represent_scalar("tag:yaml.org,2002:str", s, style="|"))


def to_yaml(item):
    """One gitops list item; multi-line SQL as a | block so it reads like the repo's own files."""
    clean = {k: (_Literal(v.rstrip() + "\n") if isinstance(v, str) and "\n" in v.strip() else v) for k, v in item.items()}
    return yaml.dump([clean], Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=1000)


class FleetRepoCommands:
    # ------------------------------------------------------------------ what Fleet has, by name
    def _fleet_names(self, kind, fid):
        """Names Fleet has for kind in one scope (fid None = global, 0 = unassigned), or None when
        that scope can't hold kind."""
        f = self.fleet
        if kind == "label":
            body = self.get(E.LABELS, "Listing labels", label="Reading labels") or {}
            return sorted({x["name"] for x in body.get("labels") or [] if x.get("label_type") != "builtin" and x.get("name")})
        if kind == "policy":
            body = self.get(E.policies(fid, f.server_major()), "Listing policies", label="Reading policies") or {}
            return sorted({x["name"] for x in body.get("policies") or [] if x.get("name")})
        if kind == "report":
            if fid == 0:
                return None
            body = self.get(E.reports(fid), "Listing reports", label="Reading reports") or {}
            items = renamed(body, "reports", "queries", [])
            return sorted({x["name"] for x in items if x.get("name") and (fleet_id_of(x) or None) == (fid or None)})
        if kind == "script":
            body = self.get(E.scripts(0 if fid is None else fid), "Listing scripts", label="Reading scripts") or {}
            return sorted({x["name"] for x in body.get("scripts") or [] if x.get("name")})
        raise ValueError(kind)

    def _repo(self):
        repo = Path(self.cfg.repo)
        if not (repo / "default.yml").is_file():
            self.ui.die("No gitops clone at %s (no default.yml)." % repo,
                        "Set \"repo\" in the config file or DECKHAND_REPO, or clone it there.")
        return repo

    # ======================================================================== drift
    def c_drift(self, args):
        opts, _ = self.parse(args, max_pos=0)
        repo = self._repo()
        try:
            roots = R.root_files(repo)
        except R.RepoError as e:
            self.ui.die(str(e))
        fleets = {x.get("name", "").lower(): x for x in self.fleet.list_fleets(label="Reading fleets")}
        want = (opts.get("--fleet") or "").strip().lower()
        if opts.get("--global") and want:
            self.ui.usage_die("Give --fleet or --global, not both.")
        if want:
            fid, fname = self.fleet.find_team(opts["--fleet"])
            roots = [r for r in roots if r[0] == "fleet" and (r[1].lower() == fname.lower() or (fid == 0 and r[1].lower() in R.UNASSIGNED))]
            if not roots:
                self.ui.die("No file in fleets/ names the fleet %s." % fname, "Its name: line must match the fleet's name in Fleet.")
        elif opts.get("--global"):
            roots = roots[:1]
        diffs, notes = [], []
        for scope, name, path in roots:
            rel = path.relative_to(repo).as_posix()
            if scope == "global":
                fid, where = None, "Global"
            elif name.lower() in R.UNASSIGNED:
                fid, where = 0, "Unassigned"
            elif name.lower() in fleets:
                fid, where = fleets[name.lower()]["id"], fleets[name.lower()]["name"]
            else:
                diffs.append({"scope": name, "file": rel, "kind": "fleet", "name": name, "side": "repo"})
                continue
            try:
                ours = R.names_in(path)
            except R.RepoError as e:
                self.ui.die(str(e))
            for kind in R.KINDS:
                if kind == "label" and scope != "global":
                    continue
                if ours[kind] is None:
                    notes.append("%s: %s are not in %s, so gitops leaves them alone (not compared)." % (where, PLURAL[kind], rel))
                    continue
                theirs = self._fleet_names(kind, fid)
                if theirs is None:
                    continue
                a, b = set(theirs), set(ours[kind])
                diffs += [{"scope": where, "file": rel, "kind": kind, "name": n, "side": "fleet"} for n in sorted(a - b)]
                diffs += [{"scope": where, "file": rel, "kind": kind, "name": n, "side": "repo"} for n in sorted(b - a)]
        if not want and not opts.get("--global"):
            files = {r[1].lower() for r in roots if r[0] == "fleet"}
            diffs += [{"scope": f["name"], "file": "", "kind": "fleet", "name": f["name"], "side": "fleet"}
                      for k, f in sorted(fleets.items()) if k not in files]
        if opts.get("--json"):
            self.out(json.dumps({"differences": diffs, "not_compared": notes}, indent=2))
            return 1 if diffs else 0
        u = self.ui
        for n in notes:
            u.dim("  " + n)
        if not diffs:
            u.ok("No drift: Fleet and %s agree on every name compared." % repo.name)
            return 0
        scopes = []
        for d in diffs:
            if d["scope"] not in scopes:
                scopes.append(d["scope"])
        for sc in scopes:
            mine = [d for d in diffs if d["scope"] == sc]
            self.out("%s%s%s%s" % (u.B, sc, u.R, ("  " + u.D + mine[0]["file"] + u.R) if mine[0]["file"] else ""))
            for side, text in (("fleet", "Only in Fleet (made in the UI; the next gitops run removes it)"),
                               ("repo", "Only in the repo (not applied yet, or named differently in Fleet)")):
                part = [d for d in mine if d["side"] == side]
                if part:
                    self.out("  %s%s:%s" % (u.YEL if side == "fleet" else u.CYN, text, u.R))
                    for d in part:
                        self.out("    %-7s %s" % (d["kind"], d["name"]))
            self.out("")
        keep = next((d for d in diffs if d["side"] == "fleet" and d["kind"] in R.KINDS), None)
        u.dim("%d difference%s. %s" % (len(diffs), "" if len(diffs) == 1 else "s",
              ("Keep one made in the UI: deckhand export %s \"%s\"%s" % (keep["kind"], keep["name"],
               "" if keep["scope"] in ("Global",) or keep["kind"] == "label" else " --fleet \"%s\"" % keep["scope"])) if keep else ""))
        return 1

    # ======================================================================== export
    def c_export(self, args):
        opts, pos = self.parse(args)
        if len(pos) < 2 or pos[0] not in R.KINDS:
            self.ui.usage_die("What to export, and its name?", "Example: deckhand export policy \"Disk encryption on\"",
                              "What: label, report, policy or script")
        kind, name = pos[0], " ".join(pos[1:])
        repo = self._repo()
        fid, fname = None, "Global"
        if opts.get("--fleet"):
            fid, fname = self.fleet.find_team(opts["--fleet"])
        elif kind == "script":
            fid, fname = self.fleet.find_team(self.cfg.default_fleet) if self.cfg.default_fleet else (0, "Unassigned")
        if kind == "label":
            fid, fname = None, "Global"
        item, text = self._export_item(kind, name, fid, fname)
        target = repo / "default.yml" if fid is None else R.fleet_file(repo, fname)
        if target is None:
            self.ui.die("No file in fleets/ names the fleet %s." % fname, "Its name: line must match the fleet's name in Fleet.")
        rel_target = target.relative_to(repo).as_posix()
        base = "lib/exported/%s" % PLURAL[kind]
        rel_file = "%s/%s" % (base, item["name"] if kind == "script" else slug(item["name"]) + ".yml")
        globbed = R.globbed_by(repo, rel_file)
        if globbed:
            self.ui.die("%s would be picked up by paths: %s in %s, so it would go live by itself." % (rel_file, globbed[0][1], globbed[0][0]),
                        "Not exporting. Move that glob, or use a different folder.")
        if (repo / rel_file).exists():
            self.ui.die("%s is already in the repo." % rel_file, "Nothing to export: deckhand drift shows what differs.")
        with open(target, encoding="utf-8") as fh:
            data = yaml.safe_load(fh) or {}
        if R.section_key(data, kind) is None:
            self.ui.die("%s has no %s section, so gitops doesn't manage %s there." % (rel_target, SECTION[kind], PLURAL[kind]),
                        "Adding one would make gitops delete every one the repo doesn't list. Add it by hand if you mean to.")
        from_target = Path(*([".."] * (len(Path(rel_target).parts) - 1)) or ["."]) / rel_file
        line = from_target.as_posix() if from_target.as_posix().startswith("..") else "./" + rel_file
        folder = opts.get("--as") or "export-%s-%s" % (kind, slug(item["name"]))
        if not re.match(r"^[A-Za-z0-9][A-Za-z0-9._-]*$", folder):
            self.ui.usage_die("--as must be a plain folder name (letters, digits, . _ -).")
        dest = staging_root(self.cfg) / "staging" / folder
        if dest.exists():
            self.ui.die("%s already exists." % dest, "Pick another name with --as, or ship or tidy the old one first.")
        files = dest / "files" / rel_file
        files.parent.mkdir(parents=True)
        files.write_text(text, encoding="utf-8")
        title = "Add %s %s (exported from Fleet)" % (kind, item["name"])
        manifest = {"title": title,
                    "body": "Exported with `deckhand export` from %s in Fleet, so the next gitops run keeps it." % fname,
                    "must_not_exist": [rel_file],
                    "run": [["python", "-m", "deckhand.gitops.addpath", rel_target, SECTION[kind], line]]}
        (dest / "ship.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        (dest / "README.md").write_text(
            "# %s\n\nExported from Fleet (%s) with `deckhand export`.\n\n- File: `%s`\n- Listed in `%s` under `%s` as:\n\n"
            "      - path: %s\n\n`deckhand ship %s` copies the file and adds that line, then runs the pre-flight checks "
            "and shows the change before anything is pushed.\n" % (title, fname, rel_file, rel_target, SECTION[kind], line, folder),
            encoding="utf-8")
        u = self.ui
        u.ok("Staging folder ready: %s" % dest)
        u.kv("File", rel_file)
        u.kv("Adds to", "%s under %s: - path: %s" % (rel_target, SECTION[kind], line))
        u.dim("  Next: deckhand ship %s" % folder)
        return 0

    def _export_item(self, kind, name, fid, fname):
        """(item dict with name, file text)."""
        if kind == "label":
            items = [x for x in (self.get(E.LABELS, "Listing labels", label="Reading labels") or {}).get("labels") or []
                     if x.get("label_type") != "builtin"]
        elif kind == "policy":
            items = (self.get(E.policies(fid, self.fleet.server_major()), "Listing policies", label="Reading policies") or {}).get("policies") or []
        elif kind == "report":
            items = [x for x in renamed(self.get(E.reports(fid), "Listing reports", label="Reading reports") or {}, "reports", "queries", [])
                     if (fleet_id_of(x) or None) == (fid or None)]
        else:
            items = (self.get(E.scripts(0 if fid is None else fid), "Listing scripts", label="Reading scripts") or {}).get("scripts") or []
        x = self.pick_by_name(items, name, "%s in %s" % (kind, fname))
        if kind == "script":
            body = self.get(E.script_contents(x["id"]), "Reading the script", label="Downloading %s" % x["name"])
            if not isinstance(body, str):
                self.ui.die("Fleet did not send %s as text." % x["name"])
            return x, body
        if kind == "label":
            mt = x.get("label_membership_type") or "dynamic"
            out = {"name": x["name"], "description": x.get("description") or ""}
            if mt == "dynamic":
                out.update(query=x.get("query") or "", platform=x.get("platform") or "", label_membership_type="dynamic")
                if not out["platform"]:
                    del out["platform"]
            elif mt == "manual":
                hosts = (self.get(E.label_hosts(x["id"]), "Reading the label's hosts", label="Reading hosts in %s" % x["name"]) or {}).get("hosts") or []
                out.update(label_membership_type="manual", hosts=sorted(h.get("hostname") or h.get("display_name") for h in hosts))
            else:
                self.ui.die("%s is a %s label; deckhand exports dynamic and manual labels only." % (x["name"], mt.replace("_", " ")),
                            "Copy it from the Fleet UI by hand.")
            return x, to_yaml(out)
        keys = REPORT_KEYS if kind == "report" else POLICY_KEYS
        out = {k: x[k] for k in keys if k in x and x[k] not in (None, "", [])}
        return x, to_yaml(out)

    def pick_by_name(self, items, name, what):
        low = name.lower()
        exact = [x for x in items if (x.get("name") or "").lower() == low]
        hits = exact or [x for x in items if low in (x.get("name") or "").lower()]
        if len(hits) == 1:
            return hits[0]
        if not hits:
            self.ui.die("No %s matches '%s'." % (what, name), "See what differs: deckhand drift")
        self.ui.die("'%s' matches %d: %s" % (name, len(hits), ", ".join(x.get("name", "?") for x in hits[:8])), "Use the full name.")
