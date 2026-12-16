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


STAGE = (1000, 860)          # the island's window, in CSS pixels: room for the widest page and the tab pills
MAX_BOXES = 6


class IslandApi:
    """What the island page may ask the native window, and nothing else (names starting with _ aren't exposed):
    - setup(): size the window to the stage, centred at the top of the main screen, off the taskbar
    - shape(boxes): cut the window to the island's shape (the notch and the tab pills), every animation frame;
      clicks outside it go through to the windows underneath. False if Windows wouldn't do it.
    - fit(width, height): the fallback when shaping fails: the window shrinks to the island instead
    - quit(): close the island, which stops Vyasa (the red x)
    The window itself never resizes while shaping works: the island springs between sizes inside it, as in urPal."""

    def __init__(self, screen_width: int = 1920) -> None:
        self._window = None
        self._screen_width = screen_width
        self._shown = False
        self._warned = False
        self._logged = False
        self._last = None

    def setup(self) -> bool:
        if self._window is None:
            return False
        self._shown = True
        ok = _stage(self._window)
        if not ok:                                              # not Windows, or Win32 refused: plain window at the top
            self._window.resize(*STAGE)
            self._window.move(int(max(0, (self._screen_width - STAGE[0]) / 2)), 0)
        try:
            self._window.show()
        except Exception:
            pass
        if ok and self._last:                                   # showing can drop the shape: put it back
            _apply_shape(self._window, self._last)
        return ok

    def shape(self, boxes) -> bool:
        if self._window is None:
            return False
        try:
            parsed = _parse_boxes(boxes)
        except (ValueError, TypeError):
            return False
        ok = _apply_shape(self._window, parsed)
        if ok:
            self._last = parsed
            if not self._logged:
                self._logged = True
                log.info("Island shaped (%d boxes, window %s).", len(parsed), _hwnd(self._window))
        if not ok and not self._warned:
            self._warned = True
            log.warning("The island couldn't cut its window to the notch's shape; it shrinks the window instead.")
        return ok

    def fit(self, width, height) -> bool:
        if self._window is None:
            return False
        w = int(max(120, min(STAGE[0], float(width))))
        h = int(max(32, min(STAGE[1], float(height))))
        if not _place(self._window, w, h):
            self._window.resize(w, h)
            self._window.move(int(max(0, (self._screen_width - w) / 2)), 0)
        return True

    def quit(self) -> bool:
        if self._window is None:
            return False
        self._window.destroy()
        return True


def _parse_boxes(raw) -> list[dict]:
    """The page's boxes, checked: at most a few, whole numbers, inside a sane range."""
    items = json.loads(raw) if isinstance(raw, str) else raw
    if not isinstance(items, list):
        raise ValueError("boxes")
    out = []
    for b in items[:MAX_BOXES]:
        if not isinstance(b, dict) or b.get("t") not in ("shell", "pill"):
            continue
        v = {k: int(max(-50, min(8000, float(b.get(k, 0))))) for k in ("x", "y", "w", "h", "r", "s")}
        if v["w"] > 0 and v["h"] > 0:
            out.append({"t": b["t"], **v})
    return out


# ---------- Win32, with exact types (untyped ctypes calls can cut 64-bit handles and fail silently) ----------
_W = None


def _win32():
    global _W
    if _W is not None:
        return _W
    import ctypes
    from ctypes import wintypes as W

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", W.DWORD), ("rcMonitor", W.RECT), ("rcWork", W.RECT), ("dwFlags", W.DWORD)]
    u32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    HRGN, I = W.HANDLE, ctypes.c_int
    sig = {
        (gdi, "CreateRectRgn"): ([I] * 4, HRGN), (gdi, "CreateRoundRectRgn"): ([I] * 6, HRGN),
        (gdi, "CreateEllipticRgn"): ([I] * 4, HRGN), (gdi, "CombineRgn"): ([HRGN, HRGN, HRGN, I], I),
        (gdi, "DeleteObject"): ([W.HANDLE], W.BOOL),
        (u32, "SetWindowRgn"): ([W.HWND, HRGN, W.BOOL], I),
        (u32, "SetWindowPos"): ([W.HWND, W.HWND, I, I, I, I, W.UINT], W.BOOL),
        (u32, "MonitorFromPoint"): ([W.POINT, W.DWORD], W.HANDLE),
        (u32, "GetMonitorInfoW"): ([W.HANDLE, ctypes.POINTER(MONITORINFO)], W.BOOL),
        (u32, "GetWindowThreadProcessId"): ([W.HWND, ctypes.POINTER(W.DWORD)], W.DWORD),
        (u32, "GetWindowTextW"): ([W.HWND, W.LPWSTR, I], I),
        (u32, "FindWindowW"): ([W.LPCWSTR, W.LPCWSTR], W.HWND),
    }
    for (lib, name), (args, res) in sig.items():
        f = getattr(lib, name)
        f.argtypes, f.restype = args, res
    try:
        u32.GetDpiForWindow.argtypes, u32.GetDpiForWindow.restype = [W.HWND], W.UINT
    except AttributeError:
        pass
    long_ptr = ctypes.c_ssize_t
    get_long = getattr(u32, "GetWindowLongPtrW", None) or u32.GetWindowLongW
    set_long = getattr(u32, "SetWindowLongPtrW", None) or u32.SetWindowLongW
    get_long.argtypes, get_long.restype = [W.HWND, I], long_ptr
    set_long.argtypes, set_long.restype = [W.HWND, I, long_ptr], long_ptr
    enum_proc = ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
    u32.EnumWindows.argtypes, u32.EnumWindows.restype = [enum_proc, W.LPARAM], W.BOOL
    _W = dict(ctypes=ctypes, W=W, u32=u32, gdi=gdi, MONITORINFO=MONITORINFO, get_long=get_long,
              set_long=set_long, enum_proc=enum_proc)
    return _W


def _hwnd(window) -> int | None:
    h = _child_or_window(window)
    if not h or os.name != "nt":
        return h
    try:
        import ctypes
        from ctypes import wintypes as W
        u32 = ctypes.WinDLL("user32")
        u32.GetAncestor.argtypes, u32.GetAncestor.restype = [W.HWND, W.UINT], W.HWND
        root = u32.GetAncestor(h, 2)          # GA_ROOT: the outer window
        return int(root) if root else h
    except Exception:
        return h


def _child_or_window(window) -> int | None:
    """The island's window handle: pywebview's form, or else the window of this process with the island's title."""
    try:
        h = int(window.native.Handle.ToInt64())
        if h:
            return h
    except Exception:
        pass
    if os.name != "nt":
        return None
    try:
        w = _win32()
        ctypes, W, u32 = w["ctypes"], w["W"], w["u32"]
        found: list[int] = []
        me = os.getpid()

        def check(hwnd, _):
            pid = W.DWORD()
            u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value == me:
                buf = ctypes.create_unicode_buffer(256)
                u32.GetWindowTextW(hwnd, buf, 256)
                if buf.value == window.title:
                    found.append(hwnd)
                    return False
            return True
        u32.EnumWindows(w["enum_proc"](check), 0)
        return found[0] if found else (u32.FindWindowW(None, window.title) or None)
    except Exception:
        log.warning("couldn't find the island's window", exc_info=True)
        return None


def _scale(w, hwnd) -> float:
    try:
        return (w["u32"].GetDpiForWindow(hwnd) or 96) / 96
    except Exception:
        return 1.0


def _main_screen(w):
    info = w["MONITORINFO"]()
    info.cbSize = w["ctypes"].sizeof(info)
    mon = w["u32"].MonitorFromPoint(w["W"].POINT(0, 0), 1)
    w["u32"].GetMonitorInfoW(mon, w["ctypes"].byref(info))
    return info.rcMonitor


def _stage(window) -> bool:
    """Win32, physical pixels: the stage at the top centre of the main screen, always on top, no taskbar
    button, and invisible until the page sends the island's shape."""
    if os.name != "nt":
        return False
    try:
        w = _win32()
        hwnd = _hwnd(window)
        if not hwnd:
            log.warning("The island's window wasn't found; using a plain window.")
            return False
        u32, gdi, ctypes = w["u32"], w["gdi"], w["ctypes"]
        k = _scale(w, hwnd)
        pw, ph = round(STAGE[0] * k), round(STAGE[1] * k)
        m = _main_screen(w)
        GWL_EXSTYLE, WS_EX_TOOLWINDOW, WS_EX_APPWINDOW = -20, 0x80, 0x40000
        style = w["get_long"](hwnd, GWL_EXSTYLE)
        w["set_long"](hwnd, GWL_EXSTYLE, (style | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW)
        try:                                                       # no Windows 11 border or rounding of its own
            dwm = ctypes.WinDLL("dwmapi")
            none, square = ctypes.c_int(-2), ctypes.c_int(1)
            dwm.DwmSetWindowAttribute(w["W"].HWND(hwnd), 34, ctypes.byref(none), 4)
            dwm.DwmSetWindowAttribute(w["W"].HWND(hwnd), 33, ctypes.byref(square), 4)
        except Exception:
            pass
        if not u32.SetWindowRgn(hwnd, gdi.CreateRectRgn(0, 0, 0, 0), True):   # hidden until the shape arrives (re-sent 4x/s)
            log.warning("Windows refused the island's window shape.")
            return False
        x = m.left + max(0, (m.right - m.left - pw) // 2)
        u32.SetWindowPos(hwnd, w["W"].HWND(-1), x, m.top, pw, ph, 0x0010 | 0x0020)   # topmost, no focus, frame changed
        log.info("Island window ready: %dx%d px at %d,%d (scale %.2f).", pw, ph, x, m.top, k)
        return True
    except Exception:
        log.warning("couldn't set up the island window", exc_info=True)
        return False


def _place(window, w_css: int, h_css: int) -> bool:
    """The fallback: the window is exactly the island's size, centred at the top of the main screen."""
    if os.name != "nt":
        return False
    try:
        w = _win32()
        hwnd = _hwnd(window)
        if not hwnd:
            return False
        k = _scale(w, hwnd)
        pw, ph = round(w_css * k), round(h_css * k)
        m = _main_screen(w)
        w["u32"].SetWindowRgn(hwnd, None, True)
        x = m.left + max(0, (m.right - m.left - pw) // 2)
        return bool(w["u32"].SetWindowPos(hwnd, w["W"].HWND(-1), x, m.top, pw, ph, 0x0010))
    except Exception:
        log.warning("couldn't place the island", exc_info=True)
        return False


def _apply_shape(window, boxes: list[dict]) -> bool:
    """The notch: a rectangle hanging from the top with round bottom corners, plus its two shoulders (a square
    with a quarter circle cut out, curving into the screen edge), plus each tab pill. One Win32 region."""
    if os.name != "nt" or not boxes:
        return False
    try:
        w = _win32()
        hwnd = _hwnd(window)
        if not hwnd:
            return False
        gdi, u32 = w["gdi"], w["u32"]
        RGN_AND, RGN_OR, RGN_DIFF = 1, 2, 4
        total = gdi.CreateRectRgn(0, 0, 0, 0)
        temps = []

        def add(rgn, mode=RGN_OR, into=None):
            target = into if into is not None else total
            gdi.CombineRgn(target, target, rgn, mode)
            temps.append(rgn)
        for b in boxes:
            x, y, bw, bh, r = b["x"], b["y"], b["w"], b["h"], b["r"]
            if b["t"] == "pill":
                add(gdi.CreateRoundRectRgn(x, y, x + bw + 1, y + bh + 1, 2 * r, 2 * r))
                continue
            d = max(2, min(2 * r, bw, 2 * bh))
            body = gdi.CreateRoundRectRgn(x, y - d, x + bw + 1, y + bh + 1, d, d)   # square top, round bottom
            add(gdi.CreateRectRgn(x, y, x + bw, y + bh + 1), RGN_AND, body)
            add(body)
            sh = b["s"]
            if sh > 0:                                               # the shoulders
                for ex, cx in ((x - sh, x - 2 * sh), (x + bw, x + bw)):
                    ear = gdi.CreateRectRgn(ex, y, ex + sh, y + sh)
                    add(gdi.CreateEllipticRgn(cx, y, cx + 2 * sh, y + 2 * sh), RGN_DIFF, ear)   # quarter circle out
                    add(ear)
        ok = bool(u32.SetWindowRgn(hwnd, total, True))             # Windows owns `total` now
        if not ok:
            temps.append(total)
        for t in temps:
            gdi.DeleteObject(t)
        return ok
    except Exception:
        log.warning("couldn't shape the island", exc_info=True)
        return False


def open_island(url: str) -> bool:
    """The island: a frameless, always-on-top stage at the top of the screen, cut to the notch's shape.
    Blocks until it's closed. False if pywebview isn't available."""
    try:
        import webview  # pywebview
    except ImportError:
        return False
    try:
        width = int(webview.screens[0].width) if webview.screens else 1920
    except Exception:
        width = 1920
    api = IslandApi(width)
    win = webview.create_window("Vyasa Island", url, js_api=api, width=STAGE[0], height=STAGE[1],
                                x=int(max(0, (width - STAGE[0]) / 2)), y=0, frameless=True, on_top=True,
                                resizable=False, background_color="#000000", text_select=False,
                                hidden=True, min_size=(120, 32))
    api._window = win

    def safety_net():                                   # if the page never asks (an old cached page, an error),
        time.sleep(6)                                   # show the island anyway instead of an invisible app
        if not api._shown:
            api.setup()
    win.events.loaded += lambda *a: threading.Thread(target=safety_net, daemon=True).start()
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
