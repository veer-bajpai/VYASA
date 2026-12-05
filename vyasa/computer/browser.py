"""Browser control with Playwright, in Vyasa's own Chromium profile (data/browser-profile).
It never touches your everyday Chrome, its passwords or its cookies. You sign in to sites in
this browser yourself if you want Vyasa to use them; Vyasa never types passwords.

Page text is untrusted (same rules as screen text): it is read, never obeyed.
Downloads are refused and no site permissions (camera, location, notifications) are granted.
"""
from __future__ import annotations

import asyncio
import logging
import re
import urllib.parse
from pathlib import Path

from .model import CLICKABLE, TYPABLE, ControlError, Element, best_match
from .risk import SENSITIVE_FIELD

log = logging.getLogger("vyasa.browser")

# Collects interactive elements with an accessible-ish name and tags each with an index.
_SCAN_JS = r"""
() => {
  const sel = 'a[href], button, input, textarea, select, [role=button], [role=link], [role=checkbox], [role=tab], [role=menuitem], [contenteditable=true], summary';
  const out = [];
  let i = 0;
  for (const el of document.querySelectorAll(sel)) {
    const r = el.getBoundingClientRect();
    const st = getComputedStyle(el);
    if (r.width < 2 || r.height < 2 || st.visibility === 'hidden' || st.display === 'none') continue;
    const tag = el.tagName.toLowerCase(), type = (el.getAttribute('type') || '').toLowerCase();
    let label = '';
    if (el.id) { const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`); if (l) label = l.innerText; }
    if (!label && el.closest('label')) label = el.closest('label').innerText;
    const name = (el.getAttribute('aria-label') || label || (tag === 'input' && ['submit','button'].includes(type) ? el.value : '')
                  || el.innerText || el.getAttribute('placeholder') || el.getAttribute('title') || el.getAttribute('name') || '').trim().replace(/\s+/g, ' ').slice(0, 120);
    let kind = el.getAttribute('role') || ({a: 'link', button: 'button', textarea: 'textbox', select: 'combobox', summary: 'button'}[tag]) || '';
    if (tag === 'input') kind = ({checkbox: 'checkbox', radio: 'radiobutton', submit: 'button', button: 'button', password: 'password'}[type]) || 'textbox';
    if (el.isContentEditable) kind = 'textbox';
    el.setAttribute('data-vyasa-idx', String(i));
    out.push({idx: i, name, kind, rect: [Math.round(r.left), Math.round(r.top), Math.round(r.right), Math.round(r.bottom)],
              enabled: !el.disabled, password: type === 'password', autocomplete: (el.getAttribute('autocomplete') || '').toLowerCase(),
              value: (type === 'password') ? '' : (el.value !== undefined && tag !== 'a' ? String(el.value).slice(0, 200) : ''),
              checked: el.checked === true});
    i++;
    if (i >= 400) break;
  }
  return out;
}
"""
_SENSITIVE_AUTOCOMPLETE = re.compile(r"cc-|current-password|new-password|one-time-code|transaction")
_ALLOWED_SCHEMES = ("http", "https")


def check_url(url: str) -> str:
    u = url.strip()
    if not re.match(r"^[a-z][a-z0-9+.-]*:", u, re.I):
        u = "https://" + u.replace(" dot ", ".").replace(" ", "")
    p = urllib.parse.urlparse(u)
    if p.scheme.lower() not in _ALLOWED_SCHEMES or not p.netloc:
        raise ControlError("I only open normal web addresses (http or https).")
    return u


def playwright_keys(keys: str) -> str:
    names = {"ctrl": "Control", "control": "Control", "alt": "Alt", "shift": "Shift", "win": "Meta",
             "enter": "Enter", "return": "Enter", "esc": "Escape", "escape": "Escape", "tab": "Tab",
             "space": "Space", "backspace": "Backspace", "delete": "Delete", "up": "ArrowUp",
             "down": "ArrowDown", "left": "ArrowLeft", "right": "ArrowRight", "home": "Home", "end": "End",
             "pageup": "PageUp", "pagedown": "PageDown", "plus": "+"}
    parts = [p.strip().lower() for p in re.split(r"\s*\+\s*", keys.strip()) if p.strip()]
    if not parts:
        raise ControlError("Which keys?")
    out = []
    for p in parts:
        if p in names:
            out.append(names[p])
        elif re.fullmatch(r"f(?:[1-9]|1[0-2])", p):
            out.append(p.upper())
        elif len(p) == 1:
            out.append(p)
        else:
            raise ControlError(f"I don't know the key “{p}”.")
    return "+".join(out)


class BrowserController:
    name = "browser"

    def __init__(self, profile_dir: Path, headless: bool = False, allow_hosts: tuple[str, ...] = (),
                 home: str = "") -> None:
        self.profile_dir = Path(profile_dir)
        self.home = home                           # opened when an action starts the browser (e.g. https://www.google.com)
        self.just_opened = False
        self.headless = headless
        self.allow_hosts = allow_hosts             # for tests: plain http on localhost
        self._pw = None
        self._ctx = None
        self.page = None
        self._lock = asyncio.Lock()

    @staticmethod
    def available() -> bool:
        try:
            import playwright  # noqa: F401
            return True
        except Exception:
            return False

    @property
    def is_open(self) -> bool:
        return self.page is not None and not self.page.is_closed()

    async def _ensure(self):
        if self.is_open:
            return self.page
        self.just_opened = True
        if self._ctx is not None:                          # the tab was closed but the browser still runs
            try:
                self.page = await self._ctx.new_page()
                return self.page
            except Exception:
                await self.close()
        try:
            from playwright.async_api import async_playwright
        except ImportError as e:
            raise ControlError("Browser control isn't installed. Run: pip install playwright, then playwright install chromium") from e
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        self._pw = await async_playwright().start()
        try:
            self._ctx = await self._pw.chromium.launch_persistent_context(
                str(self.profile_dir), headless=self.headless, accept_downloads=False,
                viewport={"width": 1280, "height": 800}, permissions=[])
        except Exception as e:
            await self._pw.stop()
            self._pw = None
            raise ControlError("I couldn't start Vyasa's browser. Run: playwright install chromium") from e
        self.page = self._ctx.pages[0] if self._ctx.pages else await self._ctx.new_page()
        return self.page

    async def ready(self):
        """The page, starting the browser on its home page if it isn't open (a click, read or key press asked for it,
        or you closed the window)."""
        if self.is_open:
            return self.page
        page = await self._ensure()
        if self.home and (page.url or "about:blank") == "about:blank":
            try:
                await page.goto(check_url(self.home), wait_until="domcontentloaded", timeout=20000)
            except Exception:
                pass                                       # a blank page still works; the next open() loads a site
        return page

    async def close(self) -> None:
        if self._ctx is not None:
            await self._ctx.close()
        if self._pw is not None:
            await self._pw.stop()
        self._ctx = self._pw = self.page = None

    # ---------- actions ----------
    async def open(self, url: str) -> dict:
        u = check_url(url)
        async with self._lock:
            page = await self._ensure()
            try:
                await page.goto(u, wait_until="domcontentloaded", timeout=20000)
            except Exception as e:
                raise ControlError(f"I couldn't load {urllib.parse.urlparse(u).netloc}.") from e
            return {"url": page.url, "title": await page.title()}

    async def state(self) -> dict:
        if not self.is_open:
            return {"open": False}
        return {"open": True, "url": self.page.url, "title": await self.page.title()}

    async def read(self, max_chars: int = 6000) -> dict:
        await self.ready()
        text = await self.page.evaluate("() => document.body ? document.body.innerText : ''")
        return {"url": self.page.url, "title": await self.page.title(), "text": (text or "")[:max_chars]}

    async def elements(self) -> list[Element]:
        await self.ready()
        raw = await self.page.evaluate(_SCAN_JS)
        out = []
        for r in raw:
            sensitive = r["password"] or bool(_SENSITIVE_AUTOCOMPLETE.search(r["autocomplete"])) \
                or bool(SENSITIVE_FIELD.search(r["name"]))
            out.append(Element(name=r["name"], control_type=r["kind"], rect=tuple(r["rect"]), enabled=r["enabled"],
                               is_password=sensitive and r["kind"] in ("password", "textbox"), value=r["value"],
                               automation_id=str(r["idx"]), handle=r))
        return out

    async def find(self, query: str, kinds: set[str]) -> Element:
        els = await self.elements()
        hits = [e for e in best_match(query, els, kinds) if e.enabled]
        if not hits:
            raise ControlError(f"I can't find “{query}” on this page.")
        if len(hits) > 1 and len({h.name.lower() for h in hits}) == 1 and len(hits) > 3:
            raise ControlError(f"There are {len(hits)} things called “{query}”. Can you be more specific?")
        return hits[0]

    def _loc(self, el: Element):
        return self.page.locator(f'[data-vyasa-idx="{el.automation_id}"]')

    async def click(self, el: Element) -> dict:
        before_url = self.page.url
        before_dom = await self.page.evaluate("() => document.body ? document.body.innerText.length : 0")
        loc = self._loc(el)
        was = el.handle.get("checked") if isinstance(el.handle, dict) else None
        try:
            await loc.click(timeout=5000)
        except Exception as e:
            raise ControlError(f"I couldn't click {el.label()}.") from e
        try:
            await self.page.wait_for_load_state("domcontentloaded", timeout=3000)
        except Exception:
            pass
        await asyncio.sleep(0.15)
        after_url = self.page.url
        if el.control_type in ("checkbox", "radiobutton"):
            now = await loc.is_checked()
            return {"verified": now != was or el.control_type == "radiobutton" and now, "checked": now}
        after_dom = await self.page.evaluate("() => document.body ? document.body.innerText.length : 0")
        changed = after_url != before_url or after_dom != before_dom
        return {"verified": True if changed else None, "url": after_url,
                "changed": "page" if after_url != before_url else ("content" if changed else "nothing visible")}

    async def fill(self, el: Element, text: str) -> dict:
        if el.is_password:
            raise ControlError("I don't type into password, PIN or payment fields. Please do that yourself.")
        loc = self._loc(el)
        try:
            await loc.fill(text, timeout=5000)
        except Exception as e:
            raise ControlError(f"I couldn't type into {el.label()}.") from e
        try:
            now = await loc.input_value()
        except Exception:                                  # contenteditable: read its text instead
            now = (await loc.inner_text()).strip()
        return {"verified": now == text, "value": now}

    async def press(self, keys: str) -> None:
        await self.ready()
        await self.page.keyboard.press(playwright_keys(keys))

    async def scroll(self, direction: str, amount: int = 600) -> None:
        await self.ready()
        await self.page.mouse.wheel(0, -amount if direction == "up" else amount)
