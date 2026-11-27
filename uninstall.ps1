<#
    Slack Keep Alive - uninstaller.

    Removes the shortcuts and the Windows startup entry, stops the app, and
    leaves your settings alone unless you ask for them to go too.

    Usage:
        powershell -ExecutionPolicy Bypass -File .\uninstall.ps1
        powershell -ExecutionPolicy Bypass -File .\uninstall.ps1 -RemoveSettings
        powershell -ExecutionPolicy Bypass -File .\uninstall.ps1 -RemoveFolder
#>
[CmdletBinding()]
param(
    [switch]$RemoveSettings,
    [switch]$RemoveFolder
)

$ErrorActionPreference = 'Continue'
$root = $PSScriptRoot
$data = Join-Path $env:APPDATA 'SlackKeepAlive'

Write-Host "`n== Stopping the app" -ForegroundColor Yellow
Get-CimInstance Win32_Process -Filter "name like 'python%'" |
    Where-Object { $_.CommandLine -like "*$root*app.py*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Write-Host '   done' -ForegroundColor Green

Write-Host "`n== Removing shortcuts" -ForegroundColor Yellow
$links = @(
    (Join-Path ([Environment]::GetFolderPath('Desktop')) 'Slack Keep Alive.lnk'),
    (Join-Path "$env:APPDATA\Microsoft\Windows\Start Menu\Programs" 'Slack Keep Alive.lnk')
)
foreach ($lnk in $links) {
    if (Test-Path $lnk) { Remove-Item $lnk -Force; Write-Host "   removed $lnk" -ForegroundColor Green }
}

Write-Host "`n== Removing the startup entry" -ForegroundColor Yellow
$runKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
try {
    Remove-ItemProperty -Path $runKey -Name 'SlackKeepAlive' -ErrorAction Stop
    Write-Host '   removed HKCU\...\Run\SlackKeepAlive' -ForegroundColor Green
} catch {
    Write-Host '   not registered' -ForegroundColor DarkGray
}

if ($RemoveSettings) {
    Write-Host "`n== Removing settings and logs" -ForegroundColor Yellow
    if (Test-Path $data) { Remove-Item $data -Recurse -Force; Write-Host "   removed $data" -ForegroundColor Green }
}

if ($RemoveFolder) {
    Write-Host "`n== Removing the application folder" -ForegroundColor Yellow
    Write-Host "   $root" -ForegroundColor DarkGray
    $answer = Read-Host '   This deletes the app and its .venv. Type yes to continue'
    if ($answer -eq 'yes') {
        Set-Location $env:TEMP
        Remove-Item $root -Recurse -Force
        Write-Host '   removed' -ForegroundColor Green
    } else {
        Write-Host '   kept' -ForegroundColor DarkGray
    }
}

Write-Host "`nDone. The app is no longer installed." -ForegroundColor Green
Write-Host "Settings left in $data" -ForegroundColor Gray
