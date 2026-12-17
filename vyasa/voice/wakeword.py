"""Wake word detection with openWakeWord.

`model_path` is a trained .onnx (or .tflite) file, by default models/hey_vyasa.onnx for "Hey Vyasa", or the
name of one of openWakeWord's pretrained models, downloaded once. The wake-word code follows jarvis by
Muhammad / Theycallmeinsane (MIT). If nothing loads, Vyasa falls back to push-to-talk.

detect() takes an optional threshold, so the caller can be stricter while music plays or while Vyasa is
speaking (barge-in), and it keeps the last score for the wake-word meter.
"""
from __future__ import annotations

import logging
import re
import time
from pathlib import Path

import numpy as np

from ..config import expand

log = logging.getLogger("vyasa.wake")
CHUNK = 1280  # openWakeWord expects 80 ms chunks at 16 kHz


def phrase_for(model_path: str | Path) -> str:
    """How to say the wake word, for the island and the hints."""
    name = Path(str(model_path)).stem.lower()
    name = re.sub(r"_v\d+(?:\.\d+)*$", "", name)            # pretrained files end in a version: _v0.1
    return name.replace("_", " ").title() or "the wake word"


def _bundled(name: str) -> str | None:
    """openWakeWord 0.4 ships its pretrained models inside the package (resources/models/<name>_v0.1.onnx)."""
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
                    log.info("Wake word model %s not trained yet; “Hey Vyasa” is heard through whisper instead.", p)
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


# ---------- "Hey Vyasa" without a trained model ----------
# openWakeWord has no ready-made "Hey Vyasa". Until models/hey_vyasa.onnx is trained, Vyasa still wakes on it:
# short bursts of speech heard while idle are run through the whisper model it already loads, and a burst that
# starts with "Hey Vyasa" wakes it. Whatever followed in the same breath ("Hey Vyasa, open Chrome") is kept as
# the command, so nothing has to be said twice.
SPOKEN_PHRASE = "Hey Vyasa"
_GREETING = r"(?:hey|hay|hi|hello|hallo|hey there|ok|okay|a|hate|he|yo)"
# How whisper writes "Vyasa" for different voices and accents. These count even without "hey" in front.
_NAME = (r"(?:vyasa|vyaasa|vyas|vyaas|viasa|viyasa|vias|via\s?sa|vya\s?sa|vy\s?asa|biasa|biyasa|byasa|bhyasa|wyasa|"
         r"pyasa|vasa|vyassa|viassa|veasa|vyasah|vayasa|vyasa's|vyasas|vysa|vyasaa)")
# These are ordinary words too ("visa", "yasa"...), so they only count straight after "hey" / "hi" / "ok".
_WEAK = r"(?:visa|vesa|veesa|wasa|yasa|asa|vaasa|bhasa|basa|vaisa|vasa\s?a|why\s?a\s?sa|vyaz)"
_SPOKEN = re.compile(rf"^\W*(?:{_GREETING}\W+)?{_NAME}\b\W*(?P<rest>.*)$", re.I | re.S)
_SPOKEN_WEAK = re.compile(rf"^\W*(?:hey|hay|hi|hello|ok|okay)\W+{_WEAK}\b\W*(?P<rest>.*)$", re.I | re.S)


def heard_wake(text: str, need_greeting: bool = False) -> tuple[bool, str]:
    """('Hey Vyasa, open notepad') -> (True, 'open notepad'). The name must come first, so talking *about*
    Vyasa in the middle of a sentence doesn't wake it."""
    m = _SPOKEN.match(text or "") or _SPOKEN_WEAK.match(text or "")
    if not m:
        return False, ""
    if need_greeting and not re.match(rf"^\W*{_GREETING}\W", text, re.I):
        return False, ""
    return True, m.group("rest").strip()


class SpokenWake:
    """Collects bursts of speech while Vyasa is idle; feed() returns a finished burst (int16 audio) to check,
    or None. The transcription itself is done by the caller on a worker thread, one burst at a time."""

    available = True

    def __init__(self, vad, min_s: float = 0.35, max_s: float = 6.0, preroll_frames: int = 10,
                 quiet_ratio: float = 0.08) -> None:
        self.vad = vad                       # an EndOfSpeech (short end silence: a pause after "Hey Vyasa")
        self.min_s, self.max_s = min_s, max_s
        self.pause_ms = int(getattr(vad, "end_silence_ms", 450))
        self.quiet_ratio = quiet_ratio       # much quieter than your voice counts as a pause, even if the
                                             # VAD calls a fan's hiss "speech"
        self.phrase = SPOKEN_PHRASE
        self.threshold = None
        self.last_score = 0.0
        self._pre_n = preroll_frames
        self.reset()

    def reset(self) -> None:
        self.vad.reset()
        self._pre: list[np.ndarray] = []
        self._burst: list[np.ndarray] = []
        self._pre, self._burst, self._too_long, self._speech_s = [], [], False, 0.0
        self._peak, self._quiet_ms = 0.0, 0

    def feed(self, frame: np.ndarray) -> np.ndarray | None:
        ev = self.vad.update(frame)
        if not self.vad.started:
            self._pre = (self._pre + [frame])[-self._pre_n:]
            return None
        if not self._burst:
            self._burst = list(self._pre)
        self._burst.append(frame)
        rms = float(np.sqrt(np.mean(frame.astype(np.float32) ** 2))) if frame.size else 0.0
        self._peak = max(self._peak, rms)
        quiet = self.vad.silence_ms > 0 or rms < self._peak * self.quiet_ratio
        if quiet:
            self._quiet_ms += round(frame.size / 16)
            if self._quiet_ms >= self.pause_ms:
                ev = "end"
        else:
            self._quiet_ms = 0
            self._speech_s += frame.size / 16000
        seconds = sum(f.size for f in self._burst) / 16000
        if seconds > self.max_s:             # a long stretch of talk (or a video): not a wake word, skip it
            self._too_long = True
            self._burst = self._burst[-1:]
        if ev != "end":
            return None
        burst, too_long, speech_s = self._burst, self._too_long, self._speech_s
        self.reset()
        if too_long or speech_s < self.min_s:              # a long stretch of talk, or a click or a cough
            return None
        return np.concatenate(burst)
