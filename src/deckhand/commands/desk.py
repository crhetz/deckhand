"""`deckhand serve`: the support desk (a local page with a curated list of checks and fixes)."""
from __future__ import annotations

import sys
import threading
from pathlib import Path

from .. import appwindow, browser, desklook, support
from ..ui import is_terminal


def _names(runs):
    return ", ".join("%s on %s" % (r["title"], r["host"]) for r in runs)


class DeskCommands:
    def c_serve(self, args):
        opts, _ = self.parse(args, max_pos=0)
        if opts.get("--example"):
            sys.stdout.write(support.EXAMPLE.read_text(encoding="utf-8"))
            return 0
        port = int(opts.get("--port") or 0)
        if opts.get("--port") and not 1024 <= port <= 65535:
            self.ui.usage_die("--port takes a number from 1024 to 65535.", "Run: deckhand serve --help")
        open_it, check, idle = not opts.get("--no-open"), opts.get("--check"), not opts.get("--keep")
        live = bool(opts.get("--live"))
        if live and not check:
            self.ui.usage_die("--live goes with --check.", "Run: deckhand serve --check --live")
        look = opts.get("--look") or self.cfg.serve_look
        u = self.ui
        try:
            sup = support.load(self.cfg.support_file)
            looks = desklook.looks(sup)
        except support.SupportError as e:
            u.die(str(e), *e.hints)
        if look not in looks:
            u.usage_die("There is no page called %s here. This support file has: %s." % (look, ", ".join(looks)),
                        "Pick one with --look, or in the serve_look setting. A team's own page comes from page: in %s." % sup["path"])
        look = looks[look]
        if check:
            return self._serve_check(sup, live)
        from .. import dex, serve, supportjobs
        logo = dex.logo_data(self.cfg.logo)
        desk = serve.Desk(self.fleet, sup, logo=logo, color=self.cfg.team_color, team_name=self.cfg.team_name, look=look,
                          jobs=supportjobs.Jobs(self.fleet, self.cfg.log_dir, warn=u.warn))
        me = desk.whoami()
        tier = support.best_role(me)
        if tier < 0:
            u.die("Your Fleet user has no observer, technician or admin role, so the support desk has nothing to show.",
                  "Ask a Fleet admin for a role on the fleets you support.")
        app = look.app and open_it
        try:
            try:
                srv = serve.Server(desk, port or (appwindow.PORT if app else 0))
            except OSError as e:
                if port or not app:
                    raise
                u.warn("Port %d is taken (%s), maybe by a support desk that is already open. This one opens in the plain window." % (appwindow.PORT, e))
                app, srv = False, serve.Server(desk, 0)
        except OSError as e:
            u.die("Could not start on port %s: %s" % (port or "auto", e), "Try another: deckhand serve --port 8732")
        u.ok("Support desk on %s %s(%s, %s list)%s" % ("http://127.0.0.1:%d" % srv.port, u.D,
                                                        support.TIER_NAMES[support.TIERS[tier]], len(support.visible(sup, tier)), u.R))
        u.dim("  List: %s" % sup["path"])
        window = self._app_window(srv, look) if app else None
        if window:
            u.dim("  Opened as an app. Close the window to stop%s." % ("" if idle else " (or press Ctrl+C)"))
        elif open_it:
            try:
                browser.open_app(srv.link(), self.cfg.browser, size=look.window)
                u.dim("  Opened as an app window in %s. Close the window to stop%s." % (self.cfg.browser, "" if idle else " (or press Ctrl+C)"))
            except browser.BrowserError as e:
                u.warn("Could not open an app window: %s." % e)
                self._print_link(srv)
        else:
            self._print_link(srv)
        u.dim("  Press Ctrl+C to stop.")
        try:
            why = srv.serve(idle_s=serve.IDLE_S if idle else 0, stop=threading.Event(), ask_stop=self._ask_stop,
                            on_hold=lambda runs: u.warn("Still running: %s. The desk stops when it is done; keep this terminal open." % _names(runs)))
        except KeyboardInterrupt:
            why = "stopped"
        finally:
            if window:
                window.close()
        u.ok("Support desk %s." % ("closed with its window" if why == "closed" else "stopped"))
        return 0

    def _app_window(self, srv, look):
        """The page as an installed app, or None after saying why not."""
        srv.start()
        try:
            w = appwindow.open_window(srv.base, srv.link(), self.cfg.browser, Path(self.cfg.cache_dir) / "desk-window", look.window)
        except appwindow.AppWindowError as e:
            self.ui.warn("Could not open the desk as an app: %s. Opening the plain window." % e)
            return None
        w.watch(srv.base, srv.desk.idle.close)
        return w

    def _print_link(self, srv):
        from ..serve import TICKET_PRINTED_S
        self.ui.hint("Open this link yourself (it works once, in the next %d minutes; don't share it):" % (TICKET_PRINTED_S // 60))
        self.out(srv.link(TICKET_PRINTED_S))

    def _ask_stop(self, runs):
        """Ctrl+C while runs are going. Enter, or Ctrl+C again, keeps the desk open."""
        u = self.ui
        u.warn("Still running: %s." % _names(runs))
        if not is_terminal(u.stdin):
            u.hint("No terminal to ask on, so the desk stops when it is done.")
            return "wait"
        u.hint("Stopping now can leave it half done, such as an app removed and not put back.")
        try:
            return "stop" if u.confirm("Stop anyway?") else "stay"
        except KeyboardInterrupt:
            return "stay"

    def _serve_check(self, sup, live=False):
        u = self.ui
        u.ok("%s is valid: %d areas, %d actions." % (sup["path"], len(sup["areas"]), len(sup["actions"])))
        for t, name in enumerate(support.TIERS):
            acts = support.visible(sup, t)
            u.kv(support.TIER_NAMES[name], ", ".join(a["title"] for a in acts.values()) or "nothing")
        for what, why in support.warnings(sup, self.cfg.repo):
            u.warn("%s %s" % (what, why))
        if not live:
            u.dim("  To look up every name in Fleet too: deckhand serve --check --live")
            return 0
        from .. import deskcheck
        found, fleets = deskcheck.live(self.fleet, sup)
        for level, what, why in found:
            {"bad": u.error, "warn": u.warn, "info": u.info}[level]("%s %s." % (what, why))
        bad = sum(x[0] == "bad" for x in found)
        if not bad:
            u.ok("Every name in it is in Fleet (%d fleets looked at%s)." % (fleets, "; see the gaps above" if found else ""))
        return 1 if bad else 0
