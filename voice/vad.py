"""End-of-speech detection with WebRTC VAD (tiny and fast on CPU).

Frames are 30 ms of 16 kHz mono int16 audio = 480 samples = 960 bytes.
"""
from __future__ import annotations

import numpy as np

FRAME_MS = 30
SAMPLE_RATE = 16000
FRAME_SAMPLES = SAMPLE_RATE * FRAME_MS // 1000  # 480


class EndOfSpeech:
    """Feed frames; returns "start" when speech begins and "end" after enough silence."""

    def __init__(self, aggressiveness: int = 2, end_silence_ms: int = 700,
                 min_speech_ms: int = 150, vad=None) -> None:
        if vad is None:
            import webrtcvad
            vad = webrtcvad.Vad(aggressiveness)
        self.vad = vad
        self.end_silence_ms = end_silence_ms
        self.min_speech_ms = min_speech_ms
        self.reset()

    def reset(self) -> None:
        self.started = False
        self.speech_ms = 0
        self.silence_ms = 0
        if hasattr(self.vad, "reset"):           # Silero keeps state between windows; WebRTC doesn't
            self.vad.reset()

    def is_speech(self, frame: np.ndarray) -> bool:
        return bool(self.vad.is_speech(frame.astype(np.int16).tobytes(), SAMPLE_RATE))

    def update(self, frame: np.ndarray) -> str | None:
        speech = self.is_speech(frame)
        if speech:
            self.speech_ms += FRAME_MS
            self.silence_ms = 0
            if not self.started and self.speech_ms >= self.min_speech_ms:
                self.started = True
                return "start"
        else:
            if self.started:
                self.silence_ms += FRAME_MS
                if self.silence_ms >= self.end_silence_ms:
                    return "end"
            else:
                self.speech_ms = 0       # require continuous speech to start
        return None


class BargeIn:
    """Detects the user talking over Vyasa: sustained speech after a grace period."""

    def __init__(self, eos: EndOfSpeech, grace_ms: int = 300, min_speech_ms: int = 350) -> None:
        self.eos = eos
        self.grace_ms = grace_ms
        self.min_speech_ms = min_speech_ms
        self.reset()

    def reset(self) -> None:
        self.elapsed = 0
        self.run = 0

    def update(self, frame: np.ndarray) -> bool:
        self.elapsed += FRAME_MS
        if self.elapsed < self.grace_ms:
            return False
        self.run = self.run + FRAME_MS if self.eos.is_speech(frame) else 0
        return self.run >= self.min_speech_ms


def rms_level(frame: np.ndarray) -> float:
    """0..1 loudness for the face animation."""
    if frame.size == 0:
        return 0.0
    rms = float(np.sqrt(np.mean((frame.astype(np.float32) / 32768.0) ** 2)))
    return min(1.0, rms * 8.0)
