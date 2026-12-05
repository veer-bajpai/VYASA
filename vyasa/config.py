"""Loads the YAML files in config/ into one Config object."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent


def _load(path: Path) -> dict:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def expand(p: str | os.PathLike) -> Path:
    """Expand ~ and make relative paths relative to the repo root."""
    path = Path(os.path.expanduser(str(p)))
    return path if path.is_absolute() else (ROOT / path)


@dataclass
class Config:
    settings: dict = field(default_factory=dict)
    aliases: dict = field(default_factory=dict)
    allowlists: dict = field(default_factory=dict)

    def get(self, dotted: str, default: Any = None) -> Any:
        node: Any = self.settings
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    @property
    def data_dir(self) -> Path:
        d = expand(self.get("paths.data_dir", "data"))
        d.mkdir(parents=True, exist_ok=True)
        return d


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in over.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


# Keys the app's settings file may override (see vyasa/api/settings.py). Anything else in it is
# ignored, so a tampered file can't turn on cloud calls or move the API off 127.0.0.1.
LOCAL_OVERRIDABLE = {"memory": {"enabled"}, "vision": {"save_captures"}, "computer": {"enabled"}}


def _local_overrides(path: Path) -> dict:
    raw = _load(path)
    return {sec: {k: bool(v) for k, v in (raw.get(sec) or {}).items() if k in keys}
            for sec, keys in LOCAL_OVERRIDABLE.items() if isinstance(raw.get(sec), dict)}


def load_config(config_dir: Path | None = None) -> Config:
    cdir = config_dir or (ROOT / "config")
    return Config(
        settings=_merge(_load(cdir / "settings.yaml"), _local_overrides(cdir / "settings.local.yaml")),
        aliases=_load(cdir / "aliases.yaml"),
        allowlists=_load(cdir / "allowlists.yaml"),
    )
