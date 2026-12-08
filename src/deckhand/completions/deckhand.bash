# bash completion for deckhand:  source <(deckhand completion bash)
_deckhand() {
  local cur prev cmd
  cur="${COMP_WORDS[COMP_CWORD]}"; prev="${COMP_WORDS[COMP_CWORD-1]}"; cmd="${COMP_WORDS[1]}"
  local cmds="host hosts tui serve open refetch dex run install diag scripts labels ship push preflight check sync tidy upload login doctor completion version help"
  if [ "$COMP_CWORD" -eq 1 ]; then COMPREPLY=($(compgen -W "$cmds -h --help --version" -- "$cur")); return; fi
  local hosts="" f="${DECKHAND_CACHE_DIR:-${DECKHAND_ROOT:-$HOME/deckhand}/.cache}/hosts"
  [ -r "$f" ] && hosts="$(cat "$f")"
  case "$prev" in
    --fleet) COMPREPLY=($(compgen -W "unassigned" -- "$cur")); return ;;
    --status) COMPREPLY=($(compgen -W "online offline" -- "$cur")); return ;;
    --host) COMPREPLY=($(compgen -W "$hosts" -- "$cur")); return ;;
    --logo) COMPREPLY=($(compgen -W "none" -- "$cur") $(compgen -f -- "$cur")); return ;;
  esac
  case "$cmd" in
    host|open) COMPREPLY=($(compgen -W "$hosts --all --json" -- "$cur")) ;;
    refetch) COMPREPLY=($(compgen -W "$hosts --no-wait" -- "$cur")) ;;
    serve) COMPREPLY=($(compgen -W "--port --no-open --keep --check --example" -- "$cur")) ;;
    dex) COMPREPLY=($(compgen -W "--fleet --logo --out --no-open" -- "$cur")) ;;
    install) if [ "$COMP_CWORD" -eq 2 ]; then COMPREPLY=($(compgen -W "$hosts" -- "$cur")); else COMPREPLY=($(compgen -W "--list --json --no-wait --timeout" -- "$cur")); fi ;;
    hosts) COMPREPLY=($(compgen -W "--fleet --status --label --limit --json" -- "$cur")) ;;
    run) if [ "$COMP_CWORD" -eq 2 ]; then COMPREPLY=($(compgen -W "$hosts" -- "$cur")); else COMPREPLY=($(compgen -f -- "$cur") $(compgen -W "--saved --no-log" -- "$cur")); fi ;;
    diag) if [ "$COMP_CWORD" -eq 2 ]; then COMPREPLY=($(compgen -W "$hosts --list" -- "$cur"))
          else local d n names=""; for d in "${DECKHAND_DIAG_DIR:-${DECKHAND_ROOT:-$HOME/deckhand}/diag}"/*.ps1; do [ -f "$d" ] || continue; n="$(basename "$d" .ps1)"; n="${n#Get-}"; n="${n#Test-}"; n="${n#Invoke-}"; names="$names $n"; done
               COMPREPLY=($(compgen -W "$names" -- "$cur")); fi ;;
    scripts) COMPREPLY=($(compgen -W "--fleet --host --json" -- "$cur")) ;;
    labels) COMPREPLY=($(compgen -W "--all --json" -- "$cur")) ;;
    ship) COMPREPLY=($(compgen -d -- "${cur:-${DECKHAND_ROOT:-$HOME/deckhand}/staging}") $(compgen -W "--here" -- "$cur")) ;;
    upload) COMPREPLY=($(compgen -f -- "$cur")) ;;
    completion) COMPREPLY=($(compgen -W "zsh bash powershell" -- "$cur")) ;;
    help) COMPREPLY=($(compgen -W "$cmds" -- "$cur")) ;;
  esac
}
complete -o filenames -F _deckhand deckhand
