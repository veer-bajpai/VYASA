"""Better listening: Silero VAD (is that speech?), Smart Turn v3 (have you finished?), a volume boost for quiet or
distant microphones, and name hints so whisper writes your names right.

All of it is local and runs on the CPU through onnxruntime (already installed for openWakeWord). The two small
models are downloaded once into models/listening/ by `vyasa setup-listening` (or the first time Vyasa starts):
  silero_vad.onnx            ~2 MB  Silero VAD v5 (MIT), taken from the silero-vad package on PyPI
  smart-turn-v3.2-cpu.onnx   ~8 MB  Smart Turn v3.2 by Daily / Pipecat (BSD 2-Clause), from Hugging Face
If either is missing or can't load, Vyasa uses the old WebRTC VAD and fixed-silence end of speech, as before.

The Whisper-style log-mel features below are vendored from Pipecat's `_whisper_features.py` (BSD 2-Clause,
Copyright (c) 2024-2026 Daily), itself derived from Hugging Face Transformers (Apache 2.0). See NOTICE.md.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import urllib.request
import zipfile
from pathlib import Path

import numpy as np

from ..config import expand

log = logging.getLogger("vyasa.listening")

MODEL_DIR = "models/listening"
SILERO_FILE = "silero_vad.onnx"
TURN_FILE = "smart-turn-v3.2-cpu.onnx"
SILERO_PYPI = "https://pypi.org/pypi/silero-vad/6.3/json"
TURN_URL = "https://huggingface.co/pipecat-ai/smart-turn-v3/resolve/main/smart-turn-v3.2-cpu.onnx"


def model_path(name: str) -> Path:
    return expand(f"{MODEL_DIR}/{name}")


# ---------- one-time download ----------
def fetch(force: bool = False, opener=urllib.request.urlopen) -> dict[str, Path]:
    """Download both models into models/listening (once). Returns {name: path} of the ones present."""
    folder = expand(MODEL_DIR)
    folder.mkdir(parents=True, exist_ok=True)
    out: dict[str, Path] = {}
    silero = folder / SILERO_FILE
    if force or not silero.exists():
        try:
            meta = json.loads(opener(SILERO_PYPI, timeout=30).read())
            url = next(u["url"] for u in meta["urls"] if u["filename"].endswith(".whl"))
            tmp = folder / "silero_vad.whl.part"
            tmp.write_bytes(opener(url, timeout=120).read())
            with zipfile.ZipFile(tmp) as z:
                silero.write_bytes(z.read("silero_vad/data/silero_vad.onnx"))
            tmp.unlink(missing_ok=True)
            log.info("Downloaded Silero VAD (%d KB).", silero.stat().st_size // 1024)
        except Exception as e:
            log.warning("Couldn't download Silero VAD (%s); the WebRTC VAD is used instead.", e)
    if silero.exists():
        out["silero"] = silero
    turn = folder / TURN_FILE
    if force or not turn.exists():
        try:
            part = folder / (TURN_FILE + ".part")
            part.write_bytes(opener(TURN_URL, timeout=120).read())
            part.replace(turn)
            log.info("Downloaded Smart Turn v3.2 (%d KB).", turn.stat().st_size // 1024)
        except Exception as e:
            log.warning("Couldn't download Smart Turn (%s); a fixed pause ends your sentence instead.", e)
    if turn.exists():
        out["smart_turn"] = turn
    return out


def _session(path: Path):
    import onnxruntime as ort
    opts = ort.SessionOptions()
    opts.inter_op_num_threads = 1
    opts.intra_op_num_threads = 1
    opts.log_severity_level = 3
    return ort.InferenceSession(str(path), sess_options=opts, providers=["CPUExecutionProvider"])


# ---------- Silero VAD ----------
class SileroVad:
    """Drop-in for webrtcvad.Vad: is_speech(frame_bytes, 16000). Frames of any size are buffered into the 512-
    sample windows Silero needs; the answer is the latest window's, with hysteresis (on at `threshold`, off below
    `threshold - 0.15`), so a soft syllable in the middle of a word doesn't count as a pause."""

    WINDOW = 512
    CONTEXT = 64

    _shared: dict[str, object] = {}
    _lock = threading.Lock()

    def __init__(self, path: Path, threshold: float = 0.5, session=None) -> None:
        if session is None:
            with SileroVad._lock:                         # one model in memory, however many detectors
                session = SileroVad._shared.get(str(path)) or _session(path)
                SileroVad._shared[str(path)] = session
        self.session = session
        self.threshold = threshold
        self.off = max(0.05, threshold - 0.15)
        self.reset()

    def reset(self) -> None:
        self.state = np.zeros((2, 1, 128), dtype=np.float32)
        self.context = np.zeros(self.CONTEXT, dtype=np.float32)
        self.buf = np.zeros(0, dtype=np.float32)
        self.speaking = False
        self.prob = 0.0

    def probability(self, window: np.ndarray) -> float:
        x = np.concatenate([self.context, window]).astype(np.float32)[None, :]
        out, self.state = self.session.run(None, {"input": x, "state": self.state, "sr": np.array(16000, dtype=np.int64)})
        self.context = window[-self.CONTEXT:]
        return float(out[0][0])

    def is_speech(self, data: bytes, rate: int = 16000) -> bool:
        frame = np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768.0
        self.buf = np.concatenate([self.buf, frame])
        while self.buf.size >= self.WINDOW:
            w, self.buf = self.buf[:self.WINDOW], self.buf[self.WINDOW:]
            self.prob = self.probability(w)
            self.speaking = self.prob >= (self.off if self.speaking else self.threshold)
        return self.speaking


# ---------- Smart Turn v3 ----------
class TurnDetector:
    """Have you finished speaking? Reads the last 8 s of what you said (tone and rhythm, not words) and gives
    a 0..1 probability that your turn is complete."""

    SECONDS = 8

    def __init__(self, path: Path, session=None) -> None:
        self.session = session or _session(path)

    def probability(self, audio: np.ndarray) -> float:
        x = audio.astype(np.float32)
        if x.dtype != np.float32 or np.abs(x).max(initial=0) > 1.5:
            x = x / 32768.0
        n = 16000 * self.SECONDS
        x = x[-n:] if x.size > n else np.pad(x, (n - x.size, 0))
        feats = log_mel(x)[None, :, :]
        out = self.session.run(None, {"input_features": feats})
        return float(np.asarray(out[0]).reshape(-1)[0])


def turn_audio(frames: list[np.ndarray], pad_ms: int = 200) -> np.ndarray:
    """What Smart Turn should hear: everything up to your last sound plus pad_ms of quiet. The VAD notices
    silence a little late, and extra silence makes the model lean towards "finished", so the clip is trimmed to
    the moment you actually stopped (the last frame within 20 dB of your loudest)."""
    if not frames:
        return np.zeros(0, dtype=np.int16)
    audio = np.concatenate(frames)
    n = frames[0].size or 480
    rms = np.sqrt(np.mean(audio[: audio.size // n * n].astype(np.float32).reshape(-1, n) ** 2, axis=1))
    if rms.size == 0 or rms.max() <= 0:
        return audio
    loud = np.nonzero(rms >= rms.max() * 0.1)[0]
    end = (int(loud[-1]) + 1) * n + int(16 * pad_ms)
    return audio[:end]


# ---------- quiet microphones ----------
def boost(audio: np.ndarray, target: float = 0.5, max_gain: float = 8.0) -> np.ndarray:
    """Raise quiet speech (a far or soft microphone) to a steady level before whisper hears it. Loud audio is
    left alone; the gain is capped so silence and hiss aren't blown up."""
    if audio.size == 0:
        return audio
    a = audio.astype(np.float32)
    peak = float(np.percentile(np.abs(a), 99.9)) / 32768.0
    if peak <= 1e-4 or peak >= target:
        return audio
    gain = min(max_gain, target / peak)
    return np.clip(a * gain, -32768, 32767).astype(np.int16)


# ---------- names whisper should know ----------
_SPLIT = re.compile(r"[,;]\s*")


def name_hints(cfg, base: str = "", limit: int = 600) -> str:
    """whisper's word list (its initial prompt): your base hints, then your voices, apps and folders, so names
    like "Selene", "Resolva" or "VS Code" come out right. Kept short: whisper only reads about 220 tokens."""
    seen: list[str] = []

    def add(term) -> None:
        t = str(term or "").strip()
        if t and t.lower() not in {s.lower() for s in seen}:
            seen.append(t)

    for t in _SPLIT.split(base or ""):
        add(t.rstrip("."))
    for name in (cfg.get("voice.voices") or {}):
        add(str(name).title())
    for name in (getattr(cfg, "aliases", {}) or {}).get("apps", {}) or {}:
        add(" ".join(w if len(w) <= 2 else w.title() for w in str(name).split()) if str(name).islower() else name)
    for name in (getattr(cfg, "aliases", {}) or {}).get("folders", {}) or {}:
        add(str(name).title())
    for t in cfg.get("voice.listening.extra_hints") or []:
        add(t)
    text = ""
    for t in seen:
        nxt = (text + ", " if text else "") + t
        if len(nxt) > limit:
            break
        text = nxt
    return (text + ".") if text else ""


# ---------- Whisper-style log-mel features (vendored from Pipecat, BSD 2-Clause; see the module docstring) ----------
_N_FFT, _HOP, _N_MELS, _SR = 400, 160, 80, 16000


def _hz_to_mel(f):
    f = np.atleast_1d(np.asarray(f, dtype=np.float64))
    m = 3.0 * f / 200.0
    r = f >= 1000.0
    m[r] = 15.0 + np.log(f[r] / 1000.0) * (27.0 / np.log(6.4))
    return m


def _mel_to_hz(m):
    m = np.atleast_1d(np.asarray(m, dtype=np.float64))
    f = 200.0 * m / 3.0
    r = m >= 15.0
    f[r] = 1000.0 * np.exp((np.log(6.4) / 27.0) * (m[r] - 15.0))
    return f


def _filterbank() -> np.ndarray:
    mels = np.linspace(_hz_to_mel(0.0)[0], _hz_to_mel(_SR / 2)[0], _N_MELS + 2)
    ff = _mel_to_hz(mels)
    fft = np.linspace(0, _SR // 2, _N_FFT // 2 + 1)
    slopes = ff[None, :] - fft[:, None]
    diff = np.diff(ff)
    fb = np.maximum(0, np.minimum(-slopes[:, :-2] / diff[:-1], slopes[:, 2:] / diff[1:]))
    return fb * (2.0 / (ff[2:_N_MELS + 2] - ff[:_N_MELS]))[None, :]


_WINDOW = np.hanning(_N_FFT + 1)[:-1]
_MEL = _filterbank()


def log_mel(audio: np.ndarray) -> np.ndarray:
    """(80, 800) features of exactly 8 s of 16 kHz float audio, as WhisperFeatureExtractor(chunk_length=8)."""
    from numpy.lib.stride_tricks import sliding_window_view
    x = np.asarray(audio, dtype=np.float32)
    n = _SR * 8
    x = np.pad(x, (0, n - x.size)) if x.size < n else x[:n]
    x = (x - x.mean()) / np.sqrt(x.var() + 1e-7)
    p = np.pad(x.astype(np.float64), (_N_FFT // 2, _N_FFT // 2), mode="reflect")
    frames = sliding_window_view(p, _N_FFT)[::_HOP]
    power = (np.abs(np.fft.rfft(frames * _WINDOW, axis=-1)) ** 2).T
    spec = np.log10(np.maximum(1e-10, _MEL.T @ power))[:, :-1]
    spec = np.maximum(spec, spec.max() - 8.0)
    return ((spec + 4.0) / 4.0).astype(np.float32)


# ---------- what VoiceIO builds from settings ----------
class Listening:
    """Reads voice.listening and loads what's available. Anything missing falls back quietly to the old way."""

    def __init__(self, cfg) -> None:
        v = lambda k, d=None: cfg.get(f"voice.listening.{k}", d)  # noqa: E731
        self.vad_kind = str(v("vad", "silero")).lower()
        self.vad_threshold = float(v("vad_threshold", 0.5))
        self.turn_on = bool(v("smart_turn", True))
        self.turn_threshold = float(v("smart_turn_threshold", 0.5))
        self.pause_ms = int(v("pause_ms", 200))            # a pause this long asks Smart Turn "finished?" (once)
        self.max_pause_ms = int(v("max_pause_ms", 1500))   # a pause this long ends it anyway
        self.boost_on = bool(v("volume_boost", True))
        self.hints_on = bool(v("name_hints", True))
        self.silero_path: Path | None = None
        self.turn: TurnDetector | None = None
        if self.vad_kind == "silero" or self.turn_on:
            if v("auto_download", True):
                try:
                    fetch()
                except Exception as e:                    # offline: fine, use what's there
                    log.debug("listening model download skipped: %s", e)
        if self.vad_kind == "silero" and model_path(SILERO_FILE).exists():
            try:
                SileroVad(model_path(SILERO_FILE), self.vad_threshold)     # loads once; shared afterwards
                self.silero_path = model_path(SILERO_FILE)
            except Exception as e:
                log.warning("Silero VAD didn't load (%s); using the WebRTC VAD.", e)
        if self.turn_on and model_path(TURN_FILE).exists():
            try:
                self.turn = TurnDetector(model_path(TURN_FILE))
            except Exception as e:
                log.warning("Smart Turn didn't load (%s); a fixed pause ends your sentence.", e)

    def make_vad(self, aggressiveness: int = 2):
        if self.silero_path is not None:
            return SileroVad(self.silero_path, self.vad_threshold)
        import webrtcvad
        return webrtcvad.Vad(aggressiveness)

    def summary(self) -> str:
        return (f"VAD {'Silero' if self.silero_path else 'WebRTC'}, end of speech "
                f"{'Smart Turn' if self.turn else 'fixed pause'}, volume boost {'on' if self.boost_on else 'off'}, "
                f"name hints {'on' if self.hints_on else 'off'}")
