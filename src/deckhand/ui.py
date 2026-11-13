"""Look and feel for deckhand: colors, symbols, messages, spinner, prompts.

Same rules as the bash version: messages go to stderr and results to stdout, so
`deckhand hosts | findstr x` / `| grep x` stays clean. Honors NO_COLOR, FORCE_COLOR,
TERM=dumb, --no-color, --ascii, -q, -v. Non-terminal output has no color and no spinner.
Windows: turns on ANSI colors in the console (Windows 10+); falls back to plain text
only if Windows refuses, which is reported with -v.
"""
from __future__ import annotations

import os
import sys
import threading
import time


class Abort(SystemExit):
    """Raised by die(): carries the exit code. Message is already printed."""


class UI:
    def __init__(self, quiet=False, verbose=False, no_color=False, ascii_only=False, stdin=None, stdout=None, stderr=None, env=None):
        self.env = os.environ if env is None else env
        self.stdin = stdin or sys.stdin
        self.out = stdout or sys.stdout
        self.err = stderr or sys.stderr
        self.quiet, self.verbose = quiet, verbose and not quiet
        self.vt_note = _enable_windows_vt()
        self.color_err = self._want_color(self.err, no_color)
        self.color_out = self._want_color(self.out, no_color)
        enc = (getattr(self.err, "encoding", "") or "").lower().replace("-", "")
        self.utf8 = not ascii_only and self.env.get("DECKHAND_ASCII", "0") != "1" and enc in ("utf8", "utf_8")
        self._set_styles()

    # --- setup ---------------------------------------------------------------
    def _want_color(self, stream, no_color):
        e = self.env
        if no_color or e.get("NO_COLOR") or e.get("DECKHAND_NO_COLOR", "0") == "1" or e.get("TERM") == "dumb":
            return False
        if e.get("FORCE_COLOR", "") not in ("", "0", "false"):
            return True
        return _isatty(stream) and self.vt_note is None

    def _set_styles(self):
        on = self.color_err
        c = (lambda code: "\033[%sm" % code) if on else (lambda code: "")
        self.B, self.D, self.R = c(1), c(2), c(0)
        self.RED, self.GRN, self.YEL, self.BLU, self.MAG, self.CYN = c(31), c(32), c(33), c(34), c(35), c(36)
        if self.utf8:
            self.S = dict(ok="✔", err="✖", warn="⚠", info="•", arrow="➜", dot="●", skip="○", rule="─", ell="…", sep="·", menu="›")
            self.frames = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
        else:
            self.S = dict(ok="ok", err="x", warn="!", info="-", arrow="->", dot="*", skip="o", rule="-", ell="...", sep="|", menu=">")
            self.frames = "|/-\\"

    # --- messages (stderr) ------------------------------------------------------
    def _e(self, s):
        self.err.write(s + "\n")
        self.err.flush()

    def header(self, t):
        if not self.quiet:
            self._e("%s==>%s %s%s%s" % (self.BLU + self.B, self.R, self.B, t, self.R))

    def ok(self, t):
        if not self.quiet:
            self._e("%s%s%s %s" % (self.GRN, self.S["ok"], self.R, t))

    def info(self, t):
        if not self.quiet:
            self._e("%s%s%s %s" % (self.BLU, self.S["info"], self.R, t))

    def dim(self, t):
        if not self.quiet:
            self._e("%s%s%s" % (self.D, t, self.R))

    def warn(self, t):
        self._e("%s%s Warning:%s %s" % (self.YEL + self.B, self.S["warn"], self.R, t))

    def debug(self, t):
        if self.verbose:
            self._e("%s  [debug] %s%s" % (self.D, t, self.R))

    def hint(self, t):
        self._e("  %s%s%s %s" % (self.CYN, self.S["arrow"], self.R, t))

    def error(self, msg, *hints):
        self._e("%s%s Error:%s %s" % (self.RED + self.B, self.S["err"], self.R, msg))
        for h in hints:
            if h:
                self.hint(h)

    def die(self, msg, *hints, code=1):
        self.error(msg, *hints)
        raise Abort(code)

    def usage_die(self, msg, hint):
        self.die(msg, hint, code=2)

    def check(self, status, label, detail=""):
        sym, col = {"ok": (self.S["ok"], self.GRN), "fail": (self.S["err"], self.RED),
                    "warn": (self.S["warn"], self.YEL)}.get(status, (self.S["skip"], self.D))
        self._e("  %s%s%s %-22s %s%s%s" % (col, sym, self.R, label, self.D, detail, self.R))

    def kv(self, k, v):
        self._e("  %s%-12s%s %s" % (self.D, k, self.R, v))

    # --- spinner ---------------------------------------------------------------
    def spin(self, label, fn, *args, **kw):
        """Runs fn(*args) and shows a spinner + elapsed time on stderr meanwhile (terminal only)."""
        if self.quiet or not _isatty(self.err) or self.env.get("DECKHAND_NO_SPINNER", "0") == "1":
            return fn(*args, **kw)
        done = threading.Event()

        def run():
            start, i = time.time(), 0
            while not done.wait(0.08):
                i += 1
                if i < 3:
                    continue  # quick calls finish before the first frame: no flicker
                el = int(time.time() - start)
                f = self.frames[i % len(self.frames)]
                tail = " %s%s%s" % (self.D, duration(el), self.R) if el >= 2 else ""
                self.err.write("\r\033[K%s%s%s %s%s" % (self.CYN, f, self.R, label, tail))
                self.err.flush()

        t = threading.Thread(target=run, daemon=True)
        self.err.write("\033[?25l")
        t.start()
        try:
            return fn(*args, **kw)
        finally:
            done.set()
            t.join()
            self.err.write("\r\033[K\033[?25h")
            self.err.flush()

    # --- prompts -----------------------------------------------------------------
    def confirm(self, question):
        """y/N: True only for y or yes. Enter, anything else, or no terminal = no. Never a silent yes."""
        if not is_terminal(self.stdin):
            self.die("This needs a yes from you, and there is no terminal to ask on.",
                     "Run it from a terminal window (not in a pipe or script). Nothing was done.")
        self.err.write("%s?%s %s %s[y/N]%s " % (self.YEL + self.B, self.R, question, self.D, self.R))
        self.err.flush()
        a = self.stdin.readline()
        return a.strip().lower() in ("y", "yes")

    def ask(self, question, default=""):
        """One line of text. Enter keeps the default (shown in brackets). No terminal = die."""
        if not is_terminal(self.stdin):
            self.die("This needs an answer from you, and there is no terminal to ask on.",
                     "Run it from a terminal window (not in a pipe or script). Nothing was done.")
        shown = " %s[%s]%s" % (self.D, default, self.R) if default else ""
        self.err.write("%s?%s %s%s: " % (self.CYN + self.B, self.R, question, shown))
        self.err.flush()
        a = self.stdin.readline()
        if not a:  # end of input: treat as "keep"
            self.err.write("\n")
        return a.strip() or default


def duration(s):
    return "%dm %02ds" % (s // 60, s % 60) if s >= 60 else "%ds" % s


def size(b):
    if b >= 1048576:
        return "%.1f MB" % (b / 1048576)
    if b >= 1024:
        return "%.1f KB" % (b / 1024)
    return "%d B" % b


def _isatty(stream):
    try:
        return stream.isatty()
    except (AttributeError, ValueError):
        return False


def is_terminal(stream):
    """True only for a real terminal a person can answer on. On Windows, isatty() is also
    True for NUL (stdin from /dev/null, a scheduled task, CI), so the console is asked too."""
    if not _isatty(stream):
        return False
    if sys.platform != "win32":
        return True
    try:
        fd = stream.fileno()
    except (AttributeError, OSError, ValueError):
        return True  # no OS handle to ask about (an in-memory stream): its isatty() answer stands
    try:  # pragma: no cover - Windows only
        import ctypes
        import msvcrt
        from ctypes import wintypes
        handle = msvcrt.get_osfhandle(fd)
        mode = wintypes.DWORD()
        return bool(ctypes.windll.kernel32.GetConsoleMode(wintypes.HANDLE(handle), ctypes.byref(mode)))
    except (AttributeError, OSError, ValueError):
        return False


def _enable_windows_vt():
    """Turns on ANSI escape handling in a Windows console. Returns None when colors are
    usable, or a short reason when they are not (shown with -v)."""
    if sys.platform != "win32":
        return None
    try:  # pragma: no cover - Windows only
        import ctypes
        k = ctypes.windll.kernel32
        h = k.GetStdHandle(-12)  # STD_ERROR_HANDLE
        mode = ctypes.c_uint32()
        if not k.GetConsoleMode(h, ctypes.byref(mode)):
            return "stderr is not a console"
        if not k.SetConsoleMode(h, mode.value | 0x0004):  # ENABLE_VIRTUAL_TERMINAL_PROCESSING
            return "this console does not support colors"
        h = k.GetStdHandle(-11)
        if k.GetConsoleMode(h, ctypes.byref(mode)):
            k.SetConsoleMode(h, mode.value | 0x0004)
        return None
    except Exception as e:  # pragma: no cover
        return "could not turn on console colors: %s" % e
