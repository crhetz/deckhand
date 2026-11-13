# deckhand one-line setup for Windows. Paste into PowerShell (a normal window, not admin):
#
#   $env:DECKHAND_REPO='https://github.com/<owner>/<repo>'; irm <raw URL of this file> | iex
#
# 1. git: if it's missing, installs Git for Windows for your user from its GitHub release
#    (asks first, checks the installer's signature; no admin, no winget)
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
        # Straight from Git for Windows' GitHub release, for this user only (no admin), and only
        # if the installer's signature checks out. Not winget: on managed PCs it is often missing
        # for the admin account or has a broken source (0x8a15000f).
        Write-Host "  git is needed to get deckhand and to keep it up to date."
        if (-not (Ask "  Download Git for Windows from GitHub and install it for your user?")) { Fail "Stopped. Nothing was installed." }
        $ProgressPreference = 'SilentlyContinue'
        [Net.ServicePointManager]::SecurityProtocol = 'Tls12'
        try { $rel = Invoke-RestMethod https://api.github.com/repos/git-for-windows/git/releases/latest }
        catch { Fail "Could not ask GitHub for the latest Git for Windows: $_" "Install Git for Windows from Company Portal / Software Center, then paste the line again." }
        $asset = $rel.assets | Where-Object { $_.name -match '^Git-[0-9.]+-64-bit\.exe$' } | Select-Object -First 1
        if (-not $asset) { Fail "GitHub's latest Git for Windows release has no 64-bit installer." "Install Git for Windows from Company Portal / Software Center." }
        $exe = Join-Path $env:TEMP $asset.name
        try { Invoke-RestMethod $asset.browser_download_url -OutFile $exe }
        catch { Fail "Could not download $($asset.name): $_" "Install Git for Windows from Company Portal / Software Center." }
        $sig = Get-AuthenticodeSignature $exe
        if ($sig.Status -ne 'Valid' -or $sig.SignerCertificate.Subject -notmatch 'Johannes Schindelin') {
            Fail "The Git installer's signature did not check out ($($sig.Status)). Nothing was installed." "Install Git for Windows from Company Portal / Software Center."
        }
        Ok "$($asset.name), signed by Git for Windows"
        Start-Process $exe '/VERYSILENT /NORESTART /NOCANCEL /SP- /CURRENTUSER' -Wait
        Update-Path
        $env:Path += ";$env:LOCALAPPDATA\Programs\Git\cmd"
        if (-not (Get-Command git -ErrorAction SilentlyContinue)) { Fail "Git was installed but this window can't see it yet." "Open a new PowerShell window and paste the line again." }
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
    if (Ask "  Set up deckhand now (Fleet URL, API token, then what's missing)?") {
        & $bin @loginArgs
    } else {
        Write-Host "  Later:  deckhand $($loginArgs -join ' ')"
    }
    # pipx put deckhand on your user PATH; this refreshes it for this window too.
    Update-Path
    Write-Host ""
    Write-Host "Done. Update any time with:  git -C `"$dir`" pull" -ForegroundColor Green
}
