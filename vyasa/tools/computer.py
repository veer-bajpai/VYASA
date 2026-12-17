"""Computer control tools. Each one plans first (exact target, per-call risk, preview, pinned
fingerprint), so the safety gateway can ask about precisely what will happen."""
from __future__ import annotations

from ..computer.model import ControlError
from ..safety import Tier
from ..vision.untrusted import scan
from .base import ToolError, registry

WHERE = {"type": "string", "enum": ["app", "browser"]}
PIN = {"type": "string"}


def _c(ctx):
    if getattr(ctx, "computer", None) is None:
        raise ToolError("Computer control isn't available.")
    return ctx.computer


async def _guard(coro):
    try:
        return await coro
    except ControlError as e:
        raise ToolError(str(e)) from e


def _planner(method):
    async def plan(ctx, **args):
        return await _guard(getattr(_c(ctx), method)(**args))
    return plan


@registry.tool("click", "Click a button, link, tab or checkbox by its name in the active app or Vyasa's browser",
               Tier.REVERSIBLE, params={"target": {"type": "string"}, "where": WHERE, "_pin": PIN},
               required=["target"], group="computer", plan=_planner("plan_click_args"), timeout_s=30)
async def click(ctx, target: str, where: str = "app", _pin: str = "") -> dict:
    return await _guard(_c(ctx).click(target, where, _pin))


@registry.tool("type_text", "Type text into a named box in the active app or Vyasa's browser", Tier.REVERSIBLE,
               params={"text": {"type": "string"}, "field": {"type": "string"}, "where": WHERE,
                       "submit": {"type": "boolean"}, "_pin": PIN},
               required=["text"], group="computer", plan=_planner("plan_type"), timeout_s=30)
async def type_text(ctx, text: str, field: str = "", where: str = "app", submit: bool = False, _pin: str = "") -> dict:
    return await _guard(_c(ctx).type_text(text, field, where, submit, _pin))


@registry.tool("press_keys", "Press a key or shortcut such as ctrl+s or alt+tab", Tier.REVERSIBLE,
               params={"keys": {"type": "string"}, "where": WHERE, "_pin": PIN}, required=["keys"],
               group="computer", plan=_planner("plan_keys"))
async def press_keys(ctx, keys: str, where: str = "app", _pin: str = "") -> dict:
    return await _guard(_c(ctx).press(keys, where, _pin))


@registry.tool("scroll", "Scroll the active app or Vyasa's browser up or down", Tier.REVERSIBLE,
               params={"direction": {"type": "string", "enum": ["up", "down"]}, "where": WHERE},
               required=["direction"], group="computer")
async def scroll(ctx, direction: str, where: str = "app") -> dict:
    return await _guard(_c(ctx).scroll(direction, where))


@registry.tool("switch_to", "Bring an open window to the front", Tier.REVERSIBLE,
               params={"name": {"type": "string"}}, required=["name"], group="computer")
async def switch_to(ctx, name: str) -> dict:
    return await _guard(_c(ctx).focus(name))


@registry.tool("list_controls", "Say which buttons and fields Vyasa can see in the active app or its browser",
               Tier.READ, params={"where": WHERE}, group="computer")
async def list_controls(ctx, where: str = "app") -> dict:
    return await _guard(_c(ctx).list_controls(where))


@registry.tool("browse", "Open a website in Vyasa's own browser (separate from your Chrome)", Tier.REVERSIBLE,
               params={"url": {"type": "string"}}, required=["url"], group="computer", timeout_s=40)
async def browse(ctx, url: str) -> dict:
    c = _c(ctx)
    c._check_enabled()
    r = await _guard(c.browser.open(url))
    return {"say": f"Opened {r['title'] or r['url']} in my browser.", "verified": bool(r["url"]), "data": r}


@registry.tool("read_page", "Read out the page open in Vyasa's browser", Tier.READ, group="computer", timeout_s=30)
async def read_page(ctx) -> dict:
    r = await _guard(_c(ctx).browser.read())
    text = " ".join(r["text"].split())
    flags = scan(text)
    say = f"{r['title']}: {text[:220]}" + ("..." if len(text) > 220 else "")
    if flags:
        say = "Heads up, this page has text trying to give me instructions, and I ignored it. " + say
    return {"say": say, "data": {"url": r["url"], "flags": flags}}


@registry.tool("close_browser", "Close Vyasa's browser", Tier.REVERSIBLE, group="computer")
async def close_browser(ctx) -> dict:
    c = _c(ctx)
    if not c.browser.is_open:
        return {"say": "My browser isn't open."}
    await c.browser.close()
    return {"say": "Closed my browser.", "verified": not c.browser.is_open}
