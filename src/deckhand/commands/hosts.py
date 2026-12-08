"""Looking things up: host, hosts, open, dex, scripts, labels."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from .. import browser, config, render
from ..api import FleetError, host_name, quote


class HostCommands:
    # ======================================================================== host
    def c_host(self, args):
        ident, js, all_ = "", False, False
        for a in args:
            if a == "--json":
                js = True
            elif a == "--all":
                all_ = True
            elif a.startswith("-"):
                self.bad_option(a)
            elif ident:
                self.ui.usage_die("One host at a time.", "Run: deckhand host --help")
            else:
                ident = a
        if not ident:
            self.ui.usage_die("Which host? Give a hostname or serial number.", "Example: deckhand host PC-0001")
        h = self.resolve(ident)
        if js:
            self.out(json.dumps({"host": h["json"]}))
            return 0
        render.cmd_host_card({"host": h["json"]}, ["--all"] if all_ else [])
        return 0

    # ======================================================================== hosts
    def c_hosts(self, args):
        q, fleet, status, limit, js, label = "", "", "", "50", False, ""
        i = 0
        while i < len(args):
            a = args[i]
            if a in ("--fleet", "--status", "--label", "--limit"):
                val = self.need_val(a, args, i)
                i += 1
                if a == "--fleet":
                    fleet = val
                elif a == "--status":
                    status = val
                elif a == "--label":
                    label = val
                else:
                    limit = val
            elif a == "--json":
                js = True
            elif a.startswith("-"):
                self.bad_option(a)
            else:
                q = a if not q else q + " " + a
            i += 1
        if not limit.isdigit():
            self.ui.usage_die("--limit takes a number.", "Run: deckhand hosts --help")
        if status not in ("", "online", "offline"):
            self.ui.usage_die("--status is online or offline.", "Run: deckhand hosts --help")
        if label:
            return self.label_hosts(label, js)
        path = "/api/v1/fleet/hosts?per_page=%s&device_mapping=true&order_key=display_name" % limit
        if q:
            path += "&query=" + quote(q)
        if status:
            path += "&status=" + status
        team_name = ""
        if fleet:
            try:
                tid, team_name = self.fleet.find_team(fleet)
            except FleetError as e:
                self.fail(e)
            path += "&fleet_id=%s" % tid
        body = self.get(path, "Searching hosts", label="Searching hosts" + (" for " + q if q else ""))
        if js:
            self.out(json.dumps(body))
            return 0
        what = ("matching '%s' " % q if q else "") + ("in %s " % team_name if fleet else "") + ("(%s)" % status if status else "")
        self.show_hosts(body, int(limit), what.rstrip())
        return 0

    def show_hosts(self, body, limit, what):
        hosts = body.get("hosts") or []
        if not hosts:
            self.ui.info("No hosts %s." % (what or "found"))
            return
        self.cache_hosts([host_name(h) for h in hosts])
        render.cmd_hosts_table(body)
        if sys.stdout.isatty():
            n = len(hosts)
            if n >= limit:
                self.ui.dim("  Showing the first %d%s. More with --limit." % (n, " " + what if what else ""))
            else:
                self.ui.dim("  %d host%s%s" % (n, "" if n == 1 else "s", " " + what if what else ""))

    # ======================================================================== open
    def c_open(self, args):
        url = self.cfg.fleet_url + "/dashboard"
        shown = None
        if args and args[0] == "--url":
            url = self.need_val("--url", args, 0)
        elif args:
            h = self.resolve(args[0])
            url, shown = self.cfg.host_url(h["id"]), h["name"]
        try:
            browser.open_url(url, self.cfg.browser)
        except browser.BrowserError as e:
            self.ui.die("%s, so the link was not opened." % e, "Open it yourself: %s" % url,
                        "Or set another browser: \"browser\" in %s, or DECKHAND_BROWSER" % config.config_path())
        self.ui.ok("Opened %s in %s  %s%s%s" % (shown or url, self.cfg.browser, self.ui.D, url, self.ui.R))
        return 0

    # ======================================================================== dex
    def c_dex(self, args):
        from .. import dex
        fleet_name, logo, out, open_it = self.cfg.default_fleet, self.cfg.logo, "", True
        i = 0
        while i < len(args):
            a = args[i]
            if a == "--fleet":
                fleet_name = self.need_val(a, args, i)
                i += 1
            elif a == "--logo":
                logo = self.need_val(a, args, i)
                i += 1
            elif a == "--out":
                out = self.need_val(a, args, i)
                i += 1
            elif a == "--no-open":
                open_it = False
            else:
                self.bad_option(a) if a.startswith("-") else self.ui.usage_die("Unexpected '%s'." % a, "Run: deckhand dex --help")
            i += 1
        if not fleet_name:
            self.ui.usage_die("Which fleet?", "deckhand dex --fleet <name>, or set \"default_fleet\" in %s" % config.config_path())
        try:
            logo_uri = dex.logo_data(logo)
            team_id, team_name = self.fleet.find_team(fleet_name)
            folder = Path(self.cfg.cache_dir) / "dex"
            folder.mkdir(parents=True, exist_ok=True)
            data = dex.collect(self.fleet, team_id, team_name, logo_uri, folder / ("history-%s.json" % dex.safe_name(team_name)))
        except FleetError as e:
            self.fail(e)
        page = Path(os.path.expanduser(out)) if out else folder / ("%s.html" % dex.safe_name(team_name))
        page.parent.mkdir(parents=True, exist_ok=True)
        page.write_text(dex.render(data), encoding="utf-8")
        hs = data["hosts"]
        na = sum(1 for h in hs if h["dex_status"] == "needs_attention")
        inc = sum(1 for h in hs if h["dex_status"] == "incomplete")
        self.ui.ok("%d of %d PCs need attention, %d incomplete  %s(%s)%s" % (na, len(hs), inc, self.ui.D, team_name, self.ui.R))
        if data.get("apps_note"):
            self.ui.info("No app-crash list: %s" % data["apps_note"])
        self.out(str(page))
        if open_it:
            try:
                browser.open_url(page.resolve().as_uri(), self.cfg.browser)
            except browser.BrowserError as e:
                self.ui.die("%s, so the page was not opened." % e, "Open it yourself: %s" % page,
                            "Or set another browser: \"browser\" in %s, or DECKHAND_BROWSER" % config.config_path())
        return 0

    # ======================================================================== scripts
    def c_scripts(self, args):
        fleet, js, host, fleet_set = self.cfg.default_fleet, False, "", False
        i = 0
        while i < len(args):
            a = args[i]
            if a == "--fleet":
                fleet, fleet_set = self.need_val(a, args, i), True
                i += 1
            elif a == "--host":
                host = self.need_val(a, args, i)
                i += 1
            elif a == "--json":
                js = True
            else:
                self.ui.usage_die("Unknown argument %s" % a, "Run: deckhand scripts --help")
            i += 1
        if host:
            if fleet_set:
                self.ui.usage_die("Give --host or --fleet, not both.", "A host's scripts come from its own fleet.")
            h = self.resolve(host)
            body = self.get("/api/v1/fleet/hosts/%s/scripts?per_page=500" % h["id"], "Listing scripts for %s" % h["name"],
                            label="Loading scripts for %s" % h["name"])
            if js:
                self.out(json.dumps(body))
                return 0
            self.ui.header("Scripts %s can run  %s(fleet %s)%s" % (h["name"], self.ui.D, h["team"], self.ui.R))
            render.cmd_host_scripts_table(body)
            return 0
        if not fleet:
            self.ui.usage_die("Which fleet?", "deckhand scripts --fleet <name>, or set \"default_fleet\" in %s" % config.config_path())
        try:
            tid, tname = self.fleet.find_team(fleet)
        except FleetError as e:
            self.fail(e)
        body = self.get("/api/v1/fleet/scripts?fleet_id=%s&per_page=500" % tid, "Listing scripts", label="Loading scripts in %s" % tname)
        if js:
            self.out(json.dumps(body))
            return 0
        self.ui.header("Scripts in %s" % tname)
        render.cmd_scripts_table(body)
        return 0

    # ======================================================================== labels
    def c_labels(self, args):
        name, all_, js = "", False, False
        for a in args:
            if a == "--all":
                all_ = True
            elif a == "--json":
                js = True
            elif a.startswith("-"):
                self.bad_option(a)
            else:
                name = a if not name else name + " " + a
        if name:
            return self.label_hosts(name, js)
        body = self.get("/api/v1/fleet/labels", "Listing labels", label="Loading labels")
        if js:
            self.out(json.dumps(body))
            return 0
        render.cmd_labels_table(body, ["--all"] if all_ else [])
        return 0

    def label_hosts(self, name, js):
        body = self.get("/api/v1/fleet/labels", "Listing labels", label="Finding label %s" % name)
        labels = body.get("labels") or []
        want = name.lower()
        pick = [l for l in labels if (l.get("name") or "").lower() == want] or [l for l in labels if want in (l.get("name") or "").lower()]
        if not pick:
            self.ui.die("No label matches '%s'." % name, "See them all: deckhand labels")
        if len(pick) > 1:
            self.ui.die("'%s' matches several labels: %s" % (name, ", ".join(sorted(l.get("name", "?") for l in pick))), "Use the full name in quotes.")
        lid, lname = pick[0]["id"], pick[0]["name"]
        body = self.get("/api/v1/fleet/labels/%s/hosts?per_page=500&device_mapping=true" % lid, "Listing hosts in %s" % lname,
                        label="Loading hosts in %s" % lname)
        if js:
            self.out(json.dumps(body))
            return 0
        self.ui.header("Hosts in %s" % lname)
        self.show_hosts(body, 500, "in %s" % lname)
        return 0
