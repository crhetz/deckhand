# Changelog

## 2.5.1 (2026-12-18)
### run picks the right script first time
- A script name now picks one script whenever the name allows it, instead of asking. Strongest rule first: the exact file name (with or without .ps1/.sh; case, spaces, - and _ ignored); the main script (the name with only a verb in front and nothing after it but "Diag", so `setuprecorder` runs `Get-...SetupRecorderDiag.ps1`, not `...SetupRecorderStop.ps1`); the only read-only match; the script picked from the list the last time the same name matched several (kept in `<cache_dir>/run-picks.json`).
- When it picks, one line says which and why, names the other matches, and shows the shortest name that runs another one. The card and `[y/N]` still show as before.
- When it can't tell, the list puts main and read-only scripts first, shows the Kind (read-only / changes PC), and Enter picks 1. A name that matches nothing suggests close names (typos).
- Inside: the rules are in scriptmatch.py (pure, tested alone); `pick()` takes a default.

### The IdP user on every screen with host data
- 2.5.0 showed the IdP user in `hosts`, `host` and the tui. Now the card before `run`, `install` and `cancel` shows it too (after the host name), and so do `software --hosts`/`--missing`, the DEX page and the support desk search and glance. Before, these used their own older rule (first mapped email, which can be a personal Chrome profile).
- Every host list and host search asks Fleet for the IdP user (`populate_end_users`), so the list shown when a host name matches several has it too.
- Inside: the three old copies (dex.user_of, questions._user, the support desk's) now call render.user_of: one rule.

## 2.5.0 (2026-12-18)
One release for three changes that were staged but never released (2.4.1, 2.4.3, 2.4.4), plus the IdP user in the hosts list.

### hosts: the IdP user
- `deckhand hosts` (and the hosts panel in `deckhand tui`, which reads it) asks Fleet for each host's IdP user (`populate_end_users`, Fleet 4.96 and later; older Fleet ignores it).
- The User column shows the IdP user first, then a device mapping that came from the IdP (`idp`, `mdm_idp_accounts`), and only then any other mapped email, such as a Chrome profile. Before, it could show a personal Chrome profile email.
- The tui detail panel shows the IdP full name next to the user, and the hosts filter matches it. `--csv` gets a Full name column.
- One `user_of`/`full_name_of` in render.py; the tui no longer keeps its own copy.

### run --yes for read-only scripts
- `deckhand run ... --yes` (or `-y`) skips the `[y/N]`, but only for a read-only script: a comment in it must say read-only, and its code must use nothing that changes a PC (Set-/Remove-/New-Item/Out-File and other changing cmdlets, .NET file or registry writes, reg add, schtasks /create, sc config, msiexec, rm, defaults write, launchctl load, redirects to a file, ...). Functions the script defines itself, Write-Host/Output, New-Object, Start-Sleep and Invoke-CimMethod Get* calls don't count. A library script is downloaded from each host's fleet and checked the same way.
- When the check fails, it stops before anything runs (exit 2) and lists the reasons by line. It works on one host and on several.
- With `--yes` the card still shows, a yellow "Confirmation skipped (--yes)" line replaces the question (also with -q), and every host's log records it. It works without a terminal, so scripts and other tools can run diagnostics. `cancel`, `install` and every other command that changes a PC still always ask.
- `run --list`'s Kind column uses the same read-only rule, so "read-only" there means `--yes` will work.
- Inside: the rule is in readonly.py (pure, no Fleet calls); the gate is commands/runguard.py.

### ship and push: text check
- `ship` and `push` keep people's names and AI-chat context out of the repo. New setting `private_names` (comma-separated, also `DECKHAND_PRIVATE_NAMES`; a team file can carry it). Built in, for everyone: chat links (claude.ai, chatgpt.com), session ids, "as we discussed", "in this thread", and AI assistant names.
- A hit in the PR title or body (ship.json, apply.sh or `push "title"`) stops before the clone changes and says what to reword.
- A hit in a line the change adds is listed as file:line with the word and why, then `Ship these lines anyway? [y/N]`. No, or no terminal, stops with nothing committed; the applied changes go to git stash as with any other stop. Yes ships and says so. A clean change prints one "Text check" line.
- Names of 3 characters or fewer match only as written (so a short handle doesn't hit an upper-case domain); longer names ignore case. Host names, DOMAIN\user, $variables and hyphenated labels (jdoe-test) are not hits. Only added lines are checked; base64 blobs are not decoded.
- Inside: new gitops/textcheck.py; pr.py calls it from ship, push and the step before the review card.

### Fixes
- `run`: a script whose last RESULT line says FAIL now counts as failed even when it exits 0. Before, one host gave exit 0, and several hosts could say "All N hosts finished cleanly" next to a "checks failed" row.
- `csp`: when the PC's MDM answer has no status for the Get, it says so with the raw answer and exits 1, instead of printing "(no value)" and exiting 0. Any status but 200 exits 1, `--json` included.
- `run A B` where B isn't a script now says the last word is the script and shows how to name two hosts (`run A,B`).
- `run --hosts-file` checks the 50-host limit before looking up any host, instead of one Fleet call per line first.
- `cancel`: a queued item without an id is reported as not canceled, instead of "finished or left the queue".
- README: run on several hosts, cancel, diag as another name for run, and where run and cancel live.

## 2.4.2 (2026-12-17)
- Pre-flight no longer blocks a ship on someone else's outage. When `fleetctl gitops --dry-run` fails only because one software package could not be downloaded from the vendor's server (EOF, timeout, connection reset or refused, DNS, 5xx or 429), and every other check passed, it says "Upstream download failed, not your change", shows the package, URL and error, tries that one URL again (one ranged GET) and asks y/N to go on.
- Yes marks the dry run SKIPPED (shown in the summary and on the review card, never counted as passed) and adds a note to the PR body. The PR's own dry-run check runs again on GitHub.
- It still stops when: there is any other error, a second failed download, an HTTP 404/403, the change itself mentions that package or URL, or there is no terminal to ask on.
- Inside: new gitops/upstream.py (classify the output, check the change, probe the URL); `dry_run` now returns its log path too.

## 2.4.0 (2026-12-14)
- `deckhand run` takes several hosts: `run A B C disk`, `run A,B disk` (or `run A,B` to pick the script), `--label <name>` for every host in a label, and `--hosts-file <file>` (one name or serial per line, `#` comments). They combine, and a host named twice runs once.
- Every host is found before anything runs: an unclear name stops the run, Windows and Mac/Linux hosts can't be mixed, a library script must be in every host's fleet (the hosts that lack it are named), the 10,000-character limit still applies, and at most 50 hosts go in one run.
- One card lists the hosts (offline ones are flagged) and one y/N covers them all. Up to 8 run at once (`--parallel`, at most 20); `--online-only` leaves offline hosts out and says which.
- Each host's output prints as it finishes, with its own log in the log folder, then a summary table: host, result, time, log. A host that fails or that Fleet refuses is shown in red and in the summary; nothing is skipped quietly. Exit 0 only when every host exited 0; 4 when the only problem was hosts that didn't answer in time; else 1. Ctrl+C names the hosts still running and the ones never sent.
- With `--saved`, every other word is a host.
- Inside: `run` moved out of actions.py into its own module, commands/run.py (RunCommands).

## 2.3.1 (2026-12-11)
- New `deckhand cancel <host>`: shows what Fleet has queued for a PC (scripts, installs, uninstalls), asks y/N, then cancels it, last item first so Fleet doesn't hand the next one to the PC mid-way. `--scripts-only` leaves installs queued, `--list` only shows the queue. It says plainly which items could not be canceled, and that the first item may already be running on the PC (Fleet can't stop a script that has started). Checks the queue again at the end.
- `deckhand run <host> [name]` is now the one way to run a script, and works like `diag`, `install` and `ask`: the name is looked up in the diag folder and the host's fleet library with the shared name rule (exact wins, else a unique part). No name, or several matches, gives a pick list (only scripts for the host's platform); a real file path still runs that file. `run --list` (or `-l`) shows both sources, for one host or without one. `--saved` keeps to the fleet library and now takes part of a name too.
- `deckhand diag` is now another name for `run`, so everything typed before still works, and `--no-log` now works for diagnostics too.
- Two runs in the same second no longer overwrite each other's log.
- Every command now reads its options from the one command list (registry.py), so options, help and tab completion can't drift apart. `ship --list` / `-l` and `--all-ps` (ship, push) are now in help and completion; a test checks that every command's help names each of its options.
- One rule for finding things by name everywhere (fleets, labels, policies, reports, scripts): the exact name wins, else a unique part of it; several matches are listed, never guessed. `ask --report` now takes part of a report's name like the other commands.
- `ask --label` / `--report`: when no PC sends rows back, it says so (exit 4) instead of printing nothing.
- `help <alias>` works (`deckhand help sw`).
- Inside: the command modules no longer wrap Fleet errors themselves (the command runner already shows them with their hints): about 150 fewer lines.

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
