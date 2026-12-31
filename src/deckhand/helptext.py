"""Help text for every deckhand command (`deckhand <cmd> --help`).

Help goes to stdout and is colored only when stdout is a terminal, so `| less` stays clean.
Same wording as bash 1.2.x, plus `login` and PowerShell completion.
"""
from __future__ import annotations

import sys

from . import __version__, config, secrets
from .commands.registry import COMMANDS_SPEC, GROUPS


class _H:
    def __init__(self, app):
        u = app.ui
        on = u.color_out
        c = (lambda code: "\033[%sm" % code) if on else (lambda code: "")
        self.B, self.D, self.R, self.CYN, self.YEL = c(1), c(2), c(0), c(36), c(33)
        self.S = u.S
        self.cfg = app.cfg

    def w(self, s):
        sys.stdout.write(s + "\n")

    def title(self, t):
        self.w("%s%s%s" % (self.B, t, self.R))

    def sec(self, t):
        self.w("\n%s%s%s" % (self.B, t, self.R))

    def cmd(self, a, b):
        self.w("  %s%-30s%s %s" % (self.CYN, a, self.R, b))

    def line(self, t=""):
        self.w("  " + t)

    def ex(self, t):
        self.w("  %s$%s %s" % (self.D, self.R, t))


def show(app, cmd):
    h = _H(app)
    globals()["_" + cmd](h)
    sys.stdout.flush()


def _help(h):
    D, R, sep = h.D, h.R, h.S["sep"]
    ed = (" %s%s%s %s%s edition%s" % (D, sep, R, h.B, h.cfg.team_name, R)) if h.cfg.team_name else ""
    h.title("deckhand %s%s  %s%s admin tools for Fleet (%s)%s" % (__version__, ed, D, sep, h.cfg.fleet_url or "no Fleet URL yet: deckhand login", R))
    h.sec("Usage")
    h.line("deckhand <command> [options]")
    fill = {"diag_dir": _short(h.cfg.diag_dir), "default_fleet": h.cfg.default_fleet or "none set", "root": _short(str(_root(h)))}
    for group in GROUPS:
        h.sec(group)
        for c in COMMANDS_SPEC:
            if c.group == group:
                for usage, summary in c.listing:
                    h.cmd(usage, summary.format(**fill))
    h.sec("Global options")
    h.cmd("-q, --quiet", "Only results and errors")
    h.cmd("-v, --verbose", "Show each Fleet API call (never the token)")
    h.cmd("    --no-color", "Plain output (NO_COLOR=1 works too)")
    h.cmd("-h, --help", "Help for any command, e.g. deckhand run --help")
    h.sec("Examples")
    h.ex("deckhand host PC-0001")
    h.ex("deckhand hosts latitude --fleet pilot --status offline")
    h.ex("deckhand diag PC-0001 setup")
    h.ex("deckhand labels test-devices")
    h.ex("deckhand ask PC-0001 network")
    h.ex("deckhand software chrome --missing")
    h.w("\n%sToken: %s or $FLEET_API_TOKEN. Settings: %s. Logs: %s%s" % (
        D, secrets.store_name(), config.config_path(), h.cfg.log_dir, R))


def _root(h):
    import os
    from pathlib import Path
    return Path(os.environ.get("DECKHAND_ROOT", str(Path(h.cfg.repo).parent)))


def _short(p):
    from pathlib import Path
    home = str(Path.home())
    return "~" + p[len(home):] if p.startswith(home) else p


def _host(h):
    h.title("deckhand host <name|serial> [--all] [--json]")
    h.line("One host at a glance: online status, serial, model, OS, fleet, user, last seen,")
    h.line("IP, agent, MDM, disk, failing policies and labels, plus its Fleet link.")
    h.line("Takes a hostname, serial or UUID. A partial name works if only one host matches.")
    h.sec("Options")
    h.cmd("--all", "Show built-in labels and every label")
    h.cmd("--json", "The host as JSON: {\"deckhand\": 1, \"kind\": \"host\", \"data\": ...} (for jq / scripts)")
    h.cmd("--raw", "Fleet's own answer, without the deckhand envelope")
    h.sec("Examples")
    h.ex("deckhand host PC-0001")
    h.ex("deckhand host PC-0001 --json | jq .host.policies")


def _hosts(h):
    h.title("deckhand hosts [search] [options]")
    h.line("Find hosts. The search matches hostname, serial, user email and IP, like the")
    h.line("search box in Fleet. Filters combine. Piped output is tab-separated with no header.")
    h.sec("Options")
    h.cmd("--fleet <name>", "Only one fleet (by name, or unassigned)")
    h.cmd("--status <online|offline>", "Only online or offline hosts")
    h.cmd("--label <name>", "Only hosts in a label (same as: labels <name>)")
    h.cmd("--failing <policy>", "Hosts failing a policy (name or a unique part of it)")
    h.cmd("--passing <policy>", "Hosts passing a policy")
    h.cmd("--mdm-pending", "MDM enrollment pending")
    h.cmd("--mdm-off", "MDM not turned on")
    h.cmd("--not-seen <7d|12h>", "Offline for at least this long")
    h.cmd("--low-disk <GB>", "Less than this much free disk (Fleet Premium)")
    h.cmd("--limit <n>", "Show up to n hosts (default 50)")
    h.cmd("--csv", "CSV with a header (for Excel)")
    h.cmd("--json", "The hosts as JSON (deckhand envelope; data is Fleet's answer)")
    h.cmd("--raw", "Fleet's own answer, without the deckhand envelope")
    h.line("")
    h.line("A policy is looked up in --fleet, else your default fleet, else the global ones.")
    h.sec("Examples")
    h.ex("deckhand hosts PC-00")
    h.ex("deckhand hosts --fleet pilot --status offline")
    h.ex("deckhand hosts --failing \"disk encryption\" --csv > failing.csv")
    h.ex("deckhand hosts --not-seen 14d")
    h.ex("deckhand hosts | cut -f1        # just the names")


def _activity(h):
    h.title("deckhand activity <host> [--limit n] [--json]")
    h.line("What happened on one PC, newest first: scripts run, software installed or")
    h.line("removed, MDM commands and their results, plus what is queued to run next.")
    h.line("Read-only. MDM commands show only when the PC is enrolled in MDM.")
    h.sec("Options")
    h.cmd("--limit <n>", "Show up to n past items (default 25)")
    h.cmd("--json", "Print the combined list as JSON")
    h.sec("Examples")
    h.ex("deckhand activity PC-0001")


def _ask(h):
    h.title("deckhand ask <host> <question|SQL>")
    h.title("deckhand ask --label <label> <question|SQL>")
    h.title("deckhand ask <host> --report \"<report name>\"")
    h.line("Asks a PC a question right now (a live query, read-only) and shows the answer.")
    h.line("Saved questions have plain names and pick the right SQL for Windows or macOS;")
    h.line("anything starting with SELECT or WITH is sent as is. Needs Observer or higher.")
    h.line("Add your own questions in %s (setting questions_file)." % _short(h.cfg.questions_file))
    h.line("With --label, every online PC in the label is asked (at most 50); offline PCs")
    h.line("are counted, not waited for. --report runs a saved Fleet report instead.")
    h.sec("Options")
    h.cmd("-l, --list", "List the saved questions")
    h.cmd("--label <name>", "Ask every online PC in a label")
    h.cmd("--report <name>", "Run a saved Fleet report (one request for all PCs)")
    h.cmd("--csv", "CSV with a header")
    h.cmd("--json", "The rows as JSON (deckhand envelope)")
    h.cmd("--raw", "Fleet's own answer, without the deckhand envelope")
    h.sec("Examples")
    h.ex("deckhand ask --list")
    h.ex("deckhand ask PC-0001 disk")
    h.ex("deckhand ask --label Pilot reboot-pending")
    h.ex("deckhand ask PC-0001 \"SELECT name, version FROM programs WHERE name LIKE '%Teams%'\"")
    h.line("")
    h.line("Exit code 4 when the PC (or every PC in the label) is offline.")


def _software(h):
    h.title("deckhand software <app> [options]")
    h.line("Which versions of an app are out there and on how many PCs. A partial name")
    h.line("works when only one app matches; otherwise deckhand lists the matches.")
    h.sec("Options")
    h.cmd("--fleet <name>", "Only one fleet")
    h.cmd("--hosts", "List the PCs on each version")
    h.cmd("--missing", "PCs (on the app's platform) that don't have it")
    h.cmd("--vulnerable", "Only versions with known vulnerabilities")
    h.cmd("--csv", "CSV with a header")
    h.cmd("--json", "Print the rows as JSON")
    h.sec("Examples")
    h.ex("deckhand software chrome")
    h.ex("deckhand software \"Zoom Workplace\" --hosts --fleet pilot")
    h.ex("deckhand sw teams --missing --csv > no-teams.csv")


def _csp(h):
    h.title("deckhand csp <host> <CSP path>")
    h.line("Reads one Windows MDM policy value (a CSP Get) on a PC through osquery's")
    h.line("mdm_bridge table. Read-only: it never sets anything. Device paths only.")
    h.line("Shows the value and the SyncML status (200 = ok, 404 = not set).")
    h.sec("Options")
    h.cmd("--json", "Print the value and status as JSON")
    h.sec("Examples")
    h.ex("deckhand csp PC-0001 ./Device/Vendor/MSFT/Policy/Result/Update/AllowAutoUpdate")
    h.ex("deckhand csp PC-0001 ./Device/Vendor/MSFT/BitLocker/Status/DeviceEncryptionStatus")


def _access(h):
    h.title("deckhand access [person|fleet] [--api-only] [--csv|--json]")
    h.line("Who has which Fleet role, globally and per fleet. Give part of a name or")
    h.line("email for one person, or a fleet name for everyone with access to it.")
    h.line("Read-only. Listing users needs the Admin role (Fleet's rule).")
    h.sec("Options")
    h.cmd("--api-only", "Only API-only users (automation accounts)")
    h.cmd("--csv", "CSV with a header")
    h.cmd("--json", "Print the rows as JSON")
    h.sec("Examples")
    h.ex("deckhand access")
    h.ex("deckhand access pilot")
    h.ex("deckhand access --api-only")


def _drift(h):
    h.title("deckhand drift [--fleet <name> | --global] [--json]")
    h.line("Compares what Fleet has with what the gitops repo says, by name: labels,")
    h.line("reports, policies and scripts. Shows only the differences: things made in the")
    h.line("Fleet UI (a gitops run would remove them) and things in the repo that Fleet")
    h.line("doesn't have yet (not applied). Read-only. Repo: %s" % _short(h.cfg.repo))
    h.sec("Options")
    h.cmd("--fleet <name>", "Only one fleet's file in fleets/")
    h.cmd("--global", "Only default.yml (labels, global reports and policies)")
    h.cmd("--json", "Print the differences as JSON")
    h.sec("Examples")
    h.ex("deckhand drift")
    h.ex("deckhand drift --fleet pilot")
    h.line("")
    h.line("Exit code 0 when nothing drifted, 1 when something did.")


def _export(h):
    h.title("deckhand export <label|report|policy|script> <name> [--fleet <name>] [--as <folder>]")
    h.line("Turns something made in the Fleet UI into a staging folder, so it can go")
    h.line("into the gitops repo with deckhand ship before a gitops run removes it.")
    h.line("Writes %s/staging/<folder>/ with the file and a README that" % _short(str(_root(h))))
    h.line("says which line to add to which YAML file. Changes nothing in Fleet or the repo.")
    h.sec("Options")
    h.cmd("--fleet <name>", "Where to look for a report, policy or script (default %s)" % (h.cfg.default_fleet or "global"))
    h.cmd("--as <folder>", "Staging folder name (default export-<what>-<name>)")
    h.sec("Examples")
    h.ex("deckhand drift                       # find what was made in the UI")
    h.ex("deckhand export label \"Finance laptops\"")
    h.ex("deckhand export script Repair-Teams.ps1 --fleet pilot")


def _open(h):
    h.title("deckhand open [name|serial]")
    h.title("deckhand open --url <link>")
    h.line("Opens the host's page in Fleet, or Fleet's home page with no host, in %s" % h.cfg.browser)
    h.line("(not your default browser). Set \"browser\" in the config file or DECKHAND_BROWSER to")
    h.line("use another app. --url opens any link the same way (the TUI uses it).")


def _run(h):
    sep = h.S["sep"]
    h.title("deckhand run <host> [name]")
    h.title("deckhand run <host> <file.ps1|file.sh>")
    h.title("deckhand run <host> <host>... <name|file>")
    h.title("deckhand run [<host>] --list")
    h.line("Runs a script on a host through Fleet and prints its output. The name is")
    h.line("looked up in your diag folder (%s) and in the host's fleet script" % h.cfg.diag_dir)
    h.line("library, the same way every deckhand command finds things: the exact name wins,")
    h.line("else any unique part of it ('disk' finds Get-Disk.ps1). With no name, or a name")
    h.line("that matches several, you pick from a list. A real file path runs that file.")
    h.line("Only scripts for the host's platform are offered (.ps1 on Windows, .sh elsewhere).")
    h.line("Windows scripts run as SYSTEM. Fleet waits up to about 5 minutes for the result")
    h.line("and keeps the last 10,000 characters of output. diag is another name for run.")
    h.line("")
    h.line("Several hosts: name them before the script (A B C disk), join them with commas")
    h.line("(A,B disk, or A,B alone to pick), or use --label / --hosts-file. Every host is")
    h.line("found first (an unclear name stops the run), one card lists them all, and one")
    h.line("y/N (none when read-only) covers them. Up to 8 run at once; each host's output prints as it finishes,")
    h.line("is saved to its own log, and a summary ends the run. At most 50 hosts; Windows")
    h.line("and Mac/Linux hosts can't be mixed. A library script must be in every host's fleet.")
    h.line("")
    h.line("%sIt always shows the hosts and script. A script that may change a PC asks y/N first%s" % (h.YEL, h.R))
    h.line("%s(Enter = no), and no option skips that.%s A read-only script runs without a question," % (h.YEL, h.R))
    h.line("also without a terminal. Read-only means: a comment in it says so, and everything it")
    h.line("calls is on the read-only list (deckhand lint shows why a script isn't). The card's")
    h.line("Kind line says which it is and why, and the logs say whether it asked. --dry-run")
    h.line("shows the card only. --yes (-y) insists on read-only: anything else stops with the")
    h.line("reasons, nothing runs.")
    h.sec("Options")
    h.cmd("--list", "What it can run: diag folder and fleet library (a host narrows it)")
    h.cmd("--saved <name>", "Look only in the fleet library; every other word is a host")
    h.cmd("--label <name>", "Run on every host in a label (deckhand labels)")
    h.cmd("--hosts-file <file>", "Hosts from a file: one name or serial per line, # comments")
    h.cmd("--online-only", "Leave out hosts that are not online (they are listed)")
    h.cmd("--parallel <n>", "Runs at a time with several hosts (default 8, at most 20)")
    h.cmd("-y, --yes", "Only run it if it is read-only; else stop instead of asking")
    h.cmd("--wait-busy <time>", "If another script is still running on a host (after a wipe, setup")
    h.cmd("", "runs for 20+ min), ask again each minute for up to this long (1m-2h, like 30m)")
    h.cmd("--dry-run", "Show the card, then stop: asks nothing, sends nothing (works without a terminal)")
    h.cmd("--no-log", "Don't save the output to %s (the audit line is still written)" % h.cfg.log_dir)
    h.sec("Exit codes")
    h.line("2 usage error, or --yes on a script that may change the PC (nothing ran)")
    h.line("0 script exited 0 (on every host)  %s 1 a script failed or Fleet refused" % sep)
    h.line("4 a host did not answer in time (and nothing else went wrong)  %s 130 Ctrl+C" % sep)
    h.sec("Examples")
    h.ex("deckhand run PC-0001")
    h.ex("deckhand run PC-0001 disk")
    h.ex("deckhand run PC-0001 --saved Get-SetupStatus")
    h.ex("deckhand run PC-0001 ./Fix-Thing.ps1")
    h.ex("deckhand run PC-0001 Get-DiskDiag       # read-only: no question")
    h.ex("deckhand run PC-0001 PC-0002 PC-0003 disk")
    h.ex("deckhand run --label Pilot --online-only ./Fix-Thing.ps1")
    h.ex("deckhand run --hosts-file ~/pcs.txt --saved Get-SetupStatus")
    h.ex("deckhand run --list")


def _refetch(h):
    h.title("deckhand refetch <host> [--no-wait]")
    h.line("Asks the host to send Fleet fresh data now (vitals, software, labels,")
    h.line("policies) instead of at its next check-in, then waits up to 3 minutes")
    h.line("for it to report back. Changes nothing on the PC, so there is no prompt.")
    h.line("An offline host refetches when it comes back online.")
    h.sec("Options")
    h.cmd("--no-wait", "Ask, and don't wait for the answer")
    h.sec("Examples")
    h.ex("deckhand refetch PC-0002")


def _lint(h):
    h.title("deckhand lint <script>... [--split | --strip] [--out <folder>] [--json]")
    h.line("Checks a .ps1 or .sh script before it goes to a PC. Changes nothing and calls")
    h.line("nothing in Fleet. A name without a folder is looked up in %s." % h.cfg.diag_dir)
    h.line("Checks: size against Fleet's 10,000-character limit (aim under 9,500), the")
    h.line("read-only rule (read-only runs skip the y/N; every reason is listed), the header line, and for a")
    h.line("diag the RESULT line, PASS/FAIL check lines and exit 1. Output is in the diag")
    h.line("format; exit 0 when nothing FAILs, 1 otherwise.")
    h.sec("Options")
    h.cmd("--split", "Write <name>-part1, -part2... cut at the diag's section calls; each part")
    h.cmd("", "repeats the setup code and the RESULT block and fits the limit")
    h.cmd("--strip", "Write <name>-stripped without comment lines and blank lines")
    h.cmd("--out <folder>", "Where --split/--strip write (default: next to the script); never overwrites")
    h.cmd("--json", "The findings as JSON")
    h.sec("Examples")
    h.ex("deckhand lint Get-DiskDiag")
    h.ex("deckhand lint ./Get-BigDiag.ps1 --split")


def _logs(h):
    h.title("deckhand logs [host|name] [--last] [--open] [--limit n] [--csv|--json]")
    h.line("Lists what deckhand saved in %s, newest first: script runs (with" % h.cfg.log_dir)
    h.line("their RESULT line), installs, moves, dry-runs, ship and push. A word narrows it")
    h.line("to a host or script name. Reads files only; nothing goes to Fleet.")
    h.sec("Options")
    h.cmd("--last", "Print the newest log (of that host or name, if given)")
    h.cmd("--open", "Open the log folder")
    h.cmd("--changes", "The audit log instead: every run, install, cancel and move (and support desk")
    h.cmd("", "action), who made it, and the result; a word narrows it to one host")
    h.cmd("--limit <n>", "Show up to n logs (default 20)")
    h.cmd("--csv", "Comma-separated output for a spreadsheet")
    h.cmd("--json", "The list as JSON")
    h.sec("Examples")
    h.ex("deckhand logs")
    h.ex("deckhand logs PC-0001 --last")
    h.ex("deckhand logs PC-0001 --changes")


def _move(h):
    h.title("deckhand move <host> [<host>...] --fleet <name|unassigned>")
    h.line("Moves one or more hosts to another fleet (what fleetctl hosts transfer and the")
    h.line("Hosts page's Transfer do). From the next check-in the new fleet's policies,")
    h.line("software, scripts and profiles apply, and the old fleet's profiles can be")
    h.line("removed, so it shows a card and asks [y/N] first. Hosts already in that fleet")
    h.line("are left alone. At most 50 hosts at once. Each move is saved in the log folder.")
    h.sec("Options")
    h.cmd("--fleet <name>", "The fleet to move to (exact name or a unique part), or unassigned")
    h.cmd("--label <name>", "Every host in a label")
    h.cmd("--hosts-file <file>", "Hosts from a file: one name or serial per line, # comments")
    h.cmd("--dry-run", "Show the card, then stop: asks nothing, sends nothing")
    h.sec("Examples")
    h.ex("deckhand move PC-0002 --fleet Pilot")
    h.ex("deckhand move PC-0002 PC-0003 --fleet unassigned")


def _dex(h):
    h.title("deckhand dex [--fleet <name>] [--logo none|<file>] [--out <file>] [--no-open]")
    h.line("Builds the device experience (DEX) dashboard from the fleet's")
    h.line("\"DEX - Windows device experience\" report, app-crash report and DEX policies,")
    h.line("writes one HTML page and opens it in %s. Changes nothing on any PC." % h.cfg.browser)
    h.line("Each run also saves the day's totals, so the trend lines grow one point a day.")
    h.sec("Options")
    h.cmd("--fleet <name>", "Which fleet (default %s)" % (h.cfg.default_fleet or "none set"))
    h.cmd("--logo none|<file>", "Logo in the page header (default: \"logo\" setting, now %s)" % h.cfg.logo)
    h.cmd("--out <file>", "Where to write the page (default %s)" % _short(h.cfg.cache_dir + "/dex/<fleet>.html"))
    h.cmd("--no-open", "Write the page, don't open it")
    h.sec("Settings")
    h.line("\"logo\": \"<path to an image>\" in %s shows your logo every time." % _short(str(config.config_path())))
    h.sec("Examples")
    h.ex("deckhand dex")
    h.ex("deckhand dex --logo ~/Pictures/logo.png --fleet Pilot")


def _install(h):
    sep = h.S["sep"]
    h.title("deckhand install <host> <package> [--no-wait]")
    h.title("deckhand install <host> --list")
    h.line("Installs a package Fleet offers this host (Software %s Library on the host" % h.S["menu"])
    h.line("page), waits for the result and prints the install output. The package name")
    h.line("is its name in Fleet; part of it works if only one package matches.")
    h.line("")
    h.line("%sIt shows the host and package and asks y/N first (Enter = no).%s" % (h.YEL, h.R))
    h.line("A package scoped to labels (labels_include_any) installs only on hosts in")
    h.line("those labels; Fleet refuses the rest and this shows Fleet's reason.")
    h.line("")
    h.line("Several hosts: join them with commas (A,B chrome), or use --label / --hosts-file")
    h.line("(then every word is the package name). Each host's own offer is checked, one card")
    h.line("lists them, one y/N covers them, and each install is queued without waiting.")
    h.sec("Options")
    h.cmd("--list", "What this host can install, with its status")
    h.cmd("--list --json", "The same as JSON (deckhand envelope; data is Fleet's answer)")
    h.cmd("--raw", "Fleet's own answer, without the deckhand envelope")
    h.cmd("--no-wait", "Queue the install and return")
    h.cmd("--timeout <min>", "How long to wait for the result (default 15)")
    h.cmd("--label <name>", "Every host in a label")
    h.cmd("--hosts-file <file>", "Hosts from a file: one name or serial per line, # comments")
    h.cmd("--dry-run", "Show the card, then stop: asks nothing, sends nothing")
    h.sec("Exit codes")
    h.line("0 installed  %s 1 failed or Fleet refused  %s 4 still pending when the wait ended" % (sep, sep))
    h.sec("Examples")
    h.ex("deckhand install PC-0002 --list")
    h.ex("deckhand install PC-0002 \"Teams Backgrounds\"")


def _cancel(h):
    sep = h.S["sep"]
    h.title("deckhand cancel <host> [--scripts-only]")
    h.title("deckhand cancel <host> --list")
    h.line("Cancels what Fleet has queued for one PC (host page %s Activity %s Upcoming):" % (sep, sep))
    h.line("scripts, software installs and uninstalls. Use it to clear the way for a")
    h.line("diagnostic: Fleet runs a PC's scripts one at a time, so a run waits behind")
    h.line("everything queued, and setup-experience items always go first.")
    h.line("")
    h.line("%sIt shows the host and the queue and asks y/N first (Enter = no).%s" % (h.YEL, h.R))
    h.line("Item #1 may already be on the PC. Fleet cancels it, but if the PC started it,")
    h.line("it keeps running there until it ends (scripts stop at the script timeout).")
    h.line("Fleet can't stop a running script. Lock and wipe can't be canceled once due.")
    h.sec("Options")
    h.cmd("--scripts-only", "Cancel only scripts; installs stay queued")
    h.cmd("--list", "Show the queue and cancel nothing")
    h.cmd("--json", "The queue as JSON (deckhand envelope)")
    h.cmd("--raw", "Fleet's own answer, without the deckhand envelope")
    h.cmd("--label <name>", "Every host in a label (several hosts: one card, one y/N)")
    h.cmd("--hosts-file <file>", "Hosts from a file; A,B on the command line works too")
    h.cmd("--dry-run", "Show the card, then stop: asks nothing, sends nothing")
    h.sec("Exit codes")
    h.line("0 canceled (or nothing queued)  %s 1 something could not be canceled" % sep)
    h.sec("Examples")
    h.ex("deckhand cancel PC-0001 --list")
    h.ex("deckhand cancel PC-0001 --scripts-only")


def _scripts(h):
    h.title("deckhand scripts [--fleet <name>] [--json | --raw]")
    h.title("deckhand scripts --host <host> [--json]")
    h.line("Lists the script library of a fleet (default %s). These are the" % h.cfg.default_fleet)
    h.line("scripts the help desk can run from a host's Actions %s Run script, and that" % h.S["menu"])
    h.line("deckhand run <host> <name> runs.")
    h.line("With --host: the scripts that host can run, and when each last ran and how.")
    h.sec("Examples")
    h.ex("deckhand scripts --fleet pilot")
    h.ex("deckhand scripts --host PC-0001")


def _labels(h):
    h.title("deckhand labels [name] [--all] [--json]")
    h.line("With no name: every label with its type and host count.")
    h.line("With a name (or part of one): the hosts in that label.")
    h.line("If labels are managed in your gitops repo, edit them there, not in Fleet.")
    h.sec("Options")
    h.cmd("--all", "Include Fleet's built-in labels")
    h.cmd("--json", "The labels as JSON (deckhand envelope; data is Fleet's answer)")
    h.cmd("--raw", "Fleet's own answer, without the deckhand envelope")
    h.sec("Examples")
    h.ex("deckhand labels")
    h.ex("deckhand labels \"Test Devices\"")


def _ship(h):
    h.title("deckhand ship [name] [\"PR title\"]")
    h.title("deckhand ship --list")
    h.line("Ships a staging folder to a draft PR in one go: fresh main, apply the folder,")
    h.line("pre-flight, one review card, %s[y/N]%s, then branch, commit, push, PR, back on main." % (h.YEL, h.R))
    h.line("With no name it lists the folders that are ready (not on main yet) to pick from.")
    h.line("Never pushes to main, never merges. A failed step leaves the clone clean: the")
    h.line("applied changes go to git stash, never deleted. Logged to %s/ship-*.log." % _short(h.cfg.log_dir))
    if h.cfg.pr_label:
        h.line("When the change needs the %s label, the card asks y/N and adds it." % h.cfg.pr_label)
    h.sec("Options")
    h.cmd("--list", "Folders ready to ship, with their PR titles")
    h.cmd("--here \"title\"", "Same as push: the changes already in your clone")
    h.cmd("--all-ps", "Lint every .ps1, not only the changed ones")
    h.sec("Staging folders")
    h.line("ship.json + files/ (files/ mirrors the repo), or an older apply.sh (needs bash).")
    h.sec("Examples")
    h.ex("deckhand ship")
    h.ex("deckhand ship teams-backgrounds")


def _push(h):
    h.title("deckhand push \"<PR title>\" [--all-ps]")
    h.line("The changes already in %s (after a fix by hand) to a draft PR:" % _short(h.cfg.repo))
    h.line("pre-flight, review card, [y/N], branch, commit, push, PR. On a branch that already")
    h.line("has unpushed commits it checks, shows and pushes those too. On a main that is behind")
    h.line("it gets the latest main first. Same as: deckhand ship --here \"title\"")


def _preflight(h):
    h.title("deckhand preflight [--all-ps]")
    h.line("The checks ship runs, by themselves: YAML, path refs, label lengths, secrets,")
    h.line("your check_script (or PowerShell lint), fleetctl gitops --dry-run with the server's")
    h.line("fleetctl version. Changes nothing in Fleet: the dry-run cannot apply.")
    h.line("When the dry run fails only on one package download from the vendor's server")
    h.line("(network error, and the change doesn't touch it), it says so and asks y/N to go on.")


def _fx(h):
    h.title("deckhand fx <fleetctl command and options>")
    h.line("Runs fleetctl with your deckhand login, so fleetctl needs no login or token of its own.")
    h.line("fleetctl is the one matching the server's version (or your fleetctl setting).")
    h.ex("deckhand fx get hosts --json")
    h.ex("deckhand fx get software --fleet Pilot")
    h.ex("deckhand fx gitops -f default.yml --dry-run")
    h.ex("deckhand fx mdm lock --host PC-123        # asks y/N first")
    h.sec("Safety")
    h.line("Read-only commands (get, query, debug, generate-gitops, --dry-run) run straight away.")
    h.line("Anything else shows a card and asks y/N; wipe, reset, lock and deletes say they can't")
    h.line("be undone. gitops and apply run only with --dry-run: real changes go through the repo")
    h.line("(deckhand ship). login, logout, config, setup and preview are refused.")
    h.sec("Why there is a token file for a moment")
    h.line("fleetctl can only read an API token from its config file (default ~/.fleet/config).")
    h.line("It has no keychain support and no token environment variable for normal commands.")
    h.line("So fx writes a config file only you can read, in a folder only you can open, passes it")
    h.line("to fleetctl through CONFIG/CONTEXT (never on the command line), and zeroes and deletes")
    h.line("it when fleetctl exits, also on Ctrl-C or a closed terminal. A run killed outright is")
    h.line("cleaned up by the next deckhand fx, preflight or doctor.")


def _sync(h):
    h.title("deckhand sync")
    h.line("Stops if the clone has uncommitted changes, else puts it on a fresh main and")
    h.line("deletes local branches git confirms are merged.")


def _upload(h):
    h.title("deckhand upload <installer>")
    h.line("Uploads an .msi/.exe/.pkg to Unassigned as a staging copy (exit-1 scripts, no host")
    h.line("installs it) and prints the hash_sha256 for the repo. If an older staging copy of")
    h.line("the same title is in the way, it shows it and asks [y/N] before removing it.")


def _check(h):
    h.title("deckhand check [--only structure,components,lint] [--changed-since main] [--no-build]")
    h.line("Runs the repo's own check script (the \"check_script\" setting, e.g. ci/check.py)")
    h.line("in %s, passing your options through. Use it when the repo has a" % _short(h.cfg.repo))
    h.line("check its CI also runs, so you see the same result before you push.")


def _tidy(h):
    from .tidy import trash_root
    h.title("deckhand tidy [--apply]")
    h.line("Checks that %s is in its agreed layout and lists" % _short(str(_root(h))) + " what can go: staging folders")
    h.line("already on main or replaced by a newer version, logs older than 30 days, caches")
    h.line("older than 7 days, and local gitops-repo branches whose work is on main. A branch")
    h.line("whose PR was closed without merging is listed and kept.")
    h.line("Without --apply it changes nothing.")
    h.line("Folders of your own at the top of the root count as part of the layout when the")
    h.line("tidy_layout setting lists them (comma-separated) in your config file.")
    h.sec("Options")
    h.cmd("--apply", "Asks [y/N], then moves the listed folders and files to")
    h.line("%s and deletes the listed merged local branches" % (_short(str(trash_root())) + "/deckhand-tidy-<time>/"))
    h.line("(their work is on main; git reflog can bring one back). Nothing else changes.")


def _serve(h):
    h.title("deckhand serve [--port <n>] [--no-open] [--keep] [--look <name>] [--check [--live]] [--example]")
    h.line("The support desk: a small local page, opened as an app window in %s." % h.cfg.browser)
    h.line("Look up a person, PC or serial; see the PC at a glance; run the checks and")
    h.line("fixes on your team's curated list. Nothing else is shown or offered.")
    h.line("")
    h.line("The list is the support file (YAML): %s" % _short(h.cfg.support_file))
    h.line("Each item names the lowest tier that sees it: help-desk (Fleet observer),")
    h.line("it-support (observer+) or engineer (technician and up). Your tier comes from")
    h.line("your own Fleet role, and Fleet still checks every call. %sAnything that changes" % h.YEL)
    h.line("a PC asks first in the page.%s Runs go to the audit log %s." % (h.R, _short(h.cfg.log_dir + "/changes-<month>.jsonl")))
    h.line("Only this computer can reach the page (127.0.0.1, with a link that")
    h.line("works once). Close the window and it stops.")
    h.sec("Options")
    h.cmd("--port <n>", "Use this port (default: a free one)")
    h.cmd("--no-open", "Print the link instead of opening a window")
    h.cmd("--keep", "Keep running after the window closes (stop with Ctrl+C)")
    h.cmd("--look <name>", "classic (default), or the name of your team's own page (page: in the list)")
    h.cmd("--check", "Check the support file and show what each tier sees")
    h.cmd("--live", "With --check: also look up every script, report, package, policy and")
    h.cmd("", "label name in Fleet (reads only; exit 1 when one is not there)")
    h.cmd("--example", "Print an example support file to start from")
    h.sec("Settings")
    h.line("\"support_file\": \"<path>\" in %s points at your team's list." % _short(str(config.config_path())))
    h.line("\"serve_look\" there names the page to open every time.")
    h.sec("Examples")
    h.ex("deckhand serve")
    h.ex("deckhand serve --example > ~/deckhand/support.yml")
    h.ex("deckhand serve --check --live")


def _tui(h):
    h.title("deckhand tui")
    h.line("A full-screen host browser built with Textual. Pick a host from a list you can")
    h.line("filter as you type, see its summary, policies, software, labels and scripts in")
    h.line("tabs, and act on it with single keys. Ctrl+P searches every action.")
    h.line("")
    h.line("Reading uses the normal deckhand commands (--json). Refetch runs in the")
    h.line("background. %sInstall, run and diag leave the screen and use the normal" % h.YEL)
    h.line("deckhand prompt: the host card and [y/N] (none for a read-only script). Nothing changes a PC without it.%s" % h.R)
    h.line("")
    h.line("Textual is an optional extra. Install it with:")
    h.ex("pipx install --force \"deckhand[tui] @ git+<repo url>\"")
    h.sec("Keys")
    h.line("/ filter   Enter search Fleet   r refetch   i install   x run script   d diag")
    h.line("o open in Fleet   F5 reload   Ctrl+P all actions   q quit")


def _login(h):
    h.title("deckhand login [--from <settings file>] [--token-only]")
    h.line("Step-by-step setup (also: deckhand setup). Run it again any time to change things.")
    h.line("  1. Your Fleet URL: checked with the server, then saved to your settings file.")
    h.line("  2. Your API token (hidden as you paste): checked with Fleet, then saved in")
    h.line("     %s. Nothing is saved if Fleet does not accept it." % secrets.store_name())
    h.line("Then one line each for default fleet, browser, gitops repo, DEX logo and tools")
    h.line("(git, gh, PowerShell), and one [y/N] to set up only what is missing. Each tool is")
    h.line("installed only after its own [y/N].")
    h.sec("Options")
    h.cmd("--from <file>", "A team settings file: its values are the suggested answers (Enter")
    h.cmd("", "accepts), and settings not asked about are copied in")
    h.cmd("--token-only", "Only replace the API token")
    h.sec("Notes")
    h.line("Get a token in Fleet: avatar %s My account %s Get API token" % (h.S["menu"], h.S["menu"]))
    h.line("The token is never printed, logged, written to a file or put on a command line.")
    h.line("$FLEET_API_TOKEN, if set, wins over the saved token.")
    h.sec("Examples")
    h.ex("deckhand login")
    h.ex("deckhand login --from ~/team-tools/deckhand-team/config.json")


def _doctor(h):
    h.title("deckhand doctor")
    h.line("Checks everything deckhand and the ship tools need, and says how to fix what's")
    h.line("missing: Fleet URL, token, access and role, default fleet, settings, browser, python,")
    h.line("git clone, pwsh, gh, fleetctl. Changes nothing.")
    h.line("When Fleet doesn't answer, it runs fleetctl debug connection to say why")
    h.line("(DNS, TLS certificate, proxy or the server).")


def _completion(h):
    h.title("deckhand completion zsh|bash|powershell")
    h.line("Prints the completion script. By hand:")
    h.ex("deckhand completion zsh  > ~/.zfunc/_deckhand    # with ~/.zfunc in fpath")
    h.ex("source <(deckhand completion bash)")
    h.ex("deckhand completion powershell | Out-String | Invoke-Expression   # add to $PROFILE")
    h.line("Host names complete from hosts you have looked up before (names only, in")
    h.line("%s/hosts)." % h.cfg.cache_dir)


def _version(h):
    h.title("deckhand version")
    h.line("Shows deckhand's version and, with a token, Fleet's.")
