"""deckhand upload <installer>: a custom package into Fleet, for the repo to use by hash_sha256.

1. SHA-256 of the file. If Fleet already has a package with that hash (Unassigned or the
   default fleet),
   nothing is uploaded and the hash is printed.
2. Otherwise it is uploaded to Unassigned as a STAGING COPY: install and uninstall scripts are
   "exit 1" plus a marker, not self-service, no policy, so no host installs it from there.
3. If Unassigned already holds an older staging copy of the same title (HTTP 409), it shows
   that copy and asks [y/N] before removing it. Only copies with the staging marker are ever
   removed; anything else stops.
4. Prints the hash_sha256 line for the package YAML.
"""
from __future__ import annotations

import hashlib
import json
import os
import uuid
from pathlib import Path

from .api import FleetError, quote
from .ui import size

MARKER = "Staging copy for the gitops repo (deckhand upload). Fleets install it with the repo scripts."
ANY_MARKER = "Staging copy for"  # also matches staging copies made by other upload scripts
TYPES = (".msi", ".exe", ".pkg", ".deb", ".rpm", ".ps1", ".sh", ".ipa", ".zip", ".tar.gz")


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class Multipart:
    """A multipart/form-data body streamed from disk (installers can be hundreds of MB)."""

    def __init__(self, fields, file_field, path):
        self.boundary = "deckhand-" + uuid.uuid4().hex
        b = self.boundary
        head = b""
        for k, v in fields.items():
            head += ('--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n%s\r\n' % (b, k, v)).encode()
        head += ('--%s\r\nContent-Disposition: form-data; name="%s"; filename="%s"\r\n'
                 "Content-Type: application/octet-stream\r\n\r\n" % (b, file_field, os.path.basename(path))).encode()
        self.head, self.tail, self.path = head, ("\r\n--%s--\r\n" % b).encode(), path
        self.length = len(head) + os.path.getsize(path) + len(self.tail)

    def __iter__(self):
        yield self.head
        with open(self.path, "rb") as f:
            yield from iter(lambda: f.read(1 << 20), b"")
        yield self.tail


def find_hash(fleet, team_id, sha):
    body = fleet.get("/api/v1/fleet/software/titles?fleet_id=%s&available_for_install=true&per_page=1000&hash_sha256=%s" % (team_id, sha),
                     "Listing software in fleet %s" % team_id, label="Looking for this hash in Fleet") or {}
    for t in body.get("software_titles") or []:
        if (t.get("hash_sha256") or "") == sha:
            return t
    return None


def upload(app, file):
    u, fleet = app.ui, app.fleet
    p = Path(os.path.expanduser(file))
    if not p.is_file():
        u.die("No file %s" % file)
    if not p.name.lower().endswith(TYPES):
        u.die("Fleet does not take %s as a custom package (%s)." % (p.name, ", ".join(t.lstrip(".") for t in TYPES)))
    u.header(p.name)
    sha = u.spin("Computing SHA-256", sha256, p)
    u.kv("Size", size(p.stat().st_size))
    u.kv("SHA-256", sha)
    u.kv("Fleet", app.cfg.fleet_url)
    try:
        fleet.get("/api/v1/fleet/version", "Checking the token", label="Checking Fleet")
        default = None
        if app.cfg.default_fleet:
            try:
                default, _ = fleet.find_team(app.cfg.default_fleet)
            except FleetError as e:
                u.warn("Could not find the %s fleet (%s), so only Unassigned is checked for this hash." % (app.cfg.default_fleet, e))
        for team, where in ((0, "Unassigned"), (default, app.cfg.default_fleet)):
            if team is None:
                continue
            hit = find_hash(fleet, team, sha)
            if hit:
                u.ok("Already in Fleet (%s): %s %s. Nothing uploaded." % (where, hit.get("name"), (hit.get("software_package") or {}).get("version", "")))
                _next(u, sha)
                return 0

        script = "# %s\nexit 1\n" % MARKER
        fields = {"install_script": script, "uninstall_script": script}
        st, body = _post_package(app, p, fields)
        if st == 409:
            u.warn("Fleet refused (409): %s" % _reason(body))
            if not _replace_old_copy(app, body):
                return 1
            st, body = _post_package(app, p, fields)
        if not 200 <= st < 300:
            raise fleet.explain("Uploading %s" % p.name, st, body)
        hit = find_hash(fleet, 0, sha)
        if not hit:
            u.die("Fleet accepted the upload but no Unassigned title has hash %s." % sha, "Check Software > Unassigned in Fleet.")
        u.ok("Uploaded to Unassigned as a staging copy: %s %s" % (hit.get("name"), (hit.get("software_package") or {}).get("version", "")))
        _next(u, sha)
        return 0
    except FleetError as e:
        u.die(str(e), *e.hints)


def _reason(body):
    from .api import error_reason
    return error_reason(body) or json.dumps(body)[:300]


def _post_package(app, p, fields):
    """POST /software/package as multipart, streamed. Returns (status, parsed body)."""
    import urllib.request
    mp = Multipart(fields, "software", str(p))  # no fleet_id = Unassigned, as the bash version
    fl = app.fleet
    req = urllib.request.Request(app.cfg.fleet_url + "/api/v1/fleet/software/package", data=iter(mp), method="POST")
    req.add_header("Authorization", "Bearer " + fl.token())
    req.add_header("Accept", "application/json")
    req.add_header("Content-Type", "multipart/form-data; boundary=" + mp.boundary)
    req.add_header("Content-Length", str(mp.length))

    def go():
        import urllib.error
        try:
            with fl._opener.open(req, timeout=1800) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()
        except (urllib.error.URLError, OSError) as e:
            return 0, str(getattr(e, "reason", e)).encode()
    st, raw = app.ui.spin("Uploading %s to Unassigned (large files take a few minutes)" % p.name, go)
    try:
        return st, json.loads(raw.decode("utf-8", "replace") or "null")
    except ValueError:
        return st, raw.decode("utf-8", "replace")


def _replace_old_copy(app, body):
    u, fleet = app.ui, app.fleet
    msg = json.dumps(body)
    titles = (fleet.get("/api/v1/fleet/software/titles?fleet_id=0&available_for_install=true&per_page=1000",
                        "Listing Unassigned software") or {}).get("software_titles") or []
    ids = [t["id"] for t in titles if t.get("name") and t["name"] in msg]
    if not ids:
        u.die("No Unassigned title matches that message.", "Check Software > Unassigned in Fleet.")
    for tid in ids:
        t = (fleet.get("/api/v1/fleet/software/titles/%s?fleet_id=0" % quote(tid), "Reading title %s" % tid) or {}).get("software_title") or {}
        pk = [x for x in (t.get("packages") or []) + [t.get("software_package")] if x]
        label = "%s / %s" % (t.get("name"), ", ".join(sorted({str(x.get("version")) for x in pk})))
        if not pk or not all(ANY_MARKER in (x.get("install_script") or "") for x in pk):
            u.die("Unassigned title %s (%s) was NOT uploaded as a staging copy. Left alone." % (tid, label), "Check it in Fleet.")
        u.kv("Old copy", "%s (title %s, Unassigned, staging copy: no host installs it)" % (label, tid))
        if not u.confirm("Remove that older staging copy and upload this one?"):
            u.info("Stopped. Nothing changed.")
            return False
        fleet.request("DELETE", "/api/v1/fleet/software/titles/%s/available_for_install?fleet_id=0" % quote(tid),
                      "Removing title %s" % tid, label="Removing the older staging copy")
        u.ok("Removed the older staging copy (title %s)." % tid)
    return True


def _next(u, sha):
    u._e("")
    u.header("Next")
    u._e("  In the repo's package YAML:")
    u._e("    hash_sha256: %s" % sha)
    u._e("  Then: deckhand ship")
