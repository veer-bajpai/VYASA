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


class FishTTS:
    """Fish Audio's text-to-speech (https://api.fish.audio/v1/tts), the online "fish" preset.

    The key comes from the FISH_API_KEY environment variable. Each sentence is one request, returned as 16-bit
    mono WAV and played through the same interruptible speaker as Piper. If a request fails (no internet, no
    credit, a bad voice ID), that sentence is spoken by the local `fallback` voice, so Vyasa never goes mute.
    """

    URL = "https://api.fish.audio/v1/tts"

    def __init__(self, api_key: str, reference_id: str = "", model: str = "", latency: str = "balanced",
                 speed: float = 1.0, sample_rate: int = 24000, timeout_s: float = 15, fallback=None,
                 client=None) -> None:
        self._key = api_key
        self.reference_id = (reference_id or "").strip()
        self.model = (model or "").strip()
        self.latency = latency if latency in ("low", "normal", "balanced") else "balanced"
        self.speed = max(0.5, min(2.0, float(speed)))
        self.sample_rate = sample_rate
        self.timeout_s = timeout_s
        self.fallback = fallback
        self._client = client
        self._warned = False

    def __repr__(self) -> str:                         # the key never shows up in a log or traceback
        return f"FishTTS(reference_id={self.reference_id!r}, model={self.model or 'default'!r})"

    def load(self) -> None:
        if self._client is None:
            import httpx
            self._client = httpx.Client(timeout=self.timeout_s)

    def _request(self, text: str) -> tuple[np.ndarray, int]:
        import io
        import wave
        self.load()
        body = {"text": text, "format": "wav", "sample_rate": self.sample_rate, "latency": self.latency,
                "normalize": True}
        if self.reference_id:
            body["reference_id"] = self.reference_id
        if self.speed != 1.0:
            body["prosody"] = {"speed": self.speed}
        headers = {"Authorization": f"Bearer {self._key}", "Content-Type": "application/json"}
        if self.model:
            headers["model"] = self.model
        r = self._client.post(self.URL, json=body, headers=headers)
        if r.status_code != 200:
            why = {401: "the API key was refused (check FISH_API_KEY)", 402: "no Fish Audio credit for this model",
                   400: "Fish Audio rejected the request (check voice.fish.reference_id)",
                   429: "Fish Audio rate limit"}.get(r.status_code, f"HTTP {r.status_code}")
            raise RuntimeError(why)
        with wave.open(io.BytesIO(r.content)) as w:
            data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
            if w.getnchannels() > 1:
                data = data.reshape(-1, w.getnchannels()).mean(axis=1).astype(np.int16)
            return data, w.getframerate()

    def synth(self, text: str) -> Iterator[tuple[np.ndarray, int]]:
        try:
            yield self._request(text)
            self._warned = False
        except Exception as e:
            if not self._warned:
                log.warning("Fish Audio voice unavailable (%s); speaking with the local voice.", e)
                self._warned = True
            if self.fallback is not None:
                yield from self.fallback.synth(text)


def build_fish(length_scale: float, configured_path, fish: dict | None, ensure, sapi_factory):
    """The Fish Audio voice with a local voice behind it, or None if FISH_API_KEY isn't set."""
    from . import presets as P
    fish = fish or {}
    key = P.fish_key(str(fish.get("api_key_env") or P.FISH_KEY_ENV))
    if key is None:
        log.warning("Voice fish: set the %s environment variable to your Fish Audio key; using the local voice.",
                    fish.get("api_key_env") or P.FISH_KEY_ENV)
        return None
    local, _ = build_tts("vyasa", length_scale, configured_path, ensure=ensure, sapi_factory=sapi_factory)
    return FishTTS(key, str(fish.get("reference_id") or ""), str(fish.get("model") or ""),
                   str(fish.get("latency") or "balanced"), 1.0 / max(0.5, float(length_scale or 1.0)),
                   int(fish.get("sample_rate") or 24000), float(fish.get("timeout_s") or 15), fallback=local)


def build_tts(preset: str, length_scale: float = 1.0, configured_path: str | Path | None = None,
              ensure=None, sapi_factory=SapiTTS, fish: dict | None = None):
    """The voice for a preset, falling back preset -> the voice in settings.yaml -> the Windows voice, so
    Vyasa always talks and the log says why. Returns (tts, preset actually used)."""
    from . import presets as P
    ensure = ensure or P.ensure
    if preset == "fish":
        tts = build_fish(length_scale, configured_path, fish, ensure, sapi_factory)
        if tts is not None:
            return tts, "fish"
        preset = "vyasa"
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
                (k for k in P.ORDER if P.voice_file(k) and P.voice_file(k).resolve() == Path(path).resolve()), "vyasa")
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


def bell(freqs: list[float], step_ms: int = 75, ring_ms: int = 260, rate: int = 22050,
         volume: float = 0.32) -> np.ndarray:
    """Overlapping bell notes (a quick attack, then a ring that fades out): the "I'm listening" sound.
    Clear over music and speakers, and short enough (under half a second) not to make you wait."""
    total = int(rate * (step_ms * (len(freqs) - 1) + ring_ms) / 1000)
    out = np.zeros(total, dtype=np.float64)
    n = int(rate * ring_ms / 1000)
    t = np.arange(n) / rate
    env = np.minimum(1.0, t * 400) * np.exp(-t * 14)                  # 2.5 ms attack, fast decay
    for i, f in enumerate(freqs):
        note = (np.sin(2 * np.pi * f * t) + 0.25 * np.sin(2 * np.pi * 2 * f * t)) * env
        start = int(rate * step_ms * i / 1000)
        out[start:start + n] += note[:max(0, total - start)]
    out *= volume / max(1e-9, float(np.max(np.abs(out))))
    return (out * 32767).astype(np.int16)


CHIMES = {
    "wake": [784, 1047, 1319],        # G5 C6 E6, rising: "Hey Vyasa" was heard, speak now
    "done": [880, 660],
    "confirm": [523, 523, 784],
    "error": [440, 330],
}


def load_wav(path: str | Path) -> tuple[np.ndarray, int] | None:
    """A custom wake sound (voice.wake_sound): 16-bit PCM .wav, mono or stereo. None if it can't be read."""
    import wave
    try:
        with wave.open(str(path), "rb") as w:
            if w.getsampwidth() != 2:
                log.warning("Wake sound %s must be 16-bit PCM; using the chime.", path)
                return None
            data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
            if w.getnchannels() > 1:
                data = data.reshape(-1, w.getnchannels()).mean(axis=1).astype(np.int16)
            return data[: w.getframerate() * 3], w.getframerate()      # at most 3 s
    except Exception as e:
        log.warning("Couldn't read the wake sound %s (%s); using the chime.", path, e)
        return None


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

    def chime(self, kind: str, sound: tuple[np.ndarray, int] | None = None) -> None:
        """`sound` is a custom (audio, rate) to play instead, e.g. the wake sound from settings."""
        if sound is not None:
            self.play(*sound)
            return
        freqs = CHIMES.get(kind)
        if freqs:
            self.play(bell(freqs) if kind == "wake" else tone(freqs), 22050)
