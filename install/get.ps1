# deckhand one-line setup for Windows. Paste into PowerShell (a normal window, not admin):
#
#   $env:DECKHAND_REPO='https://github.com/<owner>/<repo>'; irm <raw URL of this file> | iex
#
# 1. git: installs Git for Windows with winget if it's missing (asks first)
# 2. gets deckhand: clones DECKHAND_REPO to %USERPROFILE%\deckhand, or updates that clone
# 3. runs install\Install-Deckhand.ps1 (Python if needed, pipx, deckhand, tab completion)
# 4. offers to start the step-by-step setup: deckhand login (with --from $env:DECKHAND_TEAM,
#    a team settings file, when that is set)
#
# Run as a file inside a clone (powershell -File ...\install\get.ps1), it updates and installs
# that clone, no DECKHAND_REPO needed. DECKHAND_DIR picks another folder. DECKHAND_SUBDIR is the deckhand folder inside the repo,
# for a repo that holds deckhand in a subfolder. Every step says what it does; a step that
# fails stops with the reason.
& {
    $ErrorActionPreference = 'Continue'
    function Say($t) { Write-Host "==> $t" -ForegroundColor Cyan }
    function Ok($t)  { Write-Host "  ok $t" -ForegroundColor Green }
    function Fail($t, $hint) {
        Write-Host "  x  $t" -ForegroundColor Red
        if ($hint) { Write-Host "     $hint" }
        throw "deckhand setup stopped."
    }
    function Ask($q) { return ((Read-Host "$q [y/N]") -match '^(y|yes)$') }
    function Update-Path {
        $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
    }

    $repo = $env:DECKHAND_REPO
    $selfPkg = $null
    $dir = if ($env:DECKHAND_DIR) { $env:DECKHAND_DIR } else { Join-Path $HOME 'deckhand' }
    if (-not $repo -and $PSScriptRoot) {
        # Run as a file from inside a clone: update and install that clone.
        $top = (git -C $PSScriptRoot rev-parse --show-toplevel 2>$null)
        if ($LASTEXITCODE -eq 0 -and $top) {
            $dir = (Resolve-Path $top.Trim()).Path
            $repo = (git -C $dir remote get-url origin 2>$null)
            $selfPkg = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
            $env:DECKHAND_SUBDIR = $selfPkg.Substring($dir.Length).TrimStart('\', '/')
        }
    }
    if (-not $repo) { Fail "Which repo should deckhand come from?" "Set it first:  `$env:DECKHAND_REPO='https://github.com/<owner>/<repo>'" }
    $sub = if ($env:DECKHAND_SUBDIR) { $env:DECKHAND_SUBDIR } else { '' }

    Say "1/4 git"
    if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
        Write-Host "  git is needed to get deckhand and to keep it up to date."
        if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
            Fail "git is not installed, and winget is not available to install it." "Install Git for Windows (Company Portal / Software Center or https://git-scm.com), then paste the line again."
        }
        if (-not (Ask "  Install Git for Windows with winget? (Windows may ask for approval)")) { Fail "Stopped. Nothing was installed." }
        winget install --exact --id Git.Git --source winget --accept-package-agreements --accept-source-agreements
        if ($LASTEXITCODE -ne 0) { Fail "winget could not install git (exit $LASTEXITCODE)." "Install Git for Windows yourself, then paste the line again." }
        Update-Path
        if (-not (Get-Command git -ErrorAction SilentlyContinue)) { Fail "git was installed but this window can't see it yet." "Open a new PowerShell window and paste the line again." }
    }
    Ok (git --version)

    Say "2/4 deckhand from $repo"
    if ($selfPkg) {
        Ok "using this clone: $dir (update it with git pull)"
    } elseif (Test-Path (Join-Path $dir '.git')) {
        git -C $dir pull --ff-only
        if ($LASTEXITCODE -ne 0) { Fail "Could not update $dir (git pull failed, see above)." "Fix the clone (git status) or move it away, then paste the line again." }
        Ok "updated $dir"
    } elseif (Test-Path $dir) {
        Fail "$dir already exists and is not a git clone." "Move or rename it, or set `$env:DECKHAND_DIR to another folder."
    } else {
        Write-Host "  A private repo opens a GitHub sign-in."
        git clone $repo $dir
        if ($LASTEXITCODE -ne 0) { Fail "git clone failed (see above)." "Check the repo URL and that your GitHub account can see it." }
        Ok "cloned into $dir"
    }
    $pkg = if ($sub) { Join-Path $dir $sub } else { $dir }
    $installer = Join-Path $pkg 'install\Install-Deckhand.ps1'
    if (-not (Test-Path $installer)) { Fail "$installer is not there." "Is DECKHAND_REPO (and DECKHAND_SUBDIR) right?" }

    Say "3/4 Install"
    $env:DECKHAND_BIN_OUT = Join-Path $env:TEMP "deckhand-bin-$PID.txt"
    try {
        powershell -NoProfile -ExecutionPolicy Bypass -File $installer
        if ($LASTEXITCODE -ne 0) { Fail "The installer stopped (see above)." }
        $bin = (Get-Content -Raw $env:DECKHAND_BIN_OUT -ErrorAction SilentlyContinue)
    } finally {
        Remove-Item $env:DECKHAND_BIN_OUT -ErrorAction SilentlyContinue
        Remove-Item Env:\DECKHAND_BIN_OUT
    }
    $bin = if ($bin) { $bin.Trim() } else { '' }
    if (-not $bin -or -not (Test-Path $bin)) { Fail "The installer finished but did not say where deckhand is." "Open a new PowerShell window and run: deckhand login" }

    Say "4/4 Setup"
    $loginArgs = @('login')
    if ($env:DECKHAND_TEAM) {
        if (-not (Test-Path $env:DECKHAND_TEAM)) { Fail "Team settings file $env:DECKHAND_TEAM is not there." }
        $loginArgs += @('--from', (Resolve-Path $env:DECKHAND_TEAM).Path)
    }
    if (Ask "  Start the step-by-step setup (deckhand $($loginArgs -join ' ')) now?") {
        & $bin @loginArgs
    } else {
        Write-Host "  Later, in a new PowerShell window:  deckhand $($loginArgs -join ' ')"
    }
    Write-Host ""
    Write-Host "Done. Update any time with:  git -C `"$dir`" pull" -ForegroundColor Green
}
