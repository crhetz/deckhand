"""Shell completion scripts (zsh, bash, PowerShell), generated from commands/registry.py.

Hosts come from the names deckhand has looked up before (<cache_dir>/hosts), diagnostics from
the diag folder, staging folders from <root>/staging. Nothing here talks to Fleet.
"""
from __future__ import annotations

from .commands.registry import ALIASES, COMMANDS_SPEC, GLOBAL_OPTS

SHELLS = ("zsh", "bash", "powershell")


def generate(shell: str) -> str:
    return {"zsh": _zsh, "bash": _bash, "powershell": _powershell}[shell]()


def _words(c):
    return [o.flag for o in c.opts] + [o.short for o in c.opts if o.short]


def _q(s):
    """Single-quote for zsh/bash: it's -> 'it'"'"'s'."""
    return "'" + s.replace("'", "'\"'\"'") + "'"


# ============================================================================ bash
def _bash():
    names = " ".join([c.name for c in COMMANDS_SPEC] + list(ALIASES))
    value_cases = []
    for kind, words in (("fleet", '$(compgen -W "unassigned" -- "$cur")'), ("host", '$(compgen -W "$hosts" -- "$cur")'),
                        ("file", '$(compgen -f -- "$cur")'), ("dir", '$(compgen -d -- "$cur")')):
        flags = sorted({o.flag for c in COMMANDS_SPEC for o in c.opts if o.value == kind})
        if flags:
            value_cases.append('    %s) COMPREPLY=(%s); return ;;' % ("|".join(flags), words))
    for c in COMMANDS_SPEC:
        for o in c.opts:
            if o.value == "choice":
                value_cases.append('    %s) [ "$cmd" = %s ] && { COMPREPLY=($(compgen -W "%s" -- "$cur")); return; } ;;' % (o.flag, c.name, " ".join(o.choices)))
    text_flags = sorted({o.flag for c in COMMANDS_SPEC for o in c.opts if o.value in ("text", "number")})
    if text_flags:
        value_cases.append('    %s) return ;;' % "|".join(text_flags))
    cmd_cases = []
    for c in COMMANDS_SPEC:
        opts = " ".join(_words(c))
        arms = []
        for i, a in enumerate(c.args, start=2):
            arms.append('[ "$n" -eq %d ] && { COMPREPLY=(%s $(compgen -W "%s" -- "$cur")); return; };' % (i, _bash_arg(a), opts))
        cmd_cases.append('    %s) n=$(_deckhand_pos); %s COMPREPLY=($(compgen -W "%s" -- "$cur")) ;;'
                         % ("|".join((c.name,) + c.aliases), " ".join(arms), opts))
    return """# bash completion for deckhand (generated from deckhand's command list):  source <(deckhand completion bash)
_deckhand_pos() {  # which positional word is being completed (options and their values skipped)
  local i n=1 w
  for ((i=1; i<COMP_CWORD; i++)); do
    w="${COMP_WORDS[i]}"
    case "$w" in -*) case "$w" in %(valued)s) i=$((i+1)) ;; esac ;; *) n=$((n+1)) ;; esac
  done
  echo "$n"
}
_deckhand() {
  local cur prev cmd n
  cur="${COMP_WORDS[COMP_CWORD]}"; prev="${COMP_WORDS[COMP_CWORD-1]}"; cmd="${COMP_WORDS[1]}"
  local cmds="%(names)s"
  if [ "$COMP_CWORD" -eq 1 ]; then COMPREPLY=($(compgen -W "$cmds -h --help --version" -- "$cur")); return; fi
  local root="${DECKHAND_ROOT:-$HOME/deckhand}"
  local hosts="" f="${DECKHAND_CACHE_DIR:-$root/.cache}/hosts"
  [ -r "$f" ] && hosts="$(cat "$f")"
  case "$prev" in
%(values)s
  esac
  case "$cmd" in
%(cmds_cases)s
  esac
}
complete -o filenames -F _deckhand deckhand
""" % {"names": names, "values": "\n".join(value_cases), "cmds_cases": "\n".join(cmd_cases),
       "valued": "|".join(sorted({o.flag for c in COMMANDS_SPEC for o in c.opts if o.value})) or "--never"}


def _bash_arg(a):
    if a.kind == "host":
        return '$(compgen -W "$hosts" -- "$cur")'
    if a.kind == "file":
        return '$(compgen -f -- "$cur")'
    if a.kind == "staging":
        return '$(compgen -d -- "${cur:-$root/staging/}")'
    if a.kind == "script":
        return ('$(compgen -f -- "$cur") $(for d in "${DECKHAND_DIAG_DIR:-$root/diag}"/*.ps1 "${DECKHAND_DIAG_DIR:-$root/diag}"/*.sh; do [ -f "$d" ] || continue; '
                'd="${d##*/}"; d="${d%.*}"; d="${d#Get-}"; d="${d#Test-}"; d="${d#Invoke-}"; echo "$d"; done | grep -- "^$cur")')
    if a.kind == "choice":
        return '$(compgen -W "%s" -- "$cur")' % " ".join(a.choices)
    if a.kind == "command":
        return '$(compgen -W "$cmds" -- "$cur")'
    return ""


# ============================================================================ zsh
def _zsh():
    cmd_lines = "\n".join("    %s" % _q("%s:%s" % (c.name, c.summary.replace(":", "\\:"))) for c in COMMANDS_SPEC)
    glob = " ".join(_zsh_opt(o) for o in GLOBAL_OPTS)
    cases = []
    for c in COMMANDS_SPEC:
        specs = ["$global"] + [_zsh_opt(o) for o in c.opts]
        for i, a in enumerate(c.args, start=1):
            specs.append(_q("%d:%s:%s" % (i, a.help.replace(":", "\\:"), _zsh_action(a))))
        cases.append("        %s) _arguments %s ;;" % ("|".join((c.name,) + c.aliases), " ".join(specs)))
    return """#compdef deckhand
# zsh completion for deckhand (generated from deckhand's command list):  deckhand completion zsh > ~/.zfunc/_deckhand

_deckhand_hosts() {
  local f="${DECKHAND_CACHE_DIR:-${DECKHAND_ROOT:-$HOME/deckhand}/.cache}/hosts"
  local -a h; [[ -r $f ]] && h=(${(f)"$(<$f)"})
  _describe -t hosts 'host (looked up before)' h
}
_deckhand_diags() {
  local d="${DECKHAND_DIAG_DIR:-${DECKHAND_ROOT:-$HOME/deckhand}/diag}" f n
  local -a items
  for f in $d/*.(ps1|sh)(N); do
    n=${${f:t:r}#(Get|Test|Invoke)-}
    items+=("${n}:$(head -1 $f | sed -E 's/^#[[:space:]]*//; s/^[^ ]+ - //')")
  done
  _describe -t diags 'diagnostic' items
}
_deckhand_scripts() { _deckhand_diags; _files -g "*.(ps1|sh)"; }
_deckhand_staging() { _files -/ -W "${DECKHAND_ROOT:-$HOME/deckhand}/staging"; }

_deckhand() {
  local -a cmds
  cmds=(
%(cmds)s
  )
  local -a global=(%(glob)s)

  _arguments -C $global '1:command:->cmd' '*::arg:->args' && return
  case $state in
    cmd) _describe -t commands 'deckhand command' cmds ;;
    args)
      case $words[1] in
%(cases)s
        *) _arguments $global ;;
      esac ;;
  esac
}

_deckhand "$@"
""" % {"cmds": cmd_lines, "glob": glob, "cases": "\n".join(cases)}


def _zsh_opt(o):
    h = o.help.replace("[", "(").replace("]", ")").replace(":", "\\:")
    action = {"fleet": ":fleet:(unassigned)", "host": ":host:_deckhand_hosts", "file": ":file:_files", "dir": ":folder:_files -/",
              "text": ":value:", "number": ":number:", "choice": ":value:(%s)" % " ".join(o.choices)}.get(o.value, "")
    if o.short:
        return "'(%s %s)'{%s,%s}%s" % (o.short, o.flag, o.short, o.flag, _q("[%s]%s" % (h, action)))
    return _q("%s[%s]%s" % (o.flag, h, action))


def _zsh_action(a):
    if a.kind == "host":
        return "_deckhand_hosts"
    if a.kind == "file":
        return '_files -g "*.(%s)"' % "|".join(a.globs) if a.globs else "_files"
    if a.kind == "script":
        return "_deckhand_scripts"
    if a.kind == "staging":
        return "_deckhand_staging"
    if a.kind == "choice":
        return "(%s)" % " ".join(a.choices)
    if a.kind == "command":
        return "(%s)" % " ".join(c.name for c in COMMANDS_SPEC)
    return " "


# ============================================================================ PowerShell
def _powershell():
    def ps_list(items):
        return ", ".join("'%s'" % i.replace("'", "''") for i in items) or "@()"
    names = [c.name for c in COMMANDS_SPEC] + list(ALIASES)
    values = []
    for kind, expr in (("fleet", "'unassigned'"), ("host", "$hosts")):
        flags = sorted({o.flag for c in COMMANDS_SPEC for o in c.opts if o.value == kind})
        if flags:
            values.append("        { $_ -in %s } { %s; break }" % (ps_list(flags), expr))
    for c in COMMANDS_SPEC:
        for o in c.opts:
            if o.value == "choice":
                values.append("        { $_ -eq '%s' -and $cmd -eq '%s' } { %s; break }" % (o.flag, c.name, ps_list(o.choices)))
    cmds = []
    for c in COMMANDS_SPEC:
        opts = ps_list(_words(c))
        arms = []
        for i, a in enumerate(c.args, start=2):
            arms.append("if ($pos -eq %d) { %s }" % (i, _ps_arg(a, opts)))
        body = " else".join(arms) + (" else { %s }" % opts if arms else opts)
        cmds.append("                    { $_ -in %s } { %s }" % (ps_list((c.name,) + c.aliases), body))
    return """# PowerShell completion for deckhand (generated from deckhand's command list). Add to your $PROFILE:
#   deckhand completion powershell | Out-String | Invoke-Expression
Register-ArgumentCompleter -Native -CommandName deckhand, deckhand.exe -ScriptBlock {
    param($wordToComplete, $commandAst, $cursorPosition)
    $cmds = %(names)s
    $words = @($commandAst.CommandElements | ForEach-Object { $_.ToString() })
    if ($wordToComplete -ne '' -and $words.Count -gt 0) { $words = $words[0..($words.Count - 2)] }
    $cmd = if ($words.Count -gt 1) { $words[1] } else { '' }
    $prev = if ($words.Count -gt 0) { $words[-1] } else { '' }
    $valued = %(valued)s
    $pos = 1
    for ($i = 1; $i -lt $words.Count; $i++) {
        if ($words[$i].StartsWith('-')) { if ($valued -contains $words[$i]) { $i++ } } else { $pos++ }
    }

    $root = if ($env:DECKHAND_ROOT) { $env:DECKHAND_ROOT } else { Join-Path $HOME 'deckhand' }
    $cache = if ($env:DECKHAND_CACHE_DIR) { $env:DECKHAND_CACHE_DIR } else { Join-Path $root '.cache' }
    $hostFile = Join-Path $cache 'hosts'
    $hosts = if (Test-Path -LiteralPath $hostFile) { @(Get-Content -LiteralPath $hostFile | Where-Object { $_ }) } else { @() }
    $diags = {
        $d = if ($env:DECKHAND_DIAG_DIR) { $env:DECKHAND_DIAG_DIR } else { Join-Path $root 'diag' }
        Get-ChildItem -Path (Join-Path $d '*') -Include *.ps1, *.sh -File -ErrorAction SilentlyContinue |
            ForEach-Object { $_.BaseName -replace '^(Get|Test|Invoke)-', '' }
    }
    $staging = { Get-ChildItem -Path (Join-Path $root 'staging') -Directory -ErrorAction SilentlyContinue | ForEach-Object { $_.Name } }

    $items = switch ($prev) {
%(values)s
        default {
            if ($pos -le 1) { $cmds + @('-h', '--help', '--version') }
            else {
                switch ($cmd) {
%(cmds_cases)s
                }
            }
        }
    }
    $items | Where-Object { $_ -like "$wordToComplete*" } | ForEach-Object {
        [System.Management.Automation.CompletionResult]::new($_, $_, 'ParameterValue', $_)
    }
}
""" % {"names": ps_list(names), "values": "\n".join(values), "cmds_cases": "\n".join(cmds),
       "valued": ps_list(sorted({o.flag for c in COMMANDS_SPEC for o in c.opts if o.value}))}


def _ps_arg(a, opts):
    if a.kind == "host":
        return "$hosts + @(%s)" % opts
    if a.kind == "script":
        return "& $diags"
    if a.kind == "staging":
        return "& $staging"
    if a.kind == "choice":
        return ", ".join("'%s'" % x for x in a.choices)
    if a.kind == "command":
        return "$cmds"
    return opts
