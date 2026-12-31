# deckhand

`deckhand` is an admin command for [Fleet](https://fleetdm.com). It's one tool for macOS and Windows, covering:
- looking up hosts and labels
- a full-screen host browser in your terminal (`deckhand tui`)
- a device experience (DEX) dashboard in your browser, built from live Fleet data (`deckhand dex`)
- a small support desk window with a curated list of checks and fixes (`deckhand serve`)
- running scripts and installing packages on a PC, always after a card, and a `[y/N]` for anything that may change the PC (read-only scripts run without the question)
- shipping changes to a `fleetctl gitops` repo as draft PRs

## Commands

| Command | What it does |
| --- | --- |
| `deckhand host <name\|serial>` | One host at a glance: status, user, OS, disk, failing policies, labels |
| `deckhand hosts [search]` | Find hosts by name, serial, user email or IP; the User column is the IdP user when Fleet has one; filters `--failing <policy>`, `--mdm-off`, `--not-seen 7d`, `--low-disk <GB>`, `--csv` |
| `deckhand activity <host>` | What happened on a PC: scripts, installs, MDM commands, and what's queued |
| `deckhand ask <host> <question>` | Ask a PC now (live, read-only): a saved question such as `disk` or `reboot-pending`, or SQL; `--label` asks a whole label |
| `deckhand software <app>` | Which versions are out there and on how many PCs; `--hosts`, `--missing`, `--vulnerable` |
| `deckhand csp <host> <path>` | Read one Windows MDM policy (CSP) value, never a change |
| `deckhand access [person\|fleet]` | Who has which Fleet role, per fleet |
| `deckhand tui` | Full-screen host browser (see below) |
| `deckhand dex` | DEX dashboard in your browser (see below) |
| `deckhand serve` | Support desk window: look up a user or PC, see it at a glance, run curated checks and fixes (see below) |
| `deckhand serve --check --live` | Check the support file, and look up every name in it in Fleet (reads only) |
| `deckhand open <host>` | Open the host's Fleet page |
| `deckhand refetch <host>` | Ask the host to report in now |
| `deckhand move <host>... --fleet <name>` | Move hosts to another fleet, or unassigned (asks first); `--label`, `--hosts-file` |
| `deckhand run <host> [script]` | Run a script (diag folder, fleet library or a file) on a host and print its output; no name = pick from a list; `--list` shows them. A part of a name picks the main (Get-...Diag) script, the only read-only one, or your last pick; add a word (`setuprecorderstop`) for another |
| `deckhand run A,B [script]` | The same on several hosts (also `A B C script`, `--label`, `--hosts-file`): one y/N, up to 8 at a time, a log per host and a summary |
| `deckhand run <host> <script> --yes` | Same, but stop instead of asking when the script does not pass the read-only check |
| `deckhand run <host> <script> --wait-busy 30m` | If another script is still running there, ask again each minute for up to that long |
| `deckhand install <host> <package>` | Install a package Fleet offers the host; `A,B`, `--label` or `--hosts-file` queue it on several (one y/N) |
| `deckhand diag <host> <name>` | Another name for `run` |
| `deckhand cancel <host>` | Show what Fleet has queued for a PC and cancel it (asks first); `--scripts-only`, `--list`; several hosts with `A,B`, `--label`, `--hosts-file` |
| `deckhand lint <script>` | Check a script before it runs: Fleet's 10,000-character limit, the read-only check `run` uses, the diag format; `--split` cuts a big diag into parts that fit |
| `deckhand fx <fleetctl command>` | Run fleetctl with your deckhand login (matching version); asks y/N before changes; gitops/apply only with `--dry-run` |
| `deckhand logs [host]` | What deckhand saved: runs (with their RESULT line), installs, moves; `--last` prints the newest |
| `deckhand logs --changes [host]` | The audit log: every change to a PC, who made it, from where, and the result |
| `deckhand scripts`, `deckhand labels` | List scripts and labels |
| `deckhand ship`, `push`, `preflight`, `check`, `sync`, `tidy`, `upload` | Work with your gitops repo |
| `deckhand drift`, `export` | What Fleet has that the repo doesn't (and back); turn a UI-made label, report, policy or script into a staging folder |
| `deckhand login` (or `setup`) | Step-by-step setup: Fleet URL, token, then only what's missing |
| `deckhand doctor`, `completion`, `version` | Checks and shell completion |

`deckhand help <command>` shows the options and examples for each one. Add `-v` to see each Fleet call and, at the end, how many calls a command made.

## Safety

- Anything that changes a PC (run, install, cancel, move) first shows a card (the hosts, what will happen, what it runs as) and asks one `[y/N]`. Only `y` or `yes` goes ahead; Enter is no. The card shows even with `-q`. With no terminal to ask in, it refuses.
- `--dry-run` shows that card and stops: it asks nothing and sends nothing, so it also works from a script.
- A script that passes the read-only check (`deckhand lint` shows that check and every reason) runs right after the card, without the `[y/N]` and without a terminal. The card's Kind line says which it is and the run's log and the audit log say whether it asked. Every other script asks, and so does every `.ps1` on a computer without PowerShell, because the check needs PowerShell to read it (on a Mac: `brew install powershell`). No option skips that: `run --yes` only insists, so it stops when the script is not read-only. Install, cancel and move always ask and have no `--yes`.
- Every change is also one line per PC in the audit log, `changes-YYYYMM.jsonl` in the log folder: when, who, PC, action, target, result, and whether it asked (`deckhand logs --changes`).
- One command reaches at most 50 hosts. For more, use Fleet's own batch tools.
- Every run, install and move is saved to the log folder (`deckhand logs`).
- The token comes from `FLEET_API_TOKEN` or the keychain (`deckhand login`). deckhand never prints it or writes it to a file.
- Fleet is read gently: lists page by page, the fleet list once per command, and one retry, said out loud, when Fleet answers 429.

Nothing organization-specific is built in. You point it at your Fleet and your folders in a settings file.

## Repo layout

- `src/deckhand/`: the tool. `cli.py` reads the command line; the commands live in `commands/` (`registry.py` lists every command and option once: parsing, help and completions come from it; `hosts.py` and `lookups.py` look-ups, `questions.py` ask/software/csp, `run.py` run/diag (`runscripts.py` picks the script, `runguard.py` the read-only check), `cancel.py` cancel, `actions.py` refetch/install/move, `targets.py` which hosts a command works on, `lintcmd.py` lint, `logs.py` logs, `changes.py` the one place that shows a card and asks, `fx.py` fx (fleetctl; its short-lived token file is `gitops/ctlconfig.py`), `repo.py` and `fleetrepo.py` the gitops repo, `admin.py` login/doctor/tui/help). Every Fleet API path is in `endpoints.py`; `gitops/` is the ship/push/preflight package. `setup.py` is the step-by-step login, `lint.py` the script checks behind `deckhand lint`, `readonly.py` the read-only check (`psparse.py` reads PowerShell with its own parser, `allowlist.py` compares with `data/readonly-allow.json`), `change.py` the audit log, `deskcheck.py` `serve --check --live`, `api.py` talks to Fleet (paged lists, one said-out-loud retry on 429), `support.py` (the curated list), `glance.py` (what needs a look), `words.py` (its sentences), `desklook.py` (the pages: classic and a team's own), `appwindow.py` (a page as an installed app), `activity.py` (Fleet activities in words), `supportjobs.py` (runs), `swtitle.py` (which package is meant, and Fleet's ids for its installs and removals), `serve.py` (the local server) and `deskroutes.py` (its API) the support desk, with its page in `data/classic/`, `ui.py` draws the terminal output.
- `tests/`: unit and end-to-end tests against a fake Fleet (see Development).
- `install/`: the one-line setups `get.sh` (macOS) and `get.ps1` (Windows), and the installers they run, `install.sh` and `Install-Deckhand.ps1`. Run from a clone, the installers install that folder editable, so `git pull` updates the tool.
- Runtime files stay out of git: logs, caches and the fleetctl download live under the deckhand folder (`DECKHAND_ROOT`, default `~/deckhand`), settings in `~/.config/deckhand`.

## Install

**One line** (installs git if it's missing, gets this repo, installs deckhand, then offers to start `deckhand login`):

```powershell
# Windows PowerShell (a normal window, not admin)
$env:DECKHAND_REPO='<this repo's URL>'; irm <raw URL of install/get.ps1> | iex
```

```bash
# macOS Terminal
curl -fsSL <raw URL of install/get.sh> | DECKHAND_REPO=<this repo's URL> bash
```

`irm`/`curl` need the script to be readable without signing in (a public repo). For a private repo, clone it first and run the same script from the clone: `powershell -ExecutionPolicy Bypass -File deckhand\install\get.ps1` or `bash deckhand/install/get.sh`. Set `DECKHAND_TEAM` to a team settings file to start setup from it (see Set up).

**By hand:** get a copy of this repo, then run the installer inside it. No admin rights needed.

**macOS** (Terminal):

```bash
git clone <this repo's URL> deckhand
bash deckhand/install/install.sh
```

**Windows** (PowerShell):

```powershell
git clone <this repo's URL> deckhand
powershell -ExecutionPolicy Bypass -File deckhand\install\Install-Deckhand.ps1
```

No git on Windows? Use **Code > Download ZIP** on GitHub, unzip it, and run the same `Install-Deckhand.ps1` from the unzipped folder.

Installed from a clone, deckhand runs straight from that folder, so `git pull` is all an update takes. A ZIP install is a copy: download a new ZIP and run the installer again to update.

Both scripts install Python if needed (Windows only, after asking), then pipx, then deckhand with the TUI, then tab completion.

## Set up

Open a new terminal and run:

```text
deckhand login
```

It walks you through setup one step at a time:
1. **Your Fleet URL.** Paste the address you open Fleet at; deckhand checks that a Fleet server answers there.
2. **Your API token** (Fleet > avatar > My account > Get API token). It's checked with Fleet before anything is saved.

Then it shows where things stand, one line each: default fleet, browser, gitops repo, `deckhand dex` logo and tools (git, gh, PowerShell). One `[y/N]` sets up only what's missing: the fleet is picked from a list, the repo can be cloned, and each tool is installed only after its own `[y/N]` (gh can sign you in to GitHub in your chosen browser). With nothing missing, it asks whether to change any of them.

Run `deckhand login` again any time to change an answer; Enter keeps what you have. `deckhand login --token-only` only replaces the token, and `deckhand doctor` checks everything.

**Team settings:** if your team keeps a deckhand settings file, start from it with `deckhand login --from <file>`. Its values become the suggested answers, and settings that aren't asked about (like `branch_prefix` or `check_script`) are copied in.

The token goes into Keychain on a Mac or Credential Manager on Windows. It's never printed, logged, written to a file or put on a command line. `$FLEET_API_TOKEN` takes priority over the saved token if it's set.

## Settings

`deckhand login` writes your settings for you. They live in `~/.config/deckhand/config.json` on a Mac and `%APPDATA%\deckhand\config.json` on Windows (`DECKHAND_CONFIG` points at another file). The order is defaults, then this file, then `DECKHAND_*` environment variables. An unknown key is an error.

```json
{
  "fleet_url": "https://example.cloud.fleetdm.com",
  "default_fleet": "Pilot",
  "repo": "~/deckhand/gitops"
}
```

| Key | Default | What it's for |
| --- | --- | --- |
| `fleet_url` | none (required) | Your Fleet server |
| `default_fleet` | none | Fleet used when `--fleet` isn't given |
| `browser` | `Microsoft Edge` | Every link opens here, never in the default browser |
| `repo` | `~/deckhand/gitops` | Your `fleetctl gitops` repo clone |
| `tools_dir`, `diag_dir`, `log_dir`, `cache_dir` | under `~/deckhand` | Working folders |
| `logo` | none | Path to an image for the `deckhand dex` page header |
| `support_file` | `~/deckhand/support.yml` | The curated list `deckhand serve` shows |
| `serve_look` | `classic` | The page `deckhand serve` opens: `classic`, or the name of your team's own page |
| `questions_file` | `~/deckhand/questions.yml` | Your team's saved questions for `deckhand ask`, added to the built-in ones |
| `team_name`, `team_color` | none | A team edition: `deckhand version`, help, doctor and the TUI say "<name> edition", in that color (`#RRGGBB`) |
| `branch_prefix` | `deckhand/` | Branches made by `ship` and `push` |
| `check_script` | none | Repo-relative Python check that `preflight` and `check` run (e.g. `ci/check.py`) |
| `lint_script` | none | Repo-relative PowerShell lint script; without it the bundled lint runs |
| `pr_label`, `pr_label_script` | none | A PR label your repo asks for on some changes, and the repo's own Python script that says when. Set both or neither; see "PR label" below |
| `fleetctl` | none | A fleetctl to use as-is (for PCs that can't download from GitHub); without it pre-flight downloads the one matching your server |
| `private_names` | none | Comma-separated names and handles that must not land in the repo (`ship`/`push` text check), e.g. `jdoe, Doe` |
| `tidy_layout` | none | Comma-separated folders of your own at the top of the root that `tidy` should count as part of the layout |

## Host browser (`deckhand tui`)

```text
deckhand tui
```

A full-screen terminal app: the host list on top, and Summary, Policies, Software, Labels and Scripts tabs below for the selected host. Press Ctrl+P for the command palette.

| Key | Action |
| --- | --- |
| `/` | Filter hosts |
| `r` | Refetch the host |
| `i` | Install a package |
| `x` | Run a script |
| `d` | Run a diag |
| `o` | Open the host in Fleet |
| `F5` | Reload |
| `q` | Quit |

It needs Textual, which the install scripts add (the `[tui]` extra). The TUI never sees your API token: it reads through deckhand itself. Install, run and diag leave the screen and use the normal command, so the host card and its `[y/N]` prompt are still the only way to change a PC.

## DEX dashboard (`deckhand dex`)

```text
deckhand dex                  # default fleet
deckhand dex --fleet Pilot --logo ~/Pictures/logo.png
deckhand dex --no-open --out ~/Desktop/dex.html
```

Builds one HTML page from live Fleet data and opens it in your browser. It changes nothing on any PC. The page shows:
- a short briefing of how the fleet is doing today
- one bar per PC (or tiles), coloured by status; hover to magnify and preview a PC, click for its details
- cause chips (crashes, slow boot, low disk and so on) that light up the PCs they affect
- small number boxes with trend lines, the top crashing apps, and a Cmd+K (Ctrl+K) search

It reads the fleet's `DEX - Windows device experience` report, its app-crash report and its `DEX` policies. The status and reasons come from the report itself, so you tune thresholds in your gitops repo, not here. Each run saves the day's totals, so the trend lines grow one point a day. Set `logo` in your settings to show your logo every time.

## Support desk (`deckhand serve`)

```text
deckhand serve --example > ~/deckhand/support.yml   # start from the example
deckhand serve --check                               # what each tier sees, and warnings
deckhand serve                                       # open the window
```

Opens a small app window (Edge `--app`) for the support desk. It starts as just the search line and grows or shrinks to fit what it shows. Search a user, PC name or serial, and the PC comes up at a glance: one row of indicators (hover for details, click to drill in), the issues with their fixes on the same line, and a Run menu of curated checks.

Your team can have its own page on the same list, rules and log: put `page: ./folder` in the support file. The folder, next to that file, has a `page.json` with `name` (what `--look` calls it), `index`, `files` (everything the page may load; nothing else is served), and optionally `window` (first size), `manifest` (a web app manifest, see below) and `routes` (a Python file with more API routes, in the form of `deskroutes.py`). Such a page can't use inline scripts or styles. `deckhand serve --look <name>` opens it, and `serve_look` makes it the default.

A page with a `manifest` opens as an installed app, without tabs or address bar, and without a title strip when the manifest has `"display_override": ["window-controls-overlay"]`. Its `id`, `start_url` and `scope` must be `/`, and the manifest and its icons (`.png`) must be in `files`. deckhand installs it in Edge or Chrome with a browser profile of its own (`cache_dir/desk-window`) on port 8731 (`--port` for another). The shortcut that the browser makes only works while `deckhand serve` runs, so start it with deckhand. If it can't be opened this way, deckhand says why and opens the plain window.

Only what is in `support_file` shows up; every other script stays hidden. Each item has a `who` (help-desk, it-support or engineer), and your tier comes from your own Fleet role (observer, observer+, technician or higher). Fleet still checks every call against your token, so the list is a filter, not a lock. Anything that changes a PC asks first: software always, a script when it has `asks_first` or does not pass the read-only check (`deckhand lint` shows why). `serve --check` lists the scripts that will ask although they have no `asks_first`; `serve --check --live` also looks up every script, report and package name in Fleet. Your role is read again every few minutes. An area can name a `healthy:` label: without it on the PC the area says "Not confirmed", never OK. `policy_groups:` sorts policies by name and says which groups mark a PC; `hints:` adds a line when several areas need a look at once. One script or software run goes at a time per PC. A package needs its full name; part of a name is refused. A reinstall asks for the install once the removal is done, because Fleet refuses to hold both. If it ends badly after the removal, the run and the audit log say first that the app is missing. Scripts on the `never` list are refused even if added.

The server listens on 127.0.0.1 only, and every call needs a key. The link holds a ticket for it that works once, for a minute (ten minutes when you open the link yourself), so a copied link or command line is no use later. Recent PCs are remembered only until the window closes. Closing the window stops it after about a minute and a half (an installed app: a few seconds), or when the last run is done if that is later (`--keep` to stay up). Ctrl+C stops it too, and asks first while a run is going. Keep the terminal open and the computer on until then: closing the terminal or shutting down still cuts a run short. Every run goes to the audit log, `log_dir/changes-YYYYMM.jsonl`, in the same format as the command line's changes (`deckhand logs --changes`), one line at the start and one at the end.

## Shipping to your gitops repo

```text
deckhand ship            # pick a ready staging folder from a list
deckhand ship teams      # or name it
deckhand push "Title"    # the changes already in your clone
```

`ship` runs these steps in order:
1. Checks the PR title and body (see "Text check" below), then gets a fresh main.
2. Applies the staging folder.
3. Runs pre-flight: YAML, path refs, label lengths, secrets, your `check_script` or PowerShell lint, and `fleetctl gitops --dry-run`. fleetctl matches the server version and is checksum-verified. If the dry run fails only because one software package could not be downloaded from the vendor's server (EOF, timeout, connection reset, 5xx), and your change doesn't mention that package, pre-flight says "Upstream download failed, not your change", names the package and URL, tries the URL once more, and asks `[y/N]` to go on. Yes marks the dry run SKIPPED (never passed) and adds a note to the PR body; the PR's own dry-run check still runs. Any other error, an HTTP 404, or a package your change touches still stops the ship.
4. Text check on every line the change adds, then one review card and `[y/N]`. If the change needs your repo's PR label, the card first asks whether to add it.
5. Creates the branch, commits, pushes and opens a draft PR. It uses `gh` if it's signed in; otherwise it opens GitHub's new-PR page in your browser.
6. Goes back to main and lists what else is ready.

`push` checks and shows everything it will push, also commits you made earlier on the branch; the card counts them. On a main that is behind GitHub it gets the latest main first and puts your changes on top. If they conflict it names the files and changes nothing. If main has commits of its own it stops and says how to put them on a branch.

**Text check.** A gitops repo is shared work, so the PR text and the comments in it should say what changed and why, not who asked or where it was talked about. `ship` and `push` look for the names in your `private_names` setting (a name of 3 characters or fewer matches only as written; longer ones ignore case; host names, `DOMAIN\user`, `$variables` and hyphenated labels like `jdoe-test` don't count) and for AI-chat context: chat links (claude.ai, chatgpt.com), session ids, "as we discussed", "in this thread", and AI assistant names. A hit in the PR title or body stops before anything changes, with the line to reword. A hit in an added line is listed with file and line number and asks `Ship these lines anyway? [y/N]`; without a terminal it stops. Only added lines are checked, so old text never blocks a ship. Text inside base64 blobs is not decoded. Set the names once, e.g. `export DECKHAND_PRIVATE_NAMES="jdoe, Doe"` or `"private_names"` in your config file.

**PR label.** If your repo has a check that fails a PR touching certain files until the PR has a label, set `pr_label` to the label (e.g. `production`) and `pr_label_script` to the script behind that check (e.g. `ci/check_production.py`). `ship` and `push` run it as `python <script> --base origin/main` on the change as it would be committed. Exit 0 means no label is needed. Any other exit with a `RESULT:` line that names the label means it is: the card lists the script's `ERROR:` lines and asks `Add the production label to the PR? [y/N]`. No opens the PR without the label, so its check fails until someone adds it. Any other answer from the script, or none within 2 minutes, stops before anything is committed. If the label can't be added, the PR is still there, the error says how to add it by hand, and the exit code is 1.

It never pushes to main and never merges. If a step fails, the clone is left clean: the applied changes go to `git stash` rather than being deleted.

A staging folder has a `ship.json` and a `files/` folder. `files/` mirrors the repo, so `files/platforms/windows/scripts/X.ps1` lands at `platforms/windows/scripts/X.ps1`.

```json
{
  "title": "Add Drive Mapper 2.3.0",
  "body": "Pilot fleet only, scoped to a test label.",
  "delete": ["platforms/windows/scripts/Old-Thing.ps1"],
  "must_not_exist": ["platforms/windows/scripts/New-Thing.ps1"],
  "run": [["python", "ci/check.py", "--write-baseline"]]
}
```

Folders with an `apply.sh` instead still work. They need bash, which on Windows means Git Bash from `winget install Git.Git`.

## Development

```bash
python3 -m pip install -e ".[dev]"
python3 -m ruff check src tests
PYTHONPATH=tests python3 -m unittest discover -s tests
```

The tests need no Fleet and no network: `tests/fakefleet.py` is a small local Fleet API.
- `test_commands.py` runs every everyday command (host, hosts, labels, scripts, open, refetch, run, install, diag), including the `[y/N]` answers and the refusal without a terminal.
- `test_gitops.py` runs ship, push, sync and upload end to end against a local git origin and a stand-in fleetctl.
- `test_run_many.py` covers run on several hosts; `test_cancel.py` covers cancel; `test_v241.py` covers the 2.4.1 fixes; `test_v25_idp.py` covers the IdP user in the hosts list.
- `test_v23.py` covers ask, software, csp, activity, access, the hosts filters, drift, export and doctor's fleetctl check, and that every command in the registry has code, help and completions.
- `test_setup.py` walks through `deckhand login` with scripted answers; `test_tui.py` drives the TUI headless (skipped without Textual).

CI runs on macOS, Windows and Linux, plus the Mac's own Python 3.9, and the Windows jobs also do real installs with `Install-Deckhand.ps1`.
