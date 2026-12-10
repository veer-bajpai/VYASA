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
    clamped and the window stays centred at the top of the main screen. (Attributes starting with _ are
    not exposed to the page.)"""

    def __init__(self, screen_width: int) -> None:
        self._window = None
        self._screen_width = screen_width

    def resize(self, width, height) -> bool:
        if self._window is None:
            return False
        w = int(max(220, min(900, float(width))))
        h = int(max(44, min(900, float(height))))
        self._window.resize(w, h)
        self._window.move(int(max(0, (self._screen_width - w) / 2)), 0)
        return True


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
                  resizable=False, background_color="#000000", text_select=False, focus=True)
    try:
        win = webview.create_window("Vyasa", url, transparent=True, **kwargs)   # round corners where supported
    except TypeError:
        win = webview.create_window("Vyasa", url, **kwargs)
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
