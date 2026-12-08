"""deckhand's commands, one module per group. cli.App puts them together."""

COMMANDS = ["host", "hosts", "tui", "serve", "open", "refetch", "dex", "run", "install", "diag", "scripts", "labels", "ship", "push",
            "preflight", "check", "sync", "tidy", "upload", "login", "doctor", "completion", "version", "help"]
ALIASES = {"h": "help", "ls": "hosts", "label": "labels", "script": "scripts", "dr": "doctor", "setup": "login", "desk": "serve"}
