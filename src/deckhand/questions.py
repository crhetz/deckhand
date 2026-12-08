"""Saved questions for `deckhand ask`: plain names for common live queries, read-only.

Each question has one SQL per platform (windows, darwin, linux; "all" = any). Only cheap
osquery tables, no joins over big tables: a live query runs on the PC right away.
A team can add its own in a YAML file (the "questions_file" setting):

    disk-c:
      about: Free space on C:
      windows: SELECT device_id, ROUND(free_space/1e9,1) AS free_gb FROM logical_drives WHERE device_id = 'C:'
"""
from __future__ import annotations

from pathlib import Path

BUILTIN = {
    "uptime": {"about": "How long since the last restart",
               "all": "SELECT days, hours, minutes FROM uptime"},
    "os": {"about": "OS name, version and build",
           "all": "SELECT name, version, build FROM os_version"},
    "disk": {"about": "Free and total disk space",
             "windows": "SELECT device_id AS drive, ROUND(free_space/1e9, 1) AS free_gb, ROUND(size/1e9, 1) AS size_gb, "
                        "ROUND(100.0*free_space/size) AS free_pct FROM logical_drives WHERE type = 'Local Disk' AND size > 0",
             "darwin": "SELECT path, ROUND(blocks_available*blocks_size/1e9, 1) AS free_gb, ROUND(blocks*blocks_size/1e9, 1) AS size_gb, "
                       "ROUND(100.0*blocks_available/blocks) AS free_pct FROM mounts WHERE path = '/'",
             "linux": "SELECT path, ROUND(blocks_available*blocks_size/1e9, 1) AS free_gb, ROUND(blocks*blocks_size/1e9, 1) AS size_gb, "
                      "ROUND(100.0*blocks_available/blocks) AS free_pct FROM mounts WHERE path = '/'"},
    "users": {"about": "Who is signed in",
              "all": "SELECT user, type, tty, datetime(time, 'unixepoch') AS since FROM logged_in_users WHERE user != ''"},
    "network": {"about": "IP addresses (no loopback or link-local)",
                "all": "SELECT interface, address FROM interface_addresses WHERE address NOT LIKE '127.%' "
                       "AND address != '::1' AND address NOT LIKE 'fe80%' AND address NOT LIKE '169.254.%'"},
    "top-memory": {"about": "The 10 processes using the most memory",
                   "all": "SELECT name, pid, ROUND(resident_size/1048576.0) AS mb FROM processes ORDER BY resident_size DESC LIMIT 10"},
    "stopped-services": {"about": "Automatic services that are not running (Windows)",
                         "windows": "SELECT name, display_name, status FROM services WHERE start_type = 'AUTO_START' AND status != 'RUNNING'"},
    "reboot-pending": {"about": "Whether Windows Update is waiting for a restart (a row = yes)",
                       "windows": "SELECT 'Windows Update' AS waiting_for FROM registry WHERE key = "
                                  "'HKEY_LOCAL_MACHINE\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\WindowsUpdate\\Auto Update\\RebootRequired' LIMIT 1"},
    "updates": {"about": "The 10 most recent Windows updates",
                "windows": "SELECT hotfix_id, description, installed_on FROM patches ORDER BY installed_on DESC LIMIT 10"},
    "bitlocker": {"about": "BitLocker status per drive (Windows)",
                  "windows": "SELECT drive_letter, protection_status, conversion_status, encryption_method FROM bitlocker_info"},
    "local-admins": {"about": "Members of the local Administrators group (Windows)",
                     "windows": "SELECT u.username FROM user_groups ug JOIN users u ON u.uid = ug.uid "
                                "JOIN groups g ON g.gid = ug.gid WHERE g.groupname = 'Administrators'"},
    "startup": {"about": "Programs that start at sign-in",
                "all": "SELECT name, path, source FROM startup_items"},
}


class QuestionError(Exception):
    pass


def load(extra_file: str = "") -> dict:
    """The built-in questions plus the team's file (its names win)."""
    qs = dict(BUILTIN)
    if extra_file and Path(extra_file).expanduser().is_file():
        import yaml
        try:
            data = yaml.safe_load(Path(extra_file).expanduser().read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as e:
            raise QuestionError("%s is not valid YAML: %s" % (extra_file, e)) from e
        if not isinstance(data, dict):
            raise QuestionError("%s should map question names to {about, windows/darwin/linux/all: SQL}." % extra_file)
        for name, q in data.items():
            if not isinstance(q, dict) or not any(k in q for k in ("all", "windows", "darwin", "linux")):
                raise QuestionError("Question '%s' in %s needs SQL under all, windows, darwin or linux." % (name, extra_file))
            qs[str(name)] = q
    return qs


def sql_for(q: dict, platform: str):
    """The question's SQL for this platform, or None when it doesn't apply there."""
    if platform in ("ios", "ipados", "android", "chrome", ""):
        return None  # no osquery there
    plat = platform if platform in ("windows", "darwin") else "linux"
    return q.get(plat) or q.get("all")


def looks_like_sql(text: str) -> bool:
    return text.strip().lower().startswith(("select ", "with "))
