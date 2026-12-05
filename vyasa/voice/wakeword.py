"""Wake word detection with openWakeWord.

`model_path` can be a trained .onnx file (e.g. models/hey_vyasa.onnx) or the name of a
bundled pretrained model for testing. If nothing loads, Vyasa falls back to push-to-talk.
"""
from __future__ import annotations

import logging
import time
from pathlib import Path

import numpy as np

log = logging.getLogger("vyasa.wake")
CHUNK = 1280  # openWakeWord expects 80 ms chunks at 16 kHz


def _make_model(Model, name_or_path: str, framework: str):
    try:
        return Model(wakeword_models=[name_or_path], inference_framework=framework)
    except TypeError:                                  # versions without inference_framework
        return Model(wakeword_model_paths=[name_or_path]) if name_or_path.endswith((".onnx", ".tflite")) \
            else Model(wakeword_models=[name_or_path])


class WakeWord:
    def __init__(self, model_path: str | Path, threshold: float = 0.5, cooldown_s: float = 1.5):
        self.threshold = threshold
        self.cooldown_s = cooldown_s
        self._buf = np.zeros(0, dtype=np.int16)
        self._last = 0.0
        self.model = None
        self.available = False
        try:
            from openwakeword.model import Model
            p = Path(model_path)
            if p.suffix in (".onnx", ".tflite"):
                if not p.exists():
                    log.warning("Wake word model %s not found; push-to-talk only.", p)
                    return
                self.model = _make_model(Model, str(p), p.suffix[1:])
            else:
                try:                                   # openWakeWord >= 0.5 downloads on demand
                    from openwakeword.utils import download_models
                    download_models([str(model_path)])
                except ImportError:                    # older versions ship the models
                    pass
                self.model = _make_model(Model, str(model_path), "onnx")
            self.available = True
            log.info("Wake word ready: %s", model_path)
        except Exception as e:  # missing package, bad file, no internet for download
            log.warning("Wake word unavailable (%s); push-to-talk only.", e)

    def detect(self, frame: np.ndarray) -> bool:
        if not self.available:
            return False
        self._buf = np.concatenate([self._buf, frame.astype(np.int16)])
        hit = False
        while self._buf.size >= CHUNK:
            chunk, self._buf = self._buf[:CHUNK], self._buf[CHUNK:]
            scores = self.model.predict(chunk)
            if max(scores.values(), default=0.0) >= self.threshold:
                now = time.monotonic()
                if now - self._last >= self.cooldown_s:
                    self._last = now
                    hit = True
        if hit:
            self.model.reset()
            self._buf = np.zeros(0, dtype=np.int16)
        return hit
