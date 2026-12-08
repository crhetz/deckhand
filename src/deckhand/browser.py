"""Opens links in Microsoft Edge (or the `browser` setting), never the default browser.

Every deckhand link opens in the `browser` setting (Edge by default), never the system default. If that browser is missing, open_url says so and
returns False; the caller prints the link. It never falls back to another browser.
  macOS    open -a "<app name>" <url>
  Windows  Edge is found through its App Paths registry entry (msedge.exe); another
           browser setting can be an app name on PATH or a full path to its .exe.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys

EDGE_NAMES = ("microsoft edge", "edge", "msedge", "msedge.exe")


class BrowserError(Exception):
    pass


def _win_app_path(exe):  # pragma: no cover - Windows only
    import winreg
    key = "SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\App Paths\\" + exe
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, key) as k:
                path = winreg.QueryValue(k, None)
                if path and os.path.isfile(path.strip('"')):
                    return path.strip('"')
        except OSError:
            continue
    return None


def _edge_dirs():  # pragma: no cover - Windows only: where the Edge installer puts it
    for env in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        if os.environ.get(env):
            yield os.path.join(os.environ[env], "Microsoft", "Edge", "Application", "msedge.exe")


def find(browser):
    """Returns the command prefix that opens a URL in `browser`, or raises BrowserError."""
    if sys.platform == "darwin":
        if subprocess.run(["open", "-Ra", browser], capture_output=True).returncode != 0:
            raise BrowserError("%s is not installed" % browser)
        return ["open", "-a", browser]
    if sys.platform == "win32":  # pragma: no cover
        if browser.lower() in EDGE_NAMES:
            exe = _win_app_path("msedge.exe") or next((p for p in _edge_dirs() if os.path.isfile(p)), None)
        elif os.path.isfile(browser):
            exe = browser
        else:
            exe = shutil.which(browser) or _win_app_path(browser if browser.lower().endswith(".exe") else browser + ".exe")
        if not exe:
            raise BrowserError("%s is not installed" % browser)
        return [exe]
    exe = shutil.which(browser) or shutil.which(browser.lower().replace(" ", "-"))
    if not exe:
        raise BrowserError("%s is not installed" % browser)
    return [exe]


def open_url(url, browser):
    """Opens url in browser. Raises BrowserError (with the reason) instead of trying another browser."""
    cmd = find(browser) + [url]
    if sys.platform == "win32":  # pragma: no cover - a browser .exe keeps running; start it detached, don't wait
        try:
            subprocess.Popen(cmd, creationflags=0x00000008 | 0x00000200, close_fds=True,  # DETACHED_PROCESS | NEW_PROCESS_GROUP
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as e:
            raise BrowserError("%s could not open the link: %s" % (browser, e)) from e
        return
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise BrowserError("%s could not open the link: %s" % (browser, e)) from e
    if p.returncode != 0:
        raise BrowserError("%s could not open the link: %s" % (browser, (p.stderr or p.stdout).strip()))


CHROMIUM = ("microsoft edge", "edge", "msedge", "msedge.exe", "google chrome", "chrome", "chrome.exe", "chromium", "brave browser")


def app_window_ok(browser):
    """Edge, Chrome and other Chromium browsers can open a page as its own app window (--app)."""
    b = os.path.basename(browser).lower()
    return b in CHROMIUM or b.replace(".exe", "") in CHROMIUM


def open_app(url, browser, size=(560, 120)):
    """Opens url as an app window (no tabs or address bar) in a Chromium browser.
    Raises BrowserError if the browser is missing or can't do app windows; the caller says so
    and prints the link. Never switches to another browser."""
    if not app_window_ok(browser):
        raise BrowserError("%s can't open app windows (Edge or Chrome can)" % browser)
    args = ["--app=" + url, "--window-size=%d,%d" % size]
    if sys.platform == "darwin":
        find(browser)
        cmd = ["open", "-na", browser, "--args"] + args
    else:
        cmd = find(browser) + args
    if sys.platform == "win32":  # pragma: no cover
        try:
            subprocess.Popen(cmd, creationflags=0x00000008 | 0x00000200, close_fds=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as e:
            raise BrowserError("%s could not open the window: %s" % (browser, e)) from e
        return
    try:
        if sys.platform == "darwin":
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            if p.returncode != 0:
                raise BrowserError("%s could not open the window: %s" % (browser, (p.stderr or p.stdout).strip()))
        else:
            subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise BrowserError("%s could not open the window: %s" % (browser, e)) from e
