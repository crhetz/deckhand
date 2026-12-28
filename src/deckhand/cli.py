"""deckhand: admin tools for Fleet, one command (macOS and Windows).

A port of the bash deckhand 1.2.x: same commands, options, prompts, output and exit codes.
Results go to stdout, messages to stderr. Anything that changes a PC shows a card and asks
[y/N] first (Enter = no, no terminal = refuse); there is no way to skip that.
Exit codes: 0 ok, 1 failed, 2 usage error, 4 host did not answer in time, 130 Ctrl-C.
The commands live in deckhand/commands/; this file parses the command line and runs one.
"""
from __future__ import annotations

import difflib
import os
import re
import sys

from . import config
from .api import STATS, FleetError
from .commands import ALIASES, COMMANDS
from .commands.actions import ActionCommands
from .commands.admin import AdminCommands
from .commands.base import Base
from .commands.cancel import CancelCommands
from .commands.desk import DeskCommands
from .commands.fleetrepo import FleetRepoCommands
from .commands.changes import ChangeCommands
from .commands.lintcmd import LintCommands
from .commands.logs import LogCommands
from .commands.fx import FxCommands
from .commands.hosts import HostCommands
from .commands.lookups import LookupCommands
from .commands.questions import QuestionCommands
from .commands.repo import RepoCommands
from .commands.run import RunCommands
from .ui import UI, Abort

__all__ = ["App", "main", "COMMANDS", "ALIASES"]


class App(ChangeCommands, HostCommands, RunCommands, LintCommands, LogCommands, ActionCommands, CancelCommands, DeskCommands, QuestionCommands, LookupCommands, RepoCommands, FleetRepoCommands, FxCommands, AdminCommands, Base):
    """One deckhand run: settings, terminal, Fleet connection, and every c_<command>."""


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    opts = {"quiet": False, "verbose": False, "no_color": False, "ascii_only": False}
    cmd, rest = "", []
    i = 0
    while i < len(argv):
        a = argv[i]
        if cmd == "fx":  # everything after fx belongs to fleetctl, untouched (its own -h, --debug, ...)
            rest.extend(argv[i:])
            break
        if a in ("-q", "--quiet"):
            opts["quiet"] = True
        elif a in ("-v", "--verbose"):
            opts["verbose"] = True
        elif a in ("--no-color", "--no-colour"):
            opts["no_color"] = True
        elif a == "--ascii":
            opts["ascii_only"] = True
        elif a == "--version" and not cmd:
            cmd = "version"
        elif a == "--":
            rest.extend(argv[i + 1:])
            break
        elif not cmd and not a.startswith("-"):
            cmd = a
        else:
            rest.append(a)
        i += 1
    ui = UI(**opts)
    if not cmd and (not rest or "-h" in rest or "--help" in rest):
        cmd = "help"
        rest = [r for r in rest if r not in ("-h", "--help")]
    try:
        cfg = config.load()
    except config.ConfigError as e:
        ui.error(str(e), "Fix the file, or move it away to use the defaults: %s" % config.config_path())
        return 1
    cmd = ALIASES.get(cmd, cmd)
    if cmd not in COMMANDS:
        guess = difflib.get_close_matches(cmd, COMMANDS, 1, 0.5)
        hint = "Did you mean: deckhand %s" % guess[0] if guess else ""
        if not guess and re.match(r"^[A-Za-z0-9][A-Za-z0-9-]{3,}$", cmd) and any(c.isdigit() for c in cmd):
            hint = "Looking up a host? deckhand host %s" % cmd
        ui.error("Unknown command '%s'." % cmd, hint, "See all commands: deckhand --help")
        return 2
    app = App(ui, cfg)
    app.cmd = cmd
    STATS.reset()
    try:
        return _dispatch(app, ui, cmd, rest)
    finally:
        if ui.verbose and STATS.calls:
            ui.debug(STATS.line())


def _dispatch(app, ui, cmd, rest):
    try:
        if cmd != "fx" and ("-h" in rest or "--help" in rest):
            from .helptext import show
            show(app, cmd)
            return 0
        return getattr(app, "c_" + cmd)(rest) or 0
    except Abort as e:
        return e.code
    except FleetError as e:
        ui.error(str(e), *e.hints)
        return 1
    except KeyboardInterrupt:
        if ui.err.isatty():
            ui.err.write("\r\033[K\033[?25h")
        ui._e("%s%s Cancelled.%s" % (ui.YEL, ui.S["warn"], ui.R))
        return 130
    except BrokenPipeError:
        # Reader went away (e.g. `| head -1`): stop quietly, and keep Python's exit-time flush
        # from failing too (that would print 'Exception ignored' and exit 120).
        try:
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        except OSError:
            pass
        return 0


if __name__ == "__main__":
    sys.exit(main())
