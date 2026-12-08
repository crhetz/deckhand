# Changelog

## 2.3.0 (2026-12-08)
- New `deckhand ask <host> <question>`: asks a PC right now with a live query and shows the answer. Saved questions have plain names (uptime, os, disk, users, network, top-memory, stopped-services, reboot-pending, updates, bitlocker, local-admins, startup) and pick the right SQL for Windows or macOS; anything starting with SELECT is sent as is. `--label` asks every online PC in a label (at most 50), `--report` runs a saved Fleet report, `--list` shows the questions. Teams add their own in `questions_file` (new setting, also in team files).
- New `deckhand software <app>`: versions in use and how many PCs run each; `--hosts` lists the PCs, `--missing` lists PCs on the app's platform without it, `--vulnerable` keeps only versions with known CVEs. Also `deckhand sw`.
- New `deckhand csp <host> <path>`: reads one Windows MDM policy (CSP) value through osquery's mdm_bridge table, with the SyncML status. Get only, device paths only.
- New `deckhand activity <host>`: scripts, installs, MDM commands and what's queued, newest first, in one list.
- New `deckhand access [person|fleet]`: who has which Fleet role, globally and per fleet; `--api-only` for automation accounts.
- `deckhand hosts` filters: `--failing` / `--passing <policy>`, `--mdm-pending`, `--mdm-off`, `--not-seen 7d`, `--low-disk <GB>`, and `--csv` for Excel.
- New `deckhand drift`: compares Fleet with the gitops repo by name (labels, reports, policies, scripts, fleets) and shows only what differs: made in the UI (the next gitops run removes it) or in the repo but not in Fleet. Sections a repo file leaves out are named as not compared. Exit 1 when something drifted.
- New `deckhand export <label|report|policy|script> <name>`: writes a staging folder with the item as a repo file under `lib/exported/`, and a ship step that adds its `- path:` line to default.yml or the fleet's file. Refuses when the file would land under a `paths:` glob (it would go live by itself) or when the target file doesn't manage that kind.
- `deckhand doctor`: when Fleet doesn't answer, runs `fleetctl debug connection` (the fleetctl setting, one deckhand downloaded before, or one on PATH) to show whether DNS, TLS, a proxy or the server is the problem.
- Inside: every Fleet API path lives in `endpoints.py`; `gitops.py` is now a package (`gitops/`); commands, options and their help listing come from one registry, and shell completions (zsh, bash, PowerShell) are generated from it instead of kept by hand; 14 unused helpers from the bash era are gone.

## 2.2.0 (2026-12-08)
- Works with Fleet 5 as well as Fleet 4, so upgrading the Fleet server doesn't break deckhand. deckhand now uses the new names that Fleet 4 already accepts: `/fleets` instead of `/teams`, `fleet_id` instead of `team_id`, and `/reports` instead of `/queries`. It reads answers under either name.
- Two things differ between the versions, so deckhand asks the server for its version once per run: finding a host by name or serial (`/hosts/<name>` on Fleet 5, `/hosts/identifier/<name>` on Fleet 4) and a fleet's policies for `deckhand dex` (`/policies?fleet_id=` on Fleet 5). If the server doesn't report a version, deckhand stops with an error instead of guessing.
- Fleet 5 sends the OS name and version as separate fields, and the host card, host lists, TUI and support desk join them back together ("Windows 11 Pro 24H2").
- `deckhand doctor` shows which Fleet API paths deckhand uses.
- Tests: a Fleet 5 fake server that answers 410 or 422 to removed paths and names, like the real one, and fails the test if deckhand asks for any of them.

## 2.1.0 (2026-11-17)
- New `deckhand serve` (also `deckhand desk`): a small local support desk window. Search a user or PC, see it at a glance (indicators with hover and drill-down, issues with their fixes on the same line), and run a curated list of reports, scripts and software installs or reinstalls.
- The list lives in `support_file` (new setting, default `~/deckhand/support.yml`); `deckhand serve --example` prints a starting file and `--check` validates it and lists what each tier sees. Tiers follow your Fleet role (observer = help desk, observer+ = IT support, technician and up = engineer); a `never` list refuses scripts outright.
- The window opens small (just the search line) and grows or shrinks to fit what it shows, up to 90% of the screen height.
- A team settings file can carry `support_file` (`"./support.yml"` = next to the team file), so `deckhand login --from <team file>` sets up the team's list.
- Local only: 127.0.0.1, a one-time key per window, Host and Origin checks, a confirmation for anything that changes a PC, and a run log in `log_dir`.
- `deckhand ship` and `deckhand tidy`: a staging folder whose PR title is already a commit on main counts as merged, so it drops off the ready list and `tidy` offers to move it. Before, folders shipped with an older ship script (no shipped marker, files rewritten by apply.sh) kept showing as ready.

## 2.0.3 (2026-11-13)
- `deckhand push`: when the branch you're on had its PR closed without merging, the work goes on a new branch with a new PR instead of being added to the closed one (needs gh signed in; a merged PR was already handled). gh's answer also counts for merged PRs, so squash merges are caught.

## 2.0.2 (2026-11-13)
- `deckhand login` ends with a short summary (fleet, default fleet, browser, gitops repo, DEX logo, tools) and one `[y/N]` to set up only what's missing; with nothing missing it offers to change things. A team file's answers are kept either way.
- The one-line setup asks "Set up deckhand now?" and leaves deckhand working in the same window: a fresh login shell on macOS, a refreshed PATH on Windows.

## 2.0.1 (2026-11-13)
- Windows one-line setup: installs Git for your user straight from Git for Windows' GitHub release (asks first, checks the installer's signature), not with winget, which on managed PCs is often missing for the admin account or has a broken source.
- `deckhand login --from <team file>`: answering n to the optional part no longer drops the team file's default fleet, browser, gitops repo and logo; they're saved unless you set your own (so `deckhand dex` gets its fleet and logo).

## 2.0.0 (2026-11-13)
- `deckhand login` (also `deckhand setup`) is a step-by-step setup: Fleet URL (checked with the server), API token, then an optional guided part: default fleet, browser, gitops repo (offers to clone), DEX logo, and optional tools (git, gh, PowerShell) with a `[y/N]` before each install. `--from <file>` starts from a team settings file; `--token-only` only replaces the token.
- One-line setup: `install/get.ps1` and `install/get.sh` install git if missing, clone or update the repo, install deckhand and offer `deckhand login` (`DECKHAND_TEAM` = a team settings file).
- Team edition: `team_name` and `team_color` settings; version, help, doctor, setup and the TUI show "<name> edition", and `login --from` a team file opens with an animated "<name> edition loaded".
- `deckhand dex`: dark theme by default; the sun/moon button switches to light (remembered per browser).
- Install from a clone or ZIP, no wheel needed; a clone is installed editable.
- New `fleetctl` setting; Windows fixes (token read-back, prompts only on a real console, pipx app folder).
- The installers hand the path of the installed deckhand to the one-line setup (no second pipx lookup), and show as sub-steps of it.
- Inside: the commands moved out of `cli.py` into `deckhand/commands/` (hosts, actions, repo, admin); no change in behavior.
- Tests for every everyday command (host, hosts, labels, scripts, open, refetch, run, install, diag) and a headless TUI test.

## 2.0.0.dev4 (2026-11-13)
- First version in this repo.
- Commands: `host`, `hosts`, `open`, `refetch`, `dex`, `run`, `install`, `diag`, `scripts`, `labels`, `tui`, `ship`, `push`, `preflight`, `check`, `sync`, `tidy`, `upload`, `login`, `doctor`, `completion`, `version`.
- `deckhand dex`: the device experience dashboard with live data from the fleet's DEX report, app-crash report and DEX policies, with an optional header `logo`.
- Nothing organization-specific is built in: `fleet_url` and `default_fleet` come from the settings file; `branch_prefix`, `check_script` and `lint_script` are settings.
