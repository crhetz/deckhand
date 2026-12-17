"""deckhand gitops, the fleetctl that matches the server (download, cache) and `fleetctl gitops --dry-run`."""
from __future__ import annotations

import hashlib
import io
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from datetime import datetime
from pathlib import Path
from .. import secrets
from .. import endpoints as E
from ..api import FleetError


PLACEHOLDER = "deckhand-dry-run-placeholder"


def fleetctl_asset(ver):
    mach = platform.machine().lower()
    if sys.platform == "darwin":
        return "fleetctl_v%s_macos.tar.gz" % ver
    arch = "arm64" if mach in ("arm64", "aarch64") else "amd64"
    if sys.platform == "win32":
        return "fleetctl_v%s_windows_%s.zip" % (ver, arch)
    return "fleetctl_v%s_linux_%s.tar.gz" % (ver, arch)


def fleetctl_path(cfg, ver):
    return Path(cfg.tools_dir) / "bin" / ("fleetctl-%s" % ver) / ("fleetctl.exe" if sys.platform == "win32" else "fleetctl")


def local_fleetctl(cfg):
    """A fleetctl already on this computer, without downloading: the fleetctl setting, else the
    newest one deckhand downloaded before (tools_dir/bin/fleetctl-<ver>), else one on PATH. None if none."""
    if cfg.fleetctl:
        return Path(cfg.fleetctl) if Path(cfg.fleetctl).is_file() else None

    def ver(p):
        return tuple(int(x) for x in re.findall(r"\d+", p.parent.name.split("-", 1)[-1])[:3])
    exe = "fleetctl.exe" if sys.platform == "win32" else "fleetctl"
    found = sorted((p for p in (Path(cfg.tools_dir) / "bin").glob("fleetctl-*/" + exe) if p.is_file()), key=ver)
    if found:
        return found[-1]
    w = shutil.which("fleetctl")
    return Path(w) if w else None


def get_fleetctl(app, ver):
    """fleetctl matching the server, downloaded once from Fleet's GitHub release and checked
    against the release's checksums.txt. No fallback to another version.
    The "fleetctl" setting names one to use as-is instead (nothing is downloaded)."""
    if app.cfg.fleetctl:
        own = Path(app.cfg.fleetctl)
        if not own.is_file():
            raise FleetError("The fleetctl setting points at %s, which is not there." % own,
                             "Fix the path, or set \"fleetctl\": \"\" to download the one matching the server.")
        return own
    exe = fleetctl_path(app.cfg, ver)
    if exe.is_file():
        return exe
    base = "https://github.com/fleetdm/fleet/releases/download/fleet-v%s/" % ver
    asset = fleetctl_asset(ver)
    app.ui.info("Downloading fleetctl %s (one time): %s" % (ver, asset))

    def fetch(name):
        with urllib.request.urlopen(base + name, timeout=300) as r:
            return r.read()
    try:
        sums = app.ui.spin("Downloading checksums", fetch, "checksums.txt").decode()
        blob = app.ui.spin("Downloading %s" % asset, fetch, asset)
    except OSError as e:
        raise FleetError("Could not download fleetctl %s from %s: %s" % (ver, base, e)) from e
    want = next((line.split()[0] for line in sums.splitlines() if line.split()[1:2] == [asset]), "")
    got = hashlib.sha256(blob).hexdigest()
    if not want or want != got:
        raise FleetError("fleetctl %s checksum mismatch (expected %r, got %r). Not installed." % (ver, want, got))
    exe.parent.mkdir(parents=True, exist_ok=True)
    if asset.endswith(".zip"):
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            for n in z.namelist():
                if n.endswith("/" + exe.name):
                    exe.write_bytes(z.read(n))
    else:
        with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as t:
            for m in t.getmembers():
                if m.isfile() and m.name.endswith("/fleetctl"):
                    exe.write_bytes(t.extractfile(m).read())
    if not exe.is_file():
        raise FleetError("%s did not contain %s." % (asset, exe.name))
    exe.chmod(0o755)
    return exe


def dry_run(app, repo: Path):
    """(rc, log): rc 0 passed, 1 failed, 3 skipped (no token); log is the full output file, or None
    when fleetctl never ran. Always --dry-run: this cannot apply anything."""
    u = app.ui
    tok, src = secrets.load_token()
    if not tok:
        u.check("skip", "fleetctl dry-run", "no Fleet API token: run deckhand login")
        return 3, None
    u.info("Token: %s" % src)
    try:
        ver = (app.fleet.get(E.VERSION, "Reading Fleet's version", label="Asking Fleet for its version") or {}).get("version") or ""
        ver = ver.split("+")[0]
        if not re.match(r"^\d+\.\d+\.\d+$", ver):
            raise FleetError("Fleet reports version %r, which has no matching fleetctl release." % ver)
        exe = get_fleetctl(app, ver)
    except FleetError as e:
        u.error(str(e), *e.hints)
        return 1, None
    if app.cfg.fleetctl:
        u.info("fleetctl from the fleetctl setting: %s (the server is %s; they should match)" % (exe, ver))
    else:
        u.info("fleetctl %s (matches the server)" % ver)
    import yaml
    wf = repo / ".github" / "workflows" / "workflow.yml"
    try:
        names = set()
        for job in ((yaml.safe_load(wf.read_text(encoding="utf-8")) or {}).get("jobs") or {}).values():
            for step in job.get("steps") or []:
                names.update((step.get("env") or {}).keys())
    except (OSError, yaml.YAMLError, AttributeError) as e:
        u.error("Could not read env: from %s: %s" % (wf, e))
        return 1, None
    env = dict(os.environ, FLEET_URL=app.cfg.fleet_url)
    held = []
    for n in sorted(names - {"FLEET_URL", "FLEET_API_TOKEN"}):
        if not env.get(n):
            env[n] = PLACEHOLDER
            held.append(n)
    env.pop("FLEET_API_TOKEN", None)  # fleetctl gets the token from its private config file
    if held:
        u.info("Placeholders (a dry-run only checks these are set): " + " ".join(held))
    args = ["-f", "default.yml"] + [x for f in sorted((repo / "fleets").glob("*.yml")) for x in ("-f", "fleets/" + f.name)]
    args += ["--delete-other-fleets", "--dry-run"]
    log = Path(app.cfg.log_dir) / ("dryrun-%s.log" % datetime.now().strftime("%Y%m%d-%H%M%S"))
    log.parent.mkdir(parents=True, exist_ok=True)
    conf_dir = tempfile.mkdtemp(prefix="deckhandctl-")
    try:
        conf = os.path.join(conf_dir, "config")
        fd = os.open(conf, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write("contexts:\n  default:\n    address: %s\n    token: %s\n" % (app.cfg.fleet_url, tok))
        u.info("Running: fleetctl gitops %s" % " ".join(args))
        with open(log, "w", encoding="utf-8") as fh:
            rc = u.spin("fleetctl gitops --dry-run", subprocess.call, [str(exe), "gitops", "--config", conf, *args],
                        cwd=str(repo), env=env, stdout=fh, stderr=subprocess.STDOUT)
    finally:
        shutil.rmtree(conf_dir, ignore_errors=True)
    lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
    for line in lines[-(5 if rc == 0 else 25):]:
        u.dim("    " + line)
    if rc == 0:
        u.ok("fleetctl dry-run PASSED  %s(full output: %s)%s" % (u.D, log, u.R))
        return 0, log
    u.error("fleetctl dry-run FAILED (full output: %s)" % log)
    return 1, log
