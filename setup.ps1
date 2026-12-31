# Job agent setup. Safe to run again.
#   setup.bat        asks before installing anything that isn't a Python package
#   setup.ps1 -Auto  installs everything without questions
param([switch]$Auto)
# Continue (not Stop): in Windows PowerShell 5.1, Stop turns harmless stderr output from programs into crashes.
$ErrorActionPreference = 'Continue'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $here
$log = Join-Path $here 'setup-log.txt'
try { Start-Transcript -Path $log -Append | Out-Null } catch {}

function Say($m, $c = 'White') { Write-Host $m -ForegroundColor $c }
function YesNo($q) { if ($Auto) { Say "$q -> yes (-Auto)" 'DarkGray'; return $true }; $a = Read-Host "$q (Y/N)"; return ($a -match '^(y|yes)$') }
function Have($cmd) { return [bool](Get-Command $cmd -ErrorAction SilentlyContinue) }
function AddPath($p) { if ((Test-Path $p) -and ($env:Path -notlike "*$p*")) { $env:Path = "$p;$env:Path" } }
function WingetInstall($id, $name) {
    if (-not (Have 'winget')) { Say "winget isn't available, so $name can't be installed automatically." 'Yellow'; return }
    Say "Installing $name (Windows may ask for permission: click Yes)..." 'Cyan'
    winget install --id $id -e --silent --accept-package-agreements --accept-source-agreements
}

Say '=== Job agent setup ===' 'Cyan'

# ---------------------------------------------------------------- 1. Python
$py = $null
$candidates = @(
    @{ exe = 'py'; args = @('-3') },
    @{ exe = 'python'; args = @() },
    @{ exe = "$env:USERPROFILE\miniconda3\python.exe"; args = @() },
    @{ exe = "$env:USERPROFILE\anaconda3\python.exe"; args = @() },
    @{ exe = "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe"; args = @() },
    @{ exe = "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"; args = @() },
    @{ exe = "$env:LOCALAPPDATA\Programs\Python\Python311\python.exe"; args = @() }
)
foreach ($c in $candidates) {
    try {
        $cargs = $c.args
        $v = & $c.exe @cargs -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
        if ($LASTEXITCODE -eq 0 -and $v -and ([version]"$v".Trim() -ge [version]'3.10')) {
            $py = $c; Say "Python $v found: $($c.exe) $($c.args -join ' ')" 'Green'; break
        }
    } catch {}
}
if (-not $py) {
    if (YesNo 'No Python 3.10+ found. Install Python 3.12 with winget?') {
        WingetInstall 'Python.Python.3.12' 'Python 3.12'
        $py = @{ exe = "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"; args = @() }
    }
    if (-not $py -or -not (Test-Path $py.exe)) {
        Say 'Install Python from https://www.python.org/downloads/ (tick "Add to PATH"), then run setup again.' 'Red'
        exit 1
    }
}

# ---------------------------------------------------------------- 2. Private environment, packages, browser
$venvPy = Join-Path $here '.venv\Scripts\python.exe'
if (-not (Test-Path $venvPy)) {
    Say 'Creating a private Python environment in .venv ...' 'Cyan'
    $pargs = $py.args
    & $py.exe @pargs -m venv .venv
}
Say 'Installing Python packages (requests, playwright, pypdf)...' 'Cyan'
& $venvPy -m pip install --upgrade pip --quiet
& $venvPy -m pip install -r requirements.txt --quiet
if ($LASTEXITCODE -ne 0) { Say 'Package install failed. Check the internet connection and run setup again.' 'Red'; exit 1 }
Say 'Installing the browser the agent uses for applications (Chromium, about 170 MB)...' 'Cyan'
& $venvPy -m playwright install chromium
if ($LASTEXITCODE -ne 0) { Say 'Browser install failed. Run setup again later.' 'Yellow' }

# ---------------------------------------------------------------- 3. Git, Claude Code, GitHub CLI
AddPath 'C:\Program Files\Git\cmd'
if (Have 'git') { Say 'Git: found' 'Green' }
elseif (YesNo 'Git is not installed (needed to push to GitHub). Install Git for Windows?') { WingetInstall 'Git.Git' 'Git for Windows'; AddPath 'C:\Program Files\Git\cmd' }

$claudeExe = "$env:USERPROFILE\.local\bin\claude.exe"
AddPath "$env:USERPROFILE\.local\bin"
if (Test-Path $claudeExe) { Say 'Claude Code: found' 'Green' }
elseif (YesNo "Claude Code is not installed (it runs the Claude review step). Install it with Anthropic's official installer?") {
    Say 'Installing Claude Code...' 'Cyan'
    Invoke-RestMethod https://claude.ai/install.ps1 | Invoke-Expression
    AddPath "$env:USERPROFILE\.local\bin"
}

AddPath 'C:\Program Files\GitHub CLI'
if (Have 'gh') { Say 'GitHub CLI: found' 'Green' }
elseif (YesNo 'Install the GitHub CLI (lets the agent create your portfolio repo and sign in to GitHub)?') { WingetInstall 'GitHub.cli' 'GitHub CLI'; AddPath 'C:\Program Files\GitHub CLI' }

# ---------------------------------------------------------------- 4. Move your data to data_home, if set
$cfg = Get-Content (Join-Path $here 'config.json') -Raw | ConvertFrom-Json
$dataHome = "$($cfg.data_home)".Trim()
if ($dataHome) {
    $drive = Split-Path -Qualifier $dataHome
    if (Test-Path "$drive\") {
        New-Item -ItemType Directory -Force -Path $dataHome | Out-Null
        foreach ($d in 'profile', 'data', 'outputs', 'logs') {
            $src = Join-Path $here $d; $dst = Join-Path $dataHome $d
            if (Test-Path $src) {
                if (-not (Test-Path $dst)) { Move-Item -LiteralPath $src -Destination $dst; Say "Moved $d to $dst" 'Green' }
                else {
                    Get-ChildItem -LiteralPath $src -Recurse -File | ForEach-Object {
                        $rel = $_.FullName.Substring($src.Length).TrimStart('\'); $target = Join-Path $dst $rel
                        if (-not (Test-Path $target)) { New-Item -ItemType Directory -Force -Path (Split-Path $target) | Out-Null; Move-Item -LiteralPath $_.FullName -Destination $target }
                    }
                    Remove-Item -LiteralPath $src -Recurse -Force -ErrorAction SilentlyContinue
                    Say "Merged $d into $dst (kept the copies already there)" 'Green'
                }
            }
        }
        Say "Your profile, resumes, tracker and logs now live in $dataHome." 'Green'
    } else {
        Say "The drive ($drive) isn't plugged in, so your data stays in this folder for now. Run setup again with it plugged in." 'Yellow'
        $cfg.data_home = ''
        ($cfg | ConvertTo-Json -Depth 10) | Set-Content (Join-Path $here 'config.json') -Encoding UTF8
    }
}

# ---------------------------------------------------------------- 5. Sign-ins (you do these in your browser)
$sandbox = Join-Path $env:TEMP 'jobagent-claude-check'
New-Item -ItemType Directory -Force -Path $sandbox | Out-Null
function ClaudeSignedIn {
    if (-not (Test-Path $claudeExe)) { return $false }
    Push-Location $sandbox
    try {
        $out = 'Reply with the word ok.' | & $claudeExe -p --output-format json --max-turns 1 --no-session-persistence 2>$null
        return ($LASTEXITCODE -eq 0 -and "$out" -match '"is_error"\s*:\s*false')
    } catch { return $false } finally { Pop-Location }
}
if (Test-Path $claudeExe) {
    if (ClaudeSignedIn) { Say 'Claude Code: signed in' 'Green' }
    else {
        Say ''
        Say '>>> SIGN IN TO CLAUDE CODE <<<' 'Yellow'
        Say 'A new window is opening. Choose to sign in with your Claude account (the one you chat with),' 'Yellow'
        Say 'approve it in the browser page that opens, then come back. This window waits for you.' 'Yellow'
        Start-Process powershell -ArgumentList '-NoExit', '-Command', "Set-Location '$sandbox'; Write-Host 'Sign in with your Claude account. When it says you are logged in, type /exit and close this window.' -ForegroundColor Cyan; & '$claudeExe'"
        $ok = $false
        for ($i = 0; $i -lt 60; $i++) { Start-Sleep -Seconds 20; if (ClaudeSignedIn) { $ok = $true; break } }
        if ($ok) { Say 'Claude Code: signed in' 'Green' } else { Say 'Claude Code still needs signing in. Run setup again when you are at the laptop.' 'Yellow' }
    }
}

if (Have 'gh') {
    gh auth status 2>$null | Out-Null
    if ($LASTEXITCODE -eq 0) { Say 'GitHub: signed in' 'Green' }
    else {
        Say ''
        Say '>>> SIGN IN TO GITHUB <<<' 'Yellow'
        Say 'A new window shows a one-time code and opens github.com. Enter the code there and approve.' 'Yellow'
        Start-Process powershell -ArgumentList '-NoExit', '-Command', "gh auth login --web --hostname github.com --git-protocol https; gh auth setup-git; Write-Host 'Done. You can close this window.' -ForegroundColor Green"
        $ok = $false
        for ($i = 0; $i -lt 45; $i++) { Start-Sleep -Seconds 20; gh auth status 2>$null | Out-Null; if ($LASTEXITCODE -eq 0) { $ok = $true; break } }
        if ($ok) { gh auth setup-git 2>$null | Out-Null; Say 'GitHub: signed in' 'Green' } else { Say 'GitHub still needs signing in. Run setup again later.' 'Yellow' }
    }
}

# ---------------------------------------------------------------- 6. Nightly prepare run
$env:PYTHONUTF8 = '1'
if (YesNo 'Turn on the nightly run that prepares applications at 2:07 AM (it never submits anything)?') {
    & $venvPy -m jobagent schedule
}

# ---------------------------------------------------------------- 7. Check
Say ''
Say 'Running the setup check...' 'Cyan'
& $venvPy -m jobagent doctor
Say ''
Say 'Setup finished. Double-click run.bat to start.' 'Cyan'
try { Stop-Transcript | Out-Null } catch {}
