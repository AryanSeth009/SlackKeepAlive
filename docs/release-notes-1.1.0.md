## Active hours

The keep-alive can now run **only inside a window you choose**, and pause the
rest of the time.

* Pick a start and end time (5-minute steps) and the weekdays it applies to
  (M T W T F S S, with **Weekdays** / **All** shortcuts).
* Outside the window the app enters a **scheduled pause** by itself: no checks,
  no nudges, sleep prevention released, and the ring counts down to the next
  start.
* Overnight windows such as `22:00 - 06:00` work, and belong to the day they
  start on - Saturday 22:00-06:00 covers Sunday morning.
* The status strip gained an **ACTIVE HOURS** chip, and the badge reads
  `SCHEDULED` while waiting.

Manual **Pause** still overrides everything, and manual **Check now** works even
outside the window.

## Install

Download `SlackKeepAlive-1.1.0.zip`, extract, right-click `install.ps1` ->
**Run with PowerShell**. Requires Windows 10/11 and Python 3.10+.
