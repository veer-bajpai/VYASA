"""Screen tools. All three only run when you ask, go through the vision privacy policy, and
never feed screen text back into the command path."""
from __future__ import annotations

from ..brain.llm import LLMUnavailable
from ..safety import Tier
from .base import ToolError, registry

FLAG_NOTE = "Heads up, the screen has text trying to give me instructions, and I ignored it."


def _vision(ctx):
    if getattr(ctx, "vision", None) is None:
        raise ToolError("Screen reading isn't available.")
    return ctx.vision


async def _look(ctx, scope: str):
    from ..vision.ocr import OcrUnavailable
    from ..vision.privacy import CaptureDenied
    try:
        return await _vision(ctx).look(scope or None)
    except (CaptureDenied, OcrUnavailable) as e:
        raise ToolError(str(e)) from e
    except ImportError as e:
        raise ToolError("Screen capture isn't installed. Run scripts\\setup.ps1 again.") from e
    except Exception as e:                      # capture or OCR crashed: say so plainly, log details
        import logging
        logging.getLogger("vyasa.vision").exception("Screen read failed")
        raise ToolError("I couldn't read the screen. The details are in the log.") from e


@registry.tool("read_screen", "Read out the text in the active window (or the whole screen)", Tier.READ,
               params={"scope": {"type": "string", "enum": ["window", "screen"]}}, group="vision",
               timeout_s=60)
async def read_screen(ctx, scope: str = "") -> dict:
    from ..vision.service import summarize_text
    vc = await _look(ctx, scope)
    if not vc.ocr.lines:
        return {"ok": True, "say": "I can't see any text there.", "data": vc.public()}
    say = f"It says: {summarize_text(vc)}"
    if vc.flags:
        say = f"{FLAG_NOTE} {say}"
    return {"ok": True, "say": say, "data": {"lines": len(vc.ocr.lines), "flags": vc.flags}}


@registry.tool("explain_screen", "Answer a question about what is on screen, such as an error",
               Tier.READ, params={"question": {"type": "string"},
                                  "scope": {"type": "string", "enum": ["window", "screen"]}},
               required=["question"], group="vision", timeout_s=120)
async def explain_screen(ctx, question: str, scope: str = "") -> dict:
    from ..vision.service import summarize_text
    vision = _vision(ctx)
    vc = await _look(ctx, scope)
    if not vc.ocr.lines and not vc.image_b64:
        return {"ok": True, "say": "I can't read anything there to explain."}
    try:
        parts = [s async for s in vision.answer(question, vc)]
    except LLMUnavailable:
        return {"ok": True, "say": f"My language model isn't running, so I can only read it: {summarize_text(vc)}"}
    answer = " ".join(parts).strip() or "I couldn't work that out from what's on screen."
    if vc.flags:
        answer = f"{FLAG_NOTE} {answer}"
    return {"ok": True, "say": answer, "data": {"lines": len(vc.ocr.lines), "flags": vc.flags}}


@registry.tool("list_windows", "Say which windows are open", Tier.READ, group="vision")
async def list_windows_tool(ctx) -> dict:
    wins = await _vision(ctx).windows()
    if not wins:
        return {"ok": True, "say": "I can't see any open windows."}
    names = []
    for w in wins:
        label = w.process.replace(".exe", "") or w.title
        if label and label not in names:
            names.append(label)
    shown = ", ".join(names[:5]) + (f", and {len(names) - 5} more" if len(names) > 5 else "")
    return {"ok": True, "say": f"{len(wins)} windows are open: {shown}.",
            "data": [{"title": w.title, "process": w.process} for w in wins]}
