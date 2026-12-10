"""Risk rules for controlling the computer. The tier is decided per call, from what the
action would actually touch, not from the tool name alone.

READ (0)        listing controls, reading a page
REVERSIBLE (1)  focusing a window, scrolling, clicking ordinary controls, typing text
RISKY (2)       clicking anything that sends, deletes, pays, submits, signs out, installs ...;
                pressing Enter after typing; closing keys (Alt+F4, Ctrl+W); unknown key combos;
                clicks located only by screen position (coordinate fallback)
NEVER (3)       typing into password, PIN or card fields; touching excluded or sensitive windows
"""
from __future__ import annotations

import re

from ..safety import Tier

DESTRUCTIVE = re.compile(
    r"\b(delete|remove|erase|discard|clear all|empty|uninstall|format|reset|wipe|destroy|"
    r"send|submit|post|publish|share|reply all|forward|"
    r"pay|buy|purchase|order|checkout|check out|place order|subscribe|donate|transfer|withdraw|"
    r"confirm|accept|agree|allow|grant|authori[sz]e|approve|sign out|log ?out|sign up|register|"
    r"install|update now|restart|shut ?down|overwrite|replace all|move to trash|unsubscribe|block|report)\b",
    re.I)

SAFE_KEYS = {"ctrl+c", "ctrl+v", "ctrl+x", "ctrl+z", "ctrl+y", "ctrl+a", "ctrl+f", "ctrl+t", "ctrl+l",
             "ctrl+tab", "ctrl+shift+tab", "ctrl+plus", "ctrl+minus", "ctrl+0", "ctrl+s",
             "alt+tab", "tab", "shift+tab", "escape", "esc", "up", "down", "left", "right", "home", "end",
             "pageup", "pagedown", "page up", "page down", "space", "backspace", "f5", "win+d"}
RISKY_KEYS = {"enter", "return", "alt+f4", "ctrl+w", "ctrl+shift+w", "ctrl+q", "shift+delete", "delete",
              "ctrl+shift+delete", "ctrl+enter", "win+l", "ctrl+alt+delete", "ctrl+p"}
SENSITIVE_FIELD = re.compile(r"\b(password|passcode|passphrase|pin|otp|one[- ]time|cvv|cvc|security code|"
                             r"card number|credit card|debit card|expiry|account number|ifsc|upi pin|seed|"
                             r"recovery phrase|secret)\b", re.I)


def norm_keys(keys: str) -> str:
    k = keys.lower().replace("control", "ctrl").replace(" + ", "+").replace(" ", "+")
    k = re.sub(r"\+{2,}", "+", k).strip("+")
    return {"esc": "escape", "return": "enter"}.get(k, k)


CONFIRM_WORDS = {"ok", "yes", "continue", "proceed", "done", "apply", "save changes"}


def click_tier(name: str, control_type: str = "") -> Tier:
    """Destructive words, and dialog confirmations (OK / Yes / Continue: they confirm whatever
    the dialog asked, which Vyasa can't fully see), need approval."""
    n = " ".join((name or "").lower().split())
    if DESTRUCTIVE.search(n) or n in CONFIRM_WORDS:
        return Tier.RISKY
    return Tier.REVERSIBLE


def click_reason(name: str) -> str:
    """Why a click is risky: "destructive" (send, delete, pay ...), "confirm-word" (OK, Yes, Continue ...) or ""."""
    n = " ".join((name or "").lower().split())
    if DESTRUCTIVE.search(n):
        return "destructive"
    return "confirm-word" if n in CONFIRM_WORDS else ""


def keys_reason(keys: str) -> str:
    k = norm_keys(keys)
    if k in SAFE_KEYS:
        return ""
    return "enter" if k in ("enter", "ctrl+enter") else "keys"


def keys_tier(keys: str) -> Tier:
    k = norm_keys(keys)
    if k in SAFE_KEYS:
        return Tier.REVERSIBLE
    return Tier.RISKY            # RISKY_KEYS and anything unknown


def field_tier(field_name: str, is_password: bool = False) -> Tier:
    if is_password or SENSITIVE_FIELD.search(field_name or ""):
        return Tier.NEVER
    return Tier.REVERSIBLE
