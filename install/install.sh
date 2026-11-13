#!/bin/bash
# Installs deckhand (Python) on macOS for the current user. No admin rights needed.
#   bash install.sh [wheel file or git+https://... source]
# 1. python3 3.9+ (comes with the Xcode command line tools: xcode-select --install)
# 2. pipx:  python3 -m pip install --user pipx
# 3. deckhand with the TUI:  pipx install --force "<source>[tui]"
# 4. deckhand on your PATH: checks your zsh startup files and adds pipx's folder to ~/.zshrc if
#    nothing there does (pipx ensurepath sometimes doesn't, e.g. with a ~/.zprofile setup)
# 5. zsh tab completion in ~/.zfunc/_deckhand
# get.sh runs this as its step 3 and sets DECKHAND_BIN_OUT: the steps then show as sub-steps,
# the path of the installed deckhand is written to that file, and get.sh says what comes next.
set -euo pipefail
nested="${DECKHAND_BIN_OUT:-}"
step() { if [ -n "$nested" ]; then printf '  \033[36m-\033[0m %s\n' "$2"; else printf '\033[36m==>\033[0m %s %s\n' "$1" "$2"; fi; }
ok() { printf '  \033[32mok\033[0m %s\n' "$*"; }
die() { printf '  \033[31mx\033[0m  %s\n' "$*" >&2; exit 1; }

src="${1:-}"
here="$(cd "$(dirname "$0")" && pwd)"
editable=""
if [ -z "$src" ]; then
  src="$( (ls -t "$here"/deckhand-*.whl 2>/dev/null || true) | sed -n 1p)"  # none is fine: see below
  if [ -z "$src" ] && [ -f "$here/../pyproject.toml" ]; then
    # Run from inside a deckhand folder. In a git clone it is installed editable, so the tool you
    # run is exactly what is in the clone (git pull, no reinstall); a ZIP copy is copied in.
    src="$(cd "$here/.." && pwd)"
    if git -C "$src" rev-parse --is-inside-work-tree >/dev/null 2>&1; then editable="--editable"; fi
  fi
  [ -n "$src" ] || die "This script is not inside a deckhand folder. Pass one: bash install.sh <folder, wheel or git+https://...>"
fi

step 1/5 "Python"
command -v python3 >/dev/null || die "python3 not found: xcode-select --install"
python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))' || die "python3 is older than 3.9."
ok "$(python3 --version)"

step 2/5 "pipx"
python3 -m pipx --version >/dev/null 2>&1 || python3 -m pip install --user --upgrade pipx || die "pip could not install pipx"
python3 -m pipx ensurepath >/dev/null
ok "pipx $(python3 -m pipx --version)"

step 3/5 "deckhand (with the TUI)"
if [ -d "$src" ]; then spec="$src[tui]"
else case "$src" in *.whl) spec="$src[tui]" ;; *) spec="deckhand[tui] @ $src" ;; esac; fi
python3 -m pipx install --force $editable "$spec" || die "pipx could not install deckhand"
bindir="$(python3 -m pipx environment --value PIPX_BIN_DIR 2>/dev/null | tail -n 1)"
[ -x "$bindir/deckhand" ] || die "pipx finished but $bindir/deckhand is not there. Run: python3 -m pipx list"
ok "$("$bindir/deckhand" --no-color version | sed -n 1p) at $bindir/deckhand"

step 4/5 "deckhand on your PATH"
# New terminals read these files; the folder pipx put deckhand in must be on PATH in one of them.
zfiles=("$HOME/.zshenv" "$HOME/.zprofile" "$HOME/.zshrc" "$HOME/.zlogin")
tilde="~${bindir#"$HOME"}"; dollar="\$HOME${bindir#"$HOME"}"
found=""
for f in "${zfiles[@]}"; do
  if grep -qsF -e "$bindir" -e "$tilde" -e "$dollar" -e "\${HOME}${bindir#"$HOME"}" "$f"; then found="$f"; break; fi
done
if [ -n "$found" ]; then
  ok "$bindir is in ~${found#"$HOME"}"
else
  printf '\n# >>> deckhand PATH >>>\nexport PATH="%s:$PATH"\n# <<< deckhand PATH <<<\n' "$bindir" >> "$HOME/.zshrc" ||
    die "Could not add $bindir to ~/.zshrc. Add this line to it yourself: export PATH=\"$bindir:\$PATH\""
  grep -qsF "$bindir" "$HOME/.zshrc" || die "~/.zshrc still does not mention $bindir after adding it."
  ok "added $bindir to ~/.zshrc"
fi
case ":$PATH:" in *":$bindir:"*) now=1 ;; *) now=0 ;; esac

step 5/5 "zsh tab completion"
mkdir -p "$HOME/.zfunc"
"$bindir/deckhand" completion zsh > "$HOME/.zfunc/_deckhand"
grep -q 'fpath=(~/.zfunc' "$HOME/.zshrc" 2>/dev/null || printf '\nfpath=(~/.zfunc $fpath)\nautoload -Uz compinit && compinit\n' >> "$HOME/.zshrc"
ok "~/.zfunc/_deckhand"

if [ -n "$nested" ]; then printf '%s\n' "$bindir/deckhand" > "$nested"; exit 0; fi
if [ "$now" = 1 ]; then printf '\nDone. Next: deckhand login, then deckhand doctor\n'
else printf '\nDone. This terminal started before the PATH change, so run:  exec zsh\n(or open a new terminal), then: deckhand login, then deckhand doctor\n'; fi
