"""Vyasa's voices: the online Fish Audio voices you list in config/settings.yaml under `voice.voices`, each with
its own name ("switch to sarah"), its own Fish Audio voice (reference_id) and its own API key.

Keys are never written in a file: each voice reads its key from an environment variable, FISH_API_KEY_<NAME> by
default (sarah -> FISH_API_KEY_SARAH), or the one its `api_key_env` names. FISH_API_KEY is the name Fish Audio's
own SDKs use, so a voice can share that one.

These voices are online: what Vyasa says is sent to fish.audio. Behind them there is one local voice (Piper, the
file in voice.tts.voice_path, then the built-in Windows voice). It is not one of your voices and can't be picked;
it only speaks when a voice's key is missing or Fish Audio can't be reached, so Vyasa never goes silent.
"""
from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path

log = logging.getLogger("vyasa.voice")

FISH_KEY_ENV = "FISH_API_KEY"
LOCAL = "local"                              # the hidden fallback, never in PRESETS
PRESETS: dict[str, dict] = {}                # name -> {"desc", "fish": {reference_id, api_key_env, model, ...}}
ORDER: list[str] = []
_NAME = re.compile(r"[a-z][a-z0-9 _-]{0,30}")
_RESERVED = {LOCAL, "default", "voice", "voices", "the", "a", "my"}


def key_env_for(name: str) -> str:
    """sarah -> FISH_API_KEY_SARAH."""
    return f"{FISH_KEY_ENV}_{re.sub(r'[^A-Z0-9]+', '_', name.upper()).strip('_')}"


def register(voices: dict | None, default_env: str | None = None) -> list[str]:
    """Replace the voice list with the voices from settings (voice.voices). Returns their names in order.
    `default_env` (voice.fish.api_key_env) is the one key variable every voice uses unless it names its own;
    without it each voice has FISH_API_KEY_<NAME>."""
    PRESETS.clear()
    ORDER.clear()
    for raw, opts in (voices or {}).items():
        name = re.sub(r"\s+", " ", str(raw).lower()).strip()
        if not _NAME.fullmatch(name) or name in _RESERVED:
            log.warning("Voice name %r can't be used (empty, odd characters, or a reserved word).", raw)
            continue
        if not isinstance(opts, dict):
            opts = {}
        opts = {k: v for k, v in opts.items() if k != "api_key"}     # a key pasted into the file is ignored
        if "api_key" in (voices.get(raw) or {}):
            log.warning("Voice %s: api_key in settings.yaml is ignored; put the key in the %s environment variable.",
                        name, opts.get("api_key_env") or key_env_for(name))
        opts.setdefault("api_key_env", default_env or key_env_for(name))
        PRESETS[name] = {"desc": str(opts.get("desc") or "Fish Audio voice"), "fish": opts}
        ORDER.append(name)
    return list(ORDER)


def resolve(name: str | None) -> str | None:
    """'Sarah', 'the sarah voice', 'my harry' -> the voice's key, or None."""
    k = (name or "").lower().strip()
    k = re.sub(r"^(?:the|a|an|my)\s+", "", k)
    k = re.sub(r"\s+(?:voice|one)$", "", k).strip()
    k = re.sub(r"\s+", " ", k)
    return k if k in PRESETS else None


def is_voice_name(text: str) -> str | None:
    """For a bare "switch to <name>": only an exact voice name counts, so "switch to chrome" still switches
    windows."""
    k = re.sub(r"^(?:the|my)\s+", "", (text or "").lower().strip()).strip()
    return k if k in PRESETS else None


def display_name(key: str) -> str:
    return "my built-in local voice" if key == LOCAL else key.title()


def fish_key(env_name: str | None = None) -> str | None:
    """The key from its environment variable, or None. Never printed or logged."""
    return (os.environ.get(env_name or FISH_KEY_ENV) or "").strip() or None


def fish_options(preset: str, defaults: dict | None = None) -> dict:
    """voice.fish (shared defaults: model, latency, timeout) with the voice's own values on top."""
    base = {k: v for k, v in (defaults or {}).items() if k != "api_key_env"}
    return {**base, **PRESETS.get(preset, {}).get("fish", {})}


def key_env(preset: str) -> str:
    return PRESETS.get(preset, {}).get("fish", {}).get("api_key_env") or key_env_for(preset)


def default_voice(configured: str | None) -> str:
    """voice.preset if it names one of the voices, else the first voice, else the local fallback."""
    k = resolve(configured)
    return k or (ORDER[0] if ORDER else LOCAL)


def public(current: str) -> dict:
    return {"current": current,
            "presets": [{"key": k, "name": k.title(), "desc": PRESETS[k]["desc"],
                         "downloaded": fish_key(key_env(k)) is not None, "online": True} for k in ORDER]}


# ---------- the chosen voice survives a restart (data/voice.json) ----------
def load_choice(data_dir: Path, default: str) -> str:
    try:
        key = json.loads((data_dir / "voice.json").read_text(encoding="utf-8")).get("preset")
        if key in PRESETS:
            return key
    except (OSError, ValueError, AttributeError):
        pass
    return default_voice(default)


def save_choice(data_dir: Path, preset: str) -> None:
    if preset not in PRESETS:
        return
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "voice.json").write_text(json.dumps({"preset": preset}), encoding="utf-8")


def _register_from_settings() -> None:
    try:
        from ..config import load_config
        cfg = load_config()
        register(cfg.get("voice.voices") or {}, cfg.get("voice.fish.api_key_env"))
    except Exception as e:                  # a broken settings file must not stop Vyasa from talking
        log.warning("Couldn't read voice.voices: %s", e)


_register_from_settings()
