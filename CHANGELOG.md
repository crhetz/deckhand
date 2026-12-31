# Changelog

## 3.6.0 (2026-12-31)

### ship and push: the PR label your repo asks for
- Some repos fail a PR that touches certain files until it has a label. With the new settings `pr_label` and `pr_label_script`, `ship` and `push` run the repo's own script on the change, list the files on the review card and ask `Add the <label> label to the PR? [y/N]`. Yes adds it. No, or Enter, opens the PR without it and says that its check fails until someone adds it.
- Nothing is asked when the change doesn't need the label, or when the open PR has it already.
- A script that can't tell is an error, and nothing is committed or pushed. So is one that takes over 2 minutes. A label that could not be added is an error with the PR's link, and the exit code is 1.
- When GitHub's new-PR page is used instead of `gh`, the label is filled in there.
- `push` to a branch with an open PR now says so and opens that PR. Before, it tried to make a second one and then opened GitHub's new-PR page.

### push: what you check is what is pushed
- **Fixed:** commits made earlier on a branch were pushed without the text check, and the review card and the saved patch left them out. Now they are checked and shown, and the card says how many there are.
- **Fixed:** on a main that was behind GitHub, the checks ran on the old files. `push` now gets the latest main first, with your changes on top. A conflict is found before anything changes, and the files are named.
- A main with commits of its own stops `push` and says how to put them on a branch. Before, they were left out of the PR without a word.

### run and serve: no PowerShell, no "read-only"
- **Changed:** on a computer without PowerShell, a `.ps1` never counts as read-only, so `run` and the support desk ask and `run --yes` stops. Before, only the text rules looked at it, and they let through things like `Invoke-RestMethod -Method DELETE` or a program they don't know. Install PowerShell to get the full check back.

### tidy: unmerged branches stay
- **Fixed:** a local branch whose GitHub branch was deleted counted as merged, also when its PR was closed without merging. `tidy` now looks for the work on main, squash merges included. What isn't there is listed as unmerged and kept.

### serve: a smaller app window profile
- The desk's own Edge or Chrome profile no longer downloads browser components in the background. A new profile is about 20 MB instead of several hundred.
- Closing the desk releases its pipes to the browser. A message from the browser that can't be read ends the wait at once instead of after 20 seconds.

### Errors
- **Fixed:** some hints were printed one letter per line, for example when the `fleetctl` setting pointed at a missing file.

## 3.5.0 (2026-12-29)

### serve: a team's page as an installed app
- A team page with a web app manifest (`manifest:` in its `page.json`) opens as an installed app: no tabs, no address bar and, when the manifest asks for `window-controls-overlay`, no title strip. deckhand installs it by itself in a browser profile of its own (`cache_dir/desk-window`), so the everyday browser is not touched and nobody clicks anything. Nobody is signed in to that profile.
- An installed app belongs to one address, so such a page uses port 8731. `--port` picks another. If the port is taken, deckhand says so and opens the plain window on a free port.
- The link with its one-use ticket goes to the browser over a private pipe. It is not on a command line, and no debugging port is opened.
- When the app can't be installed or opened, deckhand says why and opens the plain window.
- Closing the app window stops the desk within a few seconds instead of a minute and a half. A run that is still going is finished first, as before. Stopping the desk closes the window.
- The classic page and pages without a manifest open as before.

### serve: a safer reinstall
- **Changed:** a package needs its full name in the support file (any case). One that only contains the name is refused, for an install and for a removal. `serve --check --live` checks it the same way and names close ones.
- A reinstall removes the app whenever Fleet installed it or finds it on the PC. Before, it went straight to the install unless Fleet's last status was "installed". When Fleet doesn't find the app, the run says there is nothing to remove.
- The desk compares the ids Fleet gives each install and removal, so an older result no longer passes as this one. A failed install counts only when the next look finds the same failure, because Fleet tries again by itself.
- After a removal, the desk keeps asking for the install for 5 minutes (was 3 tries). An answer it can't read no longer ends the run.
- When a run ends badly after a removal, its first line says the app is, or may be, missing from the PC. The audit log says it too.
- Nothing starts when Fleet already has an install or removal of that package waiting, or when the package has no uninstall script.
- A click made just before the window closes can't start a run that the closing desk would cut short.

## 3.4.0 (2026-12-28)
3.3.0 was never released; what it had is in here.

### serve: more for a team's own page
- `policy_groups:` in the support file sorts Fleet's policies by name (`Security: ["Security - *"]`). With `count: false` a group is shown but doesn't mark the PC. What fits no group is "Other" and doesn't mark it either. Without `policy_groups` every failing policy counts, as before.
- `hints:` is one line for when every area it names needs a look at the same time.
- A PC that enrolled but never sent its details is "Not confirmed" in every part. Before, some parts said OK and others asked for a look. The classic page says so too.
- The view of a PC also has the plain numbers and limits behind disk and uptime, the policies by group, the installed apps with versions, and when the PC was last seen, updated and enrolled. A run has the time of each step and the steps still to come.
- The uptime note is red from `bad_days` on. Times are written out: "2 minutes ago", "restart due at 14".

### serve: OK only when Fleet says so
- `healthy:` on an area names the Fleet label that says all is well. Without a problem and without that label the area says "Not confirmed" instead of OK, for example on a device the checks never ran on.
- `check:` on a problem names its check, so the facts read "Installed: Yes" and "Running: No" instead of "VPN is not running: No". Checks after the first problem say "Not checked". A label problem without `check:` says "Found" or "Not found".
- `level: info` on a problem is for something worth knowing that is not a fault, like nobody being signed in.
- A new state, `none`, means that Fleet does not say. A PC without a known user has it too. About is marked when a policy fails.
- `serve --check --live` looks up `healthy:` labels.
- Search answers include the model and when the PC was last seen, for a team's own page.

## 3.2.0 (2026-12-28)
The first release after 2.7.0. 2.7.1, 3.0.0 and 3.1.0 were never released; what they had for this repo is in here. Three things change shape; they are marked **changed**.

### Read-only check: an allow-list, read by PowerShell's own parser (**changed**)
- A script is read-only only when a comment says so and everything it calls is on the read-only list (`data/readonly-allow.json`). The older rules must pass too. PowerShell scripts are read by PowerShell's own parser on this computer, which never runs them.
- `run`, `lint`, `run --list` and the support desk use this one check. `deckhand lint` names each call that is not on the list. Some scripts that passed before now ask `[y/N]`, for example those with `Add-Type` or `& $variable`.
- Without PowerShell on this computer the older rules decide alone, and the line that says there is no question says that too.

### One safety path, one audit log (**changed**)
- `run`, `install`, `cancel`, `move` and `fx` draw the card and ask in one place. The card of a run, install, cancel or move also says how to undo it and how to check it.
- Every change writes a line per PC to `log_dir/changes-YYYYMM.jsonl`: when, who (from Fleet), PC, action, target, result, whether it asked, and the log file. `deckhand logs --changes [host]` shows them. For `fx` it keeps the fleetctl command and the names of its options, never their values.
- The support desk writes there instead of `support-YYYYMM.log`.

### `--json` has one shape (**changed**)
- Every `--json` answer is `{"deckhand": 1, "kind": "...", "data": ...}`. Scripts that read `--json` need `.data`. `--raw` gives Fleet's own answer on host, hosts, install, cancel, scripts, labels and ask.

### serve
- `serve --check --live` looks up every script, report, package, policy and label the support file names in Fleet. It exits 1 when one is in no fleet or a package name fits several, and warns when only some fleets lack it. A fleet with none of the items is one line. It only reads.
- Your Fleet role is read again every 5 minutes instead of once per start. A report that was deleted and made again in Fleet is found without a restart.
- A team can have its own page: `page: ./folder` in the support file names a folder next to it, and that folder's `page.json` lists the page's files. `--look <name>` or the `serve_look` setting opens it; `classic` stays the default. The rules for who sees what and what asks first are the server's, whatever the page.
- `aliases:` on an area or action in the support file gives a page's search more words.

### serve: safer
- The link in the window no longer holds the session key, which other programs on the PC could read from the command line. It holds a ticket that works once, for 60 seconds (10 minutes with `--no-open`).
- Recent PCs, with names and emails, are kept until the window closes and not on disk. The old list is removed the first time the page opens.
- Only listed files are served, and each page has its own content policy.
- Scripts are queued in Fleet and followed by their id, so no request is held open for minutes. A script on an offline PC is refused rather than queued for later. One without an answer after 10 minutes is said to be still queued, with the command to cancel it.
- Waiting for an install asks Fleet every 5 seconds at first and every 30 later.

### run: read-only scripts run without a question
- A script that passes the read-only check now runs right after the card, with no `[y/N]` and without a terminal, on one host or several. Anything that may change a PC still asks, and no option skips that.
- The card has a Kind line: read-only, or why the script may change the PC. The log says whether it asked. `--dry-run` shows the card without running.
- A read-only library script is sent as the text that was checked, as `--yes` already did. One that can't be read, or is over the 10,000 characters Fleet takes for sent text, asks first and then runs by name.
- **If you use `--yes`:** it still works for read-only scripts, but is no longer needed. It never skips a question; it only insists, so a script that is not read-only stops with the reasons instead of asking. The "Confirmation skipped (--yes)" line on screen and in logs is now "Read-only: running without a question" and "not asked: ...".

### serve: a change can't die with the window
- Closing the desk's window no longer stops a run that is still going. The server stops when the page has gone away and no run is left, and says in the terminal what it is waiting for. Before, closing the window during a reinstall could leave the PC with the app removed and never put back.
- Closing the window during a run that may change a PC warns first. Ctrl+C names the run and asks `[y/N]` (Enter, or Ctrl+C again, keeps the desk open); without a terminal the desk stops when the run ends.
- A support PC that slept is not taken for a closed window: after waking, the page gets the full minute and a half again. Waiting for an install counts checks, not clock time, so sleep doesn't use it up.
- Reinstall: once the app is removed, asking for the install is tried up to 3 times, one failed status check no longer ends the run, and a lost answer to the removal is followed up. If the install still can't be asked for, the desk says that the PC does not have the app now.
- The audit log gets a line when a run starts (`"state": "started"`) and one when it ends, with the same `run` id, so a run cut short leaves a trace. If the log can't be written, the page and the terminal say so.

### serve: one change per PC, and no one-click changes
- One script or software run at a time per PC. A second one is refused and names the one that is running. Reports and refetch still run alongside.
- A script without `asks_first` must pass the same read-only check as `run`, on Fleet's copy, right before each run. If it doesn't pass or can't be read, the desk says why and asks first.
- `serve --check` warns about scripts without `asks_first` that will ask (it reads them from your gitops repo clone, without calling Fleet), and about scripts and installs on a Help Desk or IT Support list, which Fleet refuses for those roles.
- Screen readers hear when a run starts, ends or is refused, and Tab stays inside the confirmation.

## 2.7.0 (2026-12-21)
### fx: fleetctl with your deckhand login
- `deckhand fx <fleetctl command>` runs fleetctl (the version matching the server) with the token deckhand already keeps in the OS secret store, so fleetctl needs no login of its own. Everything after `fx` goes to fleetctl untouched, and fleetctl's exit code comes back.
- Read-only commands (get, query, debug, generate-gitops, any `--dry-run`) run straight away. Anything else shows a card and asks `[y/N]` first (no terminal = refuse); wipe, reset, lock, user delete and hosts transfer say they can't be undone.
- `gitops` and `apply` run only with `--dry-run`: real changes go through the repo (`ship`). `login`, `logout` (it would end the session behind your token), `config` (it prints or writes the token), `setup`, `preview`, `--config` and `--context` are refused.
- Why there is a token file at all: fleetctl reads its API token only from its config file. It has no keychain support and no token environment variable for normal commands (fleetdm/fleet cmd/fleetctl/fleetctl/api.go clientFromCLI and config.go getConfigValue; the TOKEN variable only feeds `fleetctl config set`, which writes the file). Fleet issue #58470 asks for keychain support.
- So deckhand writes that file only while fleetctl runs (`gitops/ctlconfig.py`, shared with the preflight dry run): one folder per run in `<cache_dir>/fleetctl-run`, owner-only (0700 and owned by you; Windows: inheritance removed), the file created new with 0600, no symlinks followed, passed through CONFIG/CONTEXT so its path is on no command line, zeroed and deleted when fleetctl exits, also on Ctrl-C or a closed terminal. A run killed outright is cleaned up by the next fx, preflight or doctor.
- `doctor` reports leftover token files (and removes them) and warns when fleetctl's own `~/.fleet/config` keeps a token for good.

### run --yes runs the text it checked
- With `--yes`, a library script is now sent as the text that passed the read-only check (per fleet), not by name. Before, Fleet ran whatever copy it had at that moment, so an edit made in Fleet between the check and the run would have run unchecked. Over 10,000 characters (Fleet's limit for sent text; saved scripts may be longer) `--yes` refuses and says to answer the y/N instead. Without `--yes` nothing changes: Fleet runs its saved copy by name.

### lint: check a script before it goes to a PC
- `deckhand lint <script>` checks a .ps1 or .sh file without calling Fleet: its size against Fleet's 10,000-character limit (aim under 9,500), the read-only check `run --yes` uses (with every reason), the header line, and for a diag the RESULT line, check lines and `exit 1`. It prints in the diag format and exits 1 on any FAIL. A name alone is looked up in the diag folder.
- `--split` cuts a diag that is too big into parts at its section calls (`Out-Section 'Title'`). Each part keeps the setup code and the RESULT block and is checked again. `--strip` writes a copy without comment lines and blank lines. Neither overwrites a file.
- When a run's output fills Fleet's 10,000 characters, the warning says the start is missing and points to `lint --split`.

### --dry-run
- `run`, `install`, `cancel` and `move` take `--dry-run`: the card shows, then deckhand stops. It asks nothing and sends nothing, so it also works without a terminal.

### Several hosts everywhere
- `install`, `cancel` and `move` take hosts the way `run` does: `A,B`, `--label`, `--hosts-file`. The same rules apply: every name must be found exactly, duplicates are dropped, and one command reaches at most 50 hosts.
- `install` on several hosts checks each host's own offer, leaves out (and names) hosts without the package, asks one `[y/N]`, and queues each install without waiting. The log lists every host.
- `cancel` on several hosts reads each queue, shows one card with a line per host, asks one `[y/N]`, and cancels last first on each.

### run --wait-busy
- When Fleet answers "A script is already running on this host" (409; a PC in setup can be busy for 20 minutes or more), `run --wait-busy 30m` asks again once a minute until the time is up (1m to 2h). Without it, the error now says how to wait.

### logs
- `deckhand logs` lists what deckhand saved, newest first: runs with their RESULT line, installs, moves, ship and push. `deckhand logs <host> --last` prints the newest one. `--open` opens the folder. It reads files only.

### Smaller
- `-v` ends with one line: `Fleet: N calls, X s` (and how many were retried after 429).
- New `tidy_layout` setting: folders of your own at the top of the root (comma-separated) that `tidy` counts as part of the layout.
- README: a Safety section on what asks, what `--yes` and `--dry-run` do, and the 50-host limit.

### Inside
- Choosing hosts is one module, `commands/targets.py`, shared by run, move, install and cancel.
- CI uses actions/checkout v5 and setup-python v6 (Node 24).
- The test fake Fleet can send response headers and answer PUT and PATCH. A test checks that `serve` answers a bad Content-Length with a 400 at once.

## 2.6.0 (2026-12-19)
### run --yes: a stricter read-only check
- `run --yes` skips the y/N only for scripts that pass the read-only check, and that check now catches much more:
  - PowerShell aliases that change things (`ri`, `del`, `rd`, `kill`, `spps`, `ni`, `sc`, `start` and others).
  - Code run from text: `iex`/`Invoke-Expression`, `[scriptblock]::Create`, `cmd /c`, nested `powershell -enc`/`-Command`.
  - `& 'Remove-Item'` and `& "...\shutdown.exe"`: the quoted command is checked on its own. `& $scriptblock` still passes; that code is in the script and checked already.
  - .NET and WMI methods: `.Delete()`, `.Kill()`, `.Terminate()`, `.Reboot()` and others.
  - `Tee-Object`.
  - Shell: `rm` after `$(`, `xargs`, `then` and `do`; `find -delete`, `sed -i`, `sh -c`, `eval`, `osascript`, `python -c`, `curl -o`, `wget`, plus `diskutil`, `tmutil` and `security` changes.
- A `-MethodName Get...` call now clears only that call, not every other call on the line.
- None of the 64 scripts in the diag folder changed Kind. It is still a careful reading of the text, not proof.

### move: hosts to another fleet
- `deckhand move <host>... --fleet <name|unassigned>` does what `fleetctl hosts transfer` and the Hosts page's Transfer do: one card, one `[y/N]` (Enter = no, no terminal = refuse) and a log file. Hosts already in that fleet are left alone. At most 50 hosts.

### Lighter and complete Fleet reads
- Long lists are read page by page, so none stops at the first page: a label's hosts (`run --label`, `ask --label`, `labels <name>`, `export` of a manual label) and the DEX host list. Before, a label over 500 hosts was cut short; an export of such a manual label would have dropped hosts from it when shipped. A list over 50,000 rows is an error, never a cut.
- `software <name>` reads every version's count from the title's own page: 1 call instead of 1 per version (Google Chrome: 2 calls instead of 15). Fleet refreshes these counts about hourly, so a number can lag a live count by a PC or two. When the page has no counts (older Fleet), it counts each version as before.
- The fleet list is read once per run.
- When Fleet answers 429 (too many requests), deckhand says so, waits Fleet's Retry-After (at most 60 s) and asks once more. That is the only retry.
- Every call sends `User-Agent: deckhand/<version>`, so Fleet's logs show which calls came from deckhand.

### tidy: old fleetctl downloads
- `tidy` lists fleetctl downloads other than the server's version and the newest (about 100 MB each), and `--apply` moves them to the Trash.

### Inside
- `run.py` split: picking the script is in `runscripts.py`. `support.py` split: the background runs are in `supportjobs.py`. Both are now under 400 lines.
- `serve`: a missing, broken or negative Content-Length gets a 400 answer. Before, a negative one made the server wait for the connection to close.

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
