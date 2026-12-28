"""The pages `deckhand serve` can show: deckhand's own ("classic"), and a team's own page when the support
file names its folder (`page: ./folder`). The folder's page.json says what is in it:
  name     what --look and serve_look call it
  index    the page itself; files: every other file it may load. Nothing else in the folder is served.
  routes   optional: a Python file next to it with ROUTES (deskroutes.Route), added to the desk's own.
           It is code from the team's repo, trusted like the support file next to it.
  window   optional: the first size, [width, height]
A team page gets the strict content policy: no inline script or style, nothing from elsewhere."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

from . import deskroutes
from .support import SupportError

PKG = Path(__file__).resolve().parent
TYPES = {".html": "text/html", ".css": "text/css", ".js": "text/javascript", ".json": "application/json"}
_CSP = "default-src 'none'; img-src data:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'; "


class Look:
    """One look of the desk: the only files it serves (path -> file), its content policy and its own routes."""

    def __init__(self, name, folder, index, files=(), inline=False, routes=(), window=(560, 120)):
        self.name, self.routes, self.window = name, tuple(routes), tuple(window)
        self.files = {"/": Path(folder) / index}
        self.files.update({"/" + f: Path(folder) / f for f in files})
        src = "'unsafe-inline'" if inline else "'self'"
        self.csp = _CSP + "style-src %s; script-src %s" % (src, src)


CLASSIC = Look("classic", PKG / "data" / "classic", "support.html", inline=True)


def looks(sup):
    """{name: Look} for this support file."""
    out = {"classic": CLASSIC}
    if sup["page"]:
        team = _team(Path(sup["page"]))
        out[team.name] = team
    return out


def _team(folder):
    f = folder / "page.json"

    def bad(why):
        return SupportError("The team page %s %s." % (f, why), ["The support file's page: names its folder."])
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise bad("can't be read: %s" % e) from e
    if not isinstance(d, dict) or set(d) - {"name", "index", "files", "routes", "window"}:
        raise bad("may only hold name, index, files, routes and window")
    name, index, files, window = d.get("name"), d.get("index"), d.get("files", []), d.get("window", [560, 120])
    if not isinstance(name, str) or not name.isidentifier() or name == "classic":
        raise bad("needs a name: one word, not classic")
    if not isinstance(files, list) or not (isinstance(window, list) and len(window) == 2 and all(type(n) is int and n > 0 for n in window)):
        raise bad("needs files as a list and window as [width, height]")
    for x in [index, *files] + ([d["routes"]] if "routes" in d else []):
        if not isinstance(x, str) or Path(x).name != x or "\\" in x or not (folder / x).is_file():
            raise bad("names %r, which is not a file in that folder" % (x,))
        if x != d.get("routes") and Path(x).suffix not in TYPES:
            raise bad("lists %s; a page can only have %s files" % (x, ", ".join(TYPES)))
    return Look(name, folder, index, files, routes=_routes(folder / d["routes"], bad) if "routes" in d else (), window=window)


def _routes(f, bad):
    spec = importlib.util.spec_from_file_location("deckhand_team_page", f)
    mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)
        routes = list(mod.ROUTES)
    except Exception as e:  # noqa: BLE001 - said with the file's name; the desk does not start
        raise bad("has routes that don't load: %s: %s" % (type(e).__name__, e)) from e
    own = {r.path for r in deskroutes.ROUTES}
    for r in routes:
        if not isinstance(r, deskroutes.Route) or r.open or r.path in own:
            raise bad("has a route that is open without the key, or replaces one of the desk's own")
    return routes
