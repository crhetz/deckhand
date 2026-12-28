"""The support desk's phrasebook: every sentence the at-a-glance view says that is not from the support
file. glance.py picks the code, this file picks the words, so another voice is another table here.

A pair is (one, many), chosen by n."""
from __future__ import annotations

EVERYDAY = {
    # shared values
    "unknown": "Unknown", "not_reported": "not reported to Fleet", "none": "none", "yes": "Yes", "no": "No", "on": "On", "off": "Off",
    "failing": "Failing", "passing": "Passing", "not_run": "Not run", "found": "Found", "not_found": "Not found", "not_checked": "Not checked", "no_access": "No access",
    "gb": "{v:.0f} GB", "gb1": "{v:.1f} GB", "pct": "{v:.0f}%", "days1": "{v:.1f} days", "list": "{names} and {n} more",
    "ago.never": "never", "ago.now": "just now", "ago.min": ("{n} minute ago", "{n} minutes ago"), "ago.h": ("{n} hour ago", "{n} hours ago"), "ago.days": "{n} days ago",
    # fact labels
    "f.free": "Free", "f.free_pct": "Free %", "f.size": "Size", "f.last_restart": "Last restart", "f.uptime": "Uptime", "f.user": "User",
    "f.name": "Name", "f.encryption": "Disk encryption", "f.serial": "Serial number", "f.model": "Model", "f.os": "Operating system",
    "f.build": "Build", "f.ip": "IP address", "f.mac": "MAC address", "f.memory": "Memory", "f.battery": "Battery health",
    "f.apps": "Apps installed", "f.failing": "Failing policies", "f.fleet": "Fleet", "f.seen": "Last seen", "f.fresh": "Details updated",
    # areas
    "person": "Person", "about": "About", "about.line": "In the {fleet} fleet.",
    "disk.none": "Fleet has no disk size for this PC yet", "disk.free": "{v:.0f} GB free", "disk.pct": "{pct:.0f}% free",
    "disk.of": "{pct:.0f}% free of {total:.0f} GB",
    "uptime.none": "Fleet has no uptime for this PC yet", "uptime.days": ("Up {n} day", "Up {n} days"), "uptime.h": "Up {n} h",
    "uptime.aim": "restart due at {days:.0f}", "online": "Online", "offline": "Offline, last seen {ago}",
    "uptime.restarted": "Restarted {ago}",
    "user.none": "No user", "user.none_line": "Fleet has no signed-in user for this PC",
    "enc.none": "Fleet has not reported disk encryption", "enc.on": "Encrypted", "enc.off": "Not encrypted",
    "enc.on_line": "Disk encryption is on", "enc.off_line": "Disk encryption is off",
    "checks.passed": ("The check passed", "All {n} checks passed"),
    "policies": "Policies", "policies.other": "Other", "no_details": "Fleet has no details from this device yet", "no_model": "Model not reported", "no_uptime": "No uptime from Fleet yet",
    "unconfirmed": "Not confirmed", "unconfirmed.line": "Fleet found no problem, but has not confirmed that this works here. The checks may not have run yet, or may not cover this device.",
    "checks.fine": ("{n} check, nothing found", "{n} checks, nothing found"),
}


def fill(x, book=EVERYDAY):
    """x with every Say in it replaced by its text. An unknown code is an error, never shown as is."""
    if hasattr(x, "code"):
        p = book[x.code]
        args = {k: fill(v, book) for k, v in x.args.items()}
        return (p if isinstance(p, str) else p[args["n"] != 1]).format(**args)
    if isinstance(x, dict):
        return {k: fill(v, book) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [fill(v, book) for v in x]
    return x
