"""Is a script read-only? The one rule behind `run --list`'s Kind column and `run --yes`.

A script counts as read-only only when BOTH hold:
  1. a comment in it says so ("read-only" or "readonly"), and
  2. its code (comments left out) uses none of the commands below that change a PC.

It is a careful guess from the text, not proof: it reads the script, it does not run it. It errs
towards "changes PC": a script that writes even a temp file is not read-only here. The reasons
it gives name the line, so the author can see why.
"""
from __future__ import annotations

import re

# PowerShell verbs whose cmdlets change something, and the harmless cmdlets with those verbs.
_PS_VERBS = ("Set|Remove|Clear|Rename|Move|Copy|Restart|Stop|Start|Install|Uninstall|Enable|Disable|Register|"
             "Unregister|Suspend|Resume|Reset|Repair|Update|Unblock|Initialize|Mount|Dismount|Add|New|"
             "Grant|Revoke|Lock|Unlock|Protect|Unprotect|Publish|Out|Export|Import|Write|Invoke|Send|Push|Pop|Save|Sync")
_PS_SAFE = {
    "set-strictmode", "set-location", "set-variable", "set-psdebug", "remove-variable",
    "clear-host", "start-sleep", "start-job", "stop-job", "remove-job", "new-object", "new-timespan", "new-variable",
    "add-type", "add-member", "out-string", "out-null", "import-module", "import-csv", "export-modulemember",
    "write-output", "write-host", "write-verbose", "write-warning", "write-error", "write-information",
    "write-debug", "write-progress", "push-location", "pop-location", "invoke-command", "invoke-expression",
    "update-typedata", "update-formatdata", "invoke-webrequest", "invoke-restmethod",
}
_PS_CMDLET = re.compile(r"\b((?:%s)-[A-Za-z][A-Za-z0-9]*)\b" % _PS_VERBS, re.I)
_PS_OTHER = [
    (re.compile(r"\[(?:System\.)?IO\.(?:File|Directory)\]::(?:Write|Append|Delete|Move|Copy|Create|Replace)\w*", re.I), ".NET file write"),
    (re.compile(r"\.(?:SetValue|DeleteValue|DeleteSubKey\w*|CreateSubKey)\s*\(", re.I), "registry write"),
    (re.compile(r"\b(?:Invoke-WebRequest|iwr|curl|wget)\b[^\n]*-OutFile\b", re.I), "download to a file"),
    (re.compile(r"(?<![0-9&$])>>?\s*(?!\s*\$null\b)(?![&$])[\"']?[A-Za-z0-9_.:\\/~$-]", re.I), "redirect to a file"),
]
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
_SH = [
    (re.compile(r"(?:^|[;&|]\s*|\bsudo\s+)(?:rm|rmdir|mv|cp|chmod|chown|chflags|ln|touch|mkdir|tee|kill|killall|pkill|"
                r"reboot|shutdown|halt|softwareupdate|installer|dd|truncate)\b", re.M), "changes files or processes"),
    (re.compile(r"\bdefaults\s+(?:write|delete|import)\b"), "defaults write"),
    (re.compile(r"\blaunchctl\s+(?:load|unload|bootstrap|bootout|kickstart|enable|disable|kill|remove)\b"), "launchctl change"),
    (re.compile(r"\bsystemctl\s+(?:start|stop|restart|reload|enable|disable|mask|unmask|kill)\b"), "systemctl change"),
    (re.compile(r"\b(?:profiles\s+(?:remove|install|renew)|dscl\s+\.\s+-(?:create|delete|append|passwd)|"
                r"pkgutil\s+--forget|fdesetup\s+(?:enable|disable|changerecovery|add|remove)|"
                r"scutil\s+--set|networksetup\s+-set|pmset\s+-?[a-z]|spctl\s+--(?:add|remove|master))"), "system change"),
    (re.compile(r"(?<![0-9&])>>?\s*(?!/dev/null\b)(?!&)[\"']?[A-Za-z0-9_.~$/-]"), "redirect to a file"),
]
_MARK = re.compile(r"read-?only", re.I)
_FUNC = re.compile(r"^\s*function\s+(?:(?:global|script|local):)?([A-Za-z][\w-]*)", re.I | re.M)
_GET_METHOD = re.compile(r"\bInvoke-(?:Cim|Wmi)Method\b[^\n]*-(?:MethodName|Name)\s+['\"]?Get", re.I)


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
            for m in _PS_CMDLET.finditer(ln):
                name = m.group(1).lower()
                if not (name in _PS_SAFE or name in own or (name.endswith("method") and _GET_METHOD.search(raw))):
                    reasons.append("line %d: %s" % (n, m.group(1)))
        for rx, what in rules:
            if rx.search(ln):
                reasons.append("line %d: %s" % (n, what))
    return not reasons, reasons


def kind_of(name):
    return "ps1" if name.lower().endswith(".ps1") else "sh"
