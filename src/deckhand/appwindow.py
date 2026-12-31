"""The support desk as an installed app: a window without tabs, address bar or title strip.

For a page with a web app manifest (desklook.py). Edge or Chrome runs with a profile of its own, installs
the page as an app there and opens it; the person clicks nothing, and their everyday browser is not touched.
deckhand talks to it over a private pipe (--remote-debugging-pipe): no port is opened, and the link with
its one-use ticket goes through that pipe, not on a command line. When deckhand ends, the pipe closes and
the browser goes with it.

Any failure raises AppWindowError with the reason; the caller says so and opens the plain app window.
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import browser as browsers

PORT = 8731        # an installed app belongs to one address, so the port can't change with every start
ANSWER_S = 20
LOOK_S = 1.0       # how often the window is looked for


class AppWindowError(Exception):
    pass


def program(browser):
    """The browser's own program file. (`open -a` can't hand over a pipe.)"""
    if not browsers.app_window_ok(browser):
        raise AppWindowError("%s can't install a page as an app (Edge or Chrome can)" % browser)
    if sys.platform != "darwin":
        try:
            return browsers.find(browser)[0]
        except browsers.BrowserError as e:
            raise AppWindowError(str(e)) from e
    for base in (Path("/Applications"), Path.home() / "Applications"):
        f = base / (browser + ".app") / "Contents" / "MacOS" / browser
        if f.is_file():
            return str(f)
    raise AppWindowError("%s is not in the Applications folder" % browser)


def _profile(folder):
    """The app's own browser profile. Nobody signs in to it: it only ever shows the desk."""
    prefs = Path(folder) / "Default" / "Preferences"
    try:
        Path(folder).mkdir(mode=0o700, parents=True, exist_ok=True)
        if not prefs.exists():
            prefs.parent.mkdir(exist_ok=True)
            prefs.write_text(json.dumps({"signin": {"allowed": False, "allowed_on_next_startup": False}}), encoding="utf-8")
    except OSError as e:
        raise AppWindowError("its browser profile can't be made: %s" % e) from e


def _start(cmd):
    """Starts the browser with a pipe each way. Returns (process, read end, write end).
    It gets its own session or process group, so Ctrl+C reaches deckhand only, which may ask first."""
    theirs_in, ours_out = os.pipe()
    ours_in, theirs_out = os.pipe()
    quiet = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    child = [theirs_in, theirs_out]
    try:
        if sys.platform == "win32":  # pragma: no cover - Windows only: the handles go by number
            import msvcrt
            handles = [msvcrt.get_osfhandle(fd) for fd in child]
            for h in handles:
                os.set_handle_inheritable(h, True)
            si = subprocess.STARTUPINFO(lpAttributeList={"handle_list": handles})
            p = subprocess.Popen(cmd + ["--remote-debugging-io-pipes=%d,%d" % tuple(handles)], startupinfo=si,
                                 creationflags=subprocess.CREATE_NEW_PROCESS_GROUP, **quiet)
        else:   # it reads from 3 and writes to 4; the copies sit higher, so neither overwrites the other
            import fcntl
            for i, fd in enumerate(child):
                child[i] = fcntl.fcntl(fd, fcntl.F_DUPFD, 10)
                os.close(fd)
            p = subprocess.Popen(["/bin/sh", "-c", 'exec "$0" "$@" 3<&%d 4>&%d' % tuple(child)] + cmd,
                                 pass_fds=child, start_new_session=True, **quiet)
    except OSError as e:
        os.close(ours_in)
        os.close(ours_out)
        raise AppWindowError("the browser could not start: %s" % e) from e
    finally:
        for fd in child:
            os.close(fd)
    return p, ours_in, ours_out


class AppWindow:
    """The browser that shows the desk. open() returns one with the window up."""

    def __init__(self, cmd):
        self.proc, self._in, self._out = _start(cmd)
        self._answers, self._n, self._lock = queue.Queue(), 0, threading.Lock()
        self._ended = False
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        buf = b""
        try:
            while True:
                try:
                    got = os.read(self._in, 65536)
                except OSError:
                    got = b""
                if not got:
                    return
                *whole, buf = (buf + got).split(b"\0")
                for raw in whole:
                    try:
                        self._answers.put(json.loads(raw))
                    except ValueError:
                        return
        finally:
            self._ended = True
            self._answers.put(None)

    def call(self, method, **params):
        with self._lock:
            if self._ended or self._out is None:
                raise AppWindowError("the browser closed")
            self._n += 1
            try:
                os.write(self._out, json.dumps({"id": self._n, "method": method, "params": params}).encode("utf-8") + b"\0")
            except OSError as e:
                raise AppWindowError("the browser closed") from e
            until = time.monotonic() + ANSWER_S
            while True:
                try:
                    d = self._answers.get(timeout=max(0.01, until - time.monotonic()))
                except queue.Empty:
                    raise AppWindowError("the browser did not answer (%s)" % method) from None
                if d is None:
                    raise AppWindowError("the browser closed")
                if d.get("id") == self._n:
                    if "error" in d:
                        raise AppWindowError("%s: %s" % (method, d["error"].get("message") or "refused"))
                    return d.get("result") or {}

    def up(self, base):
        """Is the desk's window there?"""
        return any(t.get("type") == "page" and str(t.get("url")).startswith(base) for t in self.call("Target.getTargets").get("targetInfos") or [])

    def watch(self, base, closed):
        """Calls closed() once the window, or the whole browser, is gone."""
        def look():
            try:
                while self.up(base):
                    time.sleep(LOOK_S)
            except AppWindowError:
                pass
            closed()
        threading.Thread(target=look, daemon=True).start()

    def close(self):
        """Ends the browser this object started, and nothing else."""
        try:
            try:
                self.call("Browser.close")
            except AppWindowError:
                pass
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.terminate()
        finally:
            for attr in ("_out", "_in"):
                fd = getattr(self, attr, None)
                if fd is not None:
                    setattr(self, attr, None)
                    try:
                        os.close(fd)
                    except OSError:
                        pass


def open_window(base, link, browser, folder, size, extra=()):
    """Installs the page at base as an app when needed, and opens link in it. Returns the AppWindow."""
    cmd = [program(browser)]
    _profile(folder)
    w = AppWindow(cmd + ["--user-data-dir=%s" % folder, "--remote-debugging-pipe", "--no-first-run", "--no-default-browser-check", "--disable-sync",
                         "--disable-component-update", "--disable-background-networking",   # keep this loopback-only profile from downloading hundreds of MB of Edge components
                         "--disable-features=msImplicitSignin",   # Edge would add the computer's work account by itself
                         "--no-startup-window", "--window-size=%d,%d" % tuple(size), *extra])
    try:
        w.call("PWA.install", manifestId=base, installUrlOrBundleUrl=base)
        w.call("PWA.changeAppUserSettings", manifestId=base, displayMode="standalone")   # without it the app opens in a tab
        w.call("PWA.launch", manifestId=base, url=link)
        until = time.monotonic() + ANSWER_S
        while not w.up(base):
            if time.monotonic() > until:
                raise AppWindowError("the window did not open")
            time.sleep(0.1)
    except BaseException:
        w.close()
        raise
    return w
