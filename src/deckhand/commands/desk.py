"""`deckhand serve`: the support desk (a local page with a curated list of checks and fixes)."""
from __future__ import annotations

import sys
import threading

from .. import browser, support
from ..api import FleetError


class DeskCommands:
    def c_serve(self, args):
        port, open_it, check, idle = 0, True, False, True
        i = 0
        while i < len(args):
            a = args[i]
            if a == "--port":
                v = self.need_val(a, args, i)
                if not v.isdigit() or not 1024 <= int(v) <= 65535:
                    self.ui.usage_die("--port takes a number from 1024 to 65535.", "Run: deckhand serve --help")
                port = int(v)
                i += 1
            elif a == "--no-open":
                open_it = False
            elif a == "--keep":
                idle = False
            elif a == "--check":
                check = True
            elif a == "--example":
                sys.stdout.write(support.EXAMPLE.read_text(encoding="utf-8"))
                return 0
            else:
                self.bad_option(a) if a.startswith("-") else self.ui.usage_die("Unexpected '%s'." % a, "Run: deckhand serve --help")
            i += 1
        u = self.ui
        try:
            sup = support.load(self.cfg.support_file)
        except support.SupportError as e:
            u.die(str(e), *e.hints)
        if check:
            return self._serve_check(sup)
        from .. import dex, serve
        try:
            logo = dex.logo_data(self.cfg.logo)
        except FleetError as e:
            self.fail(e)
        desk = serve.Desk(self.fleet, sup, logo=logo, color=self.cfg.team_color, team_name=self.cfg.team_name, log_dir=self.cfg.log_dir)
        try:
            me = desk.whoami()
        except FleetError as e:
            self.fail(e)
        tier = support.best_role(me)
        if tier < 0:
            u.die("Your Fleet user has no observer, technician or admin role, so the support desk has nothing to show.",
                  "Ask a Fleet admin for a role on the fleets you support.")
        try:
            srv = serve.Server(desk, port)
        except OSError as e:
            u.die("Could not start on port %s: %s" % (port or "auto", e), "Try another: deckhand serve --port 8731")
        u.ok("Support desk on %s %s(%s, %s list)%s" % ("http://127.0.0.1:%d" % srv.port, u.D,
                                                        support.TIER_NAMES[support.TIERS[tier]], len(support.visible(sup, tier)), u.R))
        u.dim("  List: %s" % sup["path"])
        if open_it:
            try:
                browser.open_app(srv.url, self.cfg.browser)
                u.dim("  Opened as an app window in %s. Close the window to stop%s." % (self.cfg.browser, "" if idle else " (or press Ctrl+C)"))
            except browser.BrowserError as e:
                u.warn("Could not open an app window: %s." % e)
                u.hint("Open this link yourself (it holds a one-time key; don't share it):")
                self.out(srv.url)
        else:
            u.hint("Open this link (it holds a one-time key; don't share it):")
            self.out(srv.url)
        u.dim("  Press Ctrl+C to stop.")
        try:
            why = srv.serve(idle_s=serve.IDLE_S if idle else 0, stop=threading.Event())
        except KeyboardInterrupt:
            why = "stopped"
        u.ok("Support desk %s." % ("closed with its window" if why == "closed" else "stopped"))
        return 0

    def _serve_check(self, sup):
        u = self.ui
        u.ok("%s is valid: %d areas, %d actions." % (sup["path"], len(sup["areas"]), len(sup["actions"])))
        for t, name in enumerate(support.TIERS):
            acts = support.visible(sup, t)
            u.kv(support.TIER_NAMES[name], ", ".join(a["title"] for a in acts.values()) or "nothing")
        u.dim("  Names of scripts, reports and packages are checked against Fleet when they run.")
        return 0
