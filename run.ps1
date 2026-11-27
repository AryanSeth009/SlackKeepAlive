<#
    Slack Keep Alive - run without installing shortcuts.

    Starts the app with its private environment. If the environment is missing,
    run install.ps1 first.

    Usage:
        powershell -ExecutionPolicy Bypass -File .\run.ps1
#>
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$pythonw = Join-Path $root '.venv\Scripts\pythonw.exe'
$app = Join-Path $root 'app.py'

if (-not (Test-Path $pythonw)) {
    Write-Host 'No virtual environment yet. Run install.ps1 first:' -ForegroundColor Yellow
    Write-Host '   powershell -ExecutionPolicy Bypass -File .\install.ps1' -ForegroundColor Gray
    exit 1
}

Start-Process -FilePath $pythonw -ArgumentList ('"' + $app + '"') -WorkingDirectory $root
Write-Host 'Slack Keep Alive started.' -ForegroundColor Green
