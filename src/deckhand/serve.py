"""`deckhand serve`: the support desk as a small local web page.

Listens on 127.0.0.1 only, on a free port, and opens the page as an app window (Edge
--app). Every API call must carry the one-time key that is in the link the browser
was opened with, and a Host header for this port, so other pages and other people
on the network cannot use it. Calls Fleet with the person's own token (deckhand login).

Closing the window ends it: the page pings every 15 s, and the server stops about a
minute and a half after the last ping. Ctrl+C in the terminal stops it too.
"""
from __future__ import annotations

import json
import secrets as pysecrets
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import support
from . import supportjobs
from . import endpoints as E
from .api import Fleet, FleetError, fleet_id_of

PKG = Path(__file__).resolve().parent
IDLE_S = 90


class Desk:
    """State shared by the request handlers."""

    def __init__(self, fleet: Fleet, sup: dict, logo=None, color="", team_name="", log_dir=None, key=None, jobs=None):
        self.fleet, self.sup, self.logo, self.color, self.team_name = fleet, sup, logo, color, team_name
        self.key = key or pysecrets.token_urlsafe(24)
        self.jobs = jobs or supportjobs.Jobs(fleet, log_dir)
        self.me = None
        self.last_ping = None
        self.lock = threading.Lock()

    def whoami(self):
        if self.me is None:
            self.me = self.fleet.get(E.ME, "Checking your Fleet role") or {}
        return self.me

    def tier_for(self, h):
        return support.my_role(self.whoami(), fleet_id_of(h))


def page_html():
    return (PKG / "data" / "support.html").read_text(encoding="utf-8")


def make_handler(desk: Desk, port_ref):
    class H(BaseHTTPRequestHandler):
        server_version = "deckhand"
        sys_version = ""

        def log_message(self, *a):
            pass

        # --- plumbing ----------------------------------------------------------
        def _send(self, status, body, ctype="application/json"):
            raw = body if isinstance(body, bytes) else (json.dumps(body) if ctype == "application/json" else body).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", ctype + "; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            if ctype.startswith("text/html"):
                self.send_header("Content-Security-Policy", "default-src 'none'; img-src data:; style-src 'unsafe-inline'; "
                                                            "script-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(raw)

        def _err(self, status, message, hints=()):
            self._send(status, {"error": message, "hints": list(hints)})

        def _host_ok(self):
            p = port_ref[0]
            return self.headers.get("Host") in ("127.0.0.1:%d" % p, "localhost:%d" % p)

        def _key_ok(self):
            return pysecrets.compare_digest(self.headers.get("X-Deckhand-Key") or "", desk.key)

        def _guard(self):
            if not self._host_ok():
                self._err(403, "Wrong host.")
                return False
            o = self.headers.get("Origin")
            if o and o not in ("http://127.0.0.1:%d" % port_ref[0], "http://localhost:%d" % port_ref[0]):
                self._err(403, "Wrong origin.")
                return False
            if not self._key_ok():
                self._err(403, "This page's key does not match. Start it again with: deckhand serve")
                return False
            return True

        def _body(self):
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                return None
            if n < 0 or n > 10000:   # a negative length would read until the socket closes
                return None
            try:
                return json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                return None

        # --- routes --------------------------------------------------------------
        def do_GET(self):
            u = urllib.parse.urlsplit(self.path)
            if u.path in ("/", "/index.html"):
                if not self._host_ok():
                    return self._err(403, "Wrong host.")
                return self._send(200, page_html(), "text/html")
            if not u.path.startswith("/api/") or not self._guard():
                return None if u.path.startswith("/api/") else self._err(404, "Not found.")
            q = urllib.parse.parse_qs(u.query)
            try:
                if u.path == "/api/me":
                    me = desk.whoami()
                    user = me.get("user") or {}
                    tier = support.best_role(me)
                    return self._send(200, {"name": user.get("name") or "", "email": user.get("email") or "",
                                            "tier": tier, "tier_name": support.TIER_NAMES[support.TIERS[tier]] if tier >= 0 else "No access",
                                            "title": desk.sup["title"], "team": desk.team_name, "color": desk.color, "logo": desk.logo,
                                            "fleet_url": desk.fleet.cfg.fleet_url})
                if u.path == "/api/search":
                    return self._send(200, {"hosts": support.search(desk.fleet, desk.sup, (q.get("q") or [""])[0])})
                if u.path.startswith("/api/host/"):
                    hid = int(u.path.rsplit("/", 1)[1])
                    h, mapping = support.load_host(desk.fleet, hid)
                    tier = desk.tier_for(h)
                    data = support.glance(desk.sup, h, mapping, tier)
                    data["fleet_link"] = desk.fleet.cfg.host_url(hid)
                    return self._send(200, data)
                if u.path.startswith("/api/job/"):
                    j = desk.jobs.get(u.path.rsplit("/", 1)[1])
                    return self._send(200, j) if j else self._err(404, "No such run.")
            except ValueError:
                return self._err(400, "Bad request.")
            except FleetError as e:
                return self._err(502 if not e.status else min(e.status, 599), str(e), e.hints)
            return self._err(404, "Not found.")

        def do_POST(self):
            u = urllib.parse.urlsplit(self.path)
            if not self._guard():
                return None
            if u.path == "/api/ping":
                desk.last_ping = time.time()
                return self._send(200, {"ok": True})
            if u.path == "/api/run":
                b = self._body()
                if not isinstance(b, dict) or not isinstance(b.get("host_id"), int) or not isinstance(b.get("action"), str):
                    return self._err(400, "Bad request.")
                try:
                    h, _ = support.load_host(desk.fleet, b["host_id"])
                    tier = desk.tier_for(h)
                    vis = support.visible(desk.sup, tier)
                    a = vis.get(b["action"])
                    if not a:
                        return self._err(403, "That action is not on your list for this PC.")
                    if (a["asks_first"] or a["kind"] == "software") and b.get("confirmed") is not True:
                        return self._err(400, "This one changes the PC and needs a confirmation first.")
                    who = (desk.whoami().get("user") or {}).get("email") or "?"
                    jid = desk.jobs.start(a, h, who)
                except FleetError as e:
                    return self._err(502 if not e.status else min(e.status, 599), str(e), e.hints)
                return self._send(200, {"job": jid})
            return self._err(404, "Not found.")

        do_PUT = do_DELETE = lambda self: self._err(405, "Not allowed.")

    return H


class Server:
    def __init__(self, desk: Desk, port=0):
        self.desk = desk
        self.port_ref = [0]
        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), make_handler(desk, self.port_ref))
        self.httpd.daemon_threads = True
        self.port_ref[0] = self.httpd.server_address[1]

    @property
    def port(self):
        return self.port_ref[0]

    @property
    def url(self):
        return "http://127.0.0.1:%d/#k=%s" % (self.port, self.desk.key)

    def serve(self, idle_s=IDLE_S, stop=None):
        """Serves until Ctrl+C, `stop` is set, or the page stopped pinging for idle_s seconds."""
        t = threading.Thread(target=self.httpd.serve_forever, args=(0.25,), daemon=True)
        t.start()
        try:
            while not (stop and stop.is_set()):
                time.sleep(0.5)
                lp = self.desk.last_ping
                if idle_s and lp and time.time() - lp > idle_s:
                    return "closed"
            return "stopped"
        finally:
            self.httpd.shutdown()
            self.httpd.server_close()
