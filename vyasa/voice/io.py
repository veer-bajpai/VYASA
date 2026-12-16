"""Input/output front-ends. VoiceIO is the real thing; TextIO lets you test by typing.

Both expose the same four methods the orchestrator uses:
    wait_for_trigger() -> "wake" | "ptt" | "text"
    listen(no_speech_timeout) -> str | None
    speak(sentences) -> True if interrupted
    chime(kind)
"""
from __future__ import annotations

import asyncio
import collections
import logging
import re
import threading
import time
from typing import AsyncIterator

import numpy as np

from ..config import Config, expand
from ..core.events import EventBus
from ..core.latency import LatencyLog
from .tts import clean_for_speech
from .vad import FRAME_SAMPLES, SAMPLE_RATE, BargeIn, EndOfSpeech, rms_level

log = logging.getLogger("vyasa.io")


class SilentIO:
    """No microphone, no terminal input, no printing: commands arrive only through the local API
    (the terminal face or the app), and approvals are answered there. Used by `tui --text`."""

    supports_follow_up = False

    def __init__(self, bus: EventBus) -> None:
        self.bus = bus

    async def start(self) -> None: ...
    async def stop(self) -> None: ...

    async def wait_for_trigger(self) -> str:
        await asyncio.Event().wait()                 # never: nothing is spoken or typed here
        return "text"

    async def listen(self, no_speech_timeout: float | None = None) -> str | None:
        await asyncio.sleep(no_speech_timeout or 30)  # let the face or the terminal answer first
        return None

    async def speak(self, sentences) -> bool:
        async for _ in sentences:
            pass
        return False

    async def chime(self, kind: str) -> None: ...

    def public(self) -> dict:
        return {"mode": "text", "preset": None, "voice": "", "wake": {"phrase": "", "available": False}}


class TextIO:
    """Type instead of talk. Great for testing tools and the brain without audio.
    One background thread reads stdin into a queue, so listen() can be cancelled cleanly
    (for example when an approval is answered on the face instead of typed)."""

    supports_follow_up = False

    def __init__(self, bus: EventBus) -> None:
        self.bus = bus
        self._lines: asyncio.Queue[str | None] | None = None
        self._prompted = False

    async def start(self) -> None:
        loop = asyncio.get_running_loop()
        self._lines = asyncio.Queue()

        def reader() -> None:
            while True:
                try:
                    line = input()
                except EOFError:
                    loop.call_soon_threadsafe(self._lines.put_nowait, None)
                    return
                loop.call_soon_threadsafe(self._lines.put_nowait, line)

        threading.Thread(target=reader, daemon=True, name="vyasa-stdin").start()
        print("Text mode. Type a command, or 'quit' to exit.")

    async def wait_for_trigger(self) -> str:
        return "text"

    async def listen(self, no_speech_timeout: float | None = None) -> str | None:
        if not self._prompted:
            print("You   > ", end="", flush=True)
            self._prompted = True
        line = await self._lines.get()
        self._prompted = False
        if line is None:
            return "quit"
        return line.strip() or None

    async def speak(self, sentences: AsyncIterator[str]) -> bool:
        parts = [s async for s in sentences]
        if parts:
            print(("\n" if self._prompted else "") + "Vyasa > " + " ".join(parts))
            self._prompted = False
        return False

    async def chime(self, kind: str) -> None:
        return None

    def public(self) -> dict:
        return {"mode": "text", "preset": None, "voice": "", "wake": {"phrase": "", "available": False}}

    async def stop(self) -> None:
        return None


# Leftovers of the wake word at the start of what was heard ("...yasa, open notepad"): dropped, after jarvis.
WAKE_PREFIX = re.compile(r"^\W*((hey|hi|hay|hate|a|ok|okay)\W+)?"
                         r"(vyasa|vyas|viasa|via sa|vya sa|biasa|byasa|wyasa|vasa|yasa)\b\W*", re.I)
WAKE_TAILS = {"yasa", "asa", "sa", "hey", "vyasa", "vyas", "hey vyasa"}


def strip_wake(text: str) -> str:
    """'Hey Vyasa, open notepad' -> 'open notepad'; a lone '...yasa' -> ''."""
    t = WAKE_PREFIX.sub("", text or "").strip()
    return "" if re.sub(r"[^\w ]", "", t.lower()).strip() in WAKE_TAILS else t


class VoiceIO:
    supports_follow_up = True
    wants_ack = True                 # say "One moment." if the model is slow to start answering

    def __init__(self, cfg: Config, bus: EventBus, latency: LatencyLog) -> None:
        from . import presets
        from .media import Ducker, MediaWatch
        from .stt import STT
        from .tts import Speaker
        from .wakeword import WakeWord

        self.cfg, self.bus, self.latency = cfg, bus, latency
        v = lambda k, d=None: cfg.get(f"voice.{k}", d)  # noqa: E731
        self.stt = STT(v("stt.model", "base.en"), v("stt.threads", 4), v("stt.initial_prompt", ""))
        self.preset = presets.load_choice(cfg.data_dir, str(v("preset", "vyasa")))
        self.length_scale = float(v("tts.length_scale", 1.0))
        self.tts = None                                   # built in start(): may download a voice once
        self.speaker = Speaker(v("output_device"),
                               on_level=lambda x: bus.emit_threadsafe("level", level=x, source="tts"))
        self.wake = WakeWord(v("wake_word.model_path", "models/hey_vyasa.onnx"), v("wake_word.threshold", 0.5),
                             float(v("wake_word.cooldown_s", 1.5))) if v("wake_word.enabled", True) else None
        self.media_threshold = float(v("wake_word.threshold_while_media", 0.7))
        self.media = MediaWatch()
        self.ducker = Ducker(float(v("ducking.level", 0.3))) if v("ducking.enabled", True) else None
        self.eos = EndOfSpeech(v("vad.aggressiveness", 2), v("vad.end_silence_ms", 700))
        self.barge = BargeIn(EndOfSpeech(3), v("barge_in.grace_ms", 300), v("barge_in.min_speech_ms", 350))
        self.barge_enabled = bool(v("barge_in.enabled", True))
        # "wake": say the wake word to interrupt (works on speakers; Vyasa's own voice can't trigger it).
        # "speech": any speech interrupts (fastest, but best with headphones).
        self.barge_mode = str(v("barge_in.mode", "wake"))
        self.barge_threshold = float(v("barge_in.threshold", 0.8))
        self.follow_up_while_media = bool(v("follow_up_while_media", False))
        self.max_utt_s = float(v("vad.max_utterance_s", 15))
        self.default_timeout = float(v("vad.no_speech_timeout_s", 5))

        self.mode = "off"
        self.q: asyncio.Queue[np.ndarray] = asyncio.Queue(maxsize=400)
        self.preroll: collections.deque = collections.deque(maxlen=10)   # 300 ms
        self._trigger: asyncio.Future | None = None
        self._record_done: asyncio.Future | None = None
        self._rec: list[np.ndarray] = []
        self._rec_started_at = 0.0
        self._cancel = threading.Event()
        self._stream = None
        self._task: asyncio.Task | None = None
        self._level_tick = 0
        self._meter_until = 0.0
        self._meter_tick = 0
        self._tts_lock = threading.Lock()
        bus.subscribe("voice_switch", self._on_voice_switch)
        bus.subscribe("wake_meter", self._on_wake_meter)
        bus.subscribe("ptt", lambda e: self._fire_trigger("ptt"))      # the island's mic button

    # ---------- what the island shows ----------
    def public(self) -> dict:
        from . import presets
        w = self.wake
        return {"mode": "voice", "preset": self.preset, "voice": presets.PRESETS[self.preset]["desc"],
                "wake": {"phrase": w.phrase if w else "", "available": bool(w and w.available),
                         "threshold": w.threshold if w else None, "threshold_while_media": self.media_threshold},
                "media_playing": self.media.playing, "ptt": self.cfg.get("voice.push_to_talk_hotkey", "ctrl+space")}

    def follow_up_ok(self) -> bool:
        """After an answer Vyasa keeps listening without the wake word, except while music plays
        (the song would be heard as your next command)."""
        return self.follow_up_while_media or not self.media.playing

    def _load_tts(self, preset: str):
        from .tts import build_tts
        tts, used = build_tts(preset, self.length_scale, expand(self.cfg.get("voice.tts.voice_path"))
                              if self.cfg.get("voice.tts.voice_path") else None)
        return tts, used

    async def _on_voice_switch(self, event: dict) -> None:
        from . import presets
        want = presets.resolve(event.get("preset"))
        if want is None:
            return
        loop = asyncio.get_running_loop()
        try:
            tts, used = await loop.run_in_executor(None, self._load_tts, want)
        except Exception as e:
            log.warning("Couldn't switch voice: %s", e)
            await self.bus.emit("voice", preset=self.preset, ok=False, error=str(e))
            return
        with self._tts_lock:
            self.tts, self.preset = tts, used
        presets.save_choice(self.cfg.data_dir, used)
        await self.bus.emit("voice", preset=used, ok=used == want, desc=presets.PRESETS[used]["desc"])

    async def _on_wake_meter(self, event: dict) -> None:
        self._meter_until = time.monotonic() + max(0.0, min(120.0, float(event.get("seconds", 30))))

    # ---------- lifecycle ----------
    async def start(self) -> None:
        import sounddevice as sd
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, self.stt.load)   # load models before the first turn
        self.tts, self.preset = await loop.run_in_executor(None, self._load_tts, self.preset)
        self.media.start()

        def on_audio(indata, frames, t, status):  # runs on the audio thread
            frame = indata[:, 0].copy()
            try:
                loop.call_soon_threadsafe(self.q.put_nowait, frame)
            except Exception:
                pass

        self._stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16",
                                      blocksize=FRAME_SAMPLES, device=self.cfg.get("voice.input_device"),
                                      callback=on_audio)
        self._stream.start()
        self._task = asyncio.create_task(self._dispatch())
        self._register_hotkeys(loop)
        how = "wake word or " if (self.wake and self.wake.available) else ""
        log.info("Listening. Use the %spush-to-talk hotkey (%s).", how, self.cfg.get("voice.push_to_talk_hotkey"))

    async def stop(self) -> None:
        self.media.stop()
        if self.ducker:
            self.ducker.restore()
        if self._stream:
            self._stream.stop()
            self._stream.close()
        if self._task:
            self._task.cancel()

    def _register_hotkeys(self, loop) -> None:
        try:
            import keyboard
        except Exception:
            log.info("keyboard package not available; hotkeys disabled.")
            return
        ptt = self.cfg.get("voice.push_to_talk_hotkey", "ctrl+space")
        kill = self.cfg.get("voice.kill_switch_hotkey", "ctrl+alt+v")
        keyboard.add_hotkey(ptt, lambda: loop.call_soon_threadsafe(self._fire_trigger, "ptt"))
        keyboard.add_hotkey(kill, lambda: self.bus.emit_threadsafe("kill"))

    def cancel_speech(self) -> None:
        self._cancel.set()

    # ---------- the single consumer of microphone frames ----------
    async def _dispatch(self) -> None:
        while True:
            frame = await self.q.get()
            self.preroll.append(frame)
            if self.mode == "idle":
                if self.wake is not None:
                    limit = max(self.wake.threshold, self.media_threshold) if self.media.playing else None
                    if self.wake.detect(frame, limit):
                        self._fire_trigger("wake")
                    self._meter()
            elif self.mode == "record":
                self._on_record_frame(frame)
            elif self.mode == "speak" and self.barge_enabled:
                if self.barge_mode == "wake" and self.wake is not None and self.wake.available:
                    if self.wake.detect(frame, self.barge_threshold):     # "Hey Vyasa" while it talks
                        self._cancel.set()
                elif self.barge.update(frame):
                    self._cancel.set()

    def _meter(self) -> None:
        """While the island's wake-word meter is open, send the live score about 5 times a second."""
        if time.monotonic() > self._meter_until:
            return
        self._meter_tick += 1
        if self._meter_tick % 7 == 0:
            asyncio.create_task(self.bus.emit("wake_score", score=round(self.wake.last_score, 3),
                                              threshold=self.wake.threshold, media=self.media.playing))

    def _fire_trigger(self, source: str) -> None:
        if self._trigger is not None and not self._trigger.done():
            self._trigger.set_result(source)

    def _on_record_frame(self, frame: np.ndarray) -> None:
        self._rec.append(frame)
        self._level_tick += 1
        if self._level_tick % 2 == 0:
            asyncio.create_task(self.bus.emit("level", level=rms_level(frame), source="mic"))
        ev = self.eos.update(frame)
        elapsed = time.monotonic() - self._rec_started_at
        done = self._record_done
        if done is None or done.done():
            return
        if ev == "end" or elapsed > self.max_utt_s:
            done.set_result(True)
        elif not self.eos.started and elapsed > self._no_speech_timeout:
            done.set_result(False)

    # ---------- IO interface ----------
    async def wait_for_trigger(self) -> str:
        self._trigger = asyncio.get_running_loop().create_future()
        if self.ducker and self.ducker.active:            # the conversation is over: music back up
            await asyncio.get_running_loop().run_in_executor(None, self.ducker.restore)
        if self.wake is not None:
            self.wake.reset()
        self.mode = "idle"
        try:
            return await self._trigger
        finally:
            self.mode = "off"

    async def listen(self, no_speech_timeout: float | None = None) -> str | None:
        self._no_speech_timeout = no_speech_timeout or self.default_timeout
        if self.ducker:                                   # music down while you talk (restored when idle)
            await asyncio.get_running_loop().run_in_executor(None, self.ducker.duck)
        self.eos.reset()
        self._rec = list(self.preroll)
        self._rec_started_at = time.monotonic()
        self._record_done = asyncio.get_running_loop().create_future()
        self.mode = "record"
        try:
            got_speech = await self._record_done
        finally:                      # also on cancellation (approval answered on the face)
            self.mode = "off"
        await self.bus.emit("level", level=0.0, source="mic")
        if not got_speech:
            return None
        self.latency.mark("speech_end")
        audio = np.concatenate(self._rec) if self._rec else np.zeros(0, dtype=np.int16)
        text = await asyncio.get_running_loop().run_in_executor(None, self.stt.transcribe, audio)
        self.latency.mark("transcript")
        text = strip_wake(text)
        return text or None

    async def speak(self, sentences: AsyncIterator[str]) -> bool:
        """Synthesise sentence N+1 while sentence N plays. Returns True if interrupted."""
        loop = asyncio.get_running_loop()
        self._cancel = threading.Event()
        self.barge.reset()
        if self.wake is not None:
            self.wake.reset()
        previous = self.mode          # "idle" when an announcement interrupts waiting for the wake word
        self.mode = "speak"
        audio_q: asyncio.Queue = asyncio.Queue(maxsize=2)

        async def produce() -> None:
            try:
                async for sentence in sentences:
                    if self._cancel.is_set():
                        break
                    spoken = clean_for_speech(sentence)
                    if not spoken:
                        continue
                    chunks = await loop.run_in_executor(None, lambda s=spoken: self._synth(s))
                    if chunks:
                        rate = chunks[0][1]
                        await audio_q.put((np.concatenate([c for c, _ in chunks]), rate))
            finally:
                await audio_q.put(None)

        producer = asyncio.create_task(produce())
        interrupted = False
        try:
            while True:
                item = await audio_q.get()
                if item is None:
                    break
                audio, rate = item
                finished = await loop.run_in_executor(
                    None, lambda: self.speaker.play(audio, rate, self._cancel,
                                                    on_start=lambda: self.latency.mark("first_audio")))
                if not finished:
                    interrupted = True
                    break
        finally:
            if interrupted:
                producer.cancel()
            else:
                await producer
            self.mode = previous if previous == "idle" else "off"
        return interrupted

    def _synth(self, text: str) -> list:
        with self._tts_lock:                              # a voice switch waits for the current sentence
            return list(self.tts.synth(text))

    async def chime(self, kind: str) -> None:
        await asyncio.get_running_loop().run_in_executor(None, self.speaker.chime, kind)


def list_devices() -> str:
    try:
        import sounddevice as sd
        return str(sd.query_devices())
    except Exception as e:  # pragma: no cover
        return f"sounddevice unavailable: {e}"


__all__ = ["TextIO", "VoiceIO", "list_devices"]

