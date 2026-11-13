<#
.SYNOPSIS
  Lints PowerShell scripts headed for Fleet. deckhand preflight runs it; a repo's
  GitHub Action can run the same file.

.DESCRIPTION
  For each file:
    1. Parses it with the PowerShell parser. Any parse error = ERROR.
    2. Non-ASCII characters in a file without a UTF-8 BOM. Fleet runs Windows
       scripts with Windows PowerShell 5.1, which reads a BOM-less file as
       ANSI: an em dash or curly quote in code turns into other characters
       (a curly quote can even end a string early). In code = ERROR,
       only in comments = WARNING.
    3. PSScriptAnalyzer (if installed): Error-severity findings = ERROR,
       Warning-severity findings are listed but do not fail.

  Exit codes: 0 clean (warnings allowed), 1 errors found,
  3 PSScriptAnalyzer not installed (steps 1 and 2 still ran and passed);
  with -RequireAnalyzer (the GitHub Action) that is exit 1 instead.

.EXAMPLE
  pwsh -NoProfile -File ps-lint.ps1 a.ps1 'b c.ps1'
#>
[CmdletBinding()]
param(
    # Positional so it works with pwsh -File (which cannot pass arrays):
    #   pwsh -File ps-lint.ps1 [-RequireAnalyzer] a.ps1 'b c.ps1' ...
    [Parameter(Mandatory, Position = 0, ValueFromRemainingArguments)][string[]]$Path,
    [switch]$RequireAnalyzer
)

$ErrorActionPreference = 'Stop'
$errors = 0
$warnings = 0

# Rules that only make noise for Fleet scripts (Write-Host goes to Fleet's
# script output, which is what we want; scripts are not modules).
$excludeRules = @(
    'PSAvoidUsingWriteHost',
    'PSUseShouldProcessForStateChangingFunctions',
    'PSUseSingularNouns',
    'PSUseBOMForUnicodeEncodedFile',   # covered by check 2 with a clearer message
    'PSReviewUnusedParameter'
)

$analyzer = Get-Module -ListAvailable -Name PSScriptAnalyzer | Sort-Object Version -Descending | Select-Object -First 1
if ($analyzer) { Import-Module $analyzer -ErrorAction Stop }

function Write-Finding([string]$Level, [string]$File, [int]$Line, [string]$Text) {
    $where = if ($Line -gt 0) { "${File}:$Line" } else { $File }
    Write-Output ("   {0}: {1}  {2}" -f $Level, $where, $Text)
    # GitHub Actions annotation, shown on the PR's Files tab.
    if ($env:GITHUB_ACTIONS -eq 'true') {
        $kind = if ($Level -eq 'ERROR') { 'error' } else { 'warning' }
        Write-Output ("::{0} file={1},line={2}::{3}" -f $kind, $File, [Math]::Max($Line, 1), $Text)
    }
}

foreach ($file in $Path) {
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { continue }
    $full = (Resolve-Path -LiteralPath $file).Path

    # 1. Parse.
    $tokens = $null; $parseErrors = $null
    [void][System.Management.Automation.Language.Parser]::ParseFile($full, [ref]$tokens, [ref]$parseErrors)
    foreach ($e in $parseErrors) {
        Write-Finding 'ERROR' $file $e.Extent.StartLineNumber ("does not parse: " + $e.Message)
        $errors++
    }

    # 2. Non-ASCII without a BOM.
    $bytes = [System.IO.File]::ReadAllBytes($full)
    $hasBom = $bytes.Length -ge 3 -and $bytes[0] -eq 0xEF -and $bytes[1] -eq 0xBB -and $bytes[2] -eq 0xBF
    if (-not $hasBom -and ($bytes | Where-Object { $_ -gt 127 } | Select-Object -First 1)) {
        $codeHits = @()
        $commentHits = @()
        foreach ($t in $tokens) {
            if ($t.Text -match '[^\x00-\x7F]') {
                if ($t.Kind -eq 'Comment') { $commentHits += $t } else { $codeHits += $t }
            }
        }
        if ($codeHits.Count -gt 0) {
            $first = $codeHits[0]
            Write-Finding 'ERROR' $file $first.Extent.StartLineNumber ("non-ASCII character in code and no UTF-8 BOM ($($codeHits.Count) token(s)). Windows PowerShell 5.1 will misread it. Use ASCII, or save the file as UTF-8 with BOM.")
            $errors++
        } elseif ($commentHits.Count -gt 0) {
            Write-Finding 'WARNING' $file $commentHits[0].Extent.StartLineNumber ("non-ASCII characters in comments only (no UTF-8 BOM). Harmless, but ASCII is safer.")
            $warnings++
        }
    }

    # 3. PSScriptAnalyzer.
    if ($analyzer -and $parseErrors.Count -eq 0) {
        $results = Invoke-ScriptAnalyzer -Path $full -Severity Error, Warning -ExcludeRule $excludeRules
        foreach ($r in $results) {
            if ($r.Severity -eq 'Error') {
                Write-Finding 'ERROR' $file $r.Line ("$($r.RuleName): $($r.Message)")
                $errors++
            } else {
                Write-Finding 'WARNING' $file $r.Line ("$($r.RuleName): $($r.Message)")
                $warnings++
            }
        }
    }
}

$analyzerNote = if ($analyzer) { "PSScriptAnalyzer $($analyzer.Version)" } else { 'PSScriptAnalyzer NOT INSTALLED (parse and encoding checks only)' }
Write-Output ("   PowerShell: {0} file(s), {1} error(s), {2} warning(s); {3}" -f $Path.Count, $errors, $warnings, $analyzerNote)

if ($errors -gt 0) { exit 1 }
if (-not $analyzer) { if ($RequireAnalyzer) { exit 1 } else { exit 3 } }
exit 0
