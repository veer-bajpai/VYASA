"""VisionService: the one entry point for looking at the screen.

look()     policy check -> capture indicator -> capture -> OCR -> discard image
answer()   question about the screen -> chat model with screen text as untrusted data
           (plus the image, if an optional local vision model is configured)
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import AsyncIterator, Callable

from ..config import Config
from .capture import Capture, ScreenCapturer
from .ocr import OcrResult, OcrUnavailable, select_engine
from .privacy import CaptureDenied, VisionPolicy, WindowInfo
from .untrusted import SYSTEM_RULES, scan, wrap
from .windows import active_window, list_windows

log = logging.getLogger("vyasa.vision")


@dataclass
class VisualContext:
    scope: str
    window: WindowInfo | None
    size: tuple[int, int]
    ocr: OcrResult
    flags: list[str] = field(default_factory=list)       # instruction-like phrases found
    ts: float = field(default_factory=time.time)
    image_b64: str = ""                                   # only kept when a vision model needs it

    @property
    def source(self) -> str:
        if self.window and self.scope == "window":
            return f"window “{self.window.title}” ({self.window.process})"
        return "the whole screen"

    def public(self) -> dict:
        return {"scope": self.scope, "window": self.window.public() if self.window else None,
                "size": list(self.size), "ocr": self.ocr.public(), "flags": self.flags, "ts": self.ts}


class VisionService:
    def __init__(self, cfg: Config, bus, llm=None, persona=None, capturer: ScreenCapturer | None = None,
                 ocr=None, window_fn: Callable[[], WindowInfo | None] = active_window,
                 windows_fn: Callable[[], list[WindowInfo]] = list_windows) -> None:
        self.cfg = cfg
        self.bus = bus
        self.llm = llm
        self.persona = persona
        self.policy = VisionPolicy.from_config(cfg)
        self.capturer = capturer or ScreenCapturer()
        self._ocr = ocr
        self.window_fn = window_fn
        self.windows_fn = windows_fn
        self.last: VisualContext | None = None
        self.captures_taken = 0

    @property
    def ocr(self):
        if self._ocr is None:
            self._ocr = select_engine(self.cfg.get("vision.ocr_engine", "auto"))
        return self._ocr

    async def windows(self) -> list[WindowInfo]:
        wins = await asyncio.get_running_loop().run_in_executor(None, self.windows_fn)
        # sensitive windows are listed by app only, never by title
        return [WindowInfo(title="(private window)" if self.policy.sensitive_reason(w) else w.title,
                           process=w.process, pid=w.pid) for w in wins]

    async def look(self, scope: str | None = None, progress=None) -> VisualContext:
        """Raises CaptureDenied or OcrUnavailable with a speakable message."""
        loop = asyncio.get_running_loop()
        scope = scope or self.cfg.get("vision.default_scope", "window")
        front = await loop.run_in_executor(None, self.window_fn)
        self.policy.check(scope, front)
        ocr = self.ocr                                    # fail early if no engine, before capturing
        await self.bus.emit("capture", status="start", scope=scope,
                            window=front.title if front and scope == "window" else "")
        cap: Capture | None = None
        try:
            if progress:
                await progress(0.2, "Capturing")
            cap = await loop.run_in_executor(None, self.capturer.capture, scope, front)
            self.captures_taken += 1
            if self.policy.save_captures:
                self._save(cap)
            if progress:
                await progress(0.5, "Reading text")
            result = await loop.run_in_executor(None, ocr.recognize, cap.image)
            ctx = VisualContext(scope, front, cap.size, result, flags=scan(result.text))
            if self.cfg.get("vision.vlm_model"):
                ctx.image_b64 = cap.preview_b64(1280)
            await self.bus.emit("vision", preview=cap.preview_b64(), **ctx.public())
            self.last = ctx
            return ctx
        finally:
            await self.bus.emit("capture", status="done", scope=scope, saved=self.policy.save_captures)
            if cap is not None:
                cap.image.close()                         # the pixels are gone from here on
                del cap

    def _save(self, cap: Capture) -> None:
        d = self.cfg.data_dir / "captures"
        d.mkdir(parents=True, exist_ok=True)
        (d / time.strftime("capture-%Y%m%d-%H%M%S.png")).write_bytes(cap.png())

    async def answer(self, question: str, ctx: VisualContext) -> AsyncIterator[str]:
        """Streams the chat model's answer. The screen text goes in only as untrusted data."""
        from ..persona import split_sentences
        system = (self.persona.system_prompt() if self.persona else "You are a helpful assistant.")
        system += "\n" + SYSTEM_RULES
        body = (f"{question}\n\nWhat I can read on {ctx.source}:\n"
                f"{wrap(ctx.ocr.text, ctx.source, self.policy.max_ocr_chars)}")
        model = self.cfg.get("llm.agent_model", "qwen-3b")
        if ctx.image_b64 and self.cfg.get("vision.vlm_model"):
            model = self.cfg.get("vision.vlm_model")
            content = [{"type": "text", "text": body},
                       {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{ctx.image_b64}"}}]
        else:
            content = body
        msgs = [{"role": "system", "content": system}, {"role": "user", "content": content}]
        buf = ""
        async for delta in self.llm.stream(model, msgs, temperature=0.2, max_tokens=220):
            buf += delta
            done, buf = split_sentences(buf)
            for s in done:
                yield s
        if buf.strip():
            yield buf.strip()


def summarize_text(ctx: VisualContext, max_chars: int = 220) -> str:
    text = " ".join(l.text for l in ctx.ocr.lines)
    return text if len(text) <= max_chars else text[:max_chars].rsplit(" ", 1)[0] + " …"


__all__ = ["VisionService", "VisualContext", "CaptureDenied", "OcrUnavailable", "summarize_text"]
