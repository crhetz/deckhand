"""Is a script read-only? The one rule behind `run --list`'s Kind column and whether `run` asks.

A script counts as read-only only when ALL hold:
  1. a comment in it says so ("read-only" or "readonly"),
  2. its code (comments left out) uses none of the commands below that change a PC (the 2.6 text rules), and
  3. everything it calls is on the allow-list (allowlist.py, data/readonly-allow.json). PowerShell is read
     by PowerShell's own parser (psparse.py); with no PowerShell on this computer, step 3 can't be done,
     so no .ps1 counts as read-only and run asks.

It reads the script; it never runs it. It errs towards "changes PC": a script that writes even a temp
file is not read-only here. The reasons it gives name the line, so the author can see why.
"""
from __future__ import annotations

import re

from . import allowlist, psparse

# PowerShell verbs whose cmdlets change something, and the harmless cmdlets with those verbs.
_PS_VERBS = ("Set|Remove|Clear|Rename|Move|Copy|Restart|Stop|Start|Install|Uninstall|Enable|Disable|Register|"
             "Unregister|Suspend|Resume|Reset|Repair|Update|Unblock|Initialize|Mount|Dismount|Add|New|"
             "Grant|Revoke|Lock|Unlock|Protect|Unprotect|Publish|Out|Export|Import|Write|Invoke|Send|Push|Pop|Save|Sync|Tee|Edit")
_PS_SAFE = {
    "set-strictmode", "set-location", "set-variable", "set-psdebug", "remove-variable",
    "clear-host", "start-sleep", "start-job", "stop-job", "remove-job", "new-object", "new-timespan", "new-variable",
    "add-type", "add-member", "out-string", "out-null", "import-module", "import-csv", "export-modulemember",
    "write-output", "write-host", "write-verbose", "write-warning", "write-error", "write-information",
    "write-debug", "write-progress", "push-location", "pop-location",
    "update-typedata", "update-formatdata", "invoke-webrequest", "invoke-restmethod",
}
_PS_CMDLET = re.compile(r"\b((?:%s)-[A-Za-z][A-Za-z0-9]*)\b" % _PS_VERBS, re.I)
_PS_OTHER = [
    (re.compile(r"\[(?:System\.)?IO\.(?:File|Directory)\]::(?:Write|Append|Delete|Move|Copy|Create|Replace)\w*", re.I), ".NET file write"),
    (re.compile(r"\.(?:SetValue|DeleteValue|DeleteSubKey\w*|CreateSubKey)\s*\(", re.I), "registry write"),
    (re.compile(r"\b(?:Invoke-WebRequest|iwr|curl|wget)\b[^\n]*-OutFile\b", re.I), "download to a file"),
    (re.compile(r"(?<![0-9&$])>>?\s*(?!\s*\$null\b)(?![&$])[\"']?[A-Za-z0-9_.:\\/~$-]", re.I), "redirect to a file"),
    # Code built from text can't be read here, so it never counts as read-only.
    (re.compile(r"\b(?:iex|Invoke-Expression)\b|\[scriptblock\]::Create|\.InvokeScript\s*\(", re.I), "runs code from text"),
    (re.compile(r"\bcmd(?:\.exe)?\b[^\n]*\s/[ck]\b", re.I), "cmd /c"),
    (re.compile(r"\b(?:powershell|pwsh)(?:\.exe)?\b[^\n]*\s-(?:c|command|e|ec|enc|encodedcommand|f|file)\b", re.I), "nested PowerShell"),
    # Aliases at the start of a command (not a hashtable key such as `Start = $t`).
    (re.compile(r"(?:^|[;|{(]|&&|\|\|)\s*(?:ri|rm|del|erase|rd|rmdir|mv|move|mi|cp|copy|cpi|kill|spps|sasv|spsv|ni|md|mkdir|"
                r"sc|si|sp|rp|rni|ren|clc|cli|clp|ac|epcsv|start|saps|tee|rjb|sajb)(?![\w-])(?!\s*=)", re.I), "alias that changes the PC"),
    # Methods that change a PC (Stream.CopyTo and Stopwatch Start/Stop are harmless, so they are not here).
    (re.compile(r"\.(?:Delete|Kill|MoveTo|Encrypt|Decrypt|SetAccessControl|Terminate|Reboot|Win32Shutdown|Put|"
                r"InvokeMethod|Uninstall|SetPowerState)\s*\(", re.I), ".NET or WMI method that changes the PC"),
]
# `& 'C:\...\tool.exe' args`: the quoted part is blanked with the other strings, so the command it
# names is checked on its own, with the rest of its line. (`& $scriptblock` runs code that is in the
# script and checked already.)
_CALL_LIT = re.compile(r"(?:^|[;|{(=]|\bthen\b)\s*[&.]\s*(['\"])(.*?)\1([^\n;|]*)", re.I)
# Programs that change a PC when given these words (Windows and macOS/Linux).
_NATIVE = [
    (re.compile(r"\bFormat-Volume\b|\bformat(?:\.com)?\s+[a-z]:", re.I), "format a disk"),
    (re.compile(r"\breg(?:\.exe)?\s+(?:add|delete|import|copy|restore|load|unload)\b", re.I), "reg add/delete"),
    (re.compile(r"\bschtasks(?:\.exe)?\s+/(?:create|delete|run|change|end)\b", re.I), "schtasks change"),
    (re.compile(r"\bsc(?:\.exe)?\s+(?:config|stop|start|delete|create|failure)\b", re.I), "sc change"),
    (re.compile(r"\bnet(?:\.exe)?\s+(?:stop|start|user|localgroup|use)\b", re.I), "net change"),
    (re.compile(r"\b(?:msiexec|shutdown|wusa|bcdedit|diskpart|cipher|takeown|icacls)(?:\.exe)?\b", re.I), "system tool"),
    (re.compile(r"\bmanage-bde(?:\.exe)?\s+-(?:on|off|lock|unlock|pause|resume|protectors\s+-(?:add|delete|disable))\b", re.I), "BitLocker change"),
    (re.compile(r"\bdism(?:\.exe)?\b[^\n]*/(?:enable|disable|add|remove|cleanup|set|apply)", re.I), "DISM change"),
    (re.compile(r"\b(?:gpupdate|dsregcmd(?:\.exe)?\s+/(?:join|leave|forcerecovery|cleanupaccounts)|wmic\b[^\n]*\b(?:call|delete|set))\b", re.I), "system change"),
]
# Where a shell command starts: line start, after ; & | ( { ` $( or a keyword such as then/do, or after
# sudo/xargs/env/nohup/time/command and their options.
_SH_AT = (r"(?:^|[;&|({`]|\$\(|\b(?:then|do|else|elif|if|while|until|xargs|sudo|env|nohup|time|command|builtin)\b)"
          r"\s*(?:-\S+\s+)*")
_SH = [
    (re.compile(_SH_AT + r"(?:rm|rmdir|mv|cp|chmod|chown|chflags|ln|touch|mkdir|tee|kill|killall|pkill|"
                r"reboot|shutdown|halt|softwareupdate|installer|dd|truncate|unzip|ditto|rsync|install|crontab|nvram|"
                r"csrutil|sysadminctl|jamf)\b", re.M), "changes files or processes"),
    (re.compile(_SH_AT + r"(?:eval|exec|source|osascript)\b|" + _SH_AT + r"\.\s+\S|"
                r"\b(?:ba|z|k|da)?sh\s+(?:-\w+\s+)*-\w*c\b|\b(?:python[0-9.]*|perl|ruby|node|php)\s+(?:-\w+\s+)*-[ce]\b", re.M),
     "runs code it can't read (eval, sh -c, osascript, python -c...)"),
    (re.compile(r"\bfind\b[^\n;|]*\s-(?:delete|exec|execdir|ok|fprint\w*)\b|\b(?:sed|perl)\s+(?:-\w+\s+)*-\w*i"), "find -delete/-exec or in-place edit"),
    (re.compile(r"\bcurl\b[^\n;|]*\s(?:-\w*[oO]\w*|--output|--remote-name)\b|\bwget\b"), "download to a file"),
    (re.compile(r"\b(?:diskutil\s+(?:erase\w*|unmount\w*|eject|partition\w*|apfs\s+(?:delete|add|resize|encrypt|decrypt)\w*|"
                r"repair\w*|mount\w*|rename)|tmutil\s+(?:delete|disable|enable|start\w*|stop\w*|set\w*|add\w*|remove\w*)|"
                r"security\s+(?:add|delete|import|set|create|unlock|lock)-|dseditgroup\s+-o\s+edit|log\s+erase|"
                r"systemsetup\s+-set|kextload|kextunload|chsh|passwd)\b"), "system change"),
    (re.compile(r"\bdefaults\s+(?:write|delete|import)\b"), "defaults write"),
    (re.compile(r"\blaunchctl\s+(?:load|unload|bootstrap|bootout|kickstart|enable|disable|kill|remove)\b"), "launchctl change"),
    (re.compile(r"\bsystemctl\s+(?:start|stop|restart|reload|enable|disable|mask|unmask|kill)\b"), "systemctl change"),
    (re.compile(r"\b(?:profiles\s+(?:remove|install|renew)|dscl\s+\.\s+-(?:create|delete|append|passwd)|"
                r"pkgutil\s+--forget|fdesetup\s+(?:enable|disable|changerecovery|add|remove)|"
                r"scutil\s+--set|networksetup\s+-set|pmset\s+-?[a-z]|spctl\s+--(?:add|remove|master))"), "system change"),
    (re.compile(r"(?<![0-9&])>>?\s*(?!/dev/null\b)(?!&)[\"']?[A-Za-z0-9_.~$/-]"), "redirect to a file"),
]
NO_PS = "there is no PowerShell on this computer to check it with (install pwsh)"
_MARK = re.compile(r"read-?only", re.I)
_FUNC = re.compile(r"^\s*function\s+(?:(?:global|script|local):)?([A-Za-z][\w-]*)", re.I | re.M)


_METHOD_CALL = re.compile(r"\bInvoke-(?:Cim|Wmi)Method\b", re.I)


def _get_methods(raw):
    """For each Invoke-CimMethod/Invoke-WmiMethod on a line, in order: does that one call (up to the
    next ; or |) call a Get... method? One Get call never clears another call on the same line."""
    out = []
    for m in _METHOD_CALL.finditer(raw):
        seg = re.split(r"[;|]", raw[m.end():], maxsplit=1)[0]
        name = re.search(r"-(?:MethodName|Name)\s+['\"]?(\w+)", seg, re.I)
        out.append(bool(name and name.group(1).lower().startswith("get")))
    return out


def _called(raw):
    """[(what & runs, rest of the line)] for each `& 'literal'` or `. "literal"` on a line."""
    return [(m.group(2).replace("`", "").replace("/", "\\").split("\\")[-1], m.group(3)) for m in _CALL_LIT.finditer(raw)]


def _split_ps(text):
    """(comments, code) of a PowerShell script: <# ... #> blocks and # to end of line are comments."""
    comments = []

    def block(m):
        comments.append(m.group(0))
        return "\n" * m.group(0).count("\n")
    code = re.sub(r"<#.*?#>", block, text, flags=re.S)
    code = re.sub(r"@([\"']).*?^\1@", lambda m: "''" + "\n" * m.group(0).count("\n"), code, flags=re.S | re.M)  # here-strings
    lines = []
    for ln in code.split("\n"):
        i = _hash_at(ln)
        if i >= 0:
            comments.append(ln[i:])
            ln = ln[:i]
        lines.append(ln)
    return "\n".join(comments), lines


def _split_sh(text):
    comments, lines = [], []
    for ln in text.split("\n"):
        i = _hash_at(ln, sh=True)
        if i >= 0:
            comments.append(ln[i:])
            ln = ln[:i]
        lines.append(ln)
    return "\n".join(comments), lines


def _hash_at(ln, sh=False):
    """Where a # comment starts on a line, skipping # inside quotes (and $# / ${#x} in shell)."""
    q = ""
    for i, c in enumerate(ln):
        if q:
            if c == q:
                q = ""
        elif c in "'\"":
            q = c
        elif c == "#":
            if sh and i and ln[i - 1] in "${":
                continue
            if sh and i and not ln[i - 1].isspace():
                continue
            return i
    return -1


def _strip_strings(ln):
    """A code line with its quoted text blanked, so words inside messages don't count."""
    return re.sub(r"'[^']*'|\"[^\"]*\"", "''", ln)


def check(text, kind):
    """kind: "ps1" or "sh". Returns (read_only, reasons). reasons say why it is not read-only."""
    ok, reasons, _ = check_full(text, kind)
    return ok, reasons


def check_full(text, kind):
    """(read_only, reasons, how): how says what checked it, for the card, the log and lint."""
    _, rules = _text_rules(text, kind)
    if kind == "ps1":
        try:
            parsed = psparse.parse(text)
        except RuntimeError as e:
            return False, rules + [str(e) + "; not counted as read-only"], "PowerShell's parser (it failed)"
        if parsed is None:
            return False, rules + [NO_PS], "the text rules only: no PowerShell on this computer to parse it"
        allow = allowlist.check_ps(parsed)
        how = "PowerShell %s's parser, the allow-list and the text rules" % parsed.get("ps", "")
    else:
        allow = allowlist.check_sh(text)
        how = "the shell reader, the allow-list and the text rules"
    reasons = rules + [r for r in allow if not any(r == x or r.startswith(x + " ") for x in rules)]   # the same call, said once
    return not reasons, reasons, how


def _text_rules(text, kind):
    """The 2.6 block-list: (passes, reasons)."""
    ps = kind == "ps1"
    comments, lines = (_split_ps if ps else _split_sh)(text)
    reasons = []
    own = {m.group(1).lower() for m in _FUNC.finditer(text)} if ps else set()   # the script's own functions
    if not _MARK.search(comments):
        reasons.append("no comment in it says read-only")
    rules = (_PS_OTHER + _NATIVE) if ps else _SH
    for n, raw in enumerate(lines, 1):
        ln = _strip_strings(raw)
        if not ln.strip():
            continue
        if ps:
            gets = _get_methods(raw)
            for m in _PS_CMDLET.finditer(ln):
                name = m.group(1).lower()
                if name.endswith("method") and _METHOD_CALL.fullmatch(m.group(1)):
                    if gets and gets.pop(0):
                        continue
                if not (name in _PS_SAFE or name in own):
                    reasons.append("line %d: %s" % (n, m.group(1)))
            for what, rest in _called(raw):
                for c in _PS_CMDLET.finditer(what + rest):
                    if c.group(1).lower() not in _PS_SAFE:
                        reasons.append("line %d: & runs %s" % (n, c.group(1)))
                for rx, why in _NATIVE:
                    if rx.search(what + rest):
                        reasons.append("line %d: & runs a %s" % (n, why))
        for rx, what in rules:
            if rx.search(ln):
                reasons.append("line %d: %s" % (n, what))
    return not reasons, reasons


def kind_of(name):
    return "ps1" if name.lower().endswith(".ps1") else "sh"
