"""`deckhand serve`: the support desk as a small local web page.

Listens on 127.0.0.1 only, on a free port, and opens the page as an app window (Edge
--app), or on a fixed port as an installed app when the page has a manifest (appwindow.py). The link holds a ticket that works once and for a minute; the page trades it for the
session key, so the key is never on a command line. Every API call must carry that key and a
Host header for this port, so other pages and other people on the network cannot use it.
Calls Fleet with the person's own token (deckhand login). The routes are in deskroutes.py.

Closing the window ends it: the page pings every 15 s, and the server stops about a
minute and a half after the last ping, but never while a run is going. Ctrl+C in the
terminal stops it too; with a run going it asks first.
"""
from __future__ import annotations

import json
import secrets as pysecrets
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import desklook, deskroutes, support, supportjobs
from . import endpoints as E
from .api import Fleet, FleetError, fleet_id_of

IDLE_S = 90
ROLE_S = 300             # the Fleet role is read again after this
TICKET_S = 60            # the link in the app window
TICKET_PRINTED_S = 600   # a link a person opens by hand (--no-open)
TICK_S = 0.5
WAKE_GAP_S = 20   # the server looks every TICK_S; a gap this long means the PC slept


class Idle:
    """Has the page gone away? A PC that slept is not a closed window: when the time between two looks
    jumps, the page gets the full idle time again to send its next ping."""

    def __init__(self, clock=time.monotonic):
        self.clock, self.seen, self.looked, self.closed = clock, None, None, False

    def ping(self):
        self.seen, self.closed = self.clock(), False

    def close(self):
        """The window is known to be gone: no need to wait for missing pings."""
        self.closed = True

    def gone(self, idle_s):
        now, before = self.clock(), self.looked
        self.looked = now
        if self.closed and idle_s:
            return True
        if self.seen is None or not idle_s:
            return False
        if before is not None and now - before > WAKE_GAP_S:
            self.seen = now
        return now - self.seen > idle_s


class Desk:
    """State shared by the request handlers."""

    def __init__(self, fleet: Fleet, sup: dict, logo=None, color="", team_name="", log_dir=None, key=None, jobs=None, look=desklook.CLASSIC):
        self.fleet, self.sup, self.logo, self.color, self.team_name = fleet, sup, logo, color, team_name
        self.key = key or pysecrets.token_urlsafe(24)
        self.jobs = jobs or supportjobs.Jobs(fleet, log_dir)
        self.look = look
        self.me, self.me_at, self.me_lock = None, 0.0, threading.Lock()
        self.idle = Idle()
        self.lock = threading.Lock()
        self._tickets = {}   # ticket -> when it stops working

    def ticket(self, ttl=TICKET_S):
        t = pysecrets.token_urlsafe(24)
        with self.lock:
            self._tickets[t] = time.monotonic() + ttl
        return t

    def redeem(self, ticket):
        """The session key for a ticket that is known, unused and not too old; else None."""
        with self.lock:
            until = self._tickets.pop(ticket, None) if isinstance(ticket, str) else None
        return self.key if until is not None and time.monotonic() <= until else None

    def whoami(self):
        """The signed-in Fleet user, asked again after ROLE_S, so a role taken away in Fleet counts here
        soon without a restart. (Fleet checks every call itself as well.)"""
        with self.me_lock:
            if self.me is None or time.monotonic() - self.me_at > ROLE_S:
                self.me = self.fleet.get(E.ME, "Checking your Fleet role") or {}
                self.me_at = time.monotonic()
            return self.me

    def tier_for(self, h):
        return support.my_role(self.whoami(), fleet_id_of(h))


def make_handler(desk: Desk, port_ref):
    class H(BaseHTTPRequestHandler):
        server_version = "deckhand"
        sys_version = ""

        def log_message(self, *a):
            pass

        def _send(self, status, raw, ctype="application/json"):
            self.send_response(status)
            self.send_header("Content-Type", ctype + "; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", desk.look.csp)
            self.end_headers()
            self.wfile.write(raw)

        def _json(self, status, body):
            self._send(status, json.dumps(body).encode("utf-8"))

        def _err(self, status, message, hints=(), **more):
            self._json(status, dict({"error": message, "hints": list(hints)}, **more))

        def _here(self):
            """The addresses this page may be reached at."""
            return ["%s:%d" % (h, port_ref[0]) for h in ("127.0.0.1", "localhost")]

        def _body(self):
            """The parsed JSON body, or None when there is none to trust."""
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if n < 0 or n > 10000:   # a negative length would read until the socket closes
                    return None
                return json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                return None

        def _answer(self, method):
            u = urllib.parse.urlsplit(self.path)
            if self.headers.get("Host") not in self._here():
                return self._err(403, "Wrong host.")
            if not u.path.startswith("/api/"):
                f = desk.look.files.get(u.path) if method == "GET" else None
                return self._send(200, f.read_bytes(), desklook.TYPES[f.suffix]) if f else self._err(404, "Not found.")
            if self.headers.get("Origin") not in [None] + ["http://" + h for h in self._here()]:
                return self._err(403, "Wrong origin.")
            route, args = deskroutes.find(method, u.path, desk.look.routes)
            if not (route and route.open) and not pysecrets.compare_digest(
                    (self.headers.get("X-Deckhand-Key") or "").encode("utf-8"), desk.key.encode("utf-8")):
                return self._err(403, "This page's key does not match. Start it again with: deckhand serve")
            if not route:
                return self._err(404, "Not found.")
            query = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
            try:
                return self._json(200, route.fn(desk, deskroutes.Rq(args, query, self._body() if method == "POST" else None)))
            except deskroutes.Refused as e:
                return self._err(e.status, str(e), **e.more)
            except FleetError as e:
                return self._err(502 if not e.status else min(e.status, 599), str(e), e.hints)

        def do_GET(self):
            self._answer("GET")

        def do_POST(self):
            self._answer("POST")

        do_PUT = do_DELETE = lambda self: self._err(405, "Not allowed.")

    return H


class Server:
    def __init__(self, desk: Desk, port=0):
        self.desk = desk
        self.port_ref = [0]
        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), make_handler(desk, self.port_ref))
        self.httpd.daemon_threads = True
        self.port_ref[0] = self.httpd.server_address[1]
        self.thread = None

    @property
    def port(self):
        return self.port_ref[0]

    def link(self, ttl=TICKET_S):
        """A link that opens the desk once, within ttl seconds."""
        return "%s#t=%s" % (self.base, self.desk.ticket(ttl))

    @property
    def base(self):
        return "http://127.0.0.1:%d/" % self.port

    def start(self):
        """Answers from now on. serve() does this too; installing the page as an app needs it earlier."""
        if self.thread is None:
            self.thread = threading.Thread(target=self.httpd.serve_forever, args=(0.25,), daemon=True)
            self.thread.start()

    def serve(self, idle_s=IDLE_S, stop=None, ask_stop=None, on_hold=None):
        """Serves until Ctrl+C, `stop` is set, or the page stopped pinging for idle_s seconds, and then
        until the runs that are still going have ended (each has its own time limit).
        ask_stop(runs): Ctrl+C with runs going; returns "stop" (now), "stay" (keep the desk open) or
        "wait" (stop when the runs end; also the rule without ask_stop). on_hold(runs): told once when
        only the runs keep the desk up."""
        self.start()
        stopping = held = False
        try:
            while True:
                try:
                    time.sleep(TICK_S)
                    stopping = stopping or bool(stop and stop.is_set())
                    gone, runs = self.desk.idle.gone(idle_s), self.desk.jobs.running()
                    if (stopping or gone) and not runs and self.desk.jobs.close_if_idle():
                        return "stopped" if stopping else "closed"
                    if runs and (stopping or gone) and not held and on_hold:
                        on_hold(runs)
                    held = bool(runs) and (stopping or gone)
                except KeyboardInterrupt:
                    runs = self.desk.jobs.running()
                    answer = ask_stop(runs) if runs and ask_stop else "wait"   # without runs, the next look stops it
                    if answer == "stop":
                        return "stopped"
                    stopping = stopping or answer == "wait"
        finally:
            self.httpd.shutdown()
            self.httpd.server_close()
