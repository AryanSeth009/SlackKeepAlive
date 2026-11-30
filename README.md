# Slack Keep Alive

A small Windows app that stops Slack from marking you **away** when you step
away from the keyboard — and keeps the PC from sleeping while it does.

Slack decides "away" from the operating system's idle timer. This app reads that
timer, and when you have been idle it moves the pointer two pixels and back,
which resets it. To you nothing happens; to Slack you are still there.

![Slack Keep Alive](docs/screenshot.png)

---

## Why

Slack's away timer is not a setting you can turn off in the desktop app, and
"keep me active" is often the difference between being reachable and missing a
message for an hour. This does that one job, visibly, with a real interface — no
scheduled tasks, no command-line daemons, no account, no network calls.

## Features

* **5-minute idle checks** (3 / 5 / 10 / 15 minutes), with a countdown ring
* **Active hours** - work only inside a window you set (for example 09:00-18:00
  on weekdays). Outside it the app pauses by itself, releases sleep prevention
  and counts down to the next start; overnight windows are supported
* **Quiet nudge** — a 2 px pointer move, then back
* **Optional bring-forward** — raise Slack before nudging
* **Sleep prevention** — holds off system and display sleep while running
* **Finds Slack however it is installed** — Microsoft Store, classic installer,
  per-machine, or a browser tab; reports `in tray` when Slack is running with no
  window
* **Live status** — checks, nudges, awake time, current idle, last nudge, activity log
* **Tray app** — closing the window keeps it running; `Ctrl+Q` quits
* **Starts with Windows** — one switch, removable from the same screen
* **Self-contained** — its own `.venv`, no system-wide installs, no admin rights

## Requirements

* Windows 10 or 11
* Python **3.10+** — [python.org](https://www.python.org/downloads/windows/) or
  the Microsoft Store

## Install

```powershell
git clone https://github.com/Aryanseth009/SlackKeepAlive.git
cd SlackKeepAlive
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

No git? Download the repository ZIP, extract it anywhere, and run
`install.ps1` from that folder the same way (right-click → *Run with PowerShell*
also works).

The installer:

1. creates `.venv` next to itself (about 400 MB after PyQt6),
2. installs `requirements.txt` — one wheel, ~80 MB,
3. writes a desktop shortcut and a Start-menu entry,
4. registers the app under `HKCU\…\Run` so it starts with Windows,
5. launches it.

Useful switches: `-NoAutostart`, `-NoShortcuts`, `-NoLaunch`.

## Use

* **Desktop shortcut** `Slack Keep Alive` — or the Start-menu entry.
* Close the window → it keeps running in the tray. Quit from the tray menu, or
  `Ctrl+Q` with the window focused.
* **Pause** stops the checks and releases the sleep block; **Check now** nudges
  immediately.
* **Active hours only** - switch it on, pick the start and end time from the
  dropdowns, and choose the days (M T W T F S S, plus *Weekdays* / *All*). The
  badge reads `SCHEDULED` and the ring counts down to the next start while you
  are outside the window. Overnight windows such as 22:00-06:00 belong to the day
  they start on.
* Settings are saved to `%APPDATA%\SlackKeepAlive\settings.json`; today's
  counters reset at midnight.

## How it works

| Step | What happens |
|---|---|
| Idle | `GetLastInputInfo` — seconds since your last keystroke or click |
| Nudge | `SetCursorPos` 2 px and back, once per interval when idle |
| Slack | Any process whose image name contains `slack`, and any window it owns; the window title is never required. A title match is the last resort (browser tab), and no window at all reports `in tray` |
| Awake | `SetThreadExecutionState(ES_SYSTEM_REQUIRED \| ES_DISPLAY_REQUIRED)` held while running |
| Schedule | inside the configured window on the chosen weekdays; outside it no checks run, sleep prevention is released, and the ring counts down to the next start |

Everything is standard Windows API through `ctypes`; PyQt6 is the only
dependency, and only for the window.

## Troubleshooting

**The chip says `not open` but Slack is running.** Detection is by process
image name and then by window ownership, so this normally only happens if Slack
runs in another Windows session (a different user, or an elevated window) — the
app cannot see those windows.

**Smart App Control blocks Qt DLLs.** On machines where Smart App Control is
enforced, freshly downloaded Qt builds may be refused before Windows has
reputation for them. Either allow the app once Windows has vetted it, pin a Qt
version that is already trusted in `requirements.txt`, or turn Smart App Control
off if you use unsigned developer tools anyway.

**The installer fails while pip downloads.** Usually a full system drive — pip
unpacks to `%TEMP%`. Free some space and run it again; the installer already
points pip's temporary directory at the app folder.

**Another keep-alive is already running.** If you previously used a
`SlackKeepAlive.exe`, remove it from startup so two tools do not fight over the
pointer.

## Uninstall

```powershell
powershell -ExecutionPolicy Bypass -File .\uninstall.ps1
powershell -ExecutionPolicy Bypass -File .\uninstall.ps1 -RemoveSettings -RemoveFolder
```

Removes the shortcuts and the startup entry; optionally the settings folder and
the whole directory.

## Project layout

```
app.py               the entire app (PyQt6, standard library only otherwise)
requirements.txt     PyQt6==6.12.0
install.ps1          one-command installer
uninstall.ps1        removes shortcuts, startup entry, optionally everything
run.ps1              start without installing shortcuts
icon.ico             the icon the shortcuts use
tools/make_icon.py   regenerates icon.ico from the app's drawing code
docs/screenshot.png  the screenshot above
```

## Licence

MIT — see [LICENSE](LICENSE).
