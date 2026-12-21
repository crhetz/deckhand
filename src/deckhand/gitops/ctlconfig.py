"""The short-lived fleetctl config file that carries the Fleet API token to fleetctl.

Why a file at all: fleetctl reads its API token only from its config file (default
~/.fleet/config). It has no OS keychain support and no token environment variable for normal
commands: clientFromCLI -> getConfigValue(configPath, context, "token") -> readConfig ->
os.ReadFile (fleetdm/fleet cmd/fleetctl/fleetctl/api.go and config.go). The TOKEN variable only
feeds `fleetctl config set --token`, which writes the token into that same file. So deckhand
keeps the token in the OS secret store and writes it out only for the seconds fleetctl runs.

How the file is kept tight (every point is checked, and a failed check stops the run):
  * one folder per run, inside <cache_dir>/fleetctl-run, both owner-only (POSIX 0700 and owned
    by you; Windows: inheritance removed, only you have access). fleetctl itself also refuses a
    config folder that group or others can read (pkg/secure checkPermPath).
  * the file is created new (O_EXCL, no symlinks followed) with mode 0600 under umask 077,
    holds only the address and token, and its name is never printed.
  * it is deleted when fleetctl exits: normal end, error, Ctrl-C, or the terminal closing
    (SIGTERM/SIGHUP). Before deleting, its bytes are overwritten with zeros.
  * a run killed outright (kill -9, power loss) can't clean up, so every run, and doctor,
    first removes folders left by a deckhand that is no longer running.
fleetctl gets the file through the CONFIG and CONTEXT environment variables, which every
fleetctl command reads (configFlag / contextFlag), so the path never appears on a command line.
"""
from __future__ import annotations

import contextlib
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from ..api import FleetError

CONTEXT = "deckhand"
RUN_DIR = "fleetctl-run"
PID_FILE = "pid"


def base_dir(cfg) -> Path:
    return Path(cfg.cache_dir) / RUN_DIR


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        try:
            code = ctypes.c_ulong()
            ok = k.GetExitCodeProcess(h, ctypes.byref(code))
            return bool(ok) and code.value == 259  # STILL_ACTIVE
        finally:
            k.CloseHandle(h)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _wipe(path: Path):
    """Overwrite a file's bytes with zeros, then delete it. Missing = fine."""
    try:
        size = path.stat().st_size
        with open(path, "r+b", buffering=0) as fh:
            fh.write(b"\0" * size)
            os.fsync(fh.fileno())
    except FileNotFoundError:
        return
    except OSError:
        pass  # still delete below
    with contextlib.suppress(FileNotFoundError):
        path.unlink()


def _remove_run(run: Path):
    for p in list(run.glob("*")):
        if p.is_file() and not p.is_symlink():
            _wipe(p)
    shutil.rmtree(run, ignore_errors=True)


def sweep(cfg) -> int:
    """Remove run folders whose deckhand is gone. Returns how many were removed."""
    base = base_dir(cfg)
    if not base.is_dir():
        return 0
    gone = 0
    for run in base.iterdir():
        if not run.is_dir() or run.is_symlink():
            continue
        try:
            pid = int((run / PID_FILE).read_text().strip())
        except (OSError, ValueError):
            pid = 0
        if pid == os.getpid() or _pid_alive(pid):
            continue
        _remove_run(run)
        gone += 1
    return gone


def leftovers(cfg) -> int:
    """Run folders from a deckhand that is no longer running (for doctor)."""
    base = base_dir(cfg)
    if not base.is_dir():
        return 0
    n = 0
    for run in base.iterdir():
        try:
            pid = int((run / PID_FILE).read_text().strip())
        except (OSError, ValueError):
            pid = 0
        if run.is_dir() and not _pid_alive(pid):
            n += 1
    return n


def _owner_only_windows(path: Path):
    user = os.environ.get("USERNAME", "")
    dom = os.environ.get("USERDOMAIN", "")
    who = "%s\\%s" % (dom, user) if dom else user
    if not user:
        raise FleetError("Can't lock down %s: USERNAME is not set." % path)
    p = subprocess.run(["icacls", str(path), "/inheritance:r", "/grant:r", "%s:(OI)(CI)F" % who],
                       capture_output=True, text=True)
    if p.returncode != 0:
        raise FleetError("Can't make %s private to you (icacls exit %d): %s" % (path, p.returncode, (p.stdout + p.stderr).strip()),
                         "Nothing was written. Check the folder's permissions, or set cache_dir to a folder in your profile.")


def _private_dir(path: Path):
    """Create (if needed) and check a folder only you can use. Refuses instead of loosening anything."""
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink():
        raise FleetError("%s is a symlink; deckhand won't write the Fleet token through it." % path,
                         "Remove the link and run again.")
    if sys.platform == "win32":
        _owner_only_windows(path)
        return
    st = os.lstat(path)
    if st.st_uid != os.getuid():
        raise FleetError("%s belongs to another user (uid %d); deckhand won't put the Fleet token there." % (path, st.st_uid))
    if stat.S_IMODE(st.st_mode) & 0o077:
        os.chmod(path, 0o700)
        if stat.S_IMODE(os.lstat(path).st_mode) & 0o077:
            raise FleetError("%s is readable by others and could not be fixed." % path)


@contextlib.contextmanager
def _cleanup_on_signals():
    """SIGTERM/SIGHUP (terminal closed, kill) run the `finally:` below instead of skipping it."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    old = {}

    def bail(sig, frame):
        raise SystemExit(128 + sig)
    for name in ("SIGTERM", "SIGHUP"):
        sig = getattr(signal, name, None)
        if sig is not None:
            old[sig] = signal.signal(sig, bail)
    try:
        yield
    finally:
        for sig, h in old.items():
            signal.signal(sig, h)


@contextlib.contextmanager
def token_config(cfg, url: str, token: str):
    """with token_config(cfg, url, tok) as env: subprocess.run([fleetctl, ...], env=env)

    Yields a copy of os.environ for fleetctl: CONFIG/CONTEXT point at a private config file that
    exists only inside the with-block, and any other Fleet token or config variable is removed."""
    if not token or any(c.isspace() for c in token):
        raise FleetError("No usable Fleet API token.", "Run: deckhand login")
    if not url:
        raise FleetError("Fleet URL is not set.", "Run: deckhand login")
    base = base_dir(cfg)
    _private_dir(base)
    sweep(cfg)
    old_umask = os.umask(0o077) if sys.platform != "win32" else None
    run = None
    try:
        with _cleanup_on_signals():
            run = Path(tempfile.mkdtemp(prefix="run-", dir=str(base)))
            if sys.platform == "win32":
                _owner_only_windows(run)
            (run / PID_FILE).write_text(str(os.getpid()))
            conf = run / "config"
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
            fd = os.open(str(conf), flags, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                fh.write("contexts:\n  %s:\n    address: %s\n    token: %s\n" % (CONTEXT, url, token))
            env = {k: v for k, v in os.environ.items()
                   if k not in ("FLEET_API_TOKEN", "TOKEN", "CONFIG", "CONTEXT", "ADDRESS", "EMAIL", "PASSWORD")}
            env["CONFIG"] = str(conf)
            env["CONTEXT"] = CONTEXT
            yield env
    finally:
        if run is not None:
            _remove_run(run)
        if old_umask is not None:
            os.umask(old_umask)
