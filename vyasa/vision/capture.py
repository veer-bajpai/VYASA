"""Screen and window capture with mss. Images stay in memory; nothing is written to disk
unless the policy's `save_captures` is on."""
from __future__ import annotations

import base64
import io
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from .privacy import CaptureDenied, WindowInfo
from .windows import ensure_dpi_aware, is_minimized


@dataclass
class Capture:
    image: Any                               # PIL.Image.Image (RGB)
    scope: str
    window: WindowInfo | None
    origin: tuple[int, int] = (0, 0)          # screen position of the image's top-left pixel
    ts: float = field(default_factory=time.time)

    @property
    def size(self) -> tuple[int, int]:
        return self.image.size

    def png(self) -> bytes:
        buf = io.BytesIO()
        self.image.save(buf, format="PNG")
        return buf.getvalue()

    def preview_b64(self, max_width: int = 960) -> str:
        """Small JPEG for the face's vision panel (sent only to the local face, never stored)."""
        img = self.image
        if img.width > max_width:
            img = img.resize((max_width, round(img.height * max_width / img.width)))
        buf = io.BytesIO()
        img.convert("RGB").save(buf, format="JPEG", quality=70)
        return base64.b64encode(buf.getvalue()).decode("ascii")


def _grab_mss(region: dict | None) -> tuple[Any, tuple[int, int]]:
    import mss
    from PIL import Image
    with mss.mss() as sct:
        mon = region or sct.monitors[1]          # monitors[1] = primary screen
        shot = sct.grab(mon)
        return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX"), (mon["left"], mon["top"])


def _primary_bounds() -> dict:
    import mss
    with mss.mss() as sct:
        return dict(sct.monitors[0])             # virtual screen across all monitors


class ScreenCapturer:
    """`grab` is injectable so tests (and machines without a display) can run everything else."""

    def __init__(self, grab: Callable[[dict | None], tuple[Any, tuple[int, int]]] | None = None,
                 bounds: Callable[[], dict] | None = None) -> None:
        self._grab = grab or _grab_mss
        self._bounds = bounds or _primary_bounds

    def capture(self, scope: str, window: WindowInfo | None) -> Capture:
        """Blocking: call from a worker thread."""
        ensure_dpi_aware()
        if scope == "screen":
            img, origin = self._grab(None)
            return Capture(img, "screen", window, origin)
        if window is None or not window.rect:
            raise CaptureDenied("I can't tell which window is active.")
        if is_minimized(window):
            raise CaptureDenied("That window is minimized.")
        left, top, right, bottom = window.rect
        b = self._bounds()
        left, top = max(left, b["left"]), max(top, b["top"])
        right, bottom = min(right, b["left"] + b["width"]), min(bottom, b["top"] + b["height"])
        if right - left < 20 or bottom - top < 20:
            raise CaptureDenied("That window isn't visible on screen.")
        img, origin = self._grab({"left": left, "top": top, "width": right - left, "height": bottom - top})
        return Capture(img, "window", window, origin)
