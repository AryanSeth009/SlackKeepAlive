<#
    Slack Keep Alive - installer.

    Creates a private virtual environment next to this script, installs PyQt6,
    makes a desktop and Start-menu shortcut, and registers the app to start with
    Windows. Nothing is installed system-wide and no admin rights are needed.

    Usage:
        powershell -ExecutionPolicy Bypass -File .\install.ps1
        powershell -ExecutionPolicy Bypass -File .\install.ps1 -NoAutostart
        powershell -ExecutionPolicy Bypass -File .\install.ps1 -NoShortcuts
#>
[CmdletBinding()]
param(
    [switch]$NoShortcuts,
    [switch]$NoAutostart,
    [switch]$NoLaunch
)

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$venv = Join-Path $root '.venv'
$python = Join-Path $venv 'Scripts\python.exe'
$pythonw = Join-Path $venv 'Scripts\pythonw.exe'
$app = Join-Path $root 'app.py'
$icon = Join-Path $root 'icon.ico'

function Write-Step($text) { Write-Host "`n== $text" -ForegroundColor Yellow }
function Write-Ok($text)   { Write-Host "   $text" -ForegroundColor Green }

if (-not (Test-Path $app)) { throw 'app.py is missing - run this script from inside the repository.' }

# -- 1. Find Python -----------------------------------------------------------
Write-Step 'Looking for Python 3.10 or newer'
$base = $null
foreach ($candidate in @('py -3', 'python')) {
    try {
        $parts = $candidate.Split(' ')
        $exe = $parts[0]
        $pre = @($parts[1..($parts.Count - 1)] | Where-Object { $_ })
        $version = & $exe @pre -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
        if ($LASTEXITCODE -eq 0 -and $version) {
            $major, $minor = $version.Split('.')
            if ([int]$major -gt 3 -or ([int]$major -eq 3 -and [int]$minor -ge 10)) {
                $base = $candidate
                Write-Ok "using $candidate (Python $version)"
                break
            }
        }
    } catch { }
}
if (-not $base) {
    Write-Host "`n   Python 3.10+ was not found." -ForegroundColor Red
    Write-Host '   Install it from https://www.python.org/downloads/windows/ (tick' -ForegroundColor Red
    Write-Host '   "Add python.exe to PATH"), or from the Microsoft Store, then run' -ForegroundColor Red
    Write-Host '   this script again.' -ForegroundColor Red
    exit 1
}

# -- 2. Virtual environment ---------------------------------------------------
Write-Step 'Creating the private Python environment'
if (Test-Path $python) {
    Write-Ok '.venv already exists'
} else {
    $parts = $base.Split(' ')
    $exe = $parts[0]
    $pre = @($parts[1..($parts.Count - 1)] | Where-Object { $_ })
    & $exe @pre -m venv $venv
    if ($LASTEXITCODE -ne 0) { throw 'Could not create the virtual environment.' }
    Write-Ok "created $venv"
}

# -- 3. Dependencies ----------------------------------------------------------
Write-Step 'Installing PyQt6 (~80 MB, one time)'
$env:PIP_NO_CACHE_DIR = '1'
$env:PIP_DISABLE_PIP_VERSION_CHECK = '1'
$env:PIP_PROGRESS_BAR = 'off'
# Keep pip's temporary files beside the app: a full system drive is a common
# reason this step fails, and this folder always has room for the wheel.
$tmp = Join-Path $root '.tmp'
New-Item -ItemType Directory -Path $tmp -Force | Out-Null
$oldTemp = $env:TEMP
$oldTmp = $env:TMP
$env:TEMP = $tmp
$env:TMP = $tmp
try {
    & $python -m pip install --upgrade --quiet pip
    & $python -m pip install --quiet -r (Join-Path $root 'requirements.txt')
    if ($LASTEXITCODE -ne 0) { throw 'pip could not install the requirements.' }
} finally {
    $env:TEMP = $oldTemp
    $env:TMP = $oldTmp
    Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
}
$check = & $python -c "import PyQt6.QtWidgets; print('ok')" 2>$null
if ($check -ne 'ok') { throw 'PyQt6 did not import after installation.' }
Write-Ok 'PyQt6 is installed'

# -- 4. Icon ------------------------------------------------------------------
if (-not (Test-Path $icon)) {
    Write-Step 'Generating the icon'
    & $python (Join-Path $root 'tools\make_icon.py') | Out-Null
    Write-Ok "icon: $icon"
}

# -- 5. Shortcuts -------------------------------------------------------------
if (-not $NoShortcuts) {
    Write-Step 'Creating shortcuts'
    $shell = New-Object -ComObject WScript.Shell
    $targets = @(
        (Join-Path ([Environment]::GetFolderPath('Desktop')) 'Slack Keep Alive.lnk'),
        (Join-Path "$env:APPDATA\Microsoft\Windows\Start Menu\Programs" 'Slack Keep Alive.lnk')
    )
    foreach ($lnk in $targets) {
        $shortcut = $shell.CreateShortcut($lnk)
        $shortcut.TargetPath = $pythonw
        $shortcut.Arguments = '"' + $app + '"'
        $shortcut.WorkingDirectory = $root
        if (Test-Path $icon) { $shortcut.IconLocation = $icon }
        $shortcut.Description = 'Slack Keep Alive - keeps Slack from marking you away'
        $shortcut.Save()
        Write-Ok $lnk
    }
}

# -- 6. Autostart -------------------------------------------------------------
if (-not $NoAutostart) {
    Write-Step 'Registering with Windows startup'
    $runKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
    Set-ItemProperty -Path $runKey -Name 'SlackKeepAlive' -Value ('"' + $pythonw + '" "' + $app + '"') -Type String
    Write-Ok 'HKCU\...\Run\SlackKeepAlive'
}

# -- 7. Done ------------------------------------------------------------------
Write-Host "`nSlack Keep Alive is installed." -ForegroundColor Green
Write-Host "   Start it from the desktop shortcut, or run:" -ForegroundColor Gray
Write-Host "   `"$pythonw`" `"$app`"" -ForegroundColor Gray

if (-not $NoLaunch) {
    Start-Process -FilePath $pythonw -ArgumentList ('"' + $app + '"') -WorkingDirectory $root
    Write-Host "`nLaunched." -ForegroundColor Green
}
