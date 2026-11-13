"""The Fleet API token: where it is read from and where `deckhand login` saves it.

Order: $FLEET_API_TOKEN, then the OS store under the name "deckhand-api-token":
  macOS    login Keychain, generic password, account = your user
  Windows  Credential Manager, generic credential (Control Panel > Credential Manager >
           Windows Credentials shows it)
The token is never printed, logged, written to a file or passed on a command line
(it would show in `ps`): Keychain gets it on stdin via `security -i`, Windows via the API.
"""
from __future__ import annotations

import getpass
import os
import subprocess
import sys

SERVICE = "deckhand-api-token"


class SecretError(Exception):
    pass


def store_name() -> str:
    if sys.platform == "darwin":
        return "Keychain (%s)" % SERVICE
    if sys.platform == "win32":
        return "Credential Manager (%s)" % SERVICE
    return "no OS store on this system (use $FLEET_API_TOKEN)"


def load_token(env=None):
    """Returns (token, source) or (None, None)."""
    env = os.environ if env is None else env
    if env.get("FLEET_API_TOKEN"):
        return env["FLEET_API_TOKEN"], "FLEET_API_TOKEN"
    tok = _read_store()
    if tok:
        return tok, store_name()
    return None, None


def save_token(token: str) -> str:
    token = token.strip()
    if not token or any(c.isspace() for c in token):
        raise SecretError("That doesn't look like an API token (empty or contains spaces).")
    if sys.platform == "darwin":
        _mac_write(token)
    elif sys.platform == "win32":
        _win_write(token)
    else:
        raise SecretError("No OS secret store here. Set FLEET_API_TOKEN in your shell instead.")
    back = _read_store()
    if back != token:
        what = "nothing" if back is None else "a different value (%d characters)" % len(back)
        raise SecretError("Saved the token to %s, but reading it back gave %s. Nothing else was changed." % (store_name(), what))
    return store_name()


def _read_store(service=None):
    service = service or SERVICE  # looked up at call time, like the writers
    if sys.platform == "darwin":
        return _mac_read(service)
    if sys.platform == "win32":
        return _win_read(service)
    return None


# --- macOS Keychain ---------------------------------------------------------
def _mac_read(service=None):
    service = service or SERVICE
    try:
        p = subprocess.run(["security", "find-generic-password", "-a", getpass.getuser(), "-s", service, "-w"],
                           capture_output=True, text=True)
    except FileNotFoundError:
        return None
    return p.stdout.strip() if p.returncode == 0 and p.stdout.strip() else None


def _mac_write(token: str):
    if '"' in token or "\\" in token:
        raise SecretError("The token has quote or backslash characters; Fleet tokens never do. Copy it again.")
    cmd = 'add-generic-password -U -a "%s" -s "%s" -w "%s"\n' % (getpass.getuser(), SERVICE, token)
    p = subprocess.run(["security", "-i"], input=cmd, capture_output=True, text=True)
    if p.returncode != 0 or "error" in (p.stdout + p.stderr).lower():
        raise SecretError("Keychain refused the token: %s" % (p.stderr or p.stdout).strip().replace(token, "<token>"))


# --- Windows Credential Manager ----------------------------------------------
if sys.platform == "win32":  # pragma: no cover - exercised by the Windows CI job
    import ctypes
    from ctypes import wintypes

    class _FILETIME(ctypes.Structure):
        _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]

    class _CREDENTIAL(ctypes.Structure):
        _fields_ = [
            ("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
            ("Comment", wintypes.LPWSTR), ("LastWritten", _FILETIME), ("CredentialBlobSize", wintypes.DWORD),
            ("CredentialBlob", ctypes.POINTER(ctypes.c_char)), ("Persist", wintypes.DWORD),
            ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
            ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR),
        ]

    _adv = ctypes.WinDLL("advapi32", use_last_error=True)
    _adv.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.POINTER(_CREDENTIAL))]
    _adv.CredReadW.restype = wintypes.BOOL
    _adv.CredWriteW.argtypes = [ctypes.POINTER(_CREDENTIAL), wintypes.DWORD]
    _adv.CredWriteW.restype = wintypes.BOOL
    _adv.CredFree.argtypes = [ctypes.c_void_p]
    _CRED_TYPE_GENERIC, _CRED_PERSIST_LOCAL_MACHINE, _ERROR_NOT_FOUND = 1, 2, 1168


def _win_read(service=None):  # pragma: no cover
    service = service or SERVICE
    p = ctypes.POINTER(_CREDENTIAL)()
    if not _adv.CredReadW(service, _CRED_TYPE_GENERIC, 0, ctypes.byref(p)):
        err = ctypes.get_last_error()
        if err == _ERROR_NOT_FOUND:
            return None
        raise SecretError("Credential Manager could not be read (Windows error %d)." % err)
    try:
        c = p.contents
        return ctypes.string_at(c.CredentialBlob, c.CredentialBlobSize).decode("utf-8").strip() or None
    finally:
        _adv.CredFree(p)


def _win_write(token: str):  # pragma: no cover
    blob = token.encode("utf-8")
    buf = ctypes.create_string_buffer(blob, len(blob))
    c = _CREDENTIAL()
    c.Type = _CRED_TYPE_GENERIC
    c.TargetName = SERVICE
    c.CredentialBlobSize = len(blob)
    c.CredentialBlob = ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))
    c.Persist = _CRED_PERSIST_LOCAL_MACHINE
    c.UserName = getpass.getuser()
    if not _adv.CredWriteW(ctypes.byref(c), 0):
        raise SecretError("Credential Manager refused the token (Windows error %d)." % ctypes.get_last_error())
