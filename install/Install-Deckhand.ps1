<#
.SYNOPSIS
  Installs deckhand on Windows for the current user (no admin rights needed).

.DESCRIPTION
  1. Python 3.9 or newer: uses the one you have (py launcher or python on PATH), or
     installs Python 3.12 for your user with winget. Asks first.
  2. pipx (installs Python apps in their own folder): python -m pip install --user pipx
  3. deckhand itself, with the full-screen TUI: pipx install <wheel or git URL>[tui]
  4. Offers to add tab completion to your PowerShell profile. Asks first.
  Then: open a NEW terminal and run  deckhand login  and  deckhand doctor

  Changes nothing outside your user profile. Every step says what it does; a step that
  fails stops the script with the reason (no silent fallbacks).

.PARAMETER Source
  Optional. A deckhand folder, a deckhand-*.whl file, or a pip source such as
  git+https://github.com/<owner>/deckhand. Default: the folder this script is in (a git clone
  is installed editable, so git pull updates the tool; a downloaded ZIP is copied in).

.PARAMETER Completion
  ask (default), yes or no: add tab completion to your PowerShell profile.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\install\Install-Deckhand.ps1
#>
[CmdletBinding()]
param(
    [string]$Source,
    # ask (default), yes or no: whether to add tab completion to your PowerShell profile
    [ValidateSet('ask', 'yes', 'no')][string]$Completion = 'ask'
)

# Not 'Stop': Windows PowerShell 5.1 turns any stderr line from python/pip/winget into a
# terminating error. Every native call checks $LASTEXITCODE instead.
$ErrorActionPreference = 'Continue'
# pipx prints emoji; a cp1252 console makes Python crash on them ('charmap' codec can't encode).
$env:PYTHONUTF8 = '1'; $env:PYTHONIOENCODING = 'utf-8'
function Say($t)  { Write-Host "==> $t" -ForegroundColor Cyan }
function Ok($t)   { Write-Host "  ok $t" -ForegroundColor Green }
function Stop-Install($t, $hint) {
    Write-Host "  x  $t" -ForegroundColor Red
    if ($hint) { Write-Host "     $hint" }
    exit 1
}
function Ask($q) {
    $a = Read-Host "$q [y/N]"
    return ($a -match '^(y|yes)$')
}

# --- what to install -----------------------------------------------------------
$editable = @()
if (-not $Source) {
    # A wheel next to the script wins (that is how CI tests the built package); otherwise the
    # deckhand folder this script sits in.
    $whl = Get-ChildItem -Path $PSScriptRoot -Filter 'deckhand-*.whl' -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending | Select-Object -First 1
    $folder = Split-Path $PSScriptRoot -Parent
    if ($whl) { $Source = $whl.FullName }
    elseif (Test-Path (Join-Path $folder 'pyproject.toml')) { $Source = $folder }
    else { Stop-Install "This script is not inside a deckhand folder." "Run it from the install folder of a deckhand clone or ZIP, or pass -Source <folder, .whl or git+https URL>." }
}
if (Test-Path $Source -PathType Container) {
    # Inside a git clone (this repo, or a bigger repo that holds a deckhand folder): install
    # editable, so the tool runs from the clone and git pull updates it. A ZIP is copied in.
    $d = (Resolve-Path $Source).Path
    while ($d) {
        if (Test-Path (Join-Path $d '.git')) { $editable = @('--editable'); break }
        $d = Split-Path $d -Parent
    }
}
Say "Installing deckhand from $Source$(if ($editable) { ' (editable: git pull updates it)' })"

# --- 1. Python -----------------------------------------------------------------
Say "1/4 Python 3.9 or newer"
function Find-Python {
    foreach ($cmd in @(@('py', '-3'), @('python'))) {
        $exe = Get-Command $cmd[0] -ErrorAction SilentlyContinue
        if (-not $exe) { continue }
        # The Microsoft Store stub "python.exe" opens the Store instead of running: skip it.
        if ($exe.Source -like '*\WindowsApps\*') { continue }
        # --version, not -c "...": PowerShell 5.1 strips double quotes from native arguments.
        $probe = @($cmd | Select-Object -Skip 1) + @('--version')
        $v = (& $cmd[0] @probe 2>&1 | Out-String).Trim()
        if ($LASTEXITCODE -eq 0 -and $v -match '^Python 3\.(\d+)' -and [int]$Matches[1] -ge 9) {
            return , @($cmd + @("3.$($Matches[1])"))
        }
    }
    return $null
}
$py = Find-Python
if (-not $py) {
    Write-Host "  Python 3.9+ was not found."
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        Stop-Install "winget is not available to install Python." "Install Python 3.12 from Company Portal / Software Center or python.org, then run this again."
    }
    if (-not (Ask "  Install Python 3.12 for your user with winget?")) { Stop-Install "Stopped. Nothing was installed." }
    winget install --exact --id Python.Python.3.12 --source winget --scope user --accept-package-agreements --accept-source-agreements
    if ($LASTEXITCODE -ne 0) { Stop-Install "winget could not install Python (exit $LASTEXITCODE)." "Try: winget source update   then run this again. Or install Python 3.12 from python.org (Install for me only, tick Add python.exe to PATH)." }
    $env:Path = [Environment]::GetEnvironmentVariable('Path', 'User') + ';' + [Environment]::GetEnvironmentVariable('Path', 'Machine')
    $py = Find-Python
    if (-not $py) { Stop-Install "Python was installed but is not on PATH yet." "Open a new terminal and run this script again." }
}
$pyCmd = $py[0]; $pyArgs = @($py | Select-Object -Skip 1 | Select-Object -SkipLast 1); $pyVer = $py[-1]
Ok "Python $pyVer ($pyCmd $($pyArgs -join ' '))"

function Invoke-Py { & $pyCmd @pyArgs @args; if ($LASTEXITCODE -ne 0) { throw "python $($args -join ' ') failed with exit $LASTEXITCODE" } }

# --- 2. pipx -------------------------------------------------------------------
Say "2/4 pipx"
# A TLS-inspecting proxy signs HTTPS with its own root certificate. Windows trusts it; older pip (before
# 24.2) does not look in the Windows store and fails with CERTIFICATE_VERIFY_FAILED. Give pip
# that root for this run only (PIP_CERT, not saved), then upgrade pip, which uses the Windows store.
if (-not $env:PIP_CERT) {
    # All Windows trusted roots + intermediates, not one proxy cert: the inspecting CA can
    # be a company root, and a lone intermediate is not a trust anchor for OpenSSL.
    $certs = @(Get-ChildItem Cert:\LocalMachine\Root, Cert:\CurrentUser\Root, Cert:\LocalMachine\CA, Cert:\CurrentUser\CA -ErrorAction SilentlyContinue |
        Where-Object { $_.RawData })
    if ($certs.Count) {
        $pem = Join-Path $env:TEMP 'deckhand-windows-roots.pem'
        $certs | ForEach-Object { "-----BEGIN CERTIFICATE-----`r`n" + [Convert]::ToBase64String($_.RawData, 'InsertLineBreaks') + "`r`n-----END CERTIFICATE-----" } |
            Set-Content -Path $pem -Encoding ascii
        $env:PIP_CERT = $pem
        Ok "pip uses Windows' trusted certificates for this install ($($certs.Count) certs; covers TLS inspection)"
    }
}
& $pyCmd @pyArgs -m pip install --user --upgrade --quiet pip
if ($LASTEXITCODE -ne 0) { Stop-Install "pip could not reach pypi.org (see above)." "Behind a TLS-inspecting proxy: check that its root certificate is in Windows' trusted roots." }
& $pyCmd @pyArgs -m pipx --version *> $null
if ($LASTEXITCODE -ne 0) {
    try { Invoke-Py -m pip install --user --upgrade pipx } catch { Stop-Install "pip could not install pipx: $_" "Behind a proxy? Check that pip can reach pypi.org." }
}
try { Invoke-Py -m pipx ensurepath | Out-Null } catch { Stop-Install "pipx ensurepath failed: $_" }
Ok "pipx $(& $pyCmd @pyArgs -m pipx --version)"

# --- 3. deckhand --------------------------------------------------------------
Say "3/4 deckhand (with the TUI)"
$spec = if ((Test-Path $Source -PathType Container) -or $Source -like '*.whl') { "$Source[tui]" } else { "deckhand[tui] @ $Source" }
try { Invoke-Py -m pipx install --force @editable $spec } catch { Stop-Install "pipx could not install deckhand: $_" }
# Ask pipx where it puts apps: newer pipx versions use a different folder than ~\.local\bin.
$binDir = (& $pyCmd @pyArgs -m pipx environment --value PIPX_BIN_DIR | Select-Object -Last 1)
if ($LASTEXITCODE -ne 0 -or -not $binDir) { Stop-Install "pipx installed deckhand but would not say where (pipx environment failed)." "Run: $pyCmd $($pyArgs -join ' ') -m pipx list" }
$bin = Join-Path $binDir.Trim() 'deckhand.exe'
if (-not (Test-Path $bin)) { Stop-Install "pipx finished but $bin is not there." "Run: $pyCmd $($pyArgs -join ' ') -m pipx list" }
Ok "$(& $bin --no-color version | Select-Object -First 1) at $bin"

# --- 4. tab completion ---------------------------------------------------------
Say "4/4 Tab completion in PowerShell"
$line = 'deckhand completion powershell | Out-String | Invoke-Expression'
$profileText = if (Test-Path $PROFILE) { Get-Content -Raw $PROFILE } else { '' }
$policy = Get-ExecutionPolicy
if ($profileText -like "*$line*") {
    Ok "already in $PROFILE"
} elseif ($policy -in @('Restricted', 'AllSigned', 'Undefined')) {
    # Windows PowerShell does not run a profile under these policies; adding one would print
    # 'running scripts is disabled' in every new window.
    Write-Host "  Skipped: script execution policy is $policy, so PowerShell would not load your profile."
    Write-Host "  Tab completion for this window only:  $line"
} elseif ($Completion -eq 'yes' -or ($Completion -eq 'ask' -and (Ask "  Add tab completion to your PowerShell profile ($PROFILE)?"))) {
    New-Item -ItemType Directory -Force -Path (Split-Path $PROFILE) | Out-Null
    Add-Content -Path $PROFILE -Value "`n# deckhand tab completion`nif (Get-Command deckhand -ErrorAction SilentlyContinue) { $line }"
    Ok "added to $PROFILE"
} else {
    Write-Host "  Skipped. Add it later with:  Add-Content `$PROFILE '$line'"
}

# get.ps1 runs this as its step 3 and says what comes next: it only needs to know where deckhand is.
if ($env:DECKHAND_BIN_OUT) { Set-Content -Path $env:DECKHAND_BIN_OUT -Value $bin -Encoding utf8; exit 0 }
Write-Host ""
Write-Host "Done. Open a NEW terminal (so PATH updates), then:" -ForegroundColor Green
Write-Host "  deckhand login      # paste your Fleet API token; saved in Credential Manager"
Write-Host "  deckhand doctor     # checks token, Fleet, browser and tools"
