Windows app that keeps Slack from marking you away, and keeps the PC awake while it runs.

## Install (no git needed)

1. Download `SlackKeepAlive-1.0.0.zip` below and extract it anywhere.
2. Right-click `install.ps1` → **Run with PowerShell**, or run:
   `powershell -ExecutionPolicy Bypass -File .\install.ps1`
3. The installer creates a private Python environment, installs PyQt6, adds a
   desktop and Start-menu shortcut, and registers the app to start with Windows.

Requires **Windows 10/11** and **Python 3.10+** (python.org or Microsoft Store).
No admin rights needed.

## What it does

Every 5 minutes (3 / 5 / 10 / 15 selectable) it reads the Windows idle timer. If
you have been away it moves the pointer 2 px and back — enough to reset the timer
Slack watches — so you stay "active" without touching anything. Optionally raises
Slack first, and holds off sleep while running.

Finds Slack however it is installed: Microsoft Store, classic installer,
per-machine, or a browser tab. Reports `in tray` when Slack is running with no
window.

PyQt6 interface, tray app, single instance, no network calls, no account.

## Uninstall

```powershell
powershell -ExecutionPolicy Bypass -File .\uninstall.ps1
```
