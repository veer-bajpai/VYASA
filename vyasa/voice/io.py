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

    async def _user_is_talking(self, wait_s: float = 0.25) -> bool:
        """After the wake word: did you go straight on into the command?"""
        if getattr(self, "_pending", None):
            return True
        if getattr(self, "_carry", None) is None:
            return False
        await asyncio.sleep(wait_s)                       # hear a moment more of what follows "Hey Vyasa"
        frames = list(self._carry or [])
        if not frames:
            return False
        listening = getattr(self, "listening", None)
        vad = EndOfSpeech(2, 300, min_speech_ms=120, vad=listening.make_vad(2) if listening is not None else None)
        for f in frames:
            if vad.update(f) == "start":
                return True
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

    async def _user_is_talking(self, wait_s: float = 0.25) -> bool:
        """After the wake word: did you go straight on into the command?"""
        if getattr(self, "_pending", None):
            return True
        if getattr(self, "_carry", None) is None:
            return False
        await asyncio.sleep(wait_s)                       # hear a moment more of what follows "Hey Vyasa"
        frames = list(self._carry or [])
        if not frames:
            return False
        listening = getattr(self, "listening", None)
        vad = EndOfSpeech(2, 300, min_speech_ms=120, vad=listening.make_vad(2) if listening is not None else None)
        for f in frames:
            if vad.update(f) == "start":
                return True
        return False

    async def chime(self, kind: str) -> None:
        return None

    def public(self) -> dict:
        return {"mode": "text", "preset": None, "voice": "", "wake": {"phrase": "", "available": False}}

    async def stop(self) -> None:
        return None


# Leftovers of the wake word at the start of what was heard ("...yasa, open notepad"): dropped, after jarvis.
WAKE_PREFIX = re.compile(r"^\W*((hey|hi|hello|hay|hate|a|ok|okay)\W+)?"
                         r"(vyasa|vyaasa|vyas|vyaas|viasa|viyasa|via sa|vya sa|biasa|biyasa|byasa|wyasa|vasa|vayasa|yasa|vysa)"
                         r"\b\W*|^\W*(hey|hi|hello|ok|okay)\W+(visa|vesa|wasa|vaisa)\b\W*", re.I)
WAKE_TAILS = {"yasa", "asa", "sa", "hey", "vyasa", "vyas", "hey vyasa"}


# A sentence that stops on one of these words was cut off at a pause, not finished.
_DANGLING = re.compile(r"(?:^|\s)(?:a|an|the|to|for|of|about|and|or|but|with|into|from|my|your|his|her|their|"
                       r"because|than|can you|could you|would you|"
                       r"open|launch|close|write|tell me|search for|search|look up|set|switch to|show me|find)"
                       r"\W*$", re.I)


def dangling(text: str) -> bool:
    """'write a poem about' -> True; 'write a poem for me' -> False."""
    return bool(_DANGLING.search((text or "").strip()))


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
        from .tts import load_wav
        from .wakeword import SpokenWake, WakeWord

        self.cfg, self.bus, self.latency = cfg, bus, latency
        presets.register(cfg.get("voice.voices") or {}, cfg.get("voice.fish.api_key_env"))                   # your voices, from settings.yaml
        v = lambda k, d=None: cfg.get(f"voice.{k}", d)  # noqa: E731
        self.stt = STT(v("stt.model", "base.en"), v("stt.threads", 4), v("stt.initial_prompt", ""))
        from .listening import Listening, name_hints
        self.listening = Listening(cfg)                   # Silero VAD, Smart Turn, volume boost (voice.listening)
        if self.listening.hints_on:                       # your voices, apps and folders, so names come out right
            self.stt.initial_prompt = name_hints(cfg, self.stt.initial_prompt)
        aggr = v("vad.aggressiveness", 2)
        self.preset = presets.load_choice(cfg.data_dir, str(v("preset", "") or ""))
        self.length_scale = float(v("tts.length_scale", 1.0))
        self.tts = None                                   # built in start(): may download a voice once
        self.speaker = Speaker(v("output_device"),
                               on_level=lambda x: bus.emit_threadsafe("level", level=x, source="tts"))
        self.wake = WakeWord(v("wake_word.model_path", "models/hey_vyasa.onnx"), v("wake_word.threshold", 0.5),
                             float(v("wake_word.cooldown_s", 1.5))) if v("wake_word.enabled", True) else None
        # "Hey Vyasa" heard through whisper: on when the trained model isn't there (auto), always (on) or never (off).
        spoken = str(v("wake_word.spoken", "auto")).lower()
        use_spoken = v("wake_word.enabled", True) and (
            spoken in ("on", "true", "always") or (spoken == "auto" and not (self.wake and self.wake.available)))
        self.spoken = SpokenWake(EndOfSpeech(aggr, int(v("wake_word.spoken_pause_ms", 450)),
                                             vad=self.listening.make_vad(aggr)),
                                 max_s=float(v("wake_word.spoken_max_s", 6))) if use_spoken else None
        self.spoken_prompt = str(v("wake_word.spoken_prompt", "Hey Vyasa."))
        self.spoken_while_media = bool(v("wake_word.spoken_while_media", True))
        self._checking = False                        # a burst is being transcribed (one at a time)
        self._queued: np.ndarray | None = None        # the next burst to check, heard while whisper was busy
        self._carry: list[np.ndarray] | None = None   # audio after "Hey Vyasa", kept for the command
        self._pending: str | None = None              # "Hey Vyasa, open Chrome": the "open Chrome" part
        # The sound when Vyasa wakes: "chime" (built in), "none", or a .wav file of your own.
        sound = str(v("wake_sound", "chime") or "none")
        self.wake_sound_on = sound.lower() not in ("none", "off", "false")
        self.wake_sound = load_wav(expand(sound)) if sound.lower().endswith(".wav") else None
        self._chiming = False                         # the mic hears silence while the chime plays
        self.media_threshold = float(v("wake_word.threshold_while_media", 0.7))
        self.media = MediaWatch()
        self.ducker = Ducker(float(v("ducking.level", 0.3))) if v("ducking.enabled", True) else None
        # With Smart Turn a short pause asks "finished?"; without it, a fixed silence ends your sentence.
        self.turn = self.listening.turn
        self.eos = EndOfSpeech(aggr, self.listening.pause_ms if self.turn else v("vad.end_silence_ms", 700),
                               vad=self.listening.make_vad(aggr))
        self._turn_next_ms = 0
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
        bus.subscribe("ptt", lambda e: self._on_ptt())                  # the island's mic button

    # ---------- what the island shows ----------
    def public(self) -> dict:
        from . import presets
        w = self.wake if (self.wake and self.wake.available) else None
        sp = getattr(self, "spoken", None)
        phrase = w.phrase if w else (sp.phrase if sp else (self.wake.phrase if self.wake else ""))
        return {"mode": "voice", "preset": self.preset,
                "voice": presets.PRESETS.get(self.preset, {}).get("desc", "built-in local voice"),
                "wake": {"phrase": phrase, "available": bool(w or sp), "kind": "model" if w else "spoken" if sp else "",
                         "threshold": w.threshold if w else None, "threshold_while_media": self.media_threshold},
                "media_playing": self.media.playing, "ptt": self.cfg.get("voice.push_to_talk_hotkey", "ctrl+space")}

    def follow_up_ok(self) -> bool:
        """After an answer Vyasa keeps listening without the wake word, except while music plays
        (the song would be heard as your next command)."""
        return self.follow_up_while_media or not self.media.playing

    def _load_tts(self, preset: str):
        from .tts import build_tts
        tts, used = build_tts(preset, self.length_scale, expand(self.cfg.get("voice.tts.voice_path"))
                              if self.cfg.get("voice.tts.voice_path") else None, fish=self.cfg.get("voice.fish", {}))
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
        if used != want:                       # e.g. that voice's key isn't set: keep the voice you have
            await self.bus.emit("voice", preset=self.preset, ok=False, want=want,
                                error=f"set {presets.key_env(want)} to use {want}")
            return
        with self._tts_lock:
            self.tts, self.preset = tts, used
        presets.save_choice(self.cfg.data_dir, used)
        await self.bus.emit("voice", preset=used, ok=used == want,
                            desc=presets.PRESETS.get(used, {}).get("desc", "built-in local voice"))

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
        if self.wake and self.wake.available:
            how = f"say “{self.wake.phrase}” or use "
        elif self.spoken:
            how = f"say “{self.spoken.phrase}” (heard by whisper; train models/hey_vyasa.onnx for a lighter check) or use "
        else:
            how = "use "
        log.info("Listening: %sthe push-to-talk hotkey (%s).", how, self.cfg.get("voice.push_to_talk_hotkey"))
        log.info("Listening with %s.", self.listening.summary())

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
        keyboard.add_hotkey(ptt, lambda: loop.call_soon_threadsafe(self._on_ptt))
        keyboard.add_hotkey(kill, lambda: self.bus.emit_threadsafe("kill"))

    def cancel_speech(self) -> None:
        self._cancel.set()

    # ---------- the single consumer of microphone frames ----------
    async def _dispatch(self) -> None:
        """Never stops: if one frame makes a detector throw, that's logged and the next frame is handled as usual.
        (Before, a single error here ended this task silently and Vyasa stopped hearing anything at all.)"""
        failures = 0
        while True:
            frame = await self.q.get()
            try:
                self._handle_frame(frame)
                failures = 0
            except Exception:
                failures += 1
                if failures in (1, 50) or failures % 1000 == 0:
                    log.exception("Microphone frame failed (%d in a row); still listening.", failures)
                if failures >= 50 and getattr(self, "spoken", None) is not None:
                    self.spoken.reset()

    def _handle_frame(self, frame: np.ndarray) -> None:
        if self._chiming:                            # don't record our own chime as speech
            frame = np.zeros_like(frame)
        self.preroll.append(frame)
        if self._carry is not None and self.mode != "record":
            self._carry.append(frame)
            if len(self._carry) > 340:               # ~10 s: nobody is listening for it any more
                self._carry = None
        after = getattr(self, "_after", None)
        if after is not None and self.mode != "record":   # you kept talking while whisper was working
            after.append(frame)
            if len(after) > 340:
                self._after = None
        if self.mode == "idle":
            if self.wake is not None and self.wake.available:
                limit = max(self.wake.threshold, self.media_threshold) if self.media.playing else None
                if self.wake.detect(frame, limit):
                    self._carry = []
                    self._fire_trigger("wake")
                self._meter()
            if self.spoken is not None and (self.spoken_while_media or not self.media.playing):
                burst = self.spoken.feed(frame)
                if burst is not None:
                    if self._checking:               # whisper is busy with the last burst: this one is next
                        self._queued = burst         # (only the newest waits; it's the likeliest "Hey Vyasa")
                    else:
                        self._start_check(burst)
        elif self.mode == "record":
            self._on_record_frame(frame)
        elif self.mode == "speak" and self.barge_enabled:
            if self.barge_mode == "wake":
                # Only "Hey Vyasa" interrupts. That needs the trained model: without it, nothing heard interrupts
                # (the push-to-talk hotkey still does). Before, this fell through to "any speech interrupts", so on
                # speakers Vyasa heard its own voice and cut itself off after the first words of every answer.
                if self.wake is not None and self.wake.available and self.wake.detect(frame, self.barge_threshold):
                    self._cancel.set()
            elif self.barge.update(frame):
                self._cancel.set()

    def _boosted(self, audio: np.ndarray) -> np.ndarray:
        if getattr(self, "listening", None) is not None and self.listening.boost_on:
            from .listening import boost
            return boost(audio)
        return audio

    def _start_check(self, burst: np.ndarray) -> None:
        self._checking = True
        self._carry = []                                 # keep what you say next while the burst is checked
        asyncio.create_task(self._check_spoken(burst))

    async def _check_spoken(self, burst: np.ndarray) -> None:
        """Was that burst "Hey Vyasa"? Runs whisper on a worker thread; wakes Vyasa if so."""
        from .wakeword import heard_wake
        try:
            text = await asyncio.get_running_loop().run_in_executor(
                None, lambda: self.stt.transcribe(self._boosted(burst), prompt=self.spoken_prompt))
        except Exception as e:
            log.debug("Wake check failed: %s", e)
            text = ""
        finally:
            self._checking = False
        hit, rest = heard_wake(text)
        queued, self._queued = getattr(self, "_queued", None), None
        if hit and self.mode == "idle":
            log.info("Wake word heard: %r", text)
            self._pending = rest or None
            self._fire_trigger("wake")
            return
        if text:
            log.debug("Heard %r: not the wake word", text)     # `vyasa -v` shows what whisper heard
        self._carry = None
        if queued is not None and self.mode == "idle":
            self._start_check(queued)

    def _meter(self) -> None:
        """While the island's wake-word meter is open, send the live score about 5 times a second."""
        if time.monotonic() > self._meter_until:
            return
        self._meter_tick += 1
        if self._meter_tick % 7 == 0:
            asyncio.create_task(self.bus.emit("wake_score", score=round(self.wake.last_score, 3),
                                              threshold=self.wake.threshold, media=self.media.playing))

    def _on_ptt(self) -> None:
        """Push-to-talk: starts listening, or, while Vyasa is talking, stops it so you can speak."""
        if self.mode == "speak":
            self._cancel.set()
        self._fire_trigger("ptt")

    def _fire_trigger(self, source: str) -> None:
        if self._trigger is not None and not self._trigger.done():
            self._trigger.set_result(source)

    def _on_record_frame(self, frame: np.ndarray) -> None:
        self._rec.append(frame)
        self._level_tick += 1
        if self._level_tick % 2 == 0:
            asyncio.create_task(self.bus.emit("level", level=rms_level(frame), source="mic"))
        ev = self.eos.update(frame)
        if self.eos.silence_ms == 0:
            self._turn_next_ms = 0                # you're talking again: the next pause gets its own question
        elapsed = time.monotonic() - self._rec_started_at
        done = self._record_done
        if done is None or done.done():
            return
        if ev == "end" and getattr(self, "turn", None) is not None and not self._turn_finished():
            return                                # a pause, not the end: keep listening
        if ev == "end" or elapsed > self.max_utt_s:
            done.set_result(True)
        elif not self.eos.started and elapsed > self._no_speech_timeout:
            done.set_result(False)

    def _turn_finished(self) -> bool:
        """Smart Turn: at a short pause (pause_ms), have you finished? Asked once per pause, as Pipecat does: the
        model reads your tone right after you stop, and more silence would push it towards "finished". If it says
        you haven't, Vyasa keeps listening; a pause of max_pause_ms ends it anyway."""
        L = self.listening
        silence = self.eos.silence_ms
        if silence >= L.max_pause_ms:
            return True
        if self._turn_next_ms:                    # already asked during this pause: "not finished yet"
            return False
        self._turn_next_ms = 1
        try:
            from .listening import turn_audio
            p = self.turn.probability(turn_audio(self._rec))
        except Exception as e:                    # never let the model stop you being heard
            log.debug("Smart Turn failed: %s", e)
            return True
        return p >= L.turn_threshold

    # ---------- IO interface ----------
    async def wait_for_trigger(self) -> str:
        self._trigger = asyncio.get_running_loop().create_future()
        if self.ducker and self.ducker.active:            # the conversation is over: music back up
            await asyncio.get_running_loop().run_in_executor(None, self.ducker.restore)
        if self.wake is not None:
            self.wake.reset()
        if self.spoken is not None:
            self.spoken.reset()
        self._carry, self._pending, self._queued = None, None, None
        self.mode = "idle"
        try:
            return await self._trigger
        finally:
            self.mode = "off"

    async def listen(self, no_speech_timeout: float | None = None) -> str | None:
        text = await self._listen_once(no_speech_timeout)
        if text and dangling(text):
            # "Write a poem about ..." and a pause to think: that isn't the end of the sentence, so wait for the rest
            # (once, briefly) instead of answering half a command.
            more = await self._listen_once(1.6, carry_on=True)
            if more:
                if not more.startswith(("I ", "I'")):
                    more = more[0].lower() + more[1:]
                text = f"{text.rstrip(' ,.')} {more}"
        return text

    async def _listen_once(self, no_speech_timeout: float | None = None, carry_on: bool = False) -> str | None:
        self._no_speech_timeout = no_speech_timeout or self.default_timeout
        if self.ducker:                                   # music down while you talk (restored when idle)
            await asyncio.get_running_loop().run_in_executor(None, self.ducker.duck)
        pending, self._pending = (None, self._pending) if carry_on else (self._pending, None)
        carry, self._carry = (None, self._carry) if carry_on else (self._carry, None)
        if pending:                                       # "Hey Vyasa, open Chrome" in one breath
            await self.bus.emit("level", level=0.0, source="mic")
            return pending
        self.eos.reset()
        self._turn_next_ms = 0
        self._rec = []
        self._rec_started_at = time.monotonic()
        self._record_done = asyncio.get_running_loop().create_future()
        if carry_on:                                      # what you said while the first part was transcribed
            carry, self._after = self._after or [], None
        for f in (carry if carry is not None else list(self.preroll)):   # what you said right after waking it
            self._on_record_frame(f)
        if self._record_done.done():                      # the whole command was already in the carry
            self.mode = "off"
        else:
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
        audio = self._boosted(audio)                      # a quiet or distant mic, raised before whisper hears it
        self._after = []                                  # keep anything said from here on, in case it's cut off
        try:
            text = await asyncio.get_running_loop().run_in_executor(None, self.stt.transcribe, audio)
        except BaseException:
            self._after = None
            raise
        self.latency.mark("transcript")
        text = strip_wake(text) if not carry_on else text
        if not (text and dangling(text)) or carry_on:
            self._after = None
        return text or None

    async def speak(self, sentences: AsyncIterator[str]) -> bool:
        """Synthesise sentence N+1 while sentence N plays. Returns True if interrupted."""
        loop = asyncio.get_running_loop()
        self._cancel = threading.Event()
        self.barge.reset()
        if self.wake is not None:
            self.wake.reset()
        if self.spoken is not None:
            self.spoken.reset()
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

    async def _user_is_talking(self, wait_s: float = 0.25) -> bool:
        """After the wake word: did you go straight on into the command?"""
        if getattr(self, "_pending", None):
            return True
        if getattr(self, "_carry", None) is None:
            return False
        await asyncio.sleep(wait_s)                       # hear a moment more of what follows "Hey Vyasa"
        frames = list(self._carry or [])
        if not frames:
            return False
        listening = getattr(self, "listening", None)
        vad = EndOfSpeech(2, 300, min_speech_ms=120, vad=listening.make_vad(2) if listening is not None else None)
        for f in frames:
            if vad.update(f) == "start":
                return True
        return False

    async def chime(self, kind: str) -> None:
        loop = asyncio.get_running_loop()
        if kind != "wake":
            await loop.run_in_executor(None, self.speaker.chime, kind)
            return
        # The "I'm listening" sound after "Hey Vyasa" or the hotkey: music goes down first so it is heard.
        if self.ducker:
            await loop.run_in_executor(None, self.ducker.duck)
        await self.bus.emit("wake_heard")
        if not self.wake_sound_on:
            return
        if await self._user_is_talking():
            # "Hey Vyasa, write a poem for me" in one go: you're already talking, so no chime. The chime blanks the
            # microphone while it plays, and it used to erase the first words of the command ("write a ...").
            return
        self._chiming = True
        try:
            await loop.run_in_executor(None, lambda: self.speaker.chime("wake", self.wake_sound))
        finally:
            self._chiming = False


def list_devices() -> str:
    try:
        import sounddevice as sd
        return str(sd.query_devices())
    except Exception as e:  # pragma: no cover
        return f"sounddevice unavailable: {e}"


__all__ = ["TextIO", "VoiceIO", "list_devices"]
