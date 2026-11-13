#!/bin/bash
# Installs deckhand (Python) on macOS for the current user. No admin rights needed.
#   bash install.sh [wheel file or git+https://... source]
# 1. python3 3.9+ (comes with the Xcode command line tools: xcode-select --install)
# 2. pipx:  python3 -m pip install --user pipx
# 3. deckhand with the TUI:  pipx install --force "<source>[tui]"
# 4. zsh tab completion in ~/.zfunc/_deckhand
set -euo pipefail
say() { printf '==> %s\n' "$*"; }
die() { printf '  x  %s\n' "$*" >&2; exit 1; }

src="${1:-}"
here="$(cd "$(dirname "$0")" && pwd)"
editable=""
if [ -z "$src" ]; then
  src="$(ls -t "$here"/deckhand-*.whl 2>/dev/null | sed -n 1p)"
  if [ -z "$src" ] && [ -f "$here/../pyproject.toml" ]; then
    # Run from a clone of the deckhand repo: install that folder, editable, so the tool you run
    # is exactly what is in the repo (edit or git pull, no reinstall).
    src="$(cd "$here/.." && pwd)"; editable="--editable"
  fi
  [ -n "$src" ] || die "No deckhand-*.whl next to this script. Pass one: bash install.sh <wheel or git+https://...>"
fi

say "1/4 Python"
command -v python3 >/dev/null || die "python3 not found: xcode-select --install"
python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))' || die "python3 is older than 3.9."
printf '  ok %s\n' "$(python3 --version)"

say "2/4 pipx"
python3 -m pipx --version >/dev/null 2>&1 || python3 -m pip install --user --upgrade pipx || die "pip could not install pipx"
python3 -m pipx ensurepath >/dev/null

say "3/4 deckhand (with the TUI)"
if [ -d "$src" ]; then spec="$src[tui]"
else case "$src" in *.whl) spec="$src[tui]" ;; *) spec="deckhand[tui] @ $src" ;; esac; fi
python3 -m pipx install --force $editable "$spec" || die "pipx could not install deckhand"
"$HOME/.local/bin/deckhand" --no-color version | sed -n 1p

say "4/4 zsh tab completion"
mkdir -p "$HOME/.zfunc"
"$HOME/.local/bin/deckhand" completion zsh > "$HOME/.zfunc/_deckhand"
grep -q 'fpath=(~/.zfunc' "$HOME/.zshrc" 2>/dev/null || printf '\nfpath=(~/.zfunc $fpath)\nautoload -Uz compinit && compinit\n' >> "$HOME/.zshrc"
printf '  ok ~/.zfunc/_deckhand\n'

printf '\nDone. Open a new terminal, then: deckhand login, then deckhand doctor\n'
