"""Speech-to-text with whisper.cpp through pywhispercpp. Runs fully offline on CPU."""
from __future__ import annotations

import logging
import re
import threading

import numpy as np

log = logging.getLogger("vyasa.stt")

# Things whisper "hears" in silence or noise.
_JUNK = re.compile(r"\[[^\]]*\]|\([^)]*\)|\*[^*]*\*")
_HALLUCINATIONS = {"", "you", "thank you.", "thanks for watching.", "bye.", "."}


def clean_transcript(text: str) -> str:
    text = _JUNK.sub("", text)
    text = re.sub(r"\s+", " ", text).strip()
    return "" if text.lower() in _HALLUCINATIONS else text


class STT:
    def __init__(self, model: str = "base.en", threads: int = 4, initial_prompt: str = ""):
        self.model_name = model
        self.threads = threads
        self.initial_prompt = initial_prompt
        self._model = None
        self._lock = threading.Lock()      # the wake-word check and a command never transcribe at once

    def load(self) -> None:
        if self._model is None:
            from pywhispercpp.model import Model  # downloads the model on first use
            log.info("Loading whisper.cpp %s ...", self.model_name)
            self._model = Model(self.model_name, n_threads=self.threads, print_realtime=False,
                                print_progress=False, redirect_whispercpp_logs_to=None)

    def transcribe(self, audio: np.ndarray, prompt: str | None = None) -> str:
        """audio: int16 mono 16 kHz. Blocking: call from a worker thread. `prompt` replaces the usual
        initial prompt (the "Hey Vyasa" check uses its own)."""
        with self._lock:
            return self._transcribe(audio, self.initial_prompt if prompt is None else prompt)

    def _transcribe(self, audio: np.ndarray, initial_prompt: str) -> str:
        self.load()
        if audio.size < 16000 * 0.3:      # under 0.3 s: nothing useful
            return ""
        pcm = audio.astype(np.float32) / 32768.0
        seconds = audio.size / 16000
        kwargs = {"language": "en", "no_context": True}
        if seconds < 10:
            # Whisper pads everything to 30 s. Shrinking the audio context to fit short
            # commands cut transcription time from ~1.7 s to ~0.6 s in testing, same text.
            kwargs["audio_ctx"] = int(min(1500, max(384, seconds * 50 + 192)))
            kwargs["single_segment"] = True
        if initial_prompt:
            kwargs["initial_prompt"] = initial_prompt
        segments = self._model.transcribe(pcm, **kwargs)
        return clean_transcript(" ".join(s.text for s in segments))
