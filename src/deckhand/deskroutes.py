"""The support desk's API: one function per route, and the table that lists them all.

A route takes (desk, rq) and returns the JSON answer; it raises Refused for a plain "no". serve.py
does the plumbing: it checks the key before any route that is not `open`, and turns errors into answers."""
from __future__ import annotations

import re
from typing import NamedTuple

from . import glance, support, words


class Refused(Exception):
    def __init__(self, status, message, **more):
        super().__init__(message)
        self.status, self.more = status, more


class Rq(NamedTuple):
    args: tuple     # what the path pattern captured
    query: dict     # name -> first value
    body: object    # the parsed JSON body of a POST, None when it is not JSON


class Route(NamedTuple):
    method: str
    path: str       # a regular expression for the whole path
    fn: object
    open: bool = False   # True = works without the session key


def _dict(rq):
    if not isinstance(rq.body, dict):
        raise Refused(400, "Bad request.")
    return rq.body


def session(desk, rq):
    """Trades the one-use ticket in the window's link for the session key."""
    key = desk.redeem(_dict(rq).get("ticket"))
    if not key:
        raise Refused(403, "This link was already used or is too old. Start again with: deckhand serve")
    return {"key": key}


def me(desk, rq):
    who = desk.whoami()
    user = who.get("user") or {}
    tier = support.best_role(who)
    return {"name": user.get("name") or "", "email": user.get("email") or "", "tier": tier,
            "tier_name": support.TIER_NAMES[support.TIERS[tier]] if tier >= 0 else "No access",
            "title": desk.sup["title"], "team": desk.team_name, "color": desk.color, "logo": desk.logo, "fleet_url": desk.fleet.cfg.fleet_url}


def search(desk, rq):
    hosts = support.search(desk.fleet, desk.sup, rq.query.get("q", ""))
    return {"hosts": [dict(h, seen=words.fill(glance.ago(h["seen"]))) for h in hosts]}


def host(desk, rq):
    hid = int(rq.args[0])
    h, mapping = support.load_host(desk.fleet, hid)
    return dict(words.fill(glance.read(desk.sup, h, mapping, desk.tier_for(h))), fleet_link=desk.fleet.cfg.host_url(hid))


def job(desk, rq):
    j = desk.jobs.get(rq.args[0])
    if not j:
        raise Refused(404, "No such run.")
    return j


def ping(desk, rq):
    desk.idle.ping()
    return {"ok": True, "changing": any(r["changes"] for r in desk.jobs.running())}


def run(desk, rq):
    b = _dict(rq)
    if type(b.get("host_id")) is not int or not isinstance(b.get("action"), str):
        raise Refused(400, "Bad request.")
    h, _ = support.load_host(desk.fleet, b["host_id"])
    a = support.visible(desk.sup, desk.tier_for(h)).get(b["action"])
    if not a:
        raise Refused(403, "That action is not on your list for this PC.")
    confirmed = b.get("confirmed") is True
    if support.needs_ok(a) and not confirmed:
        raise Refused(400, "This one changes the PC and needs a confirmation first.")
    if a["kind"] == "script" and not confirmed:
        why = support.why_ask(desk.fleet, a, h)
        if why:   # the page shows this sentence and asks
            raise Refused(409, "This one may change the PC and needs a confirmation first.", confirm=why)
    who = (desk.whoami().get("user") or {}).get("email") or "?"
    changes = support.needs_ok(a) or (a["kind"] == "script" and confirmed)
    return {"job": desk.jobs.start(a, h, who, changes=changes), "changes": changes}


ROUTES = [
    Route("POST", "/api/session", session, open=True),
    Route("GET", "/api/me", me),
    Route("GET", "/api/search", search),
    Route("GET", r"/api/host/(\d{1,18})", host),
    Route("GET", r"/api/job/([0-9a-f]{1,32})", job),
    Route("POST", "/api/ping", ping),
    Route("POST", "/api/run", run),
]


def find(method, path, more=()):
    """(route, captured values), or (None, ()) when there is no such route. more: a team page's own routes."""
    for r in [*ROUTES, *more]:
        m = re.fullmatch(r.path, path)
        if m and r.method == method:
            return r, m.groups()
    return None, ()
