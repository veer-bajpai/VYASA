"""Vision privacy policy: the single place that decides whether a capture may happen.

Defaults (see `vision:` in config/settings.yaml):
- Captures happen only when you ask ("read this", the face's Capture button). Nothing
  captures in the background, and there is no continuous recording.
- Images live in memory only and are discarded after use, unless `save_captures` is on.
- Windows from excluded apps (password managers, banking apps) are never captured.
- Windows whose title looks sensitive (sign-in, password, payment, private browsing) are
  refused, and a full-screen capture is refused while such a window is in front.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

DEFAULT_EXCLUDED = ["keepass.exe", "keepassxc.exe", "1password.exe", "bitwarden.exe", "lastpass.exe",
                    "dashlane.exe", "enpass.exe", "proton pass.exe", "securityhealthhost.exe",
                    "credentialuibroker.exe", "consent.exe", "logonui.exe"]
DEFAULT_SENSITIVE = ["password", "sign in", "sign-in", "log in", "login", "2fa", "otp", "one-time",
                     "verification code", "credit card", "card number", "cvv", "payment", "checkout",
                     "net banking", "netbanking", "bank", "banking", "upi", "wallet", "incognito", "inprivate",
                     "private browsing", "seed phrase", "recovery phrase", "private key"]


class CaptureDenied(Exception):
    """A capture the policy refused. The message is safe to speak."""


@dataclass
class WindowInfo:
    title: str = ""
    process: str = ""
    pid: int = 0
    rect: tuple[int, int, int, int] | None = None     # left, top, right, bottom
    handle: int = 0

    def public(self) -> dict:
        return {"title": self.title, "process": self.process, "rect": list(self.rect) if self.rect else None}


@dataclass
class VisionPolicy:
    enabled: bool = True
    excluded_processes: list[str] = field(default_factory=lambda: list(DEFAULT_EXCLUDED))
    sensitive_title_keywords: list[str] = field(default_factory=lambda: list(DEFAULT_SENSITIVE))
    save_captures: bool = False
    max_ocr_chars: int = 6000

    @classmethod
    def from_config(cls, cfg) -> "VisionPolicy":
        v = cfg.get("vision", {}) or {}
        return cls(
            enabled=bool(v.get("enabled", True)),
            excluded_processes=[p.lower() for p in (v.get("excluded_processes") or DEFAULT_EXCLUDED)],
            sensitive_title_keywords=[k.lower() for k in (v.get("sensitive_title_keywords") or DEFAULT_SENSITIVE)],
            save_captures=bool(v.get("save_captures", False)),
            max_ocr_chars=int(v.get("max_ocr_chars", 6000)),
        )

    def sensitive_reason(self, win: WindowInfo | None) -> str | None:
        if win is None:
            return None
        if win.process.lower() in self.excluded_processes:
            return f"{win.process} is on the excluded list"
        title = win.title.lower()
        for kw in self.sensitive_title_keywords:
            if re.search(r"(?<![a-z])" + re.escape(kw) + r"(?![a-z])", title):
                return f"the window title mentions “{kw}”"
        return None

    def check(self, scope: str, front: WindowInfo | None) -> None:
        """Raises CaptureDenied unless this capture is allowed right now."""
        if not self.enabled:
            raise CaptureDenied("Screen reading is turned off in settings.")
        if scope not in ("window", "screen"):
            raise CaptureDenied("I can only capture the active window or the whole screen.")
        reason = self.sensitive_reason(front)
        if reason:
            what = "that window" if scope == "window" else "the screen while that window is in front"
            raise CaptureDenied(f"I won't capture {what}: {reason}.")

    def public(self) -> dict:
        return {"enabled": self.enabled, "save_captures": self.save_captures,
                "excluded_processes": self.excluded_processes,
                "sensitive_title_keywords": self.sensitive_title_keywords,
                "storage": "saved to data/captures" if self.save_captures else "memory only, discarded after use"}
