"""fx: run fleetctl with deckhand's Fleet login, so fleetctl needs no login of its own.

fleetctl can only read an API token from its config file (see gitops/ctlconfig.py for the
source references), so fx writes a private config file for the seconds fleetctl runs and
deletes it after. Guards on top of that:
  * fleetctl matches the server's version (downloaded and checksum-checked, or the fleetctl
    setting); a mismatch never falls back to another version.
  * login, logout, config, setup and preview are refused: they would print the token, end the
    API session behind it, write it into a file, or are not Fleet-admin work.
  * --config / --context are refused: fx owns where the token comes from.
  * gitops and apply run only with --dry-run: real changes to what the gitops repo owns go
    through the repo (deckhand ship), never from a laptop.
  * anything that isn't on the read-only list shows a card and asks y/N first (no terminal =
    refuse), like every other deckhand command that can change Fleet or a PC.
"""
from __future__ import annotations

import re
import subprocess
import sys

from .. import endpoints as E
from .. import secrets
from ..api import FleetError
from ..change import Change
from ..gitops import ctlconfig

REFUSED = {
    "login": "fleetctl login would start a second session; fx already uses your deckhand token.",
    "logout": "fleetctl logout ends the session behind the token, which would sign deckhand out too.",
    "config": "fleetctl config reads or writes the token in a config file; deckhand keeps it in %s.",
    "setup": "fleetctl setup is first-time server setup, not something to run against your Fleet.",
    "preview": "fleetctl preview runs a local test Fleet; run fleetctl directly for that.",
}
DRY_RUN_ONLY = {"gitops", "apply"}
READ_ONLY = {"get", "query", "debug", "version", "help", "generate-gitops", "convert", "package", "h"}
NO_TOKEN = {"version", "help", "h", "convert", "package"}
CANT_UNDO = {("mdm", "wipe"), ("mdm", "reset"), ("mdm", "lock"), ("user", "delete"), ("hosts", "transfer")}


def verb(args):
    """(command, subcommand) from fleetctl's arguments, flags skipped."""
    words = [a for a in args if not a.startswith("-")]
    return (words[0] if words else ""), (words[1] if len(words) > 1 else "")


def classify(args):
    """'help' | 'refused:<why>' | 'dry-run-only' | 'read' | 'change' | 'cant-undo'."""
    if not args or args[0] in ("-h", "--help") or (len(args) == 1 and args[0] in ("help", "h")):
        return "help"
    cmd, sub = verb(args)
    if cmd in REFUSED:
        return "refused:" + cmd
    if any(a in ("--config", "--context") or re.match(r"^--(config|context)=", a) for a in args):
        return "refused:flag"
    dry = any(a == "--dry-run" or a.startswith("--dry-run=") and a.split("=", 1)[1].lower() in ("true", "1") for a in args)
    if cmd in DRY_RUN_ONLY:
        return "read" if dry else "dry-run-only"
    if cmd == "debug" and any(a.startswith("--flush") for a in args):
        return "change"
    if cmd in READ_ONLY or "-h" in args or "--help" in args:
        return "read"
    if (cmd, sub) in CANT_UNDO:
        return "cant-undo"
    return "change"


def audit_text(args):
    """What the audit log keeps of a fleetctl command: the command and the names of its flags. Never a
    value: it could be a password (fleetctl user create --password ...)."""
    words = [w for w in verb(args) if w]
    return " ".join(["fleetctl"] + words + sorted({a.split("=", 1)[0] for a in args if a.startswith("-") and a != "-"}))


class FxCommands:
    # ======================================================================== fx
    def c_fx(self, args):
        u = self.ui
        kind = classify(args)
        if kind == "help":
            from ..helptext import show
            show(self, "fx")
            return 0
        if kind == "refused:flag":
            u.usage_die("deckhand fx sets fleetctl's --config and --context itself.",
                        "Leave them out; fx hands fleetctl your deckhand login.")
        if kind.startswith("refused:"):
            cmd = kind.split(":", 1)[1]
            msg = REFUSED[cmd] % secrets.store_name() if "%s" in REFUSED[cmd] else REFUSED[cmd]
            u.usage_die("deckhand fx won't run fleetctl %s." % cmd, msg)
        if kind == "dry-run-only":
            cmd = verb(args)[0]
            u.usage_die("deckhand fx runs fleetctl %s only with --dry-run." % cmd,
                        "Real changes to what the gitops repo owns go through the repo: deckhand ship.",
                        "Check a change: deckhand fx %s --dry-run" % " ".join(args))
        cmd, sub = verb(args)
        exe, ver = self._fx_fleetctl()
        if kind not in ("change", "cant-undo"):
            return self._fx_run(cmd, exe, args)
        ch = Change("fx", audit_text(args), "fleetctl can change Fleet or PCs", [], "Run it?", stopped="Nothing was run.", stopped_rc=1)
        ch.kv("Fleet", self.cfg.fleet_url)
        ch.kv("Command", "fleetctl " + " ".join(args))
        ch.kv("fleetctl", "%s (server %s)" % (exe, ver))
        if kind == "cant-undo":
            ch.warn("fleetctl %s %s can't be undone." % (cmd, sub))

        def act():
            rc = self._fx_run(cmd, exe, args)
            ch.done({}, "exit %s" % rc)
            return rc
        return self.apply_change(ch, act)

    def _fx_run(self, cmd, exe, args):
        u = self.ui
        if cmd in NO_TOKEN:
            return self._fx_call([str(exe), *args], None)
        tok, _src = secrets.load_token()
        if not tok:
            u.die("No Fleet API token.", "Run: deckhand login")
        with ctlconfig.token_config(self.cfg, self.cfg.fleet_url, tok) as env:
            return self._fx_call([str(exe), *args], env)

    def _fx_fleetctl(self):
        from ..gitops.fleetctl import get_fleetctl
        ver = (self.fleet.get(E.VERSION, "Reading Fleet's version", label="Asking Fleet for its version") or {}).get("version") or ""
        ver = ver.split("+")[0]
        if not re.match(r"^\d+\.\d+\.\d+$", ver):
            raise FleetError("Fleet reports version %r, which has no matching fleetctl release." % ver)
        exe = get_fleetctl(self, ver)
        if self.cfg.fleetctl:
            self.ui.dim("  fleetctl from the fleetctl setting: %s (the server is %s; they should match)" % (exe, ver))
        return exe, ver

    def _fx_call(self, argv, env):
        self.ui.dim("  Running: fleetctl %s" % " ".join(argv[1:]))
        try:
            p = subprocess.Popen(argv, env=env)
        except OSError as e:
            raise FleetError("Could not run %s: %s" % (argv[0], e)) from e
        try:
            return p.wait()
        except KeyboardInterrupt:
            # fleetctl got the same Ctrl-C; let it finish, then the token file goes.
            try:
                return p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
                return 130
        finally:
            sys.stdout.flush()
