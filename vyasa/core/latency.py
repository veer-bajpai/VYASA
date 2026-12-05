"""Stage timestamps for every voice turn, so latency is measured, not guessed.

Stages: wake -> speech_end -> transcript -> first_token -> first_audio
The headline number is speech_end -> first_audio.
"""
from __future__ import annotations

import json
import statistics
import time
from pathlib import Path

STAGES = ["wake", "speech_end", "transcript", "first_token", "first_audio"]


class LatencyLog:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.turn: dict[str, float] = {}

    def start_turn(self) -> None:
        self.turn = {}
        self.mark("wake")

    def mark(self, stage: str) -> None:
        if stage not in self.turn:          # first mark wins
            self.turn[stage] = time.perf_counter()

    def finish_turn(self, text: str = "", route: str = "") -> dict | None:
        if "speech_end" not in self.turn:
            return None
        t0 = self.turn["speech_end"]
        row = {f"{k}_ms": round((v - t0) * 1000) for k, v in self.turn.items() if k != "wake"}
        row.update({"ts": time.time(), "route": route, "text": text[:80]})
        from .jsonlog import append_jsonl
        append_jsonl(self.path, row, max_bytes=2 * 1024 * 1024, keep=1)
        self.turn = {}
        return row


def report(path: Path) -> str:
    """p50 / p95 of speech_end -> first_audio, overall and per route."""
    if not path.exists():
        return "No latency data yet. Talk to Vyasa a few times first."
    rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    rows = [r for r in rows if "first_audio_ms" in r]
    if not rows:
        return "No completed voice turns logged yet."

    def pct(vals: list[int], p: float) -> int:
        vals = sorted(vals)
        k = max(0, min(len(vals) - 1, round(p / 100 * (len(vals) - 1))))
        return vals[k]

    lines = [f"{len(rows)} turns  (speech end -> first audio)"]
    groups: dict[str, list[int]] = {"all": [r["first_audio_ms"] for r in rows]}
    for r in rows:
        groups.setdefault(r.get("route") or "?", []).append(r["first_audio_ms"])
    for name, vals in groups.items():
        lines.append(f"  {name:<8} p50 {pct(vals, 50):>5} ms   p95 {pct(vals, 95):>5} ms   "
                     f"mean {round(statistics.mean(vals)):>5} ms   n={len(vals)}")
    lines.append("Target: p50 <= 1800 ms, p95 <= 3500 ms")
    return "\n".join(lines)
