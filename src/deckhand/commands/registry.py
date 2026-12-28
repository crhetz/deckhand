"""The one list of deckhand's commands: names, aliases, options and one-line help.

`deckhand --help`, the command list in `commands/__init__.py` and the zsh, bash and
PowerShell completion scripts are all generated from this file, so a new command or option
is added here once. The long help for each command (`deckhand <cmd> --help`) stays in
helptext.py, and the code in commands/<group>.py as a `c_<name>` method.

Summaries may use {diag_dir}, {default_fleet} and {root}; helptext fills them in.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Opt:
    flag: str                 # "--fleet"
    help: str
    value: str = ""           # "" = a switch; else host | fleet | file | dir | text | number | choice
    choices: tuple = ()       # for value="choice"
    short: str = ""           # "-l"


@dataclass(frozen=True)
class Arg:
    kind: str                 # host | file | script | staging | text | choice | command
    help: str
    globs: tuple = ()         # for kind="file": ("ps1", "sh")
    choices: tuple = ()       # for kind="choice"


@dataclass(frozen=True)
class Cmd:
    name: str
    group: str
    summary: str
    listing: tuple            # ((usage, summary), ...) lines for `deckhand --help`
    opts: tuple = ()
    args: tuple = ()
    aliases: tuple = ()


JSON = Opt("--json", "The answer as JSON: {deckhand: 1, kind, data}")
RAW = Opt("--raw", "Fleet's own answer, as it sent it (no deckhand envelope)")
FLEET = Opt("--fleet", "One fleet (by name, or unassigned)", "fleet")
CSV = Opt("--csv", "Comma-separated output for a spreadsheet")
HOST = Arg("host", "host name or serial")
DRY = Opt("--dry-run", "Show the card; ask nothing, send nothing")
LABEL = Opt("--label", "Every host in a label", "text")
HOSTS_FILE = Opt("--hosts-file", "Hosts listed in a file, one per line", "file")

GROUPS = ("Hosts", "Questions for PCs", "Scripts on PCs", "Labels and access", "gitops repo", "Setup")

COMMANDS_SPEC = (
    # ---------------------------------------------------------------- Hosts
    Cmd("host", "Hosts", "One host at a glance",
        (("host <name|serial>", "One host at a glance: status, OS, user, policies, labels"),),
        (Opt("--all", "Show built-in labels and every label"), JSON, RAW), (HOST,)),
    Cmd("hosts", "Hosts", "Find hosts by name, serial, user or IP",
        (("hosts [search]", "Find hosts by name, serial, user or IP"),
         ("hosts --failing <policy>", "Filters: --failing, --mdm-pending, --not-seen 7d, --csv")),
        (FLEET, Opt("--status", "online or offline", "choice", ("online", "offline")), Opt("--label", "Hosts in a label", "text"),
         Opt("--failing", "Hosts failing a policy (name or part of it)", "text"), Opt("--passing", "Hosts passing a policy", "text"),
         Opt("--mdm-pending", "MDM enrollment pending"), Opt("--mdm-off", "MDM not turned on"),
         Opt("--not-seen", "Offline for at least this long (7d, 12h)", "text"),
         Opt("--low-disk", "Less than this many GB free (Premium)", "number"),
         Opt("--limit", "Show up to n hosts (default 50)", "number"), CSV, JSON, RAW),
        (Arg("text", "search"),), ("ls",)),
    Cmd("open", "Hosts", "Open a host (or Fleet) in your browser",
        (("open [name|serial]", "Open a host (or Fleet) in your browser"),), (Opt("--url", "Open any link", "text"),), (HOST,)),
    Cmd("refetch", "Hosts", "Ask a host to report fresh data now",
        (("refetch <host>", "Ask a host to send Fleet fresh data now"),), (Opt("--no-wait", "Ask, and don't wait"),), (HOST,)),
    Cmd("move", "Hosts", "Move hosts to another fleet (asks first)",
        (("move <host>... --fleet <name>", "Move hosts to another fleet, or unassigned (asks first)"),),
        (Opt("--fleet", "The fleet to move to (name, or unassigned)", "fleet"), LABEL, HOSTS_FILE, DRY), (HOST,)),
    Cmd("activity", "Hosts", "What happened on a host: scripts, installs, MDM commands",
        (("activity <host>", "What happened on a PC: scripts, installs, MDM, coming up next"),),
        (Opt("--limit", "Show up to n past items (default 25)", "number"), JSON), (HOST,)),
    Cmd("dex", "Hosts", "Device experience dashboard in your browser",
        (("dex [--fleet <name>]", "Device experience dashboard with live data, in your browser"),),
        (FLEET, Opt("--logo", "Header logo (none or a file)", "file"), Opt("--out", "Where to write the page", "file"),
         Opt("--no-open", "Write the page, don't open it"))),
    Cmd("tui", "Hosts", "Full-screen host browser", (("tui", "Full-screen host browser (keys, tabs, Ctrl+P)"),)),
    Cmd("serve", "Hosts", "Support desk: curated checks and fixes",
        (("serve", "Support desk: look up a person or PC, curated checks and fixes"),),
        (Opt("--port", "Port", "number"), Opt("--no-open", "Print the link"), Opt("--keep", "Keep running after the window closes"),
         Opt("--look", "The page to open: classic or your team's (default: the serve_look setting)", "text"),
         Opt("--check", "Check the support file"), Opt("--live", "With --check: look up every name in Fleet too"), Opt("--example", "Print an example support file")), (), ("desk",)),
    # ---------------------------------------------------------------- Questions for PCs (read-only)
    Cmd("ask", "Questions for PCs", "Ask PCs a question now (live, read-only)",
        (("ask <host> <question|sql>", "Ask a PC now: a saved question (network, disk, ...) or SQL"),
         ("ask --label <label> <question>", "Ask every PC in a label; --list shows the saved questions")),
        (Opt("--label", "Every host in a label", "text"), Opt("--report", "Run a saved Fleet report by name", "text"),
         Opt("--list", "List the saved questions", short="-l"),
         CSV, JSON, RAW), (HOST, Arg("text", "question name or SQL"))),
    Cmd("software", "Questions for PCs", "Who has an app, which versions, who is missing it",
        (("software <name>", "Which versions of an app are out there, and on how many PCs"),
         ("software <name> --missing", "PCs without it; --hosts lists the PCs on each version")),
        (FLEET, Opt("--hosts", "List the PCs on each version"), Opt("--missing", "PCs that don't have it"),
         Opt("--vulnerable", "Only versions with known vulnerabilities"), CSV, JSON), (Arg("text", "app name"),), ("sw",)),
    Cmd("csp", "Questions for PCs", "Read a Windows policy (CSP) value from a PC, read-only",
        (("csp <host> <CSP path>", "Read a Windows MDM policy value (CSP Get only, never a change)"),),
        (JSON,), (HOST, Arg("text", "CSP path, e.g. ./Device/Vendor/MSFT/Policy/Result/...")),),
    # ---------------------------------------------------------------- Scripts on PCs
    Cmd("run", "Scripts on PCs", "Run a script on hosts: diag folder, fleet library or a file (asks unless read-only)",
        (("run <host> [name]", "Run a script by name from {diag_dir} or the fleet library (asks unless read-only)"),
         ("run <host> <file.ps1>", "Run any script file; no name = pick from a list; --list shows them"),
         ("run <host> <host>... <name>", "Several hosts (or A,B  --label  --hosts-file): one y/N at most, in parallel")),
        (Opt("--list", "List the scripts it can run", short="-l"), Opt("--saved", "Only the fleet library", "text"),
         LABEL, HOSTS_FILE,
         Opt("--online-only", "Leave out hosts that are not online"), Opt("--parallel", "Runs at a time (default 8)", "number"),
         Opt("--yes", "Stop unless the script is read-only (read-only runs never ask)", short="-y"),
         Opt("--wait-busy", "If another script is running there, retry each minute for this long (30m)", "text"),
         DRY, Opt("--no-log", "Don't save the output")),
        (HOST, Arg("script", "script name or file", globs=("ps1", "sh"))), ("diag",)),
    Cmd("install", "Scripts on PCs", "Install a package on a host (asks first)",
        (("install <host> <package>", "Install a Fleet package on a host (asks first)"),
         ("install A,B <package>", "Several hosts (or --label, --hosts-file): one y/N, queued on each")),
        (Opt("--list", "What the host can install", short="-l"), Opt("--no-wait", "Queue and return"), JSON, RAW,
         Opt("--timeout", "Minutes to wait", "number"), LABEL, HOSTS_FILE, DRY), (HOST, Arg("text", "package name"))),
    Cmd("cancel", "Scripts on PCs", "Cancel a host's queued scripts and installs (asks first)",
        (("cancel <host>", "Cancel what is queued on a host: scripts, installs (asks first)"),
         ("cancel <host> --scripts-only", "Only queued scripts; --list shows the queue"),
         ("cancel A,B  --label  --hosts-file", "Several hosts: one card, one y/N")),
        (Opt("--scripts-only", "Only scripts, leave installs queued"), Opt("--list", "Show the queue, cancel nothing", short="-l"),
         JSON, RAW, LABEL, HOSTS_FILE, DRY), (HOST,)),
    Cmd("lint", "Scripts on PCs", "Check a script before it runs: size, read-only, diag format",
        (("lint <script>", "Check a script: size, read-only, diag format (changes nothing)"),
         ("lint <script> --split", "Cut a diag that is too big into parts at its sections")),
        (Opt("--split", "Write the diag as parts that fit Fleet's limit"), Opt("--strip", "Write a copy without comments and blank lines"),
         Opt("--out", "Folder for --split/--strip files (default: next to the script)", "dir"), JSON),
        (Arg("file", "script file or diag name", ("ps1", "sh")),)),
    Cmd("scripts", "Scripts on PCs", "List a fleet's script library",
        (("scripts [--fleet <name>]", "List a fleet's script library (default {default_fleet})"),
         ("scripts --host <host>", "Scripts a host can run, with each one's last run")),
        (FLEET, Opt("--host", "One host's scripts", "host"), JSON, RAW), (), ("script",)),
    # ---------------------------------------------------------------- Labels and access
    Cmd("labels", "Labels and access", "List labels, or the hosts in one",
        (("labels [name]", "List labels, or the hosts in one label"),),
        (Opt("--all", "Include built-in labels"), JSON, RAW), (Arg("text", "label"),), ("label",)),
    Cmd("access", "Labels and access", "Who has which Fleet role, and where",
        (("access [person|fleet]", "Who has which Fleet role, per fleet (read-only)"),),
        (Opt("--api-only", "Only API-only users"), CSV, JSON), (Arg("text", "person or fleet"),)),
    # ---------------------------------------------------------------- gitops repo
    Cmd("ship", "gitops repo", "Staging folder to PR",
        (("ship [name]", "Pick a staging folder: apply, pre-flight, review, [y/N], draft PR"),),
        (Opt("--here", "Changes already in the clone"), Opt("--list", "Staging folders ready to ship", short="-l"),
         Opt("--all-ps", "Lint every .ps1, not only changed ones")), (Arg("staging", "staging folder"), Arg("text", "PR title"))),
    Cmd("push", "gitops repo", "Branch + PR from the clone",
        (("push \"<title>\"", "Draft PR from the changes already in your clone"),), (Opt("--all-ps", "Lint every .ps1, not only changed ones"),),
        (Arg("text", "PR title"),)),
    Cmd("preflight", "gitops repo", "Pre-flight checks only",
        (("preflight [--all-ps]", "Pre-flight checks only (YAML, lint, dry-run)"),), (Opt("--all-ps", "Lint every .ps1"),)),
    Cmd("check", "gitops repo", "Same checks as the PR GitHub Action",
        (("check", "Same checks as the PR's GitHub Action (layout, builds, tests, lint)"),),
        (Opt("--only", "Sections", "choice", ("structure", "components", "lint")),
         Opt("--changed-since", "Lint only files changed since", "choice", ("main",)), Opt("--no-build", "Skip rebuilding components"))),
    Cmd("drift", "gitops repo", "What Fleet has that the repo doesn't (and back)",
        (("drift [--fleet <name>]", "Compare Fleet with the gitops repo; show only differences"),),
        (FLEET, Opt("--global", "Only the global settings (default.yml)"), JSON)),
    Cmd("export", "gitops repo", "Turn something made in the Fleet UI into a staging folder",
        (("export <what> <name>", "Staging folder from a UI-made label, report, policy or script"),),
        (FLEET, Opt("--as", "Staging folder name", "text")),
        (Arg("choice", "what", choices=("label", "report", "policy", "script")), Arg("text", "name"))),
    Cmd("sync", "gitops repo", "Fresh main, prune merged branches",
        (("sync", "Put the clone on a fresh main, prune merged branches"),)),
    Cmd("upload", "gitops repo", "Upload a custom package",
        (("upload <installer>", "Upload a custom package; prints its hash_sha256"),), (),
        (Arg("file", "installer", globs=("msi", "exe", "pkg", "deb", "rpm", "zip", "ipa")),)),
    Cmd("fx", "gitops repo", "Run fleetctl with your deckhand login (asks before changes)",
        (("fx <fleetctl args>", "Run fleetctl with your deckhand login; asks y/N before changes"),
         ("fx gitops -f default.yml --dry-run", "gitops and apply only with --dry-run (changes go through ship)")),
        (), (Arg("text", "fleetctl command and options"),)),
    Cmd("logs", "Setup", "What deckhand saved: runs, installs, moves, ship (newest first)",
        (("logs [host|name]", "What deckhand saved: runs, installs, moves (--last prints the newest)"),),
        (Opt("--last", "Print the newest log (for a host or name, if given)"), Opt("--open", "Open the log folder"),
         Opt("--changes", "The audit log: what deckhand changed on PCs, who and when"),
         Opt("--limit", "Show up to n logs (default 20)", "number"), CSV, JSON), (Arg("text", "host or script name"),)),
    # ---------------------------------------------------------------- Setup
    Cmd("login", "Setup", "Step-by-step setup: Fleet URL, token, then what's missing",
        (("login", "Step-by-step setup: Fleet URL, API token, then what's missing"),),
        (Opt("--from", "Team settings file", "file"), Opt("--token-only", "Only replace the token")), (), ("setup",)),
    Cmd("doctor", "Setup", "Check token, Fleet access and tools",
        (("doctor", "Check token, Fleet access and local tools"),), (), (), ("dr",)),
    Cmd("tidy", "Setup", "Keep the deckhand folder in shape",
        (("tidy [--apply]", "Keep {root} in shape: shipped staging, old logs, merged branches"),),
        (Opt("--apply", "Move finished items to the Trash"),)),
    Cmd("completion", "Setup", "Print a completion script",
        (("completion zsh|bash|powershell", "Print the shell completion script"),), (),
        (Arg("choice", "shell", choices=("zsh", "bash", "powershell")),)),
    Cmd("version", "Setup", "Show versions", (("version", "Show versions"),)),
    Cmd("help", "Setup", "Help for a command", (), (), (Arg("command", "command"),), ("h",)),
)

BY_NAME = {c.name: c for c in COMMANDS_SPEC}
COMMANDS = [c.name for c in COMMANDS_SPEC]
ALIASES = {a: c.name for c in COMMANDS_SPEC for a in c.aliases}

GLOBAL_OPTS = (Opt("--quiet", "Only results and errors", short="-q"), Opt("--verbose", "Show each Fleet API call (never the token)", short="-v"),
               Opt("--no-color", "Plain output (NO_COLOR=1 works too)"), Opt("--help", "Help for any command", short="-h"))
