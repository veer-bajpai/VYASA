"""Windows UI Automation backend (pywinauto, `uia`). Semantic control: Vyasa finds a button by
its accessible name and invokes it, instead of clicking pixels. Windows only; every method is
blocking and runs in a worker thread (with COM initialised for that thread)."""
from __future__ import annotations

import re
import sys

from ..vision.privacy import WindowInfo
from .model import ControlError, Element

_SPECIAL = {"enter": "{ENTER}", "return": "{ENTER}", "tab": "{TAB}", "escape": "{ESC}", "esc": "{ESC}",
            "space": "{SPACE}", "backspace": "{BACKSPACE}", "delete": "{DELETE}", "del": "{DELETE}",
            "home": "{HOME}", "end": "{END}", "pageup": "{PGUP}", "pagedown": "{PGDN}", "page up": "{PGUP}",
            "page down": "{PGDN}", "up": "{UP}", "down": "{DOWN}", "left": "{LEFT}", "right": "{RIGHT}",
            "insert": "{INSERT}", "plus": "{+}", "minus": "-", **{f"f{i}": f"{{F{i}}}" for i in range(1, 13)}}
_MODS = {"ctrl": "^", "control": "^", "alt": "%", "shift": "+"}


def to_send_keys(keys: str) -> str:
    """'ctrl+shift+t' -> '^+t', 'alt+f4' -> '%{F4}', 'win+d' -> '{VK_LWIN down}d{VK_LWIN up}'."""
    parts = [p.strip().lower() for p in re.split(r"\s*\+\s*", keys.strip()) if p.strip()]
    if not parts:
        raise ControlError("Which keys?")
    *mods, key = parts
    if key in _MODS and not mods:
        raise ControlError("That's only a modifier key.")
    k = _SPECIAL.get(key, key if len(key) == 1 else None)
    if k is None:
        raise ControlError(f"I don't know the key “{key}”.")
    if "win" in mods or "windows" in mods:
        rest = "".join(_MODS[m] for m in mods if m in _MODS)
        return "{VK_LWIN down}" + rest + k + "{VK_LWIN up}"
    unknown = [m for m in mods if m not in _MODS]
    if unknown:
        raise ControlError(f"I don't know the key “{unknown[0]}”.")
    return "".join(_MODS[m] for m in mods) + k


def escape_text(text: str) -> str:
    """Literal text for send_keys: its control characters must be wrapped in braces."""
    return re.sub(r"([+^%~(){}\[\]])", r"{\1}", text)


def _com() -> None:
    try:
        import comtypes
        comtypes.CoInitialize()
    except Exception:
        pass


class UIABackend:
    name = "uia"

    @staticmethod
    def available() -> bool:
        if sys.platform != "win32":
            return False
        try:
            import pywinauto  # noqa: F401
            return True
        except Exception:
            return False

    def _wrapper(self, win: WindowInfo):
        _com()
        from pywinauto import Desktop
        if not win or not win.handle:
            raise ControlError("I can't tell which window to use.")
        try:
            return Desktop(backend="uia").window(handle=win.handle).wrapper_object()
        except Exception as e:
            raise ControlError("That window isn't available any more.") from e

    def controls(self, win: WindowInfo, limit: int = 600) -> list[Element]:
        w = self._wrapper(win)
        out: list[Element] = []
        for c in w.descendants():
            if len(out) >= limit:
                break
            ei = c.element_info
            try:
                if not ei.visible:
                    continue
                r = ei.rectangle
                if r.right - r.left <= 0 or r.bottom - r.top <= 0:
                    continue
                try:
                    is_pw = bool(ei.element.CurrentIsPassword)
                except Exception:
                    is_pw = False
                value = ""
                if not is_pw:
                    try:
                        value = str(c.iface_value.CurrentValue or "")[:200]
                    except Exception:
                        value = ""
                out.append(Element(name=ei.name or "", control_type=ei.control_type or "",
                                   rect=(r.left, r.top, r.right, r.bottom), enabled=bool(ei.enabled),
                                   is_password=is_pw, value=value, automation_id=ei.automation_id or "",
                                   handle=c))
            except Exception:
                continue                       # controls can vanish while we walk the tree
        return out

    def click(self, el: Element) -> str:
        _com()
        c = el.handle
        for how, fn in (("invoke", lambda: c.invoke()), ("toggle", lambda: c.toggle()),
                        ("select", lambda: c.select()), ("click", lambda: c.click_input())):
            try:
                fn()
                return how
            except Exception:
                continue
        raise ControlError(f"I couldn't press {el.label()}.")

    def set_text(self, el: Element, text: str) -> str:
        _com()
        c = el.handle
        try:
            c.set_edit_text(text)                       # Value pattern: exact, no keystrokes
            return "value"
        except Exception:
            try:
                c.set_focus()
                c.type_keys("^a{BACKSPACE}" + escape_text(text), with_spaces=True, with_tabs=True,
                            with_newlines=False, pause=0.01)
                return "keys"
            except Exception as e:
                raise ControlError(f"I couldn't type into {el.label()}.") from e

    def read_value(self, el: Element) -> str:
        _com()
        c = el.handle
        try:
            return str(c.iface_value.CurrentValue or "")
        except Exception:
            try:
                return c.window_text() or ""
            except Exception:
                return ""

    def press(self, keys: str) -> None:
        _com()
        from pywinauto.keyboard import send_keys
        send_keys(to_send_keys(keys), pause=0.02)

    def focus(self, win: WindowInfo) -> None:
        w = self._wrapper(win)
        try:
            if w.is_minimized():
                w.restore()
            w.set_focus()
        except Exception as e:
            raise ControlError("I couldn't bring that window to the front.") from e

    def scroll(self, win: WindowInfo, direction: str, amount: int) -> None:
        _com()
        from pywinauto import mouse
        if not win.rect:
            raise ControlError("I can't tell where that window is.")
        l, t, r, b = win.rect
        dist = amount if direction == "up" else -amount
        mouse.scroll(coords=((l + r) // 2, (t + b) // 2), wheel_dist=dist)

    def click_point(self, x: int, y: int) -> None:
        """Coordinate fallback only; the controller limits where this may land."""
        _com()
        from pywinauto import mouse
        mouse.click(button="left", coords=(int(x), int(y)))
