"""Setting up and looking after deckhand: tui, login, doctor, completion, version, help."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from .. import __version__, browser, config, secrets
from .. import endpoints as E
from ..api import FleetError
from ..ui import is_terminal
from . import ALIASES, COMMANDS

PKG = Path(__file__).resolve().parent.parent


class AdminCommands:
    # ======================================================================== tui
    def c_tui(self, args):
        self.parse(args, max_pos=0)
        try:
            import textual  # noqa: F401
        except ImportError:
            self.ui.die("deckhand tui needs Textual, which is not installed.",
                        "Install it with deckhand:  pipx install --force \"deckhand[tui] @ git+<repo url>\"",
                        "Or into this Python:  %s -m pip install textual" % sys.executable)
        if not (is_terminal(sys.stdin) and is_terminal(sys.stdout)):
            self.ui.die("deckhand tui needs a terminal window.", "Run it in Terminal, not in a pipe or script.")
        from .. import tui
        return tui.main(self.cfg)

    # ======================================================================== login
    def c_login(self, args):
        from .. import setup
        opts, pos = self.parse(args)
        if pos:
            self.ui.usage_die("deckhand login takes no token on the command line.",
                              "It asks for the token, so it never lands in your shell history.")
        team = Path(os.path.expanduser(opts["--from"])) if opts.get("--from") else None
        token_only = opts.get("--token-only")
        if team is not None and not team.is_file():
            self.ui.die("Settings file %s is not there." % team)
        if not is_terminal(sys.stdin):
            self.ui.die("deckhand login asks questions, and there is no terminal to ask on.", "Run it from a terminal window.")
        try:
            return setup.Setup(self, team).main(token_only=token_only)
        except config.ConfigError as e:
            self.ui.die(str(e))

    # ======================================================================== doctor
    def _debug_connection(self):
        """Fleet gave no answer: fleetctl debug connection says where it breaks (DNS, TLS, proxy, server)."""
        from ..gitops.fleetctl import local_fleetctl
        u = self.ui
        exe = local_fleetctl(self.cfg)
        if not exe:
            u.check("skip", "fleetctl debug", "no fleetctl on this computer to dig deeper (deckhand preflight downloads one)")
            return
        u.dim("  Asking fleetctl why (%s debug connection)..." % exe.name)
        try:
            p = subprocess.run([str(exe), "debug", "connection", self.cfg.fleet_url], capture_output=True, text=True, timeout=90)
        except (OSError, subprocess.TimeoutExpired) as e:
            u.check("warn", "fleetctl debug", "could not run %s: %s" % (exe, e))
            return
        for line in (p.stdout + p.stderr).strip().splitlines()[:30]:
            u.dim("    " + line)
        u.check("ok" if p.returncode == 0 else "warn", "fleetctl debug", "exit %d (details above)" % p.returncode)

    def _doctor_fleetctl_tokens(self):
        """Token files: leftovers from a killed fx/preflight (removed now), and a token saved for good
        in fleetctl's own ~/.fleet/config. Returns the number of warnings."""
        from ..gitops import ctlconfig
        u = self.ui
        warns = 0
        left = ctlconfig.leftovers(self.cfg)
        if left:
            gone = ctlconfig.sweep(self.cfg)
            u.check("warn", "fleetctl token files", "%d left by a deckhand that was killed; removed %d" % (left, gone))
            warns += 1
        else:
            u.check("ok", "fleetctl token files", "none left behind")
        own = Path.home() / ".fleet" / "config"
        try:
            import yaml
            ctx = (yaml.safe_load(own.read_text(encoding="utf-8")) or {}).get("contexts") or {}
            saved = sorted(n for n, c in ctx.items() if isinstance(c, dict) and c.get("token"))
        except FileNotFoundError:
            saved = []
        except Exception:  # unreadable or not YAML: say so, never print its content
            u.check("warn", "~/.fleet/config", "could not read it to check for a saved token")
            return warns + 1
        if saved:
            u.check("warn", "~/.fleet/config", "fleetctl keeps a Fleet token here for good (context %s); deckhand fx doesn't need it. "
                    "Remove the token: line, or the file if you don't use fleetctl on its own" % ", ".join(saved))
            warns += 1
        return warns

    def c_doctor(self, args):
        self.parse(args, max_pos=0)
        u = self.ui
        fails = warns = 0
        u._e("%s==>%s %sdeckhand doctor%s%s" % (u.BLU + u.B, u.R, u.B, u.R, u.edition(self.cfg.team_name, self.cfg.team_color)))
        u.dim("  Fleet: %s" % self.cfg.fleet_url)
        u._e("\n%sFleet%s" % (u.B, u.R))
        tok, src = secrets.load_token()
        if not self.cfg.fleet_url:
            u.check("fail", "Fleet URL", "not set: run deckhand login")
            fails += 1
        elif tok:
            u.check("ok", "API token", "from %s" % src)
            s, b = self.fleet.call("GET", E.VERSION, timeout=20, label="Checking Fleet")
            if 200 <= s < 300:
                ver = (b or {}).get("version") or "?"
                u.check("ok", "Fleet reachable", "version %s (deckhand uses Fleet %s API paths)" % (ver, "5" if ver[:2].lstrip("v").startswith("5") else "4"))
                s2, b2 = self.fleet.call("GET", E.ME, timeout=20, label="Checking your user")
                if 200 <= s2 < 300:
                    usr = (b2 or {}).get("user") or {}
                    role = usr.get("global_role") or ", ".join("%s on %s" % (t.get("role"), t.get("name")) for t in usr.get("fleets") or usr.get("teams") or []) or "no role"
                    u.check("ok", "Signed in as", "%s (%s)" % (usr.get("name") or usr.get("email") or "?", role))
                else:
                    u.check("warn", "Your user", "could not read /me (HTTP %03d)" % s2)
                    warns += 1
                if not self.cfg.default_fleet:
                    u.check("skip", "default fleet", "not set (commands then need --fleet)")
                else:
                    try:
                        self.fleet.find_team(self.cfg.default_fleet)
                        u.check("ok", "%s fleet" % self.cfg.default_fleet, "found")
                    except FleetError:
                        u.check("warn", "%s fleet" % self.cfg.default_fleet, "not visible to this token")
                        warns += 1
            else:
                if s == 401:
                    u.check("fail", "Fleet access", "token rejected (401): run deckhand login with a new token")
                elif s == 0:
                    u.check("fail", "Fleet access", "no answer (network / VPN / proxy?)")
                else:
                    from ..api import error_reason
                    u.check("fail", "Fleet access", "HTTP %03d %s" % (s, error_reason(b)))
                fails += 1
                if s == 0 or s >= 500:
                    self._debug_connection()
        else:
            u.check("fail", "API token", "none: run deckhand login")
            fails += 1

        u._e("\n%sSettings%s" % (u.B, u.R))
        cp = config.config_path()
        u.check("ok", "config file", str(cp) if cp.is_file() else "none (using defaults): %s" % cp)
        u.check("ok", "browser", "%s%s" % (self.cfg.browser, "" if self.cfg.source["browser"] == "default" else "  from " + self.cfg.source["browser"]))
        try:
            browser.find(self.cfg.browser)
        except browser.BrowserError as e:
            u.check("warn", "browser found", str(e))
            warns += 1

        u._e("\n%sLocal tools%s" % (u.B, u.R))
        u.check("ok", "python", "%d.%d.%d (%s)" % (sys.version_info[:3] + (sys.executable,)))
        from ..gitops import find_bash
        bash = find_bash()
        if bash:
            v = subprocess.run([bash, "-c", "echo $BASH_VERSION"], capture_output=True, text=True).stdout.strip()
            u.check("ok", "bash", v or "?")
        else:
            u.check("skip", "bash", "only for older staging folders with apply.sh: winget install Git.Git")
        git = shutil.which("git")
        if git:
            v = subprocess.run([git, "--version"], capture_output=True, text=True).stdout.split()
            u.check("ok", "git", v[2] if len(v) > 2 else "?")
        else:
            u.check("warn", "git", "needed for ship, push, preflight, sync: " + (
                "xcode-select --install" if sys.platform == "darwin" else "winget install Git.Git"))
            warns += 1
        repo = Path(self.cfg.repo)
        if (repo / ".git").exists() and git:
            br = subprocess.run([git, "-C", str(repo), "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True, text=True).stdout.strip()
            dirty = len([x for x in subprocess.run([git, "-C", str(repo), "status", "--porcelain"], capture_output=True, text=True).stdout.split("\n") if x])
            if dirty:
                u.check("warn", "gitops clone", "on %s, %d uncommitted change(s)" % (br, dirty))
                warns += 1
            else:
                u.check("ok", "gitops clone", "on %s, clean" % br)
        else:
            u.check("skip", "gitops clone", "not at %s (only ship, push, preflight, check need it)" % repo)
        try:
            import yaml  # noqa: F401
            u.check("ok", "PyYAML", "for pre-flight repo checks")
        except ImportError:
            u.check("fail", "PyYAML", "missing: reinstall with pipx (it comes with deckhand)")
            fails += 1
        fctl = sorted(Path(self.cfg.tools_dir).glob("bin/fleetctl-*/fleetctl*"))
        if self.cfg.fleetctl:
            if Path(self.cfg.fleetctl).is_file():
                u.check("ok", "fleetctl", "%s (fleetctl setting)" % self.cfg.fleetctl)
            else:
                u.check("fail", "fleetctl", "the fleetctl setting points at %s, which is not there" % self.cfg.fleetctl)
                fails += 1
        elif fctl:
            u.check("ok", "fleetctl", "%s (downloaded by preflight)" % fctl[-1].parent.name.replace("fleetctl-", ""))
        else:
            u.check("skip", "fleetctl", "preflight downloads it on first run")
        warns += self._doctor_fleetctl_tokens()
        pwsh = shutil.which("pwsh")
        if pwsh:
            v = subprocess.run([pwsh, "-NoProfile", "-c", "$PSVersionTable.PSVersion.ToString()"], capture_output=True, text=True).stdout.strip()
            u.check("ok", "pwsh", v)
        else:
            u.check("warn", "pwsh", "PowerShell lint is SKIPPED: " + ("brew install powershell" if sys.platform == "darwin" else "winget install Microsoft.PowerShell"))
            warns += 1
        gh = shutil.which("gh")
        if gh:
            v = subprocess.run([gh, "--version"], capture_output=True, text=True).stdout.split()
            u.check("ok", "gh", v[2] if len(v) > 2 else "?")
        else:
            u.check("skip", "gh (optional)", "PRs open in the browser instead")
        n = len(self.diag_rows())
        if n:
            u.check("ok", "diagnostics", "%d in %s" % (n, self.cfg.diag_dir))
        else:
            u.check("skip", "diagnostics", "none in %s" % self.cfg.diag_dir)
        if os.environ.get("NO_COLOR"):
            u.check("skip", "color", "off (NO_COLOR is set)")

        u._e("")
        if not fails and not warns:
            u.ok("%sEverything looks good.%s" % (u.B, u.R))
        elif not fails:
            u._e("%s%s%s Ready, with %d warning(s) above." % (u.YEL, u.S["warn"], u.R, warns))
        else:
            u._e("%s%s%s %d problem(s) to fix above." % (u.RED, u.S["err"], u.R, fails))
            return 1
        return 0

    # ======================================================================== completion / version
    def c_completion(self, args):
        from ..shellcomplete import SHELLS, generate
        _, pos = self.parse(args, max_pos=1)
        if not pos or pos[0] not in SHELLS:
            self.ui.usage_die("Say which shell: zsh, bash or powershell.", "Run: deckhand completion --help")
        sys.stdout.write(generate(pos[0]))
        return 0

    def c_version(self, args):
        self.parse(args, max_pos=0)
        self.out("deckhand %s%s" % (__version__, " (%s edition)" % self.cfg.team_name if self.cfg.team_name else ""))
        tok, _ = secrets.load_token()
        if tok:
            s, b = self.fleet.call("GET", E.VERSION, timeout=15, label="Asking Fleet")
            if 200 <= s < 300:
                self.out("Fleet     %s  %s(%s)%s" % ((b or {}).get("version") or "?", self.ui.D, self.cfg.fleet_url, self.ui.R))
        return 0

    def c_help(self, args):
        from ..helptext import show
        _, pos = self.parse(args, max_pos=1)
        if pos:
            name = ALIASES.get(pos[0], pos[0])
            if name in COMMANDS:
                show(self, name)
                return 0
            self.ui.usage_die("No help for '%s'." % pos[0], "See all commands: deckhand --help")
        show(self, "help")
        return 0
