"""ComputerController: one place for every way Vyasa can act on the computer.

Every action is planned first (find the exact target, decide its risk tier, write an exact
preview, and pin the target's fingerprint), then executed through the safety gateway, then
verified. Order of preference for finding a target:
1. Windows UI Automation (semantic: names and control types) for desktop apps
2. Vyasa's browser (DOM) for web pages
3. Screen position from OCR, only as a fallback, always tier 2 (asks first)
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

from ..safety import Tier
from ..vision.privacy import WindowInfo
from .browser import BrowserController
from .model import CLICKABLE, TYPABLE, ControlError, Element, best_match
from .risk import click_reason, click_tier, field_tier, keys_reason, keys_tier, norm_keys
from .windows_uia import UIABackend

log = logging.getLogger("vyasa.computer")


@dataclass
class Plan:
    tier: Tier
    preview: str
    pin: str                     # fingerprint of the exact target; execution refuses if it changed
    app: str = ""                # the app it happens in (process name, or "vyasa-browser"), for Autopilot
    why: str = ""                # why it's risky: destructive, confirm-word, submit, enter, keys, xy


BROWSER_APP = "vyasa-browser"


def app_name(win) -> str:
    return (getattr(win, "process", "") or "").lower().removesuffix(".exe") or (getattr(win, "title", "") or "").lower()


class ComputerController:
    def __init__(self, cfg, bus, vision, uia=None, browser: BrowserController | None = None) -> None:
        self.cfg = cfg
        self.bus = bus
        self.vision = vision
        self.uia = uia if uia is not None else (UIABackend() if UIABackend.available() else None)
        self.browser = browser or BrowserController(cfg.data_dir / "browser-profile",
                                                    headless=bool(cfg.get("computer.browser_headless", False)),
                                                    home=str(cfg.get("computer.browser_home", "https://www.google.com")))
        self.enabled = bool(cfg.get("computer.enabled", True))
        self.actions = 0

    # ---------- helpers ----------
    async def _front_app(self) -> str:
        try:
            return app_name(await self._run(self.vision.window_fn))
        except Exception:
            return ""

    async def _run(self, fn, *a):
        return await asyncio.get_running_loop().run_in_executor(None, fn, *a)

    def _check_enabled(self) -> None:
        if not self.enabled:
            raise ControlError("Computer control is turned off in settings.")

    async def _front(self) -> WindowInfo:
        self._check_enabled()
        if self.uia is None:
            raise ControlError("Controlling desktop apps needs Windows UI Automation (pywinauto).")
        win = await self._run(self.vision.window_fn)
        if win is None:
            raise ControlError("I can't tell which window is active.")
        reason = self.vision.policy.sensitive_reason(win)
        if reason:
            raise ControlError(f"I won't control that window: {reason}.")
        return win

    async def _emit(self, status: str, action: str, target: str = "", where: str = "", rect=None) -> None:
        await self.bus.emit("computer", status=status, action=action, target=target, where=where,
                            rect=list(rect) if rect else None)

    async def _app_elements(self, win: WindowInfo) -> list[Element]:
        return await self._run(self.uia.controls, win)

    @staticmethod
    def _pick(query: str, els: list[Element], kinds: set[str], where: str) -> Element:
        hits = best_match(query, els, kinds)
        if not hits:
            raise ControlError(f"I can't find “{query}” in {where}.")
        distinct = {(h.name.lower(), h.control_type.lower()) for h in hits}
        if len(hits) > 1 and len(distinct) == 1:
            raise ControlError(f"There are {len(hits)} controls called “{hits[0].name}” in {where}. "
                               "I'd rather not guess which one.")
        el = hits[0]
        if not el.enabled:
            raise ControlError(f"{el.label().capitalize()} is greyed out right now.")
        return el

    # ---------- click ----------
    async def plan_click_args(self, target: str, where: str = "app") -> Plan:
        return await self.plan_click(target, where)

    async def plan_click(self, name: str, where: str = "app") -> Plan:
        if where == "browser":
            self._check_enabled()
            el = await self.browser.find(name, CLICKABLE)
            st = await self.browser.state()
            return Plan(click_tier(el.name), f"Click {el.label()} on {st.get('title') or 'the page'} in Vyasa's browser",
                        el.fingerprint(st.get("url", "")), BROWSER_APP, click_reason(el.name))
        win = await self._front()
        try:
            el = self._pick(name, await self._app_elements(win), CLICKABLE, f"“{win.title}”")
            return Plan(click_tier(el.name), f"Click {el.label()} in “{win.title}”", el.fingerprint(win.title),
                        app_name(win), click_reason(el.name))
        except ControlError as missing:
            box = await self._locate_text(name)          # fallback: where the words are on screen
            if box is None:
                raise missing
            x, y = box
            return Plan(Tier.RISKY, f"Click the words “{name}” at screen position {x},{y} in "
                                    f"“{win.title}” (found by reading the screen, not by control name)",
                        f"xy:{x},{y}:{win.title}", app_name(win), "xy")

    async def click(self, name: str, where: str = "app", pin: str = "") -> dict:
        if where == "browser":
            el = await self.browser.find(name, CLICKABLE)
            st = await self.browser.state()
            self._check_pin(pin, el.fingerprint(st.get("url", "")))
            await self._emit("acting", "click", el.name, "browser")
            r = await self.browser.click(el)
            await self._emit("done", "click", el.name, "browser")
            self.actions += 1
            return {"verified": r.get("verified"), "say": self._click_say(el, r)}
        win = await self._front()
        if pin.startswith("xy:"):
            return await self._click_xy(name, win, pin)
        els = await self._app_elements(win)
        el = self._pick(name, els, CLICKABLE, f"“{win.title}”")
        self._check_pin(pin, el.fingerprint(win.title))
        await self._emit("acting", "click", el.name, win.title, el.rect)
        how = await self._run(self.uia.click, el)
        await asyncio.sleep(0.3)
        after = await self._run(self.vision.window_fn)
        changed = after is None or after.title != win.title or after.handle != win.handle
        if not changed:
            now = {e.fingerprint(win.title) for e in await self._app_elements(win)}
            changed = el.fingerprint(win.title) not in now or len(now) != len(els)
        await self._emit("done", "click", el.name, win.title, el.rect)
        self.actions += 1
        return {"verified": True if changed else None, "how": how,
                "say": f"Clicked {el.label()}." + ("" if changed else " Nothing visibly changed, though.")}

    @staticmethod
    def _click_say(el: Element, r: dict) -> str:
        if el.control_type in ("checkbox", "radiobutton"):
            return f"{'Ticked' if r.get('checked') else 'Unticked'} {el.label()}."
        if r.get("changed") == "page":
            return f"Clicked {el.label()}. The page changed."
        if r.get("changed") == "content":
            return f"Clicked {el.label()}."
        return f"Clicked {el.label()}. Nothing visibly changed, though."

    @staticmethod
    def _check_pin(pin: str, now: str) -> None:
        if pin and pin != now:
            raise ControlError("The screen changed after you approved, so I stopped.")

    async def _locate_text(self, text: str) -> tuple[int, int] | None:
        """OCR the active window and return the centre (screen pixels) of a unique match."""
        if self.vision is None:
            return None
        try:
            ctx = await self.vision.look("window")
        except Exception:
            return None
        q = " ".join(text.lower().split())
        hits = [l for l in ctx.ocr.lines if q in " ".join(l.text.lower().split())]
        if len(hits) != 1 or not ctx.window or not ctx.window.rect:
            return None
        x, y, w, h = hits[0].box
        left, top = ctx.window.rect[0], ctx.window.rect[1]
        return left + x + w // 2, top + y + h // 2

    async def _click_xy(self, name: str, win: WindowInfo, pin: str) -> dict:
        _, xy, title = pin.split(":", 2)
        x, y = (int(v) for v in xy.split(","))
        if title != win.title:
            raise ControlError("The screen changed after you approved, so I stopped.")
        now = await self._locate_text(name)                 # re-read: the words must still be there
        if now is None or abs(now[0] - x) > 10 or abs(now[1] - y) > 10:
            raise ControlError("The screen changed after you approved, so I stopped.")
        l, t, r, b = win.rect
        if not (l <= x <= r and t <= y <= b):
            raise ControlError("That position is outside the active window.")
        await self._emit("acting", "click", name, win.title, (x - 4, y - 4, x + 4, y + 4))
        await self._run(self.uia.click_point, x, y)
        await self._emit("done", "click", name, win.title)
        self.actions += 1
        return {"verified": None, "say": f"Clicked on “{name}”."}

    # ---------- typing ----------
    async def _find_field(self, field: str, where: str):
        if where == "browser":
            els = await self.browser.elements()
            st = await self.browser.state()
            el = self._pick(field, els, TYPABLE | {"password", "textbox"}, "the page") if field else \
                next((e for e in els if e.control_type == "textbox" and not e.is_password), None)
            if el is None:
                raise ControlError("I can't find a text box on this page.")
            return el, st.get("url", ""), st.get("title") or "the page"
        win = await self._front()
        els = await self._app_elements(win)
        if field:
            el = self._pick(field, els, TYPABLE, f"“{win.title}”")
        else:
            edits = [e for e in els if e.control_type.lower() in TYPABLE and e.enabled]
            if len(edits) != 1:
                raise ControlError("Which box should I type into? Say “type ... into <box name>”.")
            el = edits[0]
        return el, win.title, f"“{win.title}”"

    async def plan_type(self, text: str, field: str = "", where: str = "app", submit: bool = False) -> Plan:
        el, key, label = await self._find_field(field, where)
        tier = field_tier(el.name, el.is_password)
        if tier == Tier.NEVER:
            raise ControlError("I don't type into password, PIN or payment fields. Please do that yourself.")
        if submit:
            tier = Tier.RISKY
        shown = text if len(text) <= 60 else text[:57] + "..."
        return Plan(tier, f"Type “{shown}” into {el.label()} in {label}" + (" and press Enter" if submit else ""),
                    el.fingerprint(key), BROWSER_APP if where == "browser" else await self._front_app(),
                    "submit" if submit else "")

    async def type_text(self, text: str, field: str = "", where: str = "app", submit: bool = False,
                        pin: str = "") -> dict:
        el, key, label = await self._find_field(field, where)
        if field_tier(el.name, el.is_password) == Tier.NEVER:
            raise ControlError("I don't type into password, PIN or payment fields. Please do that yourself.")
        self._check_pin(pin, el.fingerprint(key))
        await self._emit("acting", "type", el.name, label, el.rect)
        if where == "browser":
            r = await self.browser.fill(el, text)
            ok = r["verified"]
            if submit:
                await self.browser.press("enter")
        else:
            await self._run(self.uia.set_text, el, text)
            ok = (await self._run(self.uia.read_value, el)) == text
            if submit:
                await self._run(self.uia.press, "enter")
        await self._emit("done", "type", el.name, label, el.rect)
        self.actions += 1
        return {"verified": ok, "say": f"Typed it into {el.label()}" + (" and pressed Enter." if submit else ".")}

    # ---------- keys, scroll, windows ----------
    async def plan_keys(self, keys: str, where: str = "app") -> Plan:
        if keys_tier(norm_keys(keys)) == Tier.RISKY and norm_keys(keys) in ("ctrl+alt+delete",):
            raise ControlError("I don't press Ctrl+Alt+Delete.")
        k = norm_keys(keys)
        if where == "browser":
            self._check_enabled()
            await self.browser.ready()
            st = await self.browser.state()
            return Plan(keys_tier(k), f"Press {k.upper()} in Vyasa's browser", st.get("url", ""), BROWSER_APP, keys_reason(k))
        win = await self._front()
        return Plan(keys_tier(k), f"Press {k.upper()} in “{win.title}”", f"win:{win.handle}:{win.title}",
                    app_name(win), keys_reason(k))

    async def press(self, keys: str, where: str = "app", pin: str = "") -> dict:
        k = norm_keys(keys)
        if where == "browser":
            st = await self.browser.state()
            self._check_pin(pin, st.get("url", ""))
            await self.browser.press(k)
        else:
            win = await self._front()
            self._check_pin(pin, f"win:{win.handle}:{win.title}")
            await self._emit("acting", "keys", k.upper(), win.title)
            await self._run(self.uia.press, k)
            await self._emit("done", "keys", k.upper(), win.title)
        self.actions += 1
        return {"verified": None, "say": f"Pressed {k.upper()}."}

    async def scroll(self, direction: str, where: str = "app", amount: int = 5) -> dict:
        if where == "browser":
            await self.browser.scroll(direction, amount * 120)
        else:
            win = await self._front()
            await self._run(self.uia.scroll, win, direction, amount)
        return {"verified": None, "say": f"Scrolled {direction}."}

    async def focus(self, name: str) -> dict:
        self._check_enabled()
        if self.uia is None:
            raise ControlError("Switching windows needs Windows UI Automation (pywinauto).")
        wins = await self._run(self.vision.windows_fn)
        q = " ".join(name.lower().split())
        hits = [w for w in wins if q in w.title.lower() or q == w.process.lower().replace(".exe", "")]
        if not hits:
            raise ControlError(f"I can't see a window called “{name}”.")
        target = hits[0]
        if self.vision.policy.sensitive_reason(target):
            raise ControlError("I won't switch to that window; it looks private.")
        await self._run(self.uia.focus, target)
        await asyncio.sleep(0.2)
        now = await self._run(self.vision.window_fn)
        ok = bool(now and now.handle == target.handle)
        label = target.process.replace(".exe", "") or target.title
        return {"verified": ok, "say": f"Switched to {label}." if ok else f"I tried to switch to {label}, but it didn't come to the front."}

    async def list_controls(self, where: str = "app") -> dict:
        if where == "browser":
            els, place = await self.browser.elements(), "this page"
        else:
            win = await self._front()
            els, place = await self._app_elements(win), f"“{win.title}”"
        names = []
        for e in els:
            if e.name and e.control_type.lower() in CLICKABLE | TYPABLE | {"textbox", "password"} and e.name not in names:
                names.append(e.name)
        if not names:
            return {"say": f"I can't find any named buttons or fields in {place}.", "data": []}
        shown = ", ".join(names[:8]) + (f", and {len(names) - 8} more" if len(names) > 8 else "")
        return {"say": f"In {place} I can see: {shown}.", "data": [e.public() for e in els]}


__all__ = ["ComputerController", "Plan", "ControlError"]
