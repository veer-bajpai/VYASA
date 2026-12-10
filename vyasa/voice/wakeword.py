"""Wake word detection with openWakeWord.

`model_path` is either the name of one of openWakeWord's pretrained models, downloaded once (the default,
"hey_jarvis", works with no training, as in jarvis by Muhammad / Theycallmeinsane, MIT), or a trained .onnx
file such as models/hey_vyasa.onnx. If nothing loads, Vyasa falls back to push-to-talk.

detect() takes an optional threshold, so the caller can be stricter while music plays or while Vyasa is
speaking (barge-in), and it keeps the last score for the wake-word meter.
"""
from __future__ import annotations

import logging
import time
from pathlib import Path

import numpy as np

from ..config import expand

log = logging.getLogger("vyasa.wake")
CHUNK = 1280  # openWakeWord expects 80 ms chunks at 16 kHz
PRETRAINED = {"hey_jarvis": "Hey Jarvis", "alexa": "Alexa", "hey_mycroft": "Hey Mycroft", "hey_rhasspy": "Hey Rhasspy"}


def phrase_for(model_path: str | Path) -> str:
    """How to say the wake word, for the island and the hints."""
    name = Path(str(model_path)).stem.lower()
    name = name.split("_v")[0] if name.startswith("hey_jarvis") else name
    return PRETRAINED.get(name, name.replace("_", " ").title() or "the wake word")


def _bundled(name: str) -> str | None:
    """openWakeWord 0.4 ships its pretrained models inside the package (resources/models/hey_jarvis_v0.1.onnx)."""
    try:
        import openwakeword
        folder = Path(openwakeword.__file__).parent / "resources" / "models"
        hits = sorted(folder.glob(f"{name}_v*.onnx")) or sorted(folder.glob(f"{name}.onnx"))
        return str(hits[-1]) if hits else None
    except Exception:
        return None


def _make_model(Model, name_or_path: str, framework: str):
    is_file = name_or_path.endswith((".onnx", ".tflite"))
    try:
        return Model(wakeword_models=[name_or_path], inference_framework=framework)
    except TypeError:                                  # openWakeWord 0.4: wakeword_model_paths, files only
        path = name_or_path if is_file else _bundled(name_or_path)
        if path is None:
            raise
        return Model(wakeword_model_paths=[path])


class WakeWord:
    def __init__(self, model_path: str | Path, threshold: float = 0.5, cooldown_s: float = 1.5,
                 model=None) -> None:
        self.threshold = threshold
        self.cooldown_s = cooldown_s
        self.phrase = phrase_for(model_path)
        self._buf = np.zeros(0, dtype=np.int16)
        self._last = float("-inf")          # the first wake word always counts
        self.last_score = 0.0
        self.model = model
        self.available = model is not None
        if model is not None:
            return
        try:
            from openwakeword.model import Model
            raw = str(model_path)
            if raw.endswith((".onnx", ".tflite")):
                p = expand(raw)
                if not p.exists():
                    log.warning("Wake word model %s not found; push-to-talk only.", p)
                    return
                self.model = _make_model(Model, str(p), p.suffix[1:])
            else:
                try:                                   # openWakeWord >= 0.5 downloads on demand
                    from openwakeword.utils import download_models
                    download_models([raw])
                except ImportError:                    # older versions ship the models
                    pass
                self.model = _make_model(Model, raw, "onnx")
            self.available = True
            log.info("Wake word ready: say “%s” (threshold %.2f)", self.phrase, threshold)
        except Exception as e:  # missing package, bad file, no internet for the first download
            log.warning("Wake word unavailable (%s); push-to-talk only.", e)

    def detect(self, frame: np.ndarray, threshold: float | None = None) -> bool:
        if not self.available:
            return False
        limit = self.threshold if threshold is None else threshold
        self._buf = np.concatenate([self._buf, frame.astype(np.int16)])
        hit = False
        while self._buf.size >= CHUNK:
            chunk, self._buf = self._buf[:CHUNK], self._buf[CHUNK:]
            scores = self.model.predict(chunk)
            score = float(max(scores.values(), default=0.0))
            self.last_score = max(self.last_score * 0.6, score)      # holds peaks briefly for the meter
            if score >= limit:
                now = time.monotonic()
                if now - self._last >= self.cooldown_s:
                    self._last = now
                    hit = True
        if hit:
            self.reset()
        return hit

    def reset(self) -> None:
        """Clear the rolling audio so one utterance can't trigger twice."""
        if self.model is not None and hasattr(self.model, "reset"):
            self.model.reset()
        self._buf = np.zeros(0, dtype=np.int16)
