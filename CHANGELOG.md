# Changelog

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
