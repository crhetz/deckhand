"""PowerShell's own parser, run on this computer, on a script's text: it lists every command, method
call, file redirect, function and assignment in the script. It parses only; nothing in the script
runs (Parser.ParseInput builds the syntax tree and stops). Used by the read-only check (readonly.py).

pwsh is used when it is installed; on Windows, Windows PowerShell (powershell.exe) also has the parser.
No PowerShell at all: parse() returns None and the caller says the check ran without the parser."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import subprocess

TIMEOUT = 30

# Reads the script as base64 on stdin (so no quoting or encoding can change it), parses it, prints JSON.
_WALK = r"""
$ErrorActionPreference = 'Stop'
$src = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String([Console]::In.ReadToEnd().Trim()))
$tok = $null; $err = $null
$ast = [System.Management.Automation.Language.Parser]::ParseInput($src, [ref]$tok, [ref]$err)
$L = 'System.Management.Automation.Language.'
function T($a) { if ($null -eq $a) { '' } else { $a.Extent.Text } }
$cmds = New-Object System.Collections.ArrayList; $meths = New-Object System.Collections.ArrayList
$reds = New-Object System.Collections.ArrayList; $asg = New-Object System.Collections.ArrayList
$fns = New-Object System.Collections.ArrayList; $errs = New-Object System.Collections.ArrayList; $pars = New-Object System.Collections.ArrayList
foreach ($e in $err) { [void]$errs.Add(@{ line = $e.Extent.StartLineNumber; msg = $e.Message }) }
foreach ($a in $ast.FindAll({ $true }, $true)) {
  $n = $a.GetType().Name
  if ($n -eq 'CommandAst') {
    $els = @($a.CommandElements)
    $args_ = @(); $kinds = @()
    for ($i = 1; $i -lt $els.Count; $i++) { $args_ += (T $els[$i]); $kinds += $els[$i].GetType().Name }
    [void]$cmds.Add(@{ line = $a.Extent.StartLineNumber; name = $a.GetCommandName(); op = $a.InvocationOperator.ToString();
      first = $els[0].GetType().Name; first_text = (T $els[0]); args = $args_; arg_kinds = $kinds })
  } elseif ($n -eq 'InvokeMemberExpressionAst' -or $n -eq 'BaseCtorInvokeMemberExpressionAst') {
    $ty = ''
    if ($a.Expression -is ($L + 'TypeExpressionAst' -as [type])) { $ty = $a.Expression.TypeName.FullName }
    $mname = if ($a.Member -is ($L + 'StringConstantExpressionAst' -as [type])) { $a.Member.Value } else { $null }
    [void]$meths.Add(@{ line = $a.Extent.StartLineNumber; name = $mname; member_text = (T $a.Member); static = [bool]$a.Static;
      type = $ty; target = (T $a.Expression); args = @($a.Arguments | ForEach-Object { T $_ }) })
  } elseif ($n -eq 'FileRedirectionAst') {
    [void]$reds.Add(@{ line = $a.Extent.StartLineNumber; target = (T $a.Location); append = [bool]$a.Append })
  } elseif ($n -eq 'FunctionDefinitionAst') {
    [void]$fns.Add($a.Name)
  } elseif ($n -eq 'AssignmentStatementAst') {
    $r = $a.Right
    $rk = if ($r -is ($L + 'CommandExpressionAst' -as [type])) { $r.Expression.GetType().Name } else { $r.GetType().Name }
    $rt = T $r; if ($rt.Length -gt 200) { $rt = $rt.Substring(0, 200) }
    [void]$asg.Add(@{ line = $a.Extent.StartLineNumber; left = (T $a.Left); right_kind = $rk; right = $rt })
  } elseif ($n -eq 'ParameterAst') {
    [void]$pars.Add(@{ name = $a.Name.VariablePath.UserPath; type = $a.StaticType.FullName })
  }
}
@{ errors = @($errs); commands = @($cmds); methods = @($meths); redirects = @($reds); functions = @($fns); assigns = @($asg); params = @($pars);
   ps = $PSVersionTable.PSVersion.ToString() } | ConvertTo-Json -Depth 6 -Compress
"""

_cache = {}


def exe():
    """The PowerShell to parse with, or None."""
    return shutil.which("pwsh") or (shutil.which("powershell") if os.name == "nt" else None)


def parse(text):
    """The script's syntax facts as a dict (commands, methods, redirects, functions, assigns, errors),
    or None when no PowerShell is installed. Raises RuntimeError when PowerShell fails to answer."""
    ps = exe()
    if not ps:
        return None
    key = hashlib.sha256(text.encode("utf-8")).hexdigest()
    if key in _cache:
        return _cache[key]
    enc = base64.b64encode(_WALK.encode("utf-16-le")).decode()
    try:
        out = _ask(ps, enc, text)
    except RuntimeError:   # PowerShell now and then crashes while starting on a busy computer; once more, then it counts
        out = _ask(ps, enc, text)
    for k in ("errors", "commands", "methods", "redirects", "functions", "assigns", "params"):   # one item can arrive as a bare object
        v = out.get(k)
        out[k] = [] if v is None else v if isinstance(v, list) else [v]
    for c in out["commands"]:
        for k in ("args", "arg_kinds"):
            v = c.get(k)
            c[k] = [] if v is None else v if isinstance(v, list) else [v]
    for m in out["methods"]:
        v = m.get("args")
        m["args"] = [] if v is None else v if isinstance(v, list) else [v]
    _cache[key] = out
    return out


def _ask(ps, enc, text):
    try:
        p = subprocess.run([ps, "-NoProfile", "-NonInteractive", "-EncodedCommand", enc],
                           input=base64.b64encode(text.encode("utf-8")).decode(), capture_output=True, text=True,
                           timeout=TIMEOUT, env=_env())
    except (OSError, subprocess.TimeoutExpired) as e:
        raise RuntimeError("PowerShell's parser did not answer (%s)" % e.__class__.__name__) from e
    if p.returncode != 0:
        raise RuntimeError("PowerShell's parser failed: %s" % (p.stderr.strip().splitlines() or ["exit %d" % p.returncode])[-1])
    try:
        out = json.loads(p.stdout)
    except ValueError as e:
        raise RuntimeError("PowerShell's parser sent something that is not JSON (%d characters, starting %r%s)" % (
            len(p.stdout), p.stdout[:60], "; it said: %s" % p.stderr.strip()[:200] if p.stderr.strip() else "")) from e
    return out


def _env():
    env = dict(os.environ)
    env["POWERSHELL_TELEMETRY_OPTOUT"] = "1"
    env["POWERSHELL_UPDATECHECK"] = "Off"
    return env
