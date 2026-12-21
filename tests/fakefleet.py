"""A tiny fake Fleet API for tests (http.server on localhost, plain HTTP).

Routes are a dict {(method, path): (status, json_body)}, or (fn, None) where fn(fake) returns
(status, json_body), for answers that change after an earlier request. A route may add a third item,
a dict of response headers (e.g. {"Retry-After": "2"}). Requests are recorded so tests
can check headers (the token goes in Authorization, never the URL).
"""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeFleet:
    def __init__(self, routes):
        self.routes = routes
        self.requests = []
        fake = self

        class H(BaseHTTPRequestHandler):
            def _do(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n) if n else b""
                fake.requests.append((self.command, self.path, dict(self.headers), body))
                default = (200, {"version": "4.96.0"}) if (self.command, self.path) == ("GET", "/api/v1/fleet/version") else \
                    (404, {"message": "Resource Not Found"})  # deckhand asks the version to pick Fleet 4 or 5 paths
                route = fake.routes.get((self.command, self.path), default)
                if callable(route[0]):  # a route can be a function of the requests so far: (fn, None)
                    route = route[0](fake)
                status, payload, extra = (tuple(route) + ({},))[:3]
                raw = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(raw)

            do_GET = do_POST = do_DELETE = do_PUT = do_PATCH = _do

            def log_message(self, *a):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = "http://127.0.0.1:%d" % self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True).start()  # quick shutdown

    def close(self):
        self.server.shutdown()
        self.server.server_close()
