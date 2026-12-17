"""Voice tools: switch between your voices by name ("switch to sarah"), and list them. The voices are the ones
in config/settings.yaml under voice.voices (see vyasa/voice/presets.py)."""
from __future__ import annotations

from ..safety import Tier
from ..voice import presets
from .base import ToolError, registry


def names() -> str:
    """'Sarah, Harry and Maya' (or a note that none are set up yet)."""
    n = [k.title() for k in presets.ORDER]
    if not n:
        return ""
    return n[0] if len(n) == 1 else ", ".join(n[:-1]) + " and " + n[-1]


@registry.tool("switch_voice", "Change Vyasa's speaking voice to one of the user's named voices (say the name)",
               Tier.REVERSIBLE, params={"voice": {"type": "string"}}, required=["voice"], group="voice", timeout_s=120)
async def switch_voice(ctx, voice: str) -> dict:
    if not presets.ORDER:
        raise ToolError("I don't have any voices set up yet. Add them under voice.voices in settings.yaml.")
    key = presets.resolve(voice)
    if key is None:
        raise ToolError(f"I don't have a voice called {voice}. I have {names()}.")
    if not ctx.bus or not ctx.bus._subs.get("voice_switch"):
        raise ToolError("I can only change my voice when I'm talking, not in typing mode.")
    if not presets.fish_key(presets.key_env(key)):
        return {"ok": False, "say": f"I need {key.title()}'s Fish Audio key first. Set the {presets.key_env(key)} "
                                    "environment variable, restart me, then ask again. I kept my current voice."}
    await ctx.bus.emit("voice_switch", preset=key)          # VoiceIO loads it
    now = presets.load_choice(ctx.cfg.data_dir, "")
    if now != key:
        return {"ok": False, "say": f"I couldn't load {key.title()}, so I kept my current voice. The details are in the log."}
    return {"say": f"This is {key.title()}.", "verified": True}


@registry.tool("list_voices", "Say which voices Vyasa can speak with", Tier.READ, group="voice")
def list_voices(ctx) -> dict:
    current = presets.load_choice(ctx.cfg.data_dir, str(ctx.cfg.get("voice.preset", "") or ""))
    if not presets.ORDER:
        return {"say": "I only have my built-in local voice right now. Add voices under voice.voices in settings.yaml.",
                "data": presets.public(current)}
    return {"say": f"I can speak as {names()}. Right now I'm using {presets.display_name(current)}. "
                   "Say switch to, then the name.", "data": presets.public(current)}
