"""The Vyasa desktop window (Milestone 7).

`python -m vyasa desktop` starts Vyasa (voice, or typing with --text) and its local API in a
background thread, then opens the app in a native window with pywebview, which uses the
Edge WebView2 already on Windows. Closing the window stops Vyasa.

- One instance: if Vyasa is already answering on the port, only a window is opened.
- The window loads only http://127.0.0.1:<port>/app; no Python functions are exposed to the
  page (no js_api), so the page has exactly the powers of the browser face, nothing more.
- Without pywebview the app opens in your default browser instead.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
import urllib.request

log = logging.getLogger("vyasa.desktop")


def is_running(port: int, timeout: float = 1.0) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/status", timeout=timeout) as r:
            return "state" in json.loads(r.read().decode("utf-8"))
    except Exception:
        return False


def wait_until_up(port: int, timeout_s: float = 30.0, alive=lambda: True) -> bool:
    end = time.monotonic() + timeout_s
    while time.monotonic() < end and alive():
        if is_running(port, 0.5):
            return True
        time.sleep(0.25)
    return False


def open_window(url: str) -> bool:
    """Blocks until the window is closed. False if pywebview isn't available."""
    try:
        import webview  # pywebview
    except ImportError:
        return False
    webview.create_window("Vyasa", url, width=1440, height=900, min_size=(980, 640),
                          background_color="#05070A", text_select=True)
    webview.start(private_mode=False)           # main thread; returns when the window closes
    return True


class IslandApi:
    """The only thing the island page may ask the native window: fit itself to the island. Sizes are
    clamped and the window stays centred at the top of the main screen; Windows then cuts the window to
    the island's shape (square top, round bottom corners), so nothing of the window shows around it.
    (Attributes starting with _ are not exposed to the page.)"""

    def __init__(self, screen_width: int) -> None:
        self._window = None
        self._screen_width = screen_width

    def resize(self, width, height, radius=24) -> bool:
        if self._window is None:
            return False
        w = int(max(120, min(900, float(width))))
        h = int(max(32, min(900, float(height))))
        r = int(max(0, min(40, float(radius))))
        if not _place(self._window, w, h, r):                  # not Windows, or no window handle yet
            self._window.resize(w, h)
            self._window.move(int(max(0, (self._screen_width - w) / 2)), 0)
        return True


def _hwnd(window) -> int | None:
    try:
        return int(window.native.Handle.ToInt64())          # pywebview's WinForms form
    except Exception:
        pass
    try:
        import ctypes
        return ctypes.windll.user32.FindWindowW(None, window.title) or None
    except Exception:
        return None


def _place(window, w_css: int, h_css: int, radius_css: int) -> bool:
    """Size, centre and shape the island in physical pixels with Win32, so display scaling (125%, 150% ...)
    can't push it off-centre or leave a gap: the window is exactly the island, at the top of the main screen,
    clipped to square top and round bottom corners (a window region: works without transparency)."""
    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes
        hwnd = _hwnd(window)
        if not hwnd:
            return False
        u32, gdi = ctypes.windll.user32, ctypes.windll.gdi32
        try:
            scale = u32.GetDpiForWindow(hwnd) / 96 or 1.0
        except Exception:
            scale = 1.0
        pw, ph = round(w_css * scale), round(h_css * scale)

        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                        ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]
        mon = u32.MonitorFromPoint(wintypes.POINT(0, 0), 1)       # the main screen
        info = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
        u32.GetMonitorInfoW(mon, ctypes.byref(info))
        m = info.rcMonitor
        x = m.left + max(0, (m.right - m.left - pw) // 2)
        HWND_TOPMOST, SWP_NOACTIVATE = -1, 0x0010
        u32.SetWindowPos(hwnd, HWND_TOPMOST, x, m.top, pw, ph, SWP_NOACTIVATE)
        d = max(2, int(radius_css * scale * 2))
        rgn = gdi.CreateRoundRectRgn(0, -d, pw + 1, ph + 1, d, d)  # top corners above the window: square
        u32.SetWindowRgn(hwnd, rgn, True)                         # Windows owns the region now
        return True
    except Exception:
        log.debug("couldn't place the island", exc_info=True)
        return False


def open_island(url: str) -> bool:
    """The island: a small frameless window, always on top, centred at the top of the screen, that grows
    into the panel when you click it. Blocks until it's closed. False if pywebview isn't available."""
    try:
        import webview  # pywebview
    except ImportError:
        return False
    try:
        width = int(webview.screens[0].width) if webview.screens else 1920
    except Exception:
        width = 1920
    api = IslandApi(width)
    w, h = 360, 52
    kwargs = dict(js_api=api, width=w, height=h, x=int((width - w) / 2), y=0, frameless=True, on_top=True,
                  resizable=False, background_color="#000000", text_select=False, focus=True,
                  min_size=(120, 32))                     # pywebview's default minimum (200 x 100) left a grey box
    win = webview.create_window("Vyasa Island", url, **kwargs)
    api._window = win
    webview.start(private_mode=False)
    return True


def run(text_mode: bool, port: int, start_core, open_ui=None, path: str = "/app") -> int:
    """start_core(stop_event) runs Vyasa until stop_event is set. open_ui(url) shows the UI and
    blocks until it closes (default: the pywebview window; the terminal face passes its own)."""
    open_ui = open_ui or (lambda u: open_window(u))
    url = f"http://127.0.0.1:{port}{path}"
    if is_running(port):
        log.info("Vyasa is already running; opening a window.")
        if not open_ui(url):
            import webbrowser
            webbrowser.open(url)
        return 0
    stop = threading.Event()
    failed: list[BaseException] = []

    def core() -> None:
        try:
            start_core(stop)
        except BaseException as e:                  # shown after the window closes
            failed.append(e)
            log.exception("Vyasa stopped with an error")
        finally:
            stop.set()

    t = threading.Thread(target=core, name="vyasa-core", daemon=True)
    t.start()
    if not wait_until_up(port, alive=lambda: t.is_alive()):
        stop.set()
        t.join(10)
        log.error("Vyasa didn't start; see the messages above.")
        return 1
    try:
        if not open_ui(url):
            import webbrowser
            log.warning("pywebview isn't installed (pip install pywebview); opening the app in your browser.")
            webbrowser.open(url)
            try:
                while t.is_alive():
                    t.join(0.5)
            except KeyboardInterrupt:
                pass
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()                              # closing the UI, however it closes, stops Vyasa
    stop.set()
    t.join(10)
    return 1 if failed else 0
