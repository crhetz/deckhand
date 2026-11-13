# Changelog

## Unreleased
- `deckhand login` (also `deckhand setup`) is a step-by-step setup: Fleet URL (checked with the server), API token, then an optional guided part: default fleet, browser, gitops repo (offers to clone), DEX logo, and optional tools (git, gh, PowerShell) with a `[y/N]` before each install. `--from <file>` starts from a team settings file; `--token-only` only replaces the token.
- One-line setup: `install/get.ps1` and `install/get.sh` install git if missing, clone or update the repo, install deckhand and offer `deckhand login` (`DECKHAND_TEAM` = a team settings file).
- Team edition: `team_name` and `team_color` settings; version, help, doctor, setup and the TUI show "<name> edition", and `login --from` a team file opens with an animated "<name> edition loaded".
- Install from a clone or ZIP, no wheel needed; a clone is installed editable.
- New `fleetctl` setting; Windows fixes (token read-back, prompts only on a real console, pipx app folder).

## 2.0.0.dev4 (2026-11-13)
- First version in this repo.
- Commands: `host`, `hosts`, `open`, `refetch`, `dex`, `run`, `install`, `diag`, `scripts`, `labels`, `tui`, `ship`, `push`, `preflight`, `check`, `sync`, `tidy`, `upload`, `login`, `doctor`, `completion`, `version`.
- `deckhand dex`: the device experience dashboard with live data from the fleet's DEX report, app-crash report and DEX policies, with an optional header `logo`.
- Nothing organization-specific is built in: `fleet_url` and `default_fleet` come from the settings file; `branch_prefix`, `check_script` and `lint_script` are settings.
