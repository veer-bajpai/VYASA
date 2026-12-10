"""Text-to-speech with Piper, plus playback that can be interrupted and chimes."""
from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Callable, Iterator

import numpy as np

log = logging.getLogger("vyasa.tts")


class TTS:
    def __init__(self, voice_path: str | Path, length_scale: float = 1.0):
        self.voice_path = Path(voice_path)
        self.length_scale = length_scale
        self.voice = None

    def load(self) -> None:
        if self.voice is not None:
            return
        if not self.voice_path.exists():
            raise FileNotFoundError(
                f"Piper voice not found at {self.voice_path}. Run scripts/setup.ps1 to download it.")
        try:
            from piper_tts import PiperVoice          # piper-tts 1.3+ (renamed package)
        except ImportError:
            from piper import PiperVoice
        self.voice = PiperVoice.load(str(self.voice_path))

    def synth(self, text: str) -> Iterator[tuple[np.ndarray, int]]:
        """Yields (int16 audio, sample_rate). Supports both piper-tts 1.2 and 1.3+ APIs."""
        self.load()
        v = self.voice
        if hasattr(v, "synthesize_stream_raw"):                       # piper-tts 1.2
            rate = v.config.sample_rate
            for raw in v.synthesize_stream_raw(text, length_scale=self.length_scale):
                yield np.frombuffer(raw, dtype=np.int16), rate
        else:                                                          # piper-tts 1.3+
            try:
                try:
                    from piper_tts import SynthesisConfig
                except ImportError:
                    from piper import SynthesisConfig
                chunks = v.synthesize(text, syn_config=SynthesisConfig(length_scale=self.length_scale))
            except ImportError:
                chunks = v.synthesize(text)
            for ch in chunks:
                yield ch.audio_int16_array, ch.sample_rate


def clean_for_speech(text: str) -> str:
    """Strip markdown, code, links, emoji and stray reasoning tags so the voice reads cleanly.
    After jarvis (MIT, Muhammad / Theycallmeinsane)."""
    import re
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    text = re.sub(r"```.*?```", " (code omitted) ", text, flags=re.S)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+", "a link", text)
    text = re.sub(r"\s?°\s?C\b", " degrees", text).replace("°", " degrees")
    text = re.sub(r"(?<=\d)\s?%", " percent", text)
    text = re.sub(r"[*_#>|~]+", "", text)
    text = re.sub(r"^\s*[-•]\s+", "", text, flags=re.M)
    text = re.sub(r"[\U0001F000-\U0001FAFF☀-➿]", "", text)
    return re.sub(r"\s+", " ", text).strip()


class SapiTTS:
    """The built-in Windows voice (pyttsx3), rendered to a temporary WAV so it plays through the same
    interruptible speaker as Piper. The last fallback: Vyasa always has a voice on Windows."""

    def __init__(self, rate: int = 185, voice: str | None = None):
        self.rate = rate
        self.voice_name = voice
        self.engine = None

    def load(self) -> None:
        if self.engine is not None:
            return
        import pyttsx3
        self.engine = pyttsx3.init()
        self.engine.setProperty("rate", self.rate)
        if self.voice_name:
            for v in self.engine.getProperty("voices"):
                if self.voice_name.lower() in v.name.lower():
                    self.engine.setProperty("voice", v.id)
                    break

    def synth(self, text: str) -> Iterator[tuple[np.ndarray, int]]:
        import tempfile
        import wave
        self.load()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "out.wav"
            self.engine.save_to_file(text, str(path))
            self.engine.runAndWait()
            with wave.open(str(path)) as w:
                rate, width = w.getframerate(), w.getsampwidth()
                data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16 if width == 2 else np.uint8)
                if w.getnchannels() > 1:
                    data = data.reshape(-1, w.getnchannels())[:, 0]
        if width != 2:
            data = ((data.astype(np.int16) - 128) * 256).astype(np.int16)
        yield data.astype(np.int16), rate


def build_tts(preset: str, length_scale: float = 1.0, configured_path: str | Path | None = None,
              ensure=None, sapi_factory=SapiTTS):
    """The voice for a preset, falling back preset -> the voice in settings.yaml -> the Windows voice, so
    Vyasa always talks and the log says why. Returns (tts, preset actually used)."""
    from . import presets as P
    ensure = ensure or P.ensure
    attempts: list[tuple[str, Path | None]] = []
    if preset in P.PRESETS and P.PRESETS[preset]["piper"]:
        attempts.append((preset, None))
    if configured_path:
        attempts.append(("configured", Path(configured_path)))
    for label, path in attempts:
        try:
            path = path or ensure(label)
            tts = TTS(path, length_scale)
            tts.load()
            used = label if label != "configured" else next(
                (k for k in P.ORDER if P.voice_file(k) and P.voice_file(k).resolve() == Path(path).resolve()), "jarvis")
            if used != preset:
                log.warning("Voice: using %s instead of %s", used, preset)
            return tts, used
        except Exception as e:                       # missing file, no internet for the first download, bad file
            log.warning("Voice %s unavailable: %s", label, e)
    sapi = sapi_factory()
    sapi.load()
    if preset != "windows":
        log.warning("Voice: using the built-in Windows voice instead of %s", preset)
    return sapi, "windows"


def tone(freqs: list[float], ms: int = 90, rate: int = 22050, volume: float = 0.18) -> np.ndarray:
    """A short soft chime made of consecutive tones."""
    parts = []
    for f in freqs:
        t = np.arange(int(rate * ms / 1000)) / rate
        env = np.minimum(1, np.minimum(t, t[::-1]) * 40)              # 25 ms fade in/out
        parts.append(np.sin(2 * np.pi * f * t) * env * volume)
    return (np.concatenate(parts) * 32767).astype(np.int16)


CHIMES = {
    "wake": [660, 880],
    "done": [880, 660],
    "confirm": [523, 523, 784],
    "error": [440, 330],
}


class Speaker:
    """Blocking playback in small blocks so it can stop within ~50 ms."""

    def __init__(self, device=None, on_level: Callable[[float], None] | None = None):
        self.device = device
        self.on_level = on_level

    def play(self, audio: np.ndarray, rate: int, cancel: threading.Event | None = None,
             on_start: Callable[[], None] | None = None) -> bool:
        """Returns False if cancelled."""
        import sounddevice as sd
        block = max(1, rate // 20)                                    # 50 ms
        started = False
        with sd.OutputStream(samplerate=rate, channels=1, dtype="int16", device=self.device) as out:
            for i in range(0, audio.size, block):
                if cancel is not None and cancel.is_set():
                    return False
                chunk = audio[i:i + block]
                if not started:
                    started = True
                    if on_start:
                        on_start()
                if self.on_level:
                    rms = float(np.sqrt(np.mean((chunk.astype(np.float32) / 32768) ** 2)))
                    self.on_level(min(1.0, rms * 6))
                out.write(chunk.reshape(-1, 1))
        if self.on_level:
            self.on_level(0.0)
        return True

    def chime(self, kind: str) -> None:
        freqs = CHIMES.get(kind)
        if freqs:
            self.play(tone(freqs), 22050)
