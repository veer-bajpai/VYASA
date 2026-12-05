"""Window information on Windows through plain Win32 calls (ctypes, no extra packages).
On other systems these return nothing, so the rest of Vyasa keeps working."""
from __future__ import annotations

import sys

import psutil

from .privacy import WindowInfo

WINDOWS = sys.platform == "win32"
_dpi_set = False


def ensure_dpi_aware() -> None:
    """Make window coordinates match real screen pixels on scaled (125%, 150%) displays."""
    global _dpi_set
    if not WINDOWS or _dpi_set:
        return
    import ctypes
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)        # per-monitor aware
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass
    _dpi_set = True


def _info(hwnd: int) -> WindowInfo | None:
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    length = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    try:
        proc = psutil.Process(pid.value).name()
    except psutil.Error:
        proc = ""
    rect = wintypes.RECT()
    # DWM's frame bounds exclude the invisible resize border that GetWindowRect includes
    try:
        ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(rect), ctypes.sizeof(rect))
    except Exception:
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
    return WindowInfo(title=buf.value, process=proc, pid=pid.value,
                      rect=(rect.left, rect.top, rect.right, rect.bottom), handle=int(hwnd))


def active_window() -> WindowInfo | None:
    if not WINDOWS:
        return None
    import ctypes
    ensure_dpi_aware()
    hwnd = ctypes.windll.user32.GetForegroundWindow()
    return _info(hwnd) if hwnd else None


def is_minimized(win: WindowInfo) -> bool:
    if not WINDOWS or not win.handle:
        return False
    import ctypes
    return bool(ctypes.windll.user32.IsIconic(win.handle))


def list_windows() -> list[WindowInfo]:
    """Visible top-level windows with a title, in Z-order (front first). Hidden 'cloaked'
    windows (suspended Store apps, other virtual desktops) are skipped."""
    if not WINDOWS:
        return []
    import ctypes
    from ctypes import wintypes
    ensure_dpi_aware()
    user32 = ctypes.windll.user32
    found: list[WindowInfo] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        if not user32.IsWindowVisible(hwnd) or user32.GetWindowTextLengthW(hwnd) == 0:
            return True
        cloaked = wintypes.DWORD()
        try:
            ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
        except Exception:
            cloaked.value = 0
        if cloaked.value:
            return True
        info = _info(hwnd)
        if info and info.title not in ("Program Manager", "Windows Input Experience"):
            found.append(info)
        return True

    user32.EnumWindows(each, 0)
    return found
