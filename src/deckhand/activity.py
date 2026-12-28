"""One Fleet activity (a line of a host's activity list) in words."""
from __future__ import annotations

TYPES = {
    "ran_script": "Script ran", "ran_script_batch": "Batch script ran", "canceled_run_script": "Script canceled",
    "installed_software": "Software install", "uninstalled_software": "Software uninstall",
    "installed_app_store_app": "App Store install", "canceled_install_software": "Install canceled",
    "canceled_uninstall_software": "Uninstall canceled", "locked_host": "Locked", "unlocked_host": "Unlocked",
    "wiped_host": "Wiped", "added_policy": "Policy added", "ran_live_query": "Live query",
    "resent_configuration_profile": "Profile resent", "read_host_disk_encryption_key": "Disk key viewed",
    "updated_host_mdm_profile": "Profile updated", "mdm_enrolled": "MDM turned on", "mdm_unenrolled": "MDM turned off",
}
DETAIL_KEYS = ("script_name", "software_title", "software_package", "app_store_id", "profile_name", "command_type", "status")


def describe(a):
    """(what, detail) for one Fleet activity."""
    d = a.get("details") or {}
    what = TYPES.get(a.get("type") or "", (a.get("type") or "?").replace("_", " ").capitalize())
    parts = []
    for k in DETAIL_KEYS:
        v = d.get(k)
        if v not in (None, "", []):
            parts.append(str(v) if k != "status" else "(%s)" % v)
    return what, " ".join(parts) or "-"
