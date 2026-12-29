"""One row of a host's software list: which package a support file means, and what Fleet knows about it.

Every install and every removal gets an id of its own in Fleet. The desk compares ids, not only the
status, so what an older run left behind never passes as the answer to this one."""
from __future__ import annotations

from .render import _sw_name, _sw_pkg


def _names(t):
    return {(t.get("display_name") or "").lower(), (t.get("name") or "").lower()} - {""}


def named(titles, name):
    """The packages with exactly this name (any case). Part of a name is never enough: the desk runs
    what the support file says, and nobody sees the package before it is installed or removed."""
    return [t for t in titles if name.strip().lower() in _names(t)]


def similar(titles, name):
    """Names that contain it, to help fix the support file."""
    return sorted({_sw_name(t) for t in titles if any(name.strip().lower() in n for n in _names(t))})


def install_id(t):
    last = _sw_pkg(t).get("last_install") or {}
    return last.get("install_uuid") or last.get("command_uuid") or ""


def removal_id(t):
    return (_sw_pkg(t).get("last_uninstall") or {}).get("script_execution_id") or ""


def on_pc(t):
    """Does Fleet say the app is there: installed by Fleet, or found on the PC?"""
    return t.get("status") == "installed" or bool(t.get("installed_versions"))


def can_remove(t):
    """False only when Fleet says the package has no uninstall script (Fleet 4 may not say)."""
    return _sw_pkg(t).get("has_uninstall_script") is not False
