"""Settings the desktop app may change, and the read-only view of the rest.

Only three switches can be changed from the app. Local-only (cloud off) and the API's
127.0.0.1 binding can't be changed here at all: they stay in config/settings.yaml, so a page
(or anything pretending to be one) can never widen what Vyasa may send or who may reach it.
Changes apply at once and are saved to config/settings.local.yaml, which load_config merges.
"""
from __future__ import annotations

import os
from pathlib import Path

import yaml

from ..config import ROOT

LOCAL_FILE = ROOT / "config" / "settings.local.yaml"
TOGGLES = ("memory.enabled", "vision.save_captures", "computer.enabled")
LOCKED = {"cloud.enabled": "Local only. Change it in config/settings.yaml and restart; every cloud "
                           "request would still need your approval.",
          "api.host": "The API only listens on this PC (127.0.0.1)."}


def _set(d: dict, dotted: str, value) -> None:
    *parents, last = dotted.split(".")
    for p in parents:
        d = d.setdefault(p, {})
    d[last] = value


def apply(vyasa, key: str, value: bool, path: Path | None = None) -> None:
    if key not in TOGGLES:
        raise KeyError(key)
    value = bool(value)
    path = path or LOCAL_FILE
    _set(vyasa.cfg.settings, key, value)                     # the config object everyone reads
    if key == "memory.enabled":
        vyasa.memory.enabled = value
        vyasa.brain.retriever = vyasa.retriever if value else None
    elif key == "vision.save_captures":
        vyasa.vision.policy.save_captures = value
    # computer.enabled is read from the config on every call
    saved = {}
    if path.exists():
        saved = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    _set(saved, key, value)
    tmp = path.with_suffix(".tmp")
    tmp.write_text("# Written by the Vyasa app. Overrides config/settings.yaml.\n"
                   + yaml.safe_dump(saved, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)


def view(vyasa) -> dict:
    from .. import __version__
    from ..agents.registry import AGENTS
    from ..config import expand
    cfg = vyasa.cfg
    wake = expand(cfg.get("voice.wake_word.model_path", "models/hey_vyasa.onnx"))
    return {
        "version": __version__, "tools": len(vyasa.registry.tools), "agents": len(AGENTS),
        "models": {"agent": cfg.get("llm.agent_model"), "router": cfg.get("llm.router_model"),
                   "base_url": cfg.get("llm.base_url"), "fallbacks": cfg.get("llm.fallback_models", {})},
        "voice": {"wake_word": "trained" if wake.exists() else (
                      "not on: push-to-talk" if str(cfg.get("voice.wake_word.spoken", "auto")).lower() == "off"
                      or not cfg.get("voice.wake_word.enabled", True) else "on (heard by whisper)"),
                  "push_to_talk": cfg.get("voice.push_to_talk_hotkey"), "kill_switch": cfg.get("voice.kill_switch_hotkey"),
                  "stt": cfg.get("voice.stt.model"), "tts": Path(str(cfg.get("voice.tts.voice_path", ""))).stem,
                  "follow_up_s": cfg.get("voice.follow_up_window_s"), "barge_in": cfg.get("voice.barge_in.enabled")},
        "toggles": {"memory.enabled": bool(vyasa.memory.enabled),
                    "vision.save_captures": bool(vyasa.vision.policy.save_captures),
                    "computer.enabled": bool(cfg.get("computer.enabled", True))},
        "locked": {"cloud.enabled": bool(cfg.get("cloud.enabled", False)),
                   "api": f"{cfg.get('api.host', '127.0.0.1')}:{cfg.get('api.port', 8765)}"},
        "locked_why": LOCKED, "data_dir": str(cfg.data_dir),
    }
