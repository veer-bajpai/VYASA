"""Voice presets, after jarvis (MIT, Muhammad / Theycallmeinsane): named local voices you can switch between
by saying "switch to the female voice", from the island's Library, or in config/settings.yaml.

Every preset is an open Piper voice that runs on the CPU. A missing voice file is downloaded once from the
rhasspy/piper-voices repository (the same place scripts/install-all.ps1 gets the default one); after that it
runs offline. If a Piper voice can't load, Vyasa falls back to the built-in Windows voice so it never goes mute.
The HD (Kokoro) voices from jarvis are left out on purpose: they need an NVIDIA GPU to speak in real time.

One preset is online: "fish" speaks through Fish Audio (fish.audio). It sends the text Vyasa says to their
servers, so you choose it yourself ("switch to the Fish voice"); it is never the default. Its key is read from
the FISH_API_KEY environment variable, the name Fish Audio's own SDKs use, never from a file. Without the key,
or when Fish Audio can't be reached, Vyasa speaks with the local Vyasa voice instead.
"""
from __future__ import annotations

import json
import logging
import re
import urllib.request
from pathlib import Path

from ..config import expand

log = logging.getLogger("vyasa.voice")

PIPER_BASE = "https://huggingface.co/rhasspy/piper-voices/resolve/main"
VOICE_DIR = "models/piper"

PRESETS: dict[str, dict] = {
    "vyasa": {"piper": "en_GB-alan-medium", "desc": "male, British"},
    "friday": {"piper": "en_GB-jenny_dioco-medium", "desc": "female, British"},
    "amy": {"piper": "en_US-amy-medium", "desc": "female, American"},
    "windows": {"piper": None, "desc": "built-in Windows voice"},
    "fish": {"piper": None, "online": True, "desc": "Fish Audio, online"},
}
FISH_KEY_ENV = "FISH_API_KEY"
ALIASES = {"male": "vyasa", "man": "vyasa", "boy": "vyasa", "female": "friday", "woman": "friday",
           "girl": "friday", "lady": "friday", "british": "friday", "american": "amy", "us": "amy",
           "default": "vyasa", "system": "windows", "built in": "windows", "built-in": "windows",
           "microsoft": "windows", "sapi": "windows", "fish audio": "fish", "fishaudio": "fish",
           "online": "fish", "cloud": "fish"}
ORDER = ["vyasa", "friday", "amy", "windows", "fish"]


def resolve(name: str | None) -> str | None:
    """'the female voice', 'Friday', 'male' -> a preset key, or None."""
    k = (name or "").lower().strip()
    k = re.sub(r"^(?:the|a|an|my)\s+", "", k)
    k = re.sub(r"\s+(?:voice|one|accent)$", "", k).strip()
    k = ALIASES.get(k, k)
    return k if k in PRESETS else None


def voice_file(preset: str) -> Path | None:
    v = PRESETS[preset]["piper"]
    return expand(f"{VOICE_DIR}/{v}.onnx") if v else None


def download_url(voice: str) -> str:
    lang_region, name, quality = voice.split("-", 2)
    return f"{PIPER_BASE}/{lang_region.split('_')[0]}/{lang_region}/{name}/{quality}/{voice}.onnx"


def ensure(preset: str, fetch=urllib.request.urlretrieve) -> Path | None:
    """The .onnx path for a preset, downloading it (and its .json) the first time. None for 'windows'."""
    path = voice_file(preset)
    if path is None:
        return None
    if path.exists() and path.with_suffix(".onnx.json").exists():
        return path
    url = download_url(PRESETS[preset]["piper"])
    path.parent.mkdir(parents=True, exist_ok=True)
    for src, dest in ((url, path), (url + ".json", path.with_suffix(".onnx.json"))):
        if dest.exists() and dest.stat().st_size > 0:
            continue
        log.info("Downloading the %s voice (%s) once ...", preset, dest.name)
        part = dest.with_name(dest.name + ".part")
        fetch(src, str(part))
        part.replace(dest)
    return path


def display_name(key: str) -> str:
    return {"windows": "the Windows voice", "fish": "Fish Audio"}.get(key, key.title())


def fish_key(env_name: str | None = None) -> str | None:
    """The Fish Audio API key from its environment variable, or None. Never printed or logged."""
    import os
    return (os.environ.get(env_name or FISH_KEY_ENV) or "").strip() or None


def _ready(k: str) -> bool:
    if k == "windows":
        return True
    if PRESETS[k].get("online"):
        return fish_key() is not None
    return bool(voice_file(k) and voice_file(k).exists())


def public(current: str) -> dict:
    names = {"windows": "Windows", "fish": "Fish Audio"}
    return {"current": current,
            "presets": [{"key": k, "name": names.get(k, k.title()), "desc": PRESETS[k]["desc"],
                         "downloaded": _ready(k), "online": bool(PRESETS[k].get("online"))}
                        for k in ORDER]}


# ---------- the chosen voice survives a restart (data/voice.json) ----------
def load_choice(data_dir: Path, default: str) -> str:
    try:
        key = json.loads((data_dir / "voice.json").read_text(encoding="utf-8")).get("preset")
        return key if key in PRESETS else default
    except (OSError, ValueError, AttributeError):
        return default


def save_choice(data_dir: Path, preset: str) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "voice.json").write_text(json.dumps({"preset": preset}), encoding="utf-8")
