#!/bin/bash
# deckhand one-line setup for macOS. Paste into Terminal:
#
#   curl -fsSL <raw URL of this file> | DECKHAND_REPO=https://github.com/<owner>/<repo> bash
#
# 1. git: comes with Apple's command line tools; starts their installer if they're missing
# 2. gets deckhand: clones DECKHAND_REPO to ~/deckhand, or updates that clone
# 3. runs install/install.sh (pipx, deckhand, tab completion)
# 4. offers to start the step-by-step setup: deckhand login (with --from $DECKHAND_TEAM,
#    a team settings file, when that is set)
#
# Run as a file inside a clone (bash install/get.sh), it updates and installs that clone.
# DECKHAND_DIR picks another folder. DECKHAND_SUBDIR is the deckhand folder inside the repo,
# for a repo that holds deckhand in a subfolder. Questions are read from the terminal, so this
# works when piped from curl. A step that fails stops with the reason.
set -euo pipefail
say() { printf '\033[36m==>\033[0m %s\n' "$*"; }
ok() { printf '  \033[32mok\033[0m %s\n' "$*"; }
die() { printf '  \033[31mx\033[0m  %s\n' "$1" >&2; [ -n "${2:-}" ] && printf '     %s\n' "$2" >&2; exit 1; }
# Piped from curl, stdin is the script itself: questions go to the terminal instead.
if (exec </dev/tty) 2>/dev/null; then TTY=/dev/tty; else TTY=/dev/stdin; fi
ask() { local a; printf '%s [y/N] ' "$1" >&2; read -r a <"$TTY" || a=""; case "$a" in y|Y|yes|YES|Yes) return 0 ;; *) return 1 ;; esac; }

repo="${DECKHAND_REPO:-}"
dir="${DECKHAND_DIR:-$HOME/deckhand}"
if [ -z "$repo" ] && [ -f "${BASH_SOURCE[0]:-}" ]; then
  # Run as a file from inside a clone: update and install that clone.
  if top="$(git -C "$(dirname "${BASH_SOURCE[0]}")" rev-parse --show-toplevel 2>/dev/null)"; then
    dir="$top"; repo="$(git -C "$dir" remote get-url origin 2>/dev/null || true)"
    self_pkg="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
    top_real="$(cd "$top" && pwd -P)"
    DECKHAND_SUBDIR="${self_pkg#"$top_real"}"; DECKHAND_SUBDIR="${DECKHAND_SUBDIR#/}"
  fi
fi
[ -n "$repo" ] || die "Which repo should deckhand come from?" "Run it as: curl -fsSL <URL> | DECKHAND_REPO=https://github.com/<owner>/<repo> bash"
sub="${DECKHAND_SUBDIR:-}"

say "1/4 git"
if ! xcode-select -p >/dev/null 2>&1; then
  echo "  git and Python come with Apple's command line tools, which are not installed yet."
  ask "  Start Apple's installer for them now?" || die "Stopped. Nothing was installed."
  xcode-select --install >/dev/null 2>&1 || true
  echo "  Finish the install in the window that opened. Waiting for it (up to 30 minutes)..."
  for _ in $(seq 1 360); do xcode-select -p >/dev/null 2>&1 && break; sleep 5; done
  xcode-select -p >/dev/null 2>&1 || die "The command line tools are still not installed." "Finish Apple's installer, then paste the line again."
fi
command -v git >/dev/null || die "git is not available even with the command line tools." "Run: xcode-select --install"
ok "$(git --version)"

say "2/4 deckhand from $repo"
if [ -n "${self_pkg:-}" ]; then
  ok "using this clone: $dir (update it with git pull)"
elif [ -d "$dir/.git" ]; then
  git -C "$dir" pull --ff-only || die "Could not update $dir (git pull failed, see above)." "Fix the clone (git status) or move it away, then paste the line again."
  ok "updated $dir"
elif [ -e "$dir" ]; then
  die "$dir already exists and is not a git clone." "Move or rename it, or set DECKHAND_DIR to another folder."
else
  echo "  A private repo asks you to sign in to GitHub."
  git clone "$repo" "$dir" || die "git clone failed (see above)." "Check the repo URL and that your GitHub account can see it."
  ok "cloned into $dir"
fi
pkg="$dir${sub:+/$sub}"
[ -f "$pkg/install/install.sh" ] || die "$pkg/install/install.sh is not there." "Is DECKHAND_REPO (and DECKHAND_SUBDIR) right?"

say "3/4 Install"
binfile="$(mktemp)"; trap 'rm -f "$binfile"' EXIT
DECKHAND_BIN_OUT="$binfile" bash "$pkg/install/install.sh" <"$TTY" || die "The installer stopped (see above)."
bin="$(cat "$binfile")"

say "4/4 Setup"
login=(login)
if [ -n "${DECKHAND_TEAM:-}" ]; then
  [ -f "$DECKHAND_TEAM" ] || die "Team settings file $DECKHAND_TEAM is not there."
  login+=(--from "$(cd "$(dirname "$DECKHAND_TEAM")" && pwd)/$(basename "$DECKHAND_TEAM")")
fi
if ask "  Set up deckhand now (Fleet URL, API token, then what's missing)?"; then
  "$bin" "${login[@]}" <"$TTY" || true
else
  echo "  Later:  deckhand ${login[*]}"
fi
printf '\nDone. Update any time with:  git -C "%s" pull\n' "$dir"
# pipx put deckhand on the PATH of new terminal windows. This window still has the old PATH,
# so start a fresh login shell here (it reads the new PATH and tab completion).
if ! command -v deckhand >/dev/null && [ "$TTY" = /dev/tty ]; then
  printf 'Starting a fresh %s here so deckhand works in this window.\n' "$(basename "${SHELL:-zsh}")"
  exec "${SHELL:-/bin/zsh}" -l <"$TTY"
fi
