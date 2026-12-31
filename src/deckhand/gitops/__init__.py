"""The gitops-repo side of deckhand (your fleetctl gitops repo, the "repo" setting): ship, push, preflight, sync (macOS and Windows).

One flow, no scripts to copy and no words to type:

  deckhand ship                 pick a ready staging folder from a numbered list
  deckhand ship teams           or name it (any part of the folder name)
  deckhand push "Title"         the changes already in your clone (after a fix)

ship: fresh main -> apply the staging folder -> pre-flight -> one card with the diff ->
[y/N] -> branch, commit, push, draft PR (gh, or GitHub's page in your browser) -> back on
main, and it lists what else is ready. Never pushes to main, never force-pushes, never
merges. A failed step leaves the clone clean: the applied changes go to `git stash`, never
deleted. Each run is logged to <log_dir>/ship-<time>.log.

A staging folder is either
  ship.json + files/   files/ mirrors the repo (files/platforms/windows/x.ps1 lands at
                       platforms/windows/x.ps1). ship.json: {"title": "...", "body": "...",
                       "delete": [repo paths], "must_not_exist": [repo paths],
                       "run": [["python", "ci/check.py", ...]]}  ("python" = this Python)
  apply.sh             older folders: run with bash (Git Bash on Windows); title from its
                       `<something>push.sh "..."` line.

Modules: gitio (git and process helpers), staging (staging folders and manifests),
fleetctl (download and dry-run), preflight (checks before a PR), prlabel (the label a repo
asks for on some PRs), pr (ship, push, sync).
"""
from .fleetctl import dry_run, get_fleetctl  # noqa: F401
from .gitio import find_bash, Git, GitError  # noqa: F401
from .pr import ship, push, sync  # noqa: F401
from .preflight import preflight  # noqa: F401
from .staging import list_ready, ready_folders, staging_root, title_of, load_manifest, apply_manifest, ManifestError, SHIPPED, pushed_record  # noqa: F401
