"""OCR: screen pixels -> text lines with bounding boxes. Fully local.

Engines, chosen by `vision.ocr_engine` (auto picks the first available):
1. windows   Windows' built-in OCR (Windows.Media.Ocr via the winrt packages). Small, fast,
             uses your installed Windows language packs. No confidence scores (Windows
             doesn't provide them), so `confidence` is None rather than invented.
2. rapidocr  RapidOCR (ONNX, any OS, ~15 MB models). Gives per-line confidence.
"""
from __future__ import annotations

import asyncio
import io
import logging
import sys
import time
from dataclasses import dataclass, field

log = logging.getLogger("vyasa.ocr")


class OcrUnavailable(Exception):
    """No OCR engine can run. The message is safe to speak."""


@dataclass
class OcrLine:
    text: str
    box: tuple[int, int, int, int]            # x, y, width, height in image pixels
    confidence: float | None = None

    def public(self) -> dict:
        return {"text": self.text, "box": list(self.box),
                "confidence": None if self.confidence is None else round(self.confidence, 3)}


@dataclass
class OcrResult:
    engine: str
    lines: list[OcrLine] = field(default_factory=list)
    ms: int = 0

    @property
    def text(self) -> str:
        return "\n".join(l.text for l in self.lines)

    def public(self) -> dict:
        return {"engine": self.engine, "ms": self.ms, "lines": [l.public() for l in self.lines]}


def _reading_order(lines: list[OcrLine]) -> list[OcrLine]:
    """Top-to-bottom, then left-to-right, treating lines within half a line height as one row."""
    if not lines:
        return lines
    lines = sorted(lines, key=lambda l: (l.box[1], l.box[0]))
    rows, current = [], [lines[0]]
    for l in lines[1:]:
        ref = current[0]
        if abs(l.box[1] - ref.box[1]) <= max(4, ref.box[3] // 2):
            current.append(l)
        else:
            rows.append(current)
            current = [l]
    rows.append(current)
    return [l for row in rows for l in sorted(row, key=lambda l: l.box[0])]


class WindowsOcr:
    name = "windows"

    @staticmethod
    def available() -> bool:
        if sys.platform != "win32":
            return False
        try:
            from winrt.windows.media.ocr import OcrEngine  # noqa: F401
            return True
        except Exception:
            return False

    def recognize(self, image) -> OcrResult:
        """Blocking; runs its own event loop because it's called from a worker thread."""
        t0 = time.perf_counter()
        scale = 1.0
        from winrt.windows.media.ocr import OcrEngine
        limit = int(OcrEngine.max_image_dimension or 10000)
        if max(image.size) > limit:
            scale = limit / max(image.size)
            image = image.resize((int(image.width * scale), int(image.height * scale)))
        buf = io.BytesIO()
        image.convert("RGB").save(buf, format="PNG")
        lines = asyncio.run(self._run(buf.getvalue()))
        if scale != 1.0:
            lines = [OcrLine(l.text, tuple(round(v / scale) for v in l.box), None) for l in lines]
        return OcrResult("windows", _reading_order(lines), round((time.perf_counter() - t0) * 1000))

    async def _run(self, png: bytes) -> list[OcrLine]:
        from winrt.windows.graphics.imaging import BitmapAlphaMode, BitmapDecoder, BitmapPixelFormat
        from winrt.windows.media.ocr import OcrEngine
        from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream

        engine = OcrEngine.try_create_from_user_profile_languages()
        if engine is None:
            raise OcrUnavailable("Windows has no OCR language pack installed for your display language.")
        stream = InMemoryRandomAccessStream()
        writer = DataWriter(stream)
        writer.write_bytes(png)
        await writer.store_async()
        writer.detach_stream()
        stream.seek(0)
        decoder = await BitmapDecoder.create_async(stream)
        bitmap = await decoder.get_software_bitmap_async(BitmapPixelFormat.BGRA8, BitmapAlphaMode.PREMULTIPLIED)
        result = await engine.recognize_async(bitmap)
        out: list[OcrLine] = []
        for line in result.lines:
            rects = [w.bounding_rect for w in line.words]
            if not rects:
                continue
            x0, y0 = min(r.x for r in rects), min(r.y for r in rects)
            x1, y1 = max(r.x + r.width for r in rects), max(r.y + r.height for r in rects)
            out.append(OcrLine(line.text, (round(x0), round(y0), round(x1 - x0), round(y1 - y0)), None))
        return out


class RapidOcr:
    name = "rapidocr"
    _engine = None

    @staticmethod
    def available() -> bool:
        try:
            import rapidocr_onnxruntime  # noqa: F401
            return True
        except Exception:
            return False

    def recognize(self, image) -> OcrResult:
        import numpy as np
        t0 = time.perf_counter()
        if RapidOcr._engine is None:
            from rapidocr_onnxruntime import RapidOCR
            RapidOcr._engine = RapidOCR()
        result, _ = RapidOcr._engine(np.array(image.convert("RGB")))
        lines = []
        for box, text, score in result or []:
            xs, ys = [p[0] for p in box], [p[1] for p in box]
            lines.append(OcrLine(str(text), (round(min(xs)), round(min(ys)), round(max(xs) - min(xs)),
                                             round(max(ys) - min(ys))), float(score)))
        return OcrResult("rapidocr", _reading_order(lines), round((time.perf_counter() - t0) * 1000))


ENGINES = {"windows": WindowsOcr, "rapidocr": RapidOcr}


def select_engine(preference: str = "auto"):
    pref = (preference or "auto").lower()
    order = [pref] if pref in ENGINES else ["windows", "rapidocr"]
    for name in order:
        cls = ENGINES[name]
        if cls.available():
            return cls()
    if pref in ENGINES:
        raise OcrUnavailable(f"The {pref} text reader isn't installed. Run scripts\\setup.ps1 again.")
    raise OcrUnavailable("No screen text reader is installed. Run scripts\\setup.ps1 again.")
