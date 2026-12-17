"""`python -m vyasa wake-test`: a live wake-word score meter in the terminal, to tune the threshold for
your microphone (after jarvis's --wake-test, MIT, Muhammad / Theycallmeinsane). Say the wake word a few
times from where you usually sit; if it misses you, lower voice.wake_word.threshold in config/settings.yaml,
and if it wakes by itself, raise it. Ctrl+C stops.
"""
from __future__ import annotations

import queue
import sys
import time

from ..config import load_config
from .wakeword import CHUNK, WakeWord


def bar(score: float, threshold: float, width: int = 40) -> str:
    filled = int(round(min(1.0, max(0.0, score)) * width))
    mark = int(round(threshold * width))
    cells = ["#" if i < filled else "-" for i in range(width)]
    if 0 <= mark < width:
        cells[mark] = "|"
    return "[" + "".join(cells) + "]"


def run(seconds: float | None = None) -> int:
    cfg = load_config()
    wake = WakeWord(cfg.get("voice.wake_word.model_path", "models/hey_vyasa.onnx"), cfg.get("voice.wake_word.threshold", 0.5))
    if not wake.available:
        print("The wake word model didn't load; see the message above.")
        return 1
    import sounddevice as sd
    frames: queue.Queue = queue.Queue()
    print(f"Say “{wake.phrase}”. Trigger at {wake.threshold:.2f} (the | mark). Ctrl+C to stop.\n")
    end = time.monotonic() + seconds if seconds else None
    peak = 0.0
    with sd.InputStream(samplerate=16000, channels=1, dtype="int16", blocksize=CHUNK,
                        device=cfg.get("voice.input_device"), callback=lambda d, *_: frames.put(d[:, 0].copy())):
        try:
            while end is None or time.monotonic() < end:
                fired = wake.detect(frames.get())
                peak = max(peak, wake.last_score)
                line = f"\r{bar(wake.last_score, wake.threshold)} {wake.last_score:0.2f}  best {peak:0.2f}"
                sys.stdout.write(line + ("   WAKE!" if fired else "        "))
                sys.stdout.flush()
        except KeyboardInterrupt:
            pass
    print(f"\n\nBest score: {peak:.2f}. A good threshold sits a little under the scores you get when you say it.")
    return 0

