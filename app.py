"""Slack Keep Alive — premium rebuild.

Keeps Slack from marking you away and keeps the PC from sleeping, with the same
behaviour as the original keep-alive tool (check every N minutes, and if the
machine is idle, nudge the pointer so the desktop stays active) — but behind a
real UI instead of a plain Win32 window.

Design: light cream surfaces, banana-yellow accent, soft cards, mono numerals.
Windows only (uses GetLastInputInfo / SetThreadExecutionState / SetCursorPos).
"""
from __future__ import annotations

import ctypes
import json
import os
import sys
import time
from ctypes import wintypes
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from PyQt6.QtCore import (
    QEasingCurve, QLockFile, QPoint, QPropertyAnimation, QRectF, QSize, Qt,
    QTimer, pyqtProperty, pyqtSignal,
)
from PyQt6.QtGui import (
    QAction, QColor, QFont, QFontDatabase, QIcon, QLinearGradient, QPainter,
    QPainterPath, QPalette, QPen, QPixmap, QRadialGradient,
)
from PyQt6.QtWidgets import (
    QApplication, QAbstractButton, QComboBox, QFrame, QGraphicsDropShadowEffect,
    QHBoxLayout, QLabel, QMainWindow, QMenu, QPushButton, QScrollArea,
    QSizePolicy, QSystemTrayIcon, QVBoxLayout, QWidget,
)

# ── Palette ──────────────────────────────────────────────────────────────────
BG        = "#FBF5E8"
BG_DEEP   = "#F6EDDB"
CARD      = "#FFFFFF"
CARD_ALT  = "#FFFCF5"
BORDER    = "#EEE1C8"
TEXT      = "#262016"
MUTED     = "#8B8071"
FAINT     = "#B6AB98"
ACCENT    = "#FFC400"
ACCENT_HI = "#FFD84D"
ACCENT_LO = "#E9A800"
ACCENT_SOFT = "#FFF2C4"
OK        = "#3E8E5C"
WARN      = "#C98A00"

APP_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("APPDATA", Path.home())) / "SlackKeepAlive"
DATA_DIR.mkdir(parents=True, exist_ok=True)
SETTINGS = DATA_DIR / "settings.json"
ICON_FILE = DATA_DIR / "icon.ico"

# ── Win32 helpers ────────────────────────────────────────────────────────────


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002


def idle_seconds() -> float:
    """Seconds since the last keyboard/mouse input on this session."""
    try:
        info = LASTINPUTINFO()
        info.cbSize = ctypes.sizeof(LASTINPUTINFO)
        if not user32.GetLastInputInfo(ctypes.byref(info)):
            return 0.0
        millis = kernel32.GetTickCount() - info.dwTime
        return max(0.0, millis / 1000.0)
    except Exception:
        return 0.0


def nudge_pointer() -> None:
    """Move the pointer 2 px and back. Enough to reset the OS idle timer."""
    try:
        point = wintypes.POINT()
        if not user32.GetCursorPos(ctypes.byref(point)):
            return
        user32.SetCursorPos(point.x + 2, point.y + 2)
        time.sleep(0.06)
        user32.SetCursorPos(point.x, point.y)
    except Exception:
        pass


def process_name(pid: int) -> str:
    """Image name of a process, lower-case, or '' when it cannot be read."""
    try:
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(len(buf))
            if not kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                return ""
            return Path(buf.value).name.lower()
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return ""


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", ctypes.c_wchar * 260),
    ]


def slack_pids() -> set[int]:
    r"""Every running process whose executable is Slack's, however it was installed.

    Matches on the image name, not a path: the Store build lives in
    `Program Files\WindowsApps`, the classic one in `%LOCALAPPDATA%\slack`, and a
    per-machine install somewhere else. All of them are `Slack.exe`, and the
    helper processes share the name.
    """
    pids: set[int] = set()
    TH32CS_SNAPPROCESS = 0x00000002
    snapshot = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snapshot or snapshot == ctypes.c_void_p(-1).value:
        return pids
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        if not kernel32.Process32FirstW(snapshot, ctypes.byref(entry)):
            return pids
        while True:
            name = (entry.szExeFile or "").lower()
            if "slack" in name and not name.startswith("slackkeepalive"):
                pids.add(int(entry.th32ProcessID))
            if not kernel32.Process32NextW(snapshot, ctypes.byref(entry)):
                break
    except Exception:
        return pids
    finally:
        kernel32.CloseHandle(snapshot)
    return pids


def slack_window(pids: set[int] | None = None) -> int:
    """A visible Slack window, from any of its processes.

    Slack's title is the conversation, not the app name — on this machine
    `* rsc-shop (Channel) - RSC - Slack` — so the owner is what identifies it.
    A window whose title mentions Slack (a browser tab) is the last resort.
    """
    pids = slack_pids() if pids is None else pids
    native: list[int] = []
    looks_like: list[int] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _enum(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        title_length = user32.GetWindowTextLengthW(hwnd)
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        owner_is_slack = pid.value in pids
        if title_length <= 0:
            if owner_is_slack:
                title_buffer = ctypes.create_unicode_buffer(256)
                user32.GetWindowTextW(hwnd, title_buffer, 256)
                native.append(hwnd)
            return True
        buf = ctypes.create_unicode_buffer(title_length + 1)
        user32.GetWindowTextW(hwnd, buf, title_length + 1)
        low = buf.value.strip().lower()
        if "keep alive" in low:            # this app's own window
            return True
        if owner_is_slack:
            native.append(hwnd)
        elif "slack" in low:
            looks_like.append(hwnd)
        return True

    try:
        user32.EnumWindows(_enum, 0)
    except Exception:
        return 0
    if native:
        return native[0]
    return looks_like[0] if looks_like else 0


def find_slack_window() -> int:
    """Backwards-compatible name for the window lookup."""
    return slack_window()


def slack_state() -> tuple[str, int]:
    """('running' | 'in tray' | 'not open', window handle)."""
    pids = slack_pids()
    if not pids:
        window = slack_window(set())
        return ("running", window) if window else ("not open", 0)
    window = slack_window(pids)
    return ("running", window) if window else ("in tray", 0)


def focus_window(hwnd: int) -> bool:
    """Bring a window forward, working around Windows' foreground lock."""
    if not hwnd:
        return False
    try:
        user32.ShowWindow(hwnd, 9)          # SW_RESTORE
        if user32.SetForegroundWindow(hwnd):
            return True
        foreground = user32.GetForegroundWindow()
        target_thread = user32.GetWindowThreadProcessId(hwnd, None)
        source_thread = user32.GetWindowThreadProcessId(foreground, None)
        user32.AttachThreadInput(source_thread, target_thread, True)
        ok = bool(user32.SetForegroundWindow(hwnd))
        user32.AttachThreadInput(source_thread, target_thread, False)
        return ok
    except Exception:
        return False


def set_awake(on: bool) -> None:
    """Hold off sleep (and display sleep) while the keep-alive is running."""
    try:
        flags = ES_CONTINUOUS | (ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED if on else 0)
        kernel32.SetThreadExecutionState(flags)
    except Exception:
        pass


def paint_titlebar(window) -> None:
    """Tint the Windows title bar cream so it belongs to the app (Windows 11)."""
    try:
        dwm = ctypes.windll.dwmapi
        hwnd = ctypes.c_void_p(int(window.winId()))
        # DWMWA_USE_IMMERSIVE_DARK_MODE = 20 (0 = light), CAPTION_COLOR = 35, TEXT_COLOR = 36
        for attribute, value in ((20, 0), (35, 0xE8F5FB), (36, 0x162026)):
            data = ctypes.c_int(value)
            dwm.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(data), ctypes.sizeof(data))
    except Exception:
        pass


# ── Settings ─────────────────────────────────────────────────────────────────


@dataclass
class Settings:
    interval_minutes: int = 5
    paused: bool = False
    keep_awake: bool = True
    bring_slack_forward: bool = False
    start_with_windows: bool = True
    # Active hours: work only inside this window, on these weekdays.
    schedule_enabled: bool = False
    schedule_start: int = 9 * 60          # minutes since midnight
    schedule_end: int = 18 * 60
    schedule_days: list = field(default_factory=lambda: list(range(7)))   # Mon=0
    day: str = field(default_factory=lambda: date.today().isoformat())
    checks: int = 0
    nudges: int = 0
    awake_seconds: int = 0

    def load(self) -> "Settings":
        try:
            raw = json.loads(SETTINGS.read_text(encoding="utf-8"))
            for key in self.__dataclass_fields__:
                if key in raw and isinstance(raw[key], type(getattr(self, key))):
                    setattr(self, key, raw[key])
        except Exception:
            pass
        self.schedule_start = min(1439, max(0, int(self.schedule_start)))
        self.schedule_end = min(1440, max(0, int(self.schedule_end)))
        self.schedule_days = sorted({int(d) for d in self.schedule_days if 0 <= int(d) <= 6}) or [0, 1, 2, 3, 4, 5, 6]
        # A new day starts a new tally.
        if self.day != date.today().isoformat():
            self.day = date.today().isoformat()
            self.checks = self.nudges = self.awake_seconds = 0
        return self

    def save(self) -> None:
        try:
            SETTINGS.write_text(json.dumps(self.__dict__, indent=2), encoding="utf-8")
        except Exception:
            pass


def in_active_window(now: datetime, start: int, end: int, days: list[int]) -> bool:
    """Whether `now` falls inside the active-hours window.

    Overnight windows (18:00 to 02:00) belong to the day they start on, so the
    small hours of Tuesday are covered by Monday's selection.
    """
    minute = now.hour * 60 + now.minute
    weekday = now.weekday()
    if start == end:                       # zero-length means "all day"
        return True
    if start < end:
        return weekday in days and start <= minute < end
    if minute >= start:                    # evening part, on the selected day
        return weekday in days
    if minute < end:                       # small hours, owned by the day before
        return ((weekday - 1) % 7) in days
    return False


def seconds_until_active(now: datetime, start: int, end: int, days: list[int]) -> int:
    """Seconds until the next moment the window opens (0 when already open)."""
    if in_active_window(now, start, end, days):
        return 0
    for offset in range(0, 8):
        candidate_day = (now.weekday() + offset) % 7
        if candidate_day not in days:
            continue
        opens = now.replace(hour=start // 60, minute=start % 60, second=0, microsecond=0)
        opens = opens + timedelta(days=offset)
        if opens > now:
            return int((opens - now).total_seconds())
    return 0


# ── Autostart ────────────────────────────────────────────────────────────────

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "SlackKeepAlive"


def _launch_command() -> str:
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    exe = pythonw if pythonw.exists() else Path(sys.executable)
    return f'"{exe}" "{Path(__file__).resolve()}"'


def autostart_enabled() -> bool:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            value, _ = winreg.QueryValueEx(key, RUN_NAME)
        return bool(value)
    except OSError:
        return False


def set_autostart(enabled: bool) -> bool:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ, _launch_command())
            else:
                try:
                    winreg.DeleteValue(key, RUN_NAME)
                except FileNotFoundError:
                    pass
        return autostart_enabled() == enabled
    except OSError:
        return False


# ── Drawing helpers ──────────────────────────────────────────────────────────


def ui_font(size: int, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    for family in ("Segoe UI Variable Display", "Segoe UI"):
        if family in QFontDatabase.families():
            font = QFont(family, size)
            font.setWeight(weight)
            return font
    font = QFont()
    font.setPointSize(size)
    font.setWeight(weight)
    return font


def mono_font(size: int, weight: QFont.Weight = QFont.Weight.DemiBold) -> QFont:
    for family in ("Cascadia Mono", "Consolas", "Courier New"):
        if family in QFontDatabase.families():
            font = QFont(family, size)
            font.setWeight(weight)
            return font
    return ui_font(size, weight)


def banana_path(rect: QRectF) -> QPainterPath:
    """A small crescent banana that fits `rect`."""
    path = QPainterPath()
    x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
    path.moveTo(x + w * 0.20, y + h * 0.16)
    path.cubicTo(x + w * 0.58, y + h * 0.02, x + w * 0.96, y + h * 0.30,
                 x + w * 0.88, y + h * 0.70)
    path.cubicTo(x + w * 0.82, y + h * 0.96, x + w * 0.44, y + h * 1.00,
                 x + w * 0.22, y + h * 0.80)
    path.cubicTo(x + w * 0.36, y + h * 0.86, x + w * 0.64, y + h * 0.80,
                 x + w * 0.70, y + h * 0.62)
    path.cubicTo(x + w * 0.76, y + h * 0.40, x + w * 0.52, y + h * 0.22,
                 x + w * 0.20, y + h * 0.30)
    path.closeSubpath()
    return path


def make_app_icon() -> QIcon:
    """Draw the tray/window icon: banana on a cream rounded tile."""
    icon = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        pm = QPixmap(size, size)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(ACCENT))
        p.drawRoundedRect(QRectF(0, 0, size, size), size * 0.26, size * 0.26)
        p.setBrush(QColor("#3A2E12"))
        p.drawPath(banana_path(QRectF(size * 0.20, size * 0.20, size * 0.60, size * 0.60)))
        p.end()
        icon.addPixmap(pm)
    return icon


# ── Widgets ──────────────────────────────────────────────────────────────────


class Card(QFrame):
    """A white card with a hairline border and a soft, warm shadow."""

    def __init__(self, parent=None, alt: bool = False):
        super().__init__(parent)
        self.setObjectName("card")
        self.setStyleSheet(
            f"QFrame#card {{ background: {CARD_ALT if alt else CARD};"
            f" border: 1px solid {BORDER}; border-radius: 18px; }}"
        )
        glow = QGraphicsDropShadowEffect(self)
        glow.setBlurRadius(34)
        glow.setOffset(0, 8)
        glow.setColor(QColor(196, 162, 92, 46))
        self.setGraphicsEffect(glow)


class Ring(QWidget):
    """Countdown ring: accent arc on a cream track, mono time in the middle."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(176, 176)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.progress = 0.0          # 0..1 of the interval elapsed
        self.caption = "05:00"
        self.state = "running"       # running | paused | idle
        self.label = "UNTIL NEXT CHECK"

    def set_state(self, progress: float, caption: str, state: str, label: str | None = None) -> None:
        self.progress = max(0.0, min(1.0, progress))
        self.caption = caption
        self.state = state
        if label:
            self.label = label
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        side = min(self.width(), self.height())
        rect = QRectF((self.width() - side) / 2 + 12, (self.height() - side) / 2 + 12,
                      side - 24, side - 24)
        thickness = 11.0

        # warm halo behind the ring
        halo = QRadialGradient(rect.center(), side / 2)
        halo.setColorAt(0.0, QColor(255, 214, 74, 90))
        halo.setColorAt(0.75, QColor(255, 214, 74, 18))
        halo.setColorAt(1.0, QColor(255, 214, 74, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(halo)
        p.drawEllipse(rect.adjusted(-6, -6, 6, 6))

        # track
        pen = QPen(QColor("#F1E6CE"), thickness)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(rect)

        # progress arc
        colour = {"running": QColor(ACCENT), "paused": QColor("#D8CCB4"),
                  "idle": QColor(ACCENT_LO)}.get(self.state, QColor(ACCENT))
        pen = QPen(colour, thickness)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        span = int(-360 * 16 * (1.0 - self.progress))
        p.drawArc(rect, 90 * 16, span)

        # centre
        p.setPen(QColor(TEXT))
        p.setFont(mono_font(26, QFont.Weight.Bold))
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, self.caption)
        p.setPen(QColor(MUTED))
        p.setFont(ui_font(8, QFont.Weight.DemiBold))
        p.drawText(rect.adjusted(0, 58, 0, 0), Qt.AlignmentFlag.AlignCenter, self.label)
        p.end()


class Toggle(QAbstractButton):
    """Pill switch with a sliding knob."""

    def __init__(self, parent=None, checked: bool = False):
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(checked)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(46, 26)
        self._pos = 1.0 if checked else 0.0
        self._anim = QPropertyAnimation(self, b"knob", self)
        self._anim.setDuration(160)
        self._anim.setEasingCurve(QEasingCurve.Type.InOutCubic)
        self.toggled.connect(self._slide)

    def _slide(self, on: bool) -> None:
        self._anim.stop()
        self._anim.setStartValue(self._pos)
        self._anim.setEndValue(1.0 if on else 0.0)
        self._anim.start()

    def get_knob(self) -> float:
        return self._pos

    def set_knob(self, value: float) -> None:
        self._pos = value
        self.update()

    knob = pyqtProperty(float, fget=get_knob, fset=set_knob)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        track = QRectF(1, 1, self.width() - 2, self.height() - 2)
        off = QColor("#E9DFC9")
        on = QLinearGradient(track.topLeft(), track.topRight())
        on.setColorAt(0.0, QColor(ACCENT_HI))
        on.setColorAt(1.0, QColor(ACCENT))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(on if self.isChecked() else off)
        p.drawRoundedRect(track, track.height() / 2, track.height() / 2)
        knob_x = 3 + (self.width() - 20 - 6) * self._pos
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(QRectF(knob_x, 3, 20, 20))
        p.end()


class Button(QPushButton):
    """Three flat styles: primary (banana), ghost, and quiet."""

    def __init__(self, text: str, kind: str = "ghost", parent=None):
        super().__init__(text, parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(40)
        self.setFont(ui_font(10, QFont.Weight.DemiBold))
        if kind == "primary":
            self.setStyleSheet(f"""
                QPushButton {{
                    background: {ACCENT}; color: #3A2E05; border: none;
                    border-radius: 12px; padding: 0 20px;
                }}
                QPushButton:hover {{ background: {ACCENT_HI}; }}
                QPushButton:pressed {{ background: {ACCENT_LO}; }}
            """)
        elif kind == "quiet":
            self.setStyleSheet(f"""
                QPushButton {{
                    background: transparent; color: {MUTED}; border: none;
                    border-radius: 10px; padding: 0 10px;
                }}
                QPushButton:hover {{ color: {TEXT}; background: {BG_DEEP}; }}
            """)
        else:
            self.setStyleSheet(f"""
                QPushButton {{
                    background: {CARD}; color: {TEXT};
                    border: 1px solid {BORDER}; border-radius: 12px; padding: 0 18px;
                }}
                QPushButton:hover {{ background: {BG_DEEP}; border-color: #E2D3B4; }}
                QPushButton:pressed {{ background: #F3E9D2; }}
            """)


class StatTile(QWidget):
    def __init__(self, label: str, value: str, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        self.value_label = QLabel(value)
        self.value_label.setFont(mono_font(17, QFont.Weight.Bold))
        self.value_label.setStyleSheet(f"color: {TEXT};")
        caption = QLabel(label.upper())
        caption.setFont(ui_font(7, QFont.Weight.DemiBold))
        caption.setStyleSheet(f"color: {FAINT}; letter-spacing: 1px;")
        layout.addWidget(self.value_label)
        layout.addWidget(caption)

    def set_value(self, value: str) -> None:
        self.value_label.setText(value)


class Timeline(QWidget):
    """A short, quiet list of what happened."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.items: list[tuple[str, str, str]] = []
        self.setMinimumHeight(150)

    def add(self, text: str, tone: str = "banana") -> None:
        self.items.insert(0, (datetime.now().strftime("%H:%M:%S"), text, tone))
        self.items = self.items[:8]
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        # a ghost banana keeps the empty half of the card from looking broken
        if len(self.items) < 6:
            ghost = QColor(ACCENT)
            ghost.setAlpha(16)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(ghost)
            p.save()
            p.translate(self.width() - 150, self.height() - 150)
            p.rotate(-12)
            p.drawPath(banana_path(QRectF(0, 0, 150, 150)))
            p.restore()

        y = 6
        if not self.items:
            p.setPen(QColor(MUTED))
            p.setFont(ui_font(9))
            p.drawText(QRectF(0, 6, self.width(), 24), Qt.AlignmentFlag.AlignLeft,
                       "Nothing yet — the first check runs shortly.")
            p.end()
            return
        for stamp, text, tone in self.items:
            colour = {"banana": QColor(ACCENT), "ok": QColor(OK),
                      "warn": QColor(WARN)}.get(tone, QColor(ACCENT))
            p.setBrush(colour)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(QRectF(2, y + 7, 7, 7))
            p.setPen(QColor(MUTED))
            p.setFont(mono_font(8, QFont.Weight.Normal))
            p.drawText(QRectF(20, y, 62, 20), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, stamp)
            p.setPen(QColor(TEXT))
            p.setFont(ui_font(9))
            p.drawText(QRectF(86, y, self.width() - 90, 20),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)
            y += 26
        p.end()


class Chip(QWidget):
    """Small status pill: coloured dot, label, optional detail."""

    def __init__(self, label: str, value: str, tone: str = "banana", parent=None):
        super().__init__(parent)
        self.label = label
        self.value = value
        self.tone = tone

    def set(self, value: str, tone: str | None = None) -> None:
        self.value = value
        if tone:
            self.tone = tone
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(150, 52)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        colour = {"banana": QColor(ACCENT), "ok": QColor(OK),
                  "warn": QColor(WARN), "muted": QColor("#CFC3AC")}.get(self.tone, QColor(ACCENT))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(CARD_ALT))
        p.drawRoundedRect(QRectF(0, 0, self.width(), self.height()), 12, 12)
        p.setBrush(colour)
        p.drawEllipse(QRectF(13, 12, 7, 7))
        p.setPen(QColor(FAINT))
        p.setFont(ui_font(7, QFont.Weight.DemiBold))
        p.drawText(QRectF(13, 23, self.width() - 20, 14), Qt.AlignmentFlag.AlignLeft,
                   self.label.upper())
        p.setPen(QColor(TEXT))
        p.setFont(ui_font(9, QFont.Weight.DemiBold))
        p.drawText(QRectF(13, 33, self.width() - 20, 16), Qt.AlignmentFlag.AlignLeft,
                   self.value)
        p.end()


class Brand(QWidget):
    """Wordmark with the banana tile."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(54)
        self.setMinimumWidth(300)

    def sizeHint(self) -> QSize:
        return QSize(300, 54)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        tile = QRectF(0, 6, 42, 42)
        grad = QLinearGradient(tile.topLeft(), tile.bottomRight())
        grad.setColorAt(0.0, QColor(ACCENT_HI))
        grad.setColorAt(1.0, QColor(ACCENT))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(grad)
        p.drawRoundedRect(tile, 13, 13)
        p.setBrush(QColor("#3A2E05"))
        p.drawPath(banana_path(tile.adjusted(9, 9, -9, -9)))
        p.setPen(QColor(TEXT))
        p.setFont(ui_font(15, QFont.Weight.Bold))
        p.drawText(QRectF(54, 4, self.width() - 54, 24), Qt.AlignmentFlag.AlignLeft,
                   "Slack Keep Alive")
        p.setPen(QColor(MUTED))
        p.setFont(ui_font(8, QFont.Weight.DemiBold))
        p.drawText(QRectF(54, 26, self.width() - 54, 18), Qt.AlignmentFlag.AlignLeft,
                   "PREMIUM")
        p.end()


class Badge(QLabel):
    def __init__(self, text: str, parent=None):
        super().__init__(text, parent)
        self.setFont(ui_font(8, QFont.Weight.DemiBold))
        self.setStyleSheet(
            f"QLabel {{ background: {ACCENT_SOFT}; color: #8A6A00;"
            f" border-radius: 9px; padding: 5px 10px; }}"
        )


# ── Main window ──────────────────────────────────────────────────────────────


class MainWindow(QMainWindow):
    def __init__(self, settings: Settings):
        super().__init__()
        self.settings = settings
        self.next_check_at = time.time() + settings.interval_minutes * 60
        self.session_started = time.time()
        self._awake_applied = False
        self._tray_note_shown = False

        self.setWindowTitle("Slack Keep Alive")
        self.setMinimumSize(1020, 700)
        self.resize(1160, 820)
        self.setWindowIcon(make_app_icon())
        self.setStyleSheet(self._window_css())

        root = QWidget()
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(26, 22, 26, 20)
        outer.setSpacing(16)

        # header
        header = QHBoxLayout()
        header.addWidget(Brand())
        header.addStretch(1)
        self.status_badge = Badge("RUNNING")
        header.addWidget(self.status_badge)
        outer.addLayout(header)

        divider = QFrame()
        divider.setFixedHeight(1)
        divider.setStyleSheet(f"QFrame {{ background: {BORDER}; border: none; }}")
        outer.addWidget(divider)

        # body: fixed left column + scrollable right column, so nothing clips
        body = QHBoxLayout()
        body.setSpacing(18)
        outer.addLayout(body, 1)

        left_host = QWidget()
        left_host.setFixedWidth(352)
        left = QVBoxLayout(left_host)
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(16)
        body.addWidget(left_host, 0)

        # hero card
        hero = Card()
        hero_layout = QVBoxLayout(hero)
        hero_layout.setContentsMargins(22, 18, 22, 18)
        hero_layout.setSpacing(10)
        self.ring = Ring()
        hero_layout.addWidget(self.ring, 0, Qt.AlignmentFlag.AlignHCenter)
        self.headline = QLabel("Keeping Slack awake")
        self.headline.setFont(ui_font(13, QFont.Weight.Bold))
        self.headline.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.headline.setStyleSheet(f"color: {TEXT};")
        self.subline = QLabel("Next check in 05:00")
        self.subline.setFont(ui_font(9))
        self.subline.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.subline.setStyleSheet(f"color: {MUTED};")
        hero_layout.addWidget(self.headline)
        hero_layout.addWidget(self.subline)

        row = QHBoxLayout()
        row.setSpacing(10)
        self.check_button = Button("Check now", "primary")
        self.check_button.clicked.connect(lambda: self.run_check(manual=True))
        self.pause_button = Button("Pause")
        self.pause_button.clicked.connect(self.toggle_pause)
        row.addWidget(self.check_button, 1)
        row.addWidget(self.pause_button, 1)
        hero_layout.addLayout(row)
        left.addWidget(hero)

        # session card
        session = Card(alt=True)
        session_layout = QVBoxLayout(session)
        session_layout.setContentsMargins(20, 16, 20, 14)
        session_layout.setSpacing(10)
        title = QLabel("TODAY")
        title.setFont(ui_font(8, QFont.Weight.DemiBold))
        title.setStyleSheet(f"color: {FAINT}; letter-spacing: 1.4px;")
        session_layout.addWidget(title)
        grid = QHBoxLayout()
        grid.setSpacing(18)
        self.stat_checks = StatTile("checks", "0")
        self.stat_nudges = StatTile("nudges", "0")
        self.stat_awake = StatTile("awake", "0m")
        self.stat_idle = StatTile("now idle", "0s")
        for tile in (self.stat_checks, self.stat_nudges, self.stat_awake, self.stat_idle):
            grid.addWidget(tile, 1)
        session_layout.addLayout(grid)
        left.addWidget(session)

        # last nudge card
        last = Card()
        last_layout = QVBoxLayout(last)
        last_layout.setContentsMargins(22, 18, 22, 18)
        last_layout.setSpacing(4)
        last_title = QLabel("LAST NUDGE")
        last_title.setFont(ui_font(8, QFont.Weight.DemiBold))
        last_title.setStyleSheet(f"color: {FAINT}; letter-spacing: 1.4px;")
        self.last_nudge = QLabel("—")
        self.last_nudge.setFont(mono_font(24, QFont.Weight.Bold))
        self.last_nudge.setStyleSheet(f"color: {TEXT};")
        self.last_nudge_sub = QLabel("waiting for the first idle window")
        self.last_nudge_sub.setFont(ui_font(8))
        self.last_nudge_sub.setStyleSheet(f"color: {MUTED};")
        last_layout.addWidget(last_title)
        last_layout.addWidget(self.last_nudge)
        last_layout.addWidget(self.last_nudge_sub)
        left.addWidget(last)
        left.addStretch(1)

        right_host = QWidget()
        right = QVBoxLayout(right_host)
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(16)
        right_scroll = QScrollArea()
        right_scroll.setWidgetResizable(True)
        right_scroll.setFrameShape(QFrame.Shape.NoFrame)
        right_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        right_scroll.setStyleSheet(
            "QScrollArea { background: transparent; border: none; }"
            "QScrollArea > QWidget > QWidget { background: transparent; }"
            f"QScrollBar:vertical {{ background: transparent; width: 8px; margin: 4px 0; }}"
            f"QScrollBar::handle:vertical {{ background: #E6D7B8; border-radius: 4px; min-height: 30px; }}"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }"
        )
        right_scroll.setWidget(right_host)
        self.right_scroll = right_scroll

        # status strip
        strip = Card(alt=True)
        strip_layout = QHBoxLayout(strip)
        strip_layout.setContentsMargins(14, 12, 14, 12)
        strip_layout.setSpacing(10)
        self.chip_slack = Chip("Slack", "checking…", "muted")
        self.chip_threshold = Chip("Idle threshold", f"{self.settings.interval_minutes} min", "banana")
        self.chip_schedule = Chip("Active hours", "any time", "muted")
        self.chip_sleep = Chip("Sleep prevention", "on" if self.settings.keep_awake else "off",
                               "ok" if self.settings.keep_awake else "muted")
        for chip in (self.chip_slack, self.chip_threshold, self.chip_schedule, self.chip_sleep):
            strip_layout.addWidget(chip, 1)

        right_column = QVBoxLayout()
        right_column.setSpacing(16)
        right_column.addWidget(strip)
        right_column.addWidget(right_scroll, 1)
        body.addLayout(right_column, 1)

        # activity card
        activity = Card()
        act_layout = QVBoxLayout(activity)
        act_layout.setContentsMargins(22, 18, 22, 16)
        act_layout.setSpacing(8)
        head = QHBoxLayout()
        act_title = QLabel("Activity")
        act_title.setFont(ui_font(11, QFont.Weight.Bold))
        act_title.setStyleSheet(f"color: {TEXT};")
        clear = Button("Clear", "quiet")
        clear.setFixedHeight(28)
        clear.clicked.connect(self._clear_activity)
        head.addWidget(act_title)
        head.addStretch(1)
        head.addWidget(clear)
        act_layout.addLayout(head)
        self.timeline = Timeline()
        self.timeline.setMaximumHeight(168)
        act_layout.addWidget(self.timeline, 1)
        right.addWidget(activity, 1)

        # settings card
        settings_card = Card()
        set_layout = QVBoxLayout(settings_card)
        set_layout.setContentsMargins(22, 14, 22, 14)
        set_layout.setSpacing(8)
        set_title = QLabel("Settings")
        set_title.setFont(ui_font(11, QFont.Weight.Bold))
        set_title.setStyleSheet(f"color: {TEXT};")
        set_layout.addWidget(set_title)

        self.toggle_awake = self._row(set_layout, "Keep this PC awake",
                                      "Holds off system and display sleep while running.",
                                      self.settings.keep_awake)
        self.toggle_slack = self._row(set_layout, "Bring Slack forward when idle",
                                      "Before nudging, raise the Slack window.",
                                      self.settings.bring_slack_forward)
        self.toggle_autostart = self._row(set_layout, "Start with Windows",
                                          "Launch when you sign in.",
                                          autostart_enabled())
        self.toggle_awake.toggled.connect(self._toggle_awake)
        self.toggle_slack.toggled.connect(self._toggle_slack)
        self.toggle_autostart.toggled.connect(self._toggle_autostart)

        interval_row = QHBoxLayout()
        interval_row.setSpacing(8)
        label = QLabel("Check every")
        label.setFont(ui_font(9, QFont.Weight.DemiBold))
        label.setStyleSheet(f"color: {TEXT};")
        hint = QLabel("minutes")
        hint.setFont(ui_font(9))
        hint.setStyleSheet(f"color: {MUTED};")
        interval_row.addWidget(label)
        interval_row.addStretch(1)
        self.interval_buttons: dict[int, Button] = {}
        for minutes in (3, 5, 10, 15):
            button = Button(f"{minutes}")
            button.setCheckable(True)
            button.setFixedSize(48, 32)
            button.setFont(mono_font(9, QFont.Weight.Bold))
            button.clicked.connect(lambda _=False, m=minutes: self.set_interval(m))
            self.interval_buttons[minutes] = button
            interval_row.addWidget(button)
        interval_row.addWidget(hint)
        set_layout.addLayout(interval_row)
        self._paint_interval_choice()

        # active hours
        rule = QFrame()
        rule.setFixedHeight(1)
        rule.setStyleSheet(f"QFrame {{ background: {BORDER}; border: none; }}")
        set_layout.addSpacing(2)
        set_layout.addWidget(rule)

        self.toggle_schedule = self._row(set_layout, "Active hours only",
                                          "Work only inside this window; paused outside it.",
                                          self.settings.schedule_enabled)
        self.toggle_schedule.toggled.connect(self._toggle_schedule)

        hours_row = QHBoxLayout()
        hours_row.setSpacing(6)
        combo_style = f"""
            QComboBox {{
                background: {CARD_ALT}; color: {TEXT};
                border: 1px solid {BORDER}; border-radius: 9px;
                padding: 0 6px;
            }}
            QComboBox:hover {{ border-color: #E2D3B4; }}
            QComboBox:disabled {{ color: {FAINT}; background: {BG_DEEP}; }}
            QComboBox::drop-down {{ width: 14px; border: none; }}
            QComboBox QAbstractItemView {{
                background: {CARD}; color: {TEXT};
                border: 1px solid {BORDER};
                selection-background-color: {ACCENT_SOFT};
                selection-color: {TEXT};
                outline: none;
            }}
        """

        def make_time_combo(values: list[str], current: str) -> QComboBox:
            combo = QComboBox()
            combo.addItems(values)
            combo.setCurrentText(current)
            combo.setFixedSize(62, 32)
            combo.setCursor(Qt.CursorShape.PointingHandCursor)
            combo.setStyleSheet(combo_style)
            combo.currentTextChanged.connect(self._schedule_changed)
            return combo

        start_h, start_m = divmod(self.settings.schedule_start, 60)
        end_h, end_m = divmod(self.settings.schedule_end, 60)
        self.start_hour = make_time_combo([f"{h:02d}" for h in range(24)], f"{start_h:02d}")
        self.start_minute = make_time_combo([f"{m:02d}" for m in range(0, 60, 5)], f"{start_m // 5 * 5:02d}")
        self.end_hour = make_time_combo([f"{h:02d}" for h in range(24)], f"{end_h:02d}")
        self.end_minute = make_time_combo([f"{m:02d}" for m in range(0, 60, 5)], f"{end_m // 5 * 5:02d}")

        between = QLabel("to")
        between.setFont(ui_font(9))
        between.setStyleSheet(f"color: {MUTED};")
        colon = QLabel(":")
        colon.setFont(mono_font(9, QFont.Weight.Bold))
        colon.setStyleSheet(f"color: {MUTED};")

        hours_row.addWidget(self.start_hour)
        hours_row.addWidget(colon)
        hours_row.addWidget(self.start_minute)
        hours_row.addSpacing(6)
        hours_row.addWidget(between)
        hours_row.addSpacing(6)
        colon2 = QLabel(":")
        colon2.setFont(mono_font(9, QFont.Weight.Bold))
        colon2.setStyleSheet(f"color: {MUTED};")
        hours_row.addWidget(self.end_hour)
        hours_row.addWidget(colon2)
        hours_row.addWidget(self.end_minute)
        hours_row.addStretch(1)
        set_layout.addLayout(hours_row)

        days_row = QHBoxLayout()
        days_row.setSpacing(6)
        self.day_buttons: dict[int, Button] = {}
        for index, letter in enumerate(("M", "T", "W", "T", "F", "S", "S")):
            day_button = Button(letter)
            day_button.setCheckable(True)
            day_button.setFixedSize(30, 30)
            day_button.setFont(ui_font(8, QFont.Weight.Bold))
            day_button.setToolTip(("Monday", "Tuesday", "Wednesday", "Thursday",
                                   "Friday", "Saturday", "Sunday")[index])
            day_button.clicked.connect(lambda _=False, i=index: self._toggle_day(i))
            self.day_buttons[index] = day_button
            days_row.addWidget(day_button)
        days_row.addStretch(1)
        self.weekdays_button = Button("Weekdays", "quiet")
        self.weekdays_button.setFixedHeight(30)
        self.weekdays_button.clicked.connect(lambda: self._set_days([0, 1, 2, 3, 4]))
        self.alldays_button = Button("All", "quiet")
        self.alldays_button.setFixedHeight(30)
        self.alldays_button.clicked.connect(lambda: self._set_days([0, 1, 2, 3, 4, 5, 6]))
        days_row.addWidget(self.weekdays_button)
        days_row.addWidget(self.alldays_button)
        set_layout.addLayout(days_row)
        self._paint_days()
        self._sync_schedule_controls()

        right.addWidget(settings_card)
        right.addStretch(1)

        # footer
        footer = QLabel(
            f"Idle threshold {self.settings.interval_minutes} min · last nudge — · close to tray · Ctrl+Q quits"
        )
        footer.setFont(ui_font(8))
        footer.setStyleSheet(f"color: {FAINT};")
        outer.addWidget(footer)
        self.footer = footer

        # tray
        self.tray = QSystemTrayIcon(make_app_icon(), self)
        menu = QMenu()
        self.action_show = QAction("Open", self)
        self.action_show.triggered.connect(self.show_from_tray)
        self.action_pause = QAction("Pause", self)
        self.action_pause.triggered.connect(self.toggle_pause)
        self.action_check = QAction("Check now", self)
        self.action_quit = QAction("Quit", self)
        self.action_quit.triggered.connect(self.quit_app)
        menu.addAction(self.action_show)
        menu.addAction(self.action_check)
        menu.addAction(self.action_pause)
        menu.addSeparator()
        menu.addAction(self.action_quit)
        self.action_check.triggered.connect(lambda: self.run_check(manual=True))
        self.tray.setContextMenu(menu)
        self.tray.setToolTip("Slack Keep Alive")
        self.tray.activated.connect(self._tray_activated)
        self.tray.show()

        # timers
        self.ticker = QTimer(self)
        self.ticker.timeout.connect(self.tick)
        self.ticker.start(1000)

        self._apply_state()
        self._refresh_chips()
        self.timeline.add("Session started", "ok")
        if self.settings.checks or self.settings.nudges:
            checks = self.settings.checks
            nudges = self.settings.nudges
            self.timeline.add(
                f"Restored today's tally: {checks} check{'s' if checks != 1 else ''}, "
                f"{nudges} nudge{'s' if nudges != 1 else ''}",
                "banana",
            )
        QTimer.singleShot(1200, lambda: self.run_check(manual=False))

    # -- layout helper ------------------------------------------------------

    def _row(self, layout: QVBoxLayout, title: str, hint: str, checked: bool) -> Toggle:
        row = QHBoxLayout()
        row.setSpacing(12)
        text = QVBoxLayout()
        text.setSpacing(1)
        name = QLabel(title)
        name.setFont(ui_font(9, QFont.Weight.DemiBold))
        name.setStyleSheet(f"color: {TEXT};")
        sub = QLabel(hint)
        sub.setFont(ui_font(8))
        sub.setStyleSheet(f"color: {MUTED};")
        text.addWidget(name)
        text.addWidget(sub)
        toggle = Toggle(checked=checked)
        row.addLayout(text, 1)
        row.addWidget(toggle, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(row)
        return toggle

    def _window_css(self) -> str:
        return f"""
            QMainWindow, QWidget {{ background: {BG}; color: {TEXT}; }}
            QLabel {{ background: transparent; }}
            QToolTip {{ background: {CARD}; color: {TEXT};
                        border: 1px solid {BORDER}; padding: 6px; }}
            QMenu {{ background: {CARD}; border: 1px solid {BORDER};
                     border-radius: 10px; padding: 6px; }}
            QMenu::item {{ padding: 7px 18px; border-radius: 7px; color: {TEXT}; }}
            QMenu::item:selected {{ background: {ACCENT_SOFT}; }}
        """

    # -- state --------------------------------------------------------------

    def _scheduled(self) -> bool:
        """Whether the clock is inside the configured active hours."""
        if not self.settings.schedule_enabled:
            return True
        return in_active_window(datetime.now(), self.settings.schedule_start,
                                self.settings.schedule_end, self.settings.schedule_days)

    def _active(self) -> bool:
        """Working right now: not paused by hand, and inside active hours."""
        return (not self.settings.paused) and self._scheduled()

    def _toggle_schedule(self, on: bool) -> None:
        self.settings.schedule_enabled = on
        self._sync_schedule_controls()
        self.timeline.add("Active hours on" if on else "Active hours off - runs any time", "ok")
        self._apply_state()
        self._refresh_chips()
        self.settings.save()

    def _schedule_changed(self, *_args) -> None:
        try:
            self.settings.schedule_start = (int(self.start_hour.currentText()) * 60
                                            + int(self.start_minute.currentText()))
            self.settings.schedule_end = (int(self.end_hour.currentText()) * 60
                                          + int(self.end_minute.currentText()))
        except (ValueError, AttributeError):
            return
        self.timeline.add(f"Active hours {self._schedule_summary()}", "ok")
        self._apply_state()
        self._refresh_chips()
        self.settings.save()

    def _toggle_day(self, index: int) -> None:
        days = set(self.settings.schedule_days)
        days.symmetric_difference_update({index})
        if not days:                      # a week with no days would never run
            days = {index}
        self.settings.schedule_days = sorted(days)
        self._paint_days()
        self._apply_state()
        self._refresh_chips()
        self.settings.save()

    def _set_days(self, days: list[int]) -> None:
        self.settings.schedule_days = sorted(days)
        self._paint_days()
        self._apply_state()
        self._refresh_chips()
        self.settings.save()

    def _paint_days(self) -> None:
        for index, button in self.day_buttons.items():
            chosen = index in self.settings.schedule_days
            button.setChecked(chosen)
            button.setStyleSheet(f"""
                QPushButton {{
                    background: {ACCENT if chosen else CARD};
                    color: {'#3A2E05' if chosen else MUTED};
                    border: 1px solid {ACCENT if chosen else BORDER};
                    border-radius: 9px;
                }}
                QPushButton:hover {{ border-color: {ACCENT_LO}; }}
                QPushButton:disabled {{ color: {FAINT}; background: {BG_DEEP}; border-color: {BORDER}; }}
            """)

    def _sync_schedule_controls(self) -> None:
        on = self.settings.schedule_enabled
        widgets = [self.start_hour, self.start_minute, self.end_hour, self.end_minute,
                   self.weekdays_button, self.alldays_button]
        widgets += list(self.day_buttons.values())
        for widget in widgets:
            widget.setEnabled(on)

    def _schedule_summary(self) -> str:
        if not self.settings.schedule_enabled:
            return "any time"
        start, end = self.settings.schedule_start, self.settings.schedule_end
        return f"{start // 60:02d}:{start % 60:02d}-{end // 60:02d}:{end % 60:02d}"

    def _apply_state(self) -> None:
        paused = self.settings.paused
        scheduled = self._scheduled()
        if paused:
            badge, background, colour = "PAUSED", "#FBE9C9", "#8A6A00"
            headline = "Paused"
        elif not scheduled:
            badge, background, colour = "SCHEDULED", "#F3E7CC", "#7A5A00"
            headline = "Outside active hours"
        else:
            badge, background, colour = "RUNNING", ACCENT_SOFT, "#7A5F00"
            headline = "Keeping Slack awake"
        self.pause_button.setText("Resume" if paused else "Pause")
        self.action_pause.setText("Resume" if paused else "Pause")
        self.status_badge.setText(badge)
        self.status_badge.setStyleSheet(
            f"QLabel {{ background: {background}; color: {colour};"
            f" border-radius: 9px; padding: 5px 10px; }}"
        )
        self.headline.setText(headline)
        if self.settings.keep_awake and not paused and scheduled:
            set_awake(True)
            self._awake_applied = True
        else:
            set_awake(False)
            self._awake_applied = False
        self._refresh_stats()

    def _refresh_stats(self) -> None:
        self.stat_checks.set_value(str(self.settings.checks))
        self.stat_nudges.set_value(str(self.settings.nudges))
        minutes = self.settings.awake_seconds // 60
        self.stat_awake.set_value(f"{minutes}m" if minutes else f"{self.settings.awake_seconds}s")
        idle = idle_seconds()
        self.stat_idle.set_value(f"{int(idle // 60)}m" if idle >= 60 else f"{int(idle)}s")
        self._update_ring()

    def _refresh_chips(self) -> None:
        state, _window = slack_state()
        tone = {"running": "ok", "in tray": "banana"}.get(state, "muted")
        self.chip_slack.set(state, tone)
        self.chip_threshold.set(f"{self.settings.interval_minutes} min")
        self.chip_sleep.set("on" if self.settings.keep_awake and self._active() else "off",
                            "ok" if self.settings.keep_awake and self._active() else "muted")
        if self.settings.schedule_enabled:
            self.chip_schedule.set(self._schedule_summary(),
                                   "ok" if self._scheduled() else "warn")
        else:
            self.chip_schedule.set("any time", "muted")

    def _update_ring(self) -> None:
        now = datetime.now()
        if self.settings.paused:
            self.ring.set_state(0.0, "--:--", "paused", "PAUSED")
            self.subline.setText("Paused - resume from the button above")
            return
        if not self._scheduled():
            seconds = seconds_until_active(now, self.settings.schedule_start,
                                           self.settings.schedule_end, self.settings.schedule_days)
            hours, rest = divmod(max(0, seconds), 3600)
            minutes, secs = divmod(rest, 60)
            caption = f"{hours:02d}:{minutes:02d}" if hours else f"{minutes:02d}:{secs:02d}"
            self.ring.set_state(0.0, caption, "idle", "RESUMES IN")
            start = f"{self.settings.schedule_start // 60:02d}:{self.settings.schedule_start % 60:02d}"
            self.subline.setText(f"Outside active hours - back at {start}")
            return
        total = max(1, self.settings.interval_minutes * 60)
        remaining = max(0.0, self.next_check_at - time.time())
        progress = 1.0 - remaining / total
        caption = f"{int(remaining) // 60:02d}:{int(remaining) % 60:02d}"
        self.ring.set_state(progress, caption, "running", "UNTIL NEXT CHECK")
        self.subline.setText(f"Next check in {caption}")

    # -- actions ------------------------------------------------------------

    def tick(self) -> None:
        active = self._active()
        if active != getattr(self, "_was_active", None):
            self._was_active = active
            if active:
                self.next_check_at = time.time() + self.settings.interval_minutes * 60
                self.timeline.add("Active hours began", "ok")
            elif not self.settings.paused:
                self.timeline.add("Outside active hours - paused", "warn")
            self._apply_state()
        if active:
            self.settings.awake_seconds += 1
            if time.time() >= self.next_check_at:
                self.run_check(manual=False)
        self._refresh_stats()
        self._ticks = getattr(self, "_ticks", 0) + 1
        if self._ticks % 5 == 0:
            self._refresh_chips()
        if self._ticks % 20 == 0:
            self.settings.save()

    def run_check(self, manual: bool = False) -> None:
        idle = idle_seconds()
        threshold = self.settings.interval_minutes * 60
        did_nudge = False
        if (manual or self._active()) and (manual or idle >= min(threshold, 60)):
            if self.settings.bring_slack_forward:
                window = find_slack_window()
                if window and focus_window(window):
                    self.timeline.add("Brought Slack to the front", "banana")
            nudge_pointer()
            did_nudge = True
            self.settings.nudges += 1
            self.last_nudge.setText(datetime.now().strftime("%H:%M"))
            self.last_nudge_sub.setText(f"machine was idle {int(idle // 60)}m {int(idle % 60)}s")
            self.timeline.add(
                f"Nudged the pointer (machine idle {int(idle // 60)}m {int(idle % 60)}s)".replace(" 0s", "s"),
                "banana",
            )
        self.settings.checks += 1
        self.next_check_at = time.time() + self.settings.interval_minutes * 60
        if manual and not did_nudge:
            self.timeline.add("Manual check - machine already active", "ok")
        self._refresh_stats()
        self._update_ring()

    def toggle_pause(self) -> None:
        self.settings.paused = not self.settings.paused
        self.next_check_at = time.time() + self.settings.interval_minutes * 60
        self.timeline.add("Paused" if self.settings.paused else "Resumed", "warn" if self.settings.paused else "ok")
        self._apply_state()
        self._refresh_chips()

    def set_interval(self, minutes: int) -> None:
        self.settings.interval_minutes = minutes
        self.next_check_at = time.time() + minutes * 60
        self.timeline.add(f"Check interval set to {minutes} minutes", "ok")
        self._paint_interval_choice()
        self._update_ring()
        self._refresh_chips()
        self.settings.save()

    def _paint_interval_choice(self) -> None:
        for minutes, button in self.interval_buttons.items():
            chosen = minutes == self.settings.interval_minutes
            button.setStyleSheet(f"""
                QPushButton {{
                    background: {ACCENT if chosen else CARD};
                    color: {'#3A2E05' if chosen else MUTED};
                    border: 1px solid {ACCENT if chosen else BORDER};
                    border-radius: 9px;
                }}
                QPushButton:hover {{ border-color: {ACCENT_LO}; }}
            """)
            button.setChecked(chosen)

    def _toggle_awake(self, on: bool) -> None:
        self.settings.keep_awake = on
        set_awake(bool(on and not self.settings.paused))
        self.timeline.add("Sleep prevention on" if on else "Sleep prevention off", "ok" if on else "warn")
        self._refresh_chips()
        self.settings.save()

    def _toggle_slack(self, on: bool) -> None:
        self.settings.bring_slack_forward = on
        self.timeline.add("Slack comes forward on idle" if on else "Slack stays in place", "ok")
        self.settings.save()

    def _toggle_autostart(self, on: bool) -> None:
        ok = set_autostart(on)
        if ok:
            self.settings.start_with_windows = on
            self.timeline.add("Starts with Windows" if on else "Autostart removed", "ok")
        else:
            self.timeline.add("Windows refused the autostart change", "warn")
            self.toggle_autostart.blockSignals(True)
            self.toggle_autostart.setChecked(not on)
            self.toggle_autostart.blockSignals(False)
        self.settings.save()

    def _clear_activity(self) -> None:
        self.timeline.items.clear()
        self.timeline.update()

    # -- window / tray ------------------------------------------------------

    def _tray_activated(self, reason) -> None:
        if reason in (QSystemTrayIcon.ActivationReason.Trigger,
                      QSystemTrayIcon.ActivationReason.DoubleClick):
            self.show_from_tray()

    def show_from_tray(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event) -> None:
        if self.tray.isSystemTrayAvailable() and not self._quitting:
            event.ignore()
            self.hide()
            if not self._tray_note_shown:
                self.tray.showMessage("Slack Keep Alive",
                                      "Still running in the tray. Quit from the tray menu.",
                                      QSystemTrayIcon.MessageIcon.Information, 4000)
                self._tray_note_shown = True
            return
        super().closeEvent(event)

    def quit_app(self) -> None:
        self._quitting = True
        self.settings.save()
        set_awake(False)
        self.tray.hide()
        QApplication.quit()

    _quitting = False


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("Slack Keep Alive")
    app.setApplicationDisplayName("Slack Keep Alive")
    app.setQuitOnLastWindowClosed(False)

    lock = QLockFile(str(DATA_DIR / "app.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(100):
        return 0

    settings = Settings().load()
    window = MainWindow(settings)
    window.show()
    paint_titlebar(window)
    window.check_button.setFocus()
    QTimer.singleShot(0, lambda: window.right_scroll.verticalScrollBar().setValue(0))

    # Design preview: --shot=<path> renders the window and exits.
    shot = next((a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("--shot=")), None)
    if shot:
        def _save_preview() -> None:
            window.toggle_schedule.setChecked(True)
            window.right_scroll.verticalScrollBar().setValue(0)
            window.last_nudge.setText(datetime.now().strftime("%H:%M"))
            window.last_nudge_sub.setText("machine was idle 6m 12s")
            window.timeline.add("Brought Slack to the front", "ok")
            window.timeline.add("Nudged the pointer (machine idle 6m 12s)", "banana")
            window.grab().save(shot, "PNG")
            app.quit()
        QTimer.singleShot(1400, _save_preview)

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())

