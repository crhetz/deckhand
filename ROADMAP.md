# deckhand roadmap: 2.7 to 3.x

Written 2026-12-19, after 2.6.0. Every item says why, what changes, size (S = an afternoon,
M = a day or two, L = several days) and how we know it is done. Items marked **breaking**
change what an existing command does or accepts, so they wait for 3.0.

The order: 2.7 is quality-of-life work that breaks nothing and makes 3.0 easier. 3.0 holds the
breaking changes. 3.x adds bigger features on top of the 3.0 base.

Update 2026-12-28: the numbers in this file are item numbers, not releases. Release 3.2.0 has items 3.0.2 (one
safety path, audit log), 3.0.3 (allow-list), 3.0.4 (`--json` shape) and the `--live` part of 3.12. Still open
from that group: 3.0.1, Fleet 5 only. It adds nothing a user sees and removes support for Fleet 4 servers, so
it waits for 4.0.

Rules that hold for every item: the card and `[y/N]` before anything that changes a PC, no silent
fallbacks, every Fleet path in `endpoints.py` checked against the Fleet source tag of the server,
no client or personal names, Python 3.9 + PyYAML (Textual only for the TUI), tests for every change.

---

## 2.7: quality of life (nothing breaks)

### 2.7.1 `deckhand lint <script>`: check a diag before it goes anywhere (S)
- **Why:** today you learn a script is too big, not read-only, or missing its RESULT line only
  when `run` refuses it or the output looks wrong.
- **What:** one read-only command that prints, for a .ps1 or .sh:
  - read-only verdict with every reason and line number (same rule as `run --yes`)
  - size against Fleet's 10,000-character limit (counting CRLF), and how much stripping comments would save
  - diag format: PASS/FAIL/WARN/INFO lines, a `RESULT:` line, `exit 1` on FAIL, 3-line header
  - exit 0 clean, 1 problems; `--json` for the TUI and editors
- **Done when:** every script in the diag folder lints, and the 2.6.0 bypass cases each show their reason.

### 2.7.2 `--dry-run` on every command that changes a PC (S)
- **Why:** to see the exact card (hosts, script, fleet, package) without being asked or sending anything.
- **What:** `run`, `install`, `cancel`, `move`: build and show the card, print "Dry run: nothing sent", exit 0.
  Works without a terminal (it never asks).
- **Done when:** a test per command shows no POST/DELETE reaches FakeFleet.

### 2.7.3 One way to name hosts, for every command that takes several (M)
- **Why:** `run` takes names, `A,B`, `--label`, `--hosts-file` and `--online-only`; `move` takes names
  only; `install` and `cancel` take one host.
- **What:** move `gather_hosts` out of run into a shared helper; `move`, `install` and `cancel` take
  the same options, one card and one `[y/N]` for all hosts, a log per host and a summary.
- **Done when:** the same targeting tests pass for all four commands.

### 2.7.4 "A script is already running on this host": wait instead of fail (S)
- **Why:** right after a wipe, setup scripts hold the host for 20+ minutes and every run fails.
- **What:** `run --wait-busy [30m]`: on that answer, say so and retry once a minute with a
  countdown until the time runs out. Without the flag, the error hint suggests it. Ctrl+C stops waiting.
- **Done when:** FakeFleet answers "already running" twice then runs; the test sees 3 POSTs and the messages.

### 2.7.5 Output over 10,000 characters (S)
- **Why:** Fleet keeps only the last 10,000 characters, so the start of a long diag is lost.
- **What:** when output is cut, say how much is missing and suggest `deckhand lint --split` (2.7.1),
  which writes `<name>-part1.ps1`, `-part2.ps1` at section boundaries, each with the header and its
  own RESULT line.
- **Done when:** a long diag splits into parts that each lint clean.

### 2.7.6 `deckhand logs`: find what you ran (S)
- **What:** `deckhand logs` lists recent logs (newest first: when, command, host, result);
  `logs --last` prints the newest; `logs <host>` filters; `logs --open` opens the folder.
- **Done when:** works on the log folder layout of 2.6 (run-, install-, move-, dryrun-, support-).

### 2.7.7 Call count and time with `-v` (S)
- **Why:** to see at a glance whether a command is heavy on Fleet.
- **What:** with `-v`, the last line is "Fleet: 12 calls, 3.4 s (1 retried after 429)".
- **Done when:** a test checks the count against FakeFleet's request list.

### 2.7.8 tidy: your own top-level folders (S)
- **Why:** tidy fails its layout check on folders that belong there (other repos, archives, recordings).
- **What:** a `tidy_layout` setting: extra folder names and what they are for. They show as PASS with
  their note, never as out of place.
- **Done when:** with the setting, the layout check passes on the real root folder.

### 2.7.9 Housekeeping (S)
- CI: bump `actions/checkout` and `actions/setup-python` to the versions that run on Node 24
  (the Node 20 deprecation warning is in the last CI log); run ruff in CI.
- FakeFleet: send response headers (Retry-After) and accept PUT/PATCH, so tests cover the 429 wait
  with a real header.
- `serve`: a test for the Content-Length fix in 2.6.0.
- README: a "Safety" section in one place (card, y/N, --yes, read-only rule, logs).

---

## 3.0: the breaking changes

### 3.0.1 Fleet 5 only (M, **breaking**)
- **Why:** the server runs 5.0.0. Fleet 4 support means `server_major()` checks, reading every
  answer under two names (`renamed`, `fleet_id_of`, `os_text`), and old-server branches, all with tests.
- **What:** refuse Fleet 4 at the first call ("deckhand 3 needs Fleet 5; use deckhand 2.x"). Remove
  the Fleet 4 paths and the old-name fallbacks; read only `fleets`, `fleet_id`, `reports`, `os_name`.
- **Done when:** no code or test mentions `team_id`/`teams`/`queries` as an answer key; the 2.x tests
  that only covered Fleet 4 are gone; every command still runs against a Fleet 5 FakeFleet.

### 3.0.2 One safety path for every change, with one audit log [done in 3.2.0] (L, **breaking**: log format)
- **Why:** `run`, `install`, `cancel`, `move` and `ship` each build their own card, y/N and log.
  Each copy has to keep the rule; a fifth command means a fifth copy.
- **What:**
  - A `Change` object: hosts, action, what it changes, whether it can be undone, how to check it.
  - One `apply_change()`: card (always shown, even with -q), y/N (or `--yes` where allowed,
    `--dry-run`), then the action, then one JSON line per host in `changes-YYYYMM.jsonl`
    (when, who from Fleet `/me`, host, action, target, result, log file). The support desk writes
    the same format.
  - Commands only build the Change and do the Fleet call.
- **Done when:** the card and the `[y/N]` are drawn in one place only (a test greps for that),
  and `deckhand logs --changes <host>` answers "what did I change on this PC?"

### 3.0.3 Read-only check: allow-list, parsed [done in 3.2.0] (L, **breaking**: some scripts that pass today won't)
- **Why:** 2.6.0 closed 22 holes, but a block-list always has more. The safe direction is to list
  what is allowed.
- **What:**
  - PowerShell: parse with PowerShell's own parser when `pwsh` is there
    (`[System.Management.Automation.Language.Parser]::ParseInput`, run locally on the script text),
    walk every command and method call. Read-only only if every command is on the safe list
    (`Get-*`, `Test-*`, `Select-*`, `Measure-*`, `Where-*`, `ForEach-*`, `Sort-*`, `Format-*`,
    `ConvertTo-*`, `ConvertFrom-*`, `Out-String`, `Write-Host/Output`, the script's own functions)
    and every native tool is on a short list with its read-only arguments (`dsregcmd /status`,
    `whoami`, `ipconfig`, `systeminfo`, `osqueryi`...).
  - No `pwsh`: fall back to the 2.6 rules and say so in the reasons ("checked without the parser").
    Shell: same idea with a word-level reader; the safe list is `cat`, `grep`, `sw_vers`, `defaults read`...
  - `lint` (2.7.1) shows exactly which call is not on the list.
- **Done when:** every 2.6.0 bypass test still fails the check, every read-only script in the diag folder
  still passes (or gets a named, fixable reason), and the safe list is one data file with its own tests.

### 3.0.4 A stable `--json` format [done in 3.2.0] (M, **breaking**: some JSON changes shape)
- **Why:** the TUI, the support desk and future tools read `--json`; today some commands pass Fleet's
  raw answer through and others shape their own.
- **What:** every `--json` answer is `{"deckhand": 1, "kind": "...", "data": ...}` with a documented
  shape per command. `--raw` still prints Fleet's own answer where that is useful.
- **Done when:** a schema per command lives in `tests/schemas/`, and a test checks every command's `--json`.

---

## 3.x: bigger features on the 3.0 base

### 3.1 Big runs through Fleet's batch run (L)
- **Why:** `run` and `move` stop at 50 hosts and send you to the Scripts page.
- **What:** `run --label X` / `--fleet X` above 50 hosts uses Fleet's batch script run: one card, one
  `[y/N]`, then progress (done / running / failed / offline), then the same PASS/FAIL summary as today.
  `deckhand runs` lists recent batch runs; `runs <id>` shows one.
- **First step:** confirm the batch-run endpoints and fields in the Fleet 5.0.0 source
  (`server/service/handler.go` and the request/response structs). Not checked yet.

### 3.2 Drift and export from Fleet's own export (M)
- **What:** `drift` and `export` compare with `fleetctl generate-gitops` output (the fleetctl that
  matches the server, as preflight already downloads), instead of deckhand writing YAML itself.
  Keep deckhand's own writer only where generate-gitops leaves something out, and say which.
- **First step:** run generate-gitops against a test fleet and diff it with `deckhand export`.

### 3.3 `lock` and `unlock` for lost devices (M)
- **What:** `deckhand lock <host>` / `unlock <host>` through the 3.0 safety path; the card says what the
  user will see and how to unlock (the PIN goes to the log and the screen once, never elsewhere).
  `wipe` stays out on purpose.
- **First step:** check the lock/unlock endpoints and per-platform behaviour in the Fleet source.

### 3.4 `deckhand watch <host>` (S)
- **What:** read-only: wait until a host is online, or a refetch, install or script finishes, then a
  desktop notification (macOS `display notification`, Windows toast) and one line. For after a wipe.

### 3.5 Desktop notifications for long commands (S)
- **What:** a `notify` setting: when a run or install over N seconds finishes, notify with the result.

### 3.6 `deckhand config` (S)
- **What:** `config` shows every setting with its value and where it came from (file, environment,
  default); `config set <key> <value>` edits the file (never the token); unknown keys are refused.

### 3.7 Update notice (S)
- **What:** `doctor` (and, at most once a day, any command) says when the installed deckhand is older
  than the team copy, with the one command to update. Never updates by itself.

### 3.8 Better completions (S)
- **What:** complete label, fleet and library script names from a small cache (filled by the commands
  that list them, kept 1 day), like host names today.

### 3.9 One connection per command (S)
- **What:** reuse one HTTPS connection for a command's calls instead of a new TLS handshake each time
  (standard library `http.client`, with the same timeout and error handling). Fewer handshakes for Fleet,
  faster multi-call commands.
- **Done when:** the 2.7.7 call summary shows the same count, faster, and all tests pass.

### 3.10 TUI split (M)
- **What:** `tui.py` (773 lines) into a package: app, host list, host detail, jobs, actions. No behaviour change.
- **Done when:** every module is under ~300 lines and `test_tui` passes unchanged.

### 3.11 Clearer 403s (S)
- **What:** a 403 says which Fleet role the call needs (from a small table per endpoint) and which
  role the user has in that fleet (`/me`), not only "not allowed".

---

### 3.12 `serve --check --live`, and the team's support file in the gitops repo (S, a team decision)
- **Why:** support file items point at names. A renamed script, report or package breaks a button, and
  `serve --check` only reads the file and the repo clone. Each person's own copy of the file drifts.
- **What:** `--live` looks up every name in Fleet (done in 3.2.0); still open: the team's support file moves
  to the gitops repo, with that check in its CI.
- **Done when:** a rename in Fleet fails the check before anyone presses the button.

## Not planned (on purpose)
- `wipe`, user management, enroll secrets, `fleetctl debug` server profiling: rare, high-stakes or
  server-admin work, better done directly in Fleet or fleetctl.
- An option that skips the `[y/N]` for anything that may change a PC.
- A heavier look (brand pill, boxes, chips): the plain v1 look stays.

## Tabled (2026-12-19)
- **Support desk with restricted API-only users** (Fleet Premium `api_endpoints`): one restricted API-only
  user per support person, allowed only the calls the desk makes. The desk runs scripts with
  `POST /scripts/run` + `GET /scripts/results/:execution_id` since 3.2.0 (restricted users get 403 on
  `/scripts/run/sync`, which is not in Fleet's endpoint catalog). Fleet limits endpoints, not scripts.
- **Central support desk**: `serve` on a server with one restricted service account, staff signed in
  through the company's identity provider, no Fleet token on support PCs, so the curated list is a real limit.
