# PowerShell completion for deckhand. Add to your $PROFILE:
#   deckhand completion powershell | Out-String | Invoke-Expression
Register-ArgumentCompleter -Native -CommandName deckhand, deckhand.exe -ScriptBlock {
    param($wordToComplete, $commandAst, $cursorPosition)
    $cmds = 'host','hosts','tui','serve','open','refetch','dex','run','install','diag','scripts','labels','ship','push',
            'preflight','check','sync','tidy','upload','login','doctor','completion','version','help'
    $words = @($commandAst.CommandElements | ForEach-Object { $_.ToString() })
    if ($wordToComplete -ne '' -and $words.Count -gt 0) { $words = $words[0..($words.Count - 2)] }
    $pos = $words.Count            # index of the word being completed
    $cmd = if ($words.Count -gt 1) { $words[1] } else { '' }
    $prev = if ($words.Count -gt 0) { $words[-1] } else { '' }

    $root = if ($env:DECKHAND_ROOT) { $env:DECKHAND_ROOT } else { Join-Path $HOME 'deckhand' }
    $cache = if ($env:DECKHAND_CACHE_DIR) { $env:DECKHAND_CACHE_DIR } else { Join-Path $root '.cache' }
    $hostFile = Join-Path $cache 'hosts'
    $hosts = if (Test-Path -LiteralPath $hostFile) { @(Get-Content -LiteralPath $hostFile | Where-Object { $_ }) } else { @() }

    $items = switch ($prev) {
        '--fleet'  { 'unassigned'; break }
        '--status' { 'online', 'offline'; break }
        '--host'   { $hosts; break }
        '--logo'   { 'none'; break }
        default {
            if ($pos -le 1) { $cmds + @('-h', '--help', '--version') }
            else {
                switch ($cmd) {
                    { $_ -in 'host', 'open' } { $hosts + @('--all', '--json') }
                    'refetch' { $hosts + @('--no-wait') }
                    'serve'   { '--port', '--no-open', '--keep', '--check', '--example' }
                    'dex'     { '--fleet', '--logo', '--out', '--no-open' }
                    'install' { if ($pos -eq 2) { $hosts } else { '--list', '--json', '--no-wait', '--timeout' } }
                    'hosts'   { '--fleet', '--status', '--label', '--limit', '--json' }
                    'run'     { if ($pos -eq 2) { $hosts } else { '--saved', '--no-log' } }
                    'diag'    {
                        if ($pos -eq 2) { $hosts + @('--list') }
                        else {
                            $d = if ($env:DECKHAND_DIAG_DIR) { $env:DECKHAND_DIAG_DIR } else { Join-Path $root 'diag' }
                            Get-ChildItem -Path (Join-Path $d '*') -Include *.ps1, *.sh -File -ErrorAction SilentlyContinue |
                                ForEach-Object { $_.BaseName -replace '^(Get|Test|Invoke)-', '' }
                        }
                    }
                    'scripts'    { '--fleet', '--host', '--json' }
                    'labels'     { '--all', '--json' }
                    'tidy'       { '--apply' }
                    'check'      { '--only', '--changed-since', '--no-build' }
                    'preflight'  { '--all-ps' }
                    'ship'       { '--here' }
                    'completion' { 'zsh', 'bash', 'powershell' }
                    'help'       { $cmds }
                }
            }
        }
    }
    $items | Where-Object { $_ -like "$wordToComplete*" } | ForEach-Object {
        [System.Management.Automation.CompletionResult]::new($_, $_, 'ParameterValue', $_)
    }
}
