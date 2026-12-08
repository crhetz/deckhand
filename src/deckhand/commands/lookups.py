"""Read-only lookups: activity (what happened on a PC) and access (who has which Fleet role)."""
from __future__ import annotations

from .. import endpoints as E
from .. import render
from ..api import FleetError, renamed

TYPES = {
    "ran_script": "Script ran", "ran_script_batch": "Batch script ran", "canceled_run_script": "Script canceled",
    "installed_software": "Software install", "uninstalled_software": "Software uninstall",
    "installed_app_store_app": "App Store install", "canceled_install_software": "Install canceled",
    "canceled_uninstall_software": "Uninstall canceled", "locked_host": "Locked", "unlocked_host": "Unlocked",
    "wiped_host": "Wiped", "added_policy": "Policy added", "ran_live_query": "Live query",
    "resent_configuration_profile": "Profile resent", "read_host_disk_encryption_key": "Disk key viewed",
    "updated_host_mdm_profile": "Profile updated", "mdm_enrolled": "MDM turned on", "mdm_unenrolled": "MDM turned off",
}
DETAIL_KEYS = ("script_name", "software_title", "software_package", "app_store_id", "profile_name", "command_type", "status")


def describe(a):
    """(what, detail) for one activity."""
    d = a.get("details") or {}
    what = TYPES.get(a.get("type") or "", (a.get("type") or "?").replace("_", " ").capitalize())
    parts = []
    for k in DETAIL_KEYS:
        v = d.get(k)
        if v not in (None, "", []):
            parts.append(str(v) if k != "status" else "(%s)" % v)
    return what, " ".join(parts) or "-"


class LookupCommands:
    # ======================================================================== activity
    def c_activity(self, args):
        opts, pos = self.parse(args, max_pos=1)
        if not pos:
            self.ui.usage_die("Which host?", "Example: deckhand activity PC-0001")
        limit = int(opts.get("--limit") or 25)
        h = self.resolve(pos[0])
        past = self.get(E.host_activities(h["id"], per_page=100), "Reading past activity", label="Reading what happened on %s" % h["name"])
        coming = self.get(E.host_upcoming_activities(h["id"]), "Reading upcoming activity", label="Reading what's queued")
        hj = h["json"]
        mdm_ident = hj.get("uuid") or hj.get("hardware_serial") or hj.get("hostname")
        mdm, mdm_note = [], None
        if (hj.get("mdm") or {}).get("enrollment_status") not in (None, "", "Off"):
            st, body = self.fleet.call("GET", E.host_mdm_commands(mdm_ident), label="Reading MDM commands")
            if 200 <= st < 300:
                mdm = (body or {}).get("results") or []
            else:
                mdm_note = "MDM commands not shown: %s" % self.fleet.explain("Reading MDM commands", st, body)
        if opts.get("--json"):
            import json
            self.out(json.dumps({"past": past.get("activities") or [], "upcoming": coming.get("activities") or [], "mdm_commands": mdm}))
            return 0
        rows = []
        for a in coming.get("activities") or []:
            what, detail = describe(a)
            rows.append(["queued", what, detail, a.get("fleet_initiated") and "Fleet" or a.get("actor_full_name") or "-"])
        events = []
        for a in past.get("activities") or []:
            what, detail = describe(a)
            events.append((a.get("created_at") or "", what, detail, a.get("fleet_initiated") and "Fleet" or a.get("actor_full_name") or "-"))
        for c in mdm:
            events.append((c.get("updated_at") or "", "MDM command", "%s (%s)" % (c.get("request_type") or "?", c.get("status") or "?"), "-"))
        events.sort(key=lambda e: e[0], reverse=True)
        for when, what, detail, who in events[:limit]:
            rows.append([render.ago(when), what, detail, who])
        u = self.ui
        u._e("%s%s%s  %s" % (u.B, h["name"], u.R, u.D + "fleet " + h["team"] + u.R))
        if not rows:
            self.ui.info("Nothing recorded for %s yet." % h["name"])
        self.emit(["When", "What", "Detail", "By"], rows, opts, flex=2,
                  footer="%d queued %s %d of %d past items" % (len(coming.get("activities") or []), u.S["sep"], min(limit, len(events)), len(events)))
        if mdm_note:
            u.dim("  " + mdm_note)
        return 0

    # ======================================================================== access
    def c_access(self, args):
        opts, pos = self.parse(args)
        want = " ".join(pos).strip().lower()
        try:
            users = (self.fleet.get(E.users(), "Listing users", label="Reading Fleet users") or {}).get("users") or []
        except FleetError as e:
            if e.status == 403:
                self.ui.die("Your Fleet role can't list users (403).", "Only admins can. Ask a Fleet admin to run deckhand access.")
            self.fail(e)
        fleets = {f.get("name", "").lower(): f for f in self.fleet.list_fleets()} if want else {}
        fleet = fleets.get(want) if want else None
        rows = []
        for x in sorted(users, key=lambda x: (x.get("name") or x.get("email") or "").lower()):
            if opts.get("--api-only") and not x.get("api_only"):
                continue
            roles = renamed(x, "fleets", "teams", [])
            if fleet:
                role = x.get("global_role") and "%s (global)" % x["global_role"] or \
                    next((r.get("role") for r in roles if r.get("id") == fleet.get("id")), None)
                if not role:
                    continue
                where = role
            else:
                if want and want not in (x.get("name") or "").lower() and want not in (x.get("email") or "").lower():
                    continue
                where = ("%s (global)" % x["global_role"]) if x.get("global_role") else \
                    ", ".join("%s on %s" % (r.get("role"), r.get("name")) for r in roles) or "no role"
            rows.append([x.get("name") or "-", x.get("email") or "-", where, "API" if x.get("api_only") else "SSO" if x.get("sso_enabled") else "password"])
        if want and not rows:
            self.ui.info("No one matches '%s'." % want)
            return 0
        self.emit(["Name", "Email", "Role" if fleet else "Roles", "Sign-in"], rows, opts, flex=2,
                  footer="%d user%s%s" % (len(rows), "" if len(rows) == 1 else "s", " with access to " + fleet["name"] if fleet else ""))
        return 0
