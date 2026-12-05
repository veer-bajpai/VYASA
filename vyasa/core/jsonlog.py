"""Append-only JSON-lines logs with size-based rotation, so the audit log and histories can
never fill the disk: audit.jsonl → audit.1.jsonl → audit.2.jsonl …, oldest dropped."""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

DEFAULT_MAX_BYTES = 5 * 1024 * 1024
DEFAULT_KEEP = 3
_lock = threading.Lock()


def _rotated(path: Path, n: int) -> Path:
    return path.with_name(f"{path.stem}.{n}{path.suffix}")


def rotate_if_needed(path: Path, max_bytes: int | None = None, keep: int | None = None) -> bool:
    max_bytes, keep = max_bytes or DEFAULT_MAX_BYTES, keep or DEFAULT_KEEP
    try:
        if path.stat().st_size < max_bytes:
            return False
    except FileNotFoundError:
        return False
    oldest = _rotated(path, keep)
    if oldest.exists():
        oldest.unlink()
    for n in range(keep - 1, 0, -1):
        src = _rotated(path, n)
        if src.exists():
            os.replace(src, _rotated(path, n + 1))
    os.replace(path, _rotated(path, 1))
    return True


def append_jsonl(path: Path, row: dict, max_bytes: int | None = None, keep: int | None = None) -> None:
    line = json.dumps(row, default=str, ensure_ascii=False) + "\n"
    with _lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        rotate_if_needed(path, max_bytes, keep)
        with path.open("a", encoding="utf-8") as f:
            f.write(line)
