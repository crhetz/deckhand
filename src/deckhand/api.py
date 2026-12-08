"""Fleet REST API access for deckhand (standard library urllib).

`Fleet.call()` returns (status, parsed JSON or text). `Fleet.get()` & co. raise
FleetError on anything but 2xx, with the same plain-English explanations as the bash
version (fleet_fail). Never retries quietly: a failure is shown, not hidden.
"""
from __future__ import annotations

import json
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

from . import secrets
from .config import Config


class FleetError(Exception):
    def __init__(self, message, hints=(), status=None, reason=None):
        super().__init__(message)
        self.hints = [h for h in hints if h]
        self.status = status
        self.reason = reason


TOKEN_HELP = ("Get one in Fleet: avatar > My account > Get API token",
              "Save it once:  deckhand login")


def quote(s):
    return urllib.parse.quote(str(s), safe="")


def error_reason(body):
    """The human part of a Fleet error body ({"message":..., "errors":[{"name":..., "reason":...}]})."""
    if not isinstance(body, dict):
        return (str(body or "")[:300]).strip()
    parts = []
    for e in body.get("errors") or []:
        if isinstance(e, dict) and e.get("reason"):
            n = e.get("name") or ""
            parts.append(e["reason"] if n in ("", "base") else "%s: %s" % (n, e["reason"]))
    if not parts and body.get("message"):
        parts.append(body["message"])
    return "; ".join(parts)


def host_name(h):
    return h.get("display_name") or h.get("computer_name") or h.get("hostname") or "?"


# Fleet 5 renamed teams to fleets and queries to reports in requests and answers. Fleet 4 already
# takes the new names in requests (Fleet's Upgrade to Fleet 5 guide), so deckhand always sends them. Answers are read
# under the new name, then the old one, because a Fleet 4 server only sends the old name.
def renamed(d, new, old, default=None):
    """d[new] if Fleet sent it, else d[old] (the Fleet 4 name), else default."""
    d = d or {}
    v = d.get(new)
    if v is None:
        v = d.get(old)
    return default if v is None else v


def fleet_id_of(h):
    return renamed(h, "fleet_id", "team_id", 0)


def fleet_name_of(h):
    return renamed(h, "fleet_name", "team_name") or "Unassigned"


def os_text(h):
    """'Windows 11 Pro 24H2'. Fleet 5 splits os_name and os_version; Fleet 4 has the whole name in os_version."""
    name, ver = h.get("os_name") or "", h.get("os_version") or ""
    if name and not ver.startswith(name):
        return ("%s %s" % (name, ver)).strip()
    return ver or name or h.get("platform") or ""


class Fleet:
    def __init__(self, cfg: Config, ui=None, token=None, opener=None):
        self.cfg = cfg
        self.ui = ui
        self._token = token
        self.token_source = "argument" if token else None
        self._opener = opener or urllib.request.build_opener(urllib.request.HTTPSHandler(context=ssl.create_default_context()))
        self._major = None

    # --- token -----------------------------------------------------------------
    def token(self):
        if not self._token:
            self._token, self.token_source = secrets.load_token()
        if not self._token:
            raise FleetError("No Fleet API token found.", TOKEN_HELP)
        return self._token

    # --- raw call ----------------------------------------------------------------
    def call(self, method, path, body=None, timeout=60, label="Talking to Fleet"):
        if not self.cfg.fleet_url:
            raise FleetError("No Fleet URL is set.", ["Set it up step by step:  deckhand login"])
        url = self.cfg.fleet_url + path
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Authorization", "Bearer " + self.token())
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        if self.ui:
            self.ui.debug("%s %s" % (method, path))
        t0 = time.time()

        def go():
            try:
                with self._opener.open(req, timeout=timeout) as r:
                    return r.status, r.read()
            except urllib.error.HTTPError as e:
                return e.code, e.read()
            except (urllib.error.URLError, OSError) as e:
                return 0, str(getattr(e, "reason", e)).encode()

        status, raw = self.ui.spin(label, go) if self.ui else go()
        if self.ui:
            self.ui.debug("%s %s -> HTTP %03d in %ds" % (method, path, status, time.time() - t0))
        text = raw.decode("utf-8", "replace")
        try:
            parsed = json.loads(text) if text.strip() else None
        except ValueError:
            parsed = text
        return status, parsed

    def request(self, method, path, what, body=None, timeout=60, label=None, hint_404=None):
        status, parsed = self.call(method, path, body, timeout, label or what)
        if 200 <= status < 300:
            return parsed
        raise self.explain(what, status, parsed, hint_404)

    def get(self, path, what, **kw):
        return self.request("GET", path, what, **kw)

    def post(self, path, what, body=None, **kw):
        return self.request("POST", path, what, body=body, **kw)

    # --- errors ------------------------------------------------------------------
    def explain(self, what, status, body, hint_404=None):
        reason = error_reason(body)
        url = self.cfg.fleet_url
        if status == 0:
            return FleetError("%s: no answer from %s." % (what, url),
                              [reason, "Check your internet / VPN / proxy connection, then try again."], status, reason)
        if status == 401:
            return FleetError("%s: Fleet did not accept the API token (401)." % what,
                              ["The token may have expired. Get a new one: Fleet > avatar > My account > Get API token",
                               "Replace it:  deckhand login"], status, reason)
        if status == 403:
            return FleetError("%s: your Fleet user is not allowed to do this (403)." % what,
                              [reason or "Ask a Fleet admin for a role with access to this fleet."], status, reason)
        if status == 404:
            return FleetError("%s: not found (404)." % what, [hint_404 or reason], status, reason)
        if 500 <= status < 600:
            return FleetError("%s: Fleet had a server error (%d)." % (what, status),
                              [reason or "Try again in a minute.", "Fleet status: https://status.fleetdm.com"], status, reason)
        return FleetError("%s: Fleet said HTTP %d." % (what, status), [reason], status, reason)

    # --- server version ----------------------------------------------------------------
    def server_major(self):
        """Fleet's major version (4 or 5), asked once per run. Unknown = an error, never a guess:
        the two versions need different paths for host lookups and policies."""
        if self._major is None:
            v = str((self.get("/api/v1/fleet/version", "Reading Fleet's version", label="Checking Fleet's version") or {}).get("version") or "")
            m = re.match(r"v?(\d+)\.", v)
            if not m:
                raise FleetError("Fleet did not say which version it runs ('%s')." % v,
                                 ["deckhand needs it to pick Fleet 4 or Fleet 5 paths. Run with -v and check %s" % self.cfg.fleet_url])
            self._major = int(m.group(1))
        return self._major

    def host_by_identifier_path(self, ident):
        """Fleet 5 looks hosts up by serial, UUID or hostname in /hosts/:id; Fleet 4 needs /hosts/identifier/."""
        if self.server_major() >= 5:
            return "/api/v1/fleet/hosts/" + quote(ident)
        return "/api/v1/fleet/hosts/identifier/" + quote(ident)

    def fleet_policies(self, fleet_id, label="Reading policies"):
        """A fleet's policies plus the global ones it inherits, on Fleet 4 or 5."""
        if self.server_major() >= 5:
            body = self.get("/api/v1/fleet/policies?fleet_id=%d&merge_inherited=true&per_page=500" % fleet_id, "Reading policies", label=label) or {}
            return body.get("policies") or []
        body = self.get("/api/v1/fleet/fleets/%d/policies" % fleet_id, "Reading policies", label=label) or {}
        return (body.get("policies") or []) + (body.get("inherited_policies") or [])

    def list_fleets(self, label="Listing fleets"):
        body = self.get("/api/v1/fleet/fleets?per_page=500", "Listing fleets", label=label) or {}
        return renamed(body, "fleets", "teams", [])

    # --- lookups -------------------------------------------------------------------
    def find_team(self, want):
        """Returns (fleet_id, name). 'unassigned'/'none' -> (0, 'Unassigned'). Ambiguous = error, never a guess."""
        if want.strip().lower() in ("unassigned", "none", "no-team", "no team"):
            return 0, "Unassigned"
        teams = self.list_fleets(label="Looking up fleet %s" % want)
        exact = [t for t in teams if t.get("name", "").lower() == want.lower()]
        hits = exact or [t for t in teams if want.lower() in t.get("name", "").lower()]
        if len(hits) == 1:
            return hits[0]["id"], hits[0]["name"]
        if not hits:
            raise FleetError("No single fleet matches '%s'." % want, ["Fleets: " + ", ".join(t.get("name", "?") for t in teams)])
        raise FleetError("No single fleet matches '%s'." % want,
                         ["It matches " + ", ".join(t.get("name", "?") for t in hits) + ". Be more specific."])

    def resolve_host(self, ident):
        """Exact identifier first (hostname, serial, UUID). Otherwise a search: one match is
        used (and said so), several are returned for the caller to list. Never guesses.
        Returns (host dict, note or None, matches list)."""
        if not ident:
            raise FleetError("Which host? Give a hostname or serial number.")
        status, body = self.call("GET", self.host_by_identifier_path(ident), label="Finding %s" % ident)
        if 200 <= status < 300:
            return (body or {}).get("host") or {}, None, []
        if status != 404:
            raise self.explain("Finding host %s" % ident, status, body)
        hosts = (self.get("/api/v1/fleet/hosts?query=%s&per_page=20" % quote(ident), "Searching hosts",
                          label="Searching for %s" % ident) or {}).get("hosts") or []
        if not hosts:
            raise FleetError("No host matches '%s'." % ident, ["Try part of the name or serial:  deckhand hosts %s" % ident.split(".")[0]])
        if len(hosts) > 1:
            return None, None, hosts
        h = self.get("/api/v1/fleet/hosts/%s" % hosts[0]["id"], "Loading host", label="Loading host")
        return (h or {}).get("host") or {}, "No exact match for '%s'; using the one host that matches: %s" % (
            ident, host_name(hosts[0])), []
