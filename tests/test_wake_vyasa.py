"""'Hey Vyasa' without a trained model (heard through whisper), carrying what you say next, and the wake chime."""
import asyncio
import collections
import wave

import numpy as np
import pytest

from vyasa.core.events import EventBus
from vyasa.voice.io import VoiceIO
from vyasa.voice.tts import CHIMES, bell, load_wav
from vyasa.voice.vad import FRAME_SAMPLES, EndOfSpeech
from vyasa.voice.wakeword import SpokenWake, heard_wake

SPEECH = np.full(FRAME_SAMPLES, 3000, dtype=np.int16)
QUIET = np.zeros(FRAME_SAMPLES, dtype=np.int16)


class LoudVad:
    """Anything non-silent is speech."""
    def is_speech(self, data: bytes, rate: int) -> bool:
        return any(data)


def eos(end_ms=450):
    return EndOfSpeech(end_silence_ms=end_ms, vad=LoudVad())


@pytest.mark.parametrize("heard, rest", [("Hey Vyasa, open notepad", "open notepad"), ("Hey, Vyasa.", ""),
                                         ("hey via sa what's the time", "what's the time"), ("Hey Viasa!", ""),
                                         ("OK Vyasa, set a timer", "set a timer"), ("Vyasa open chrome", "open chrome")])
def test_hey_vyasa_is_heard(heard, rest):
    assert heard_wake(heard) == (True, rest)


@pytest.mark.parametrize("heard, rest", [("Hello Vyasa, open chrome", "open chrome"), ("Hey Visa.", ""),
                                         ("Hey Viyasa, play music", "play music"), ("Hey Vyas.", "")])
def test_accent_spellings_wake_it(heard, rest):
    assert heard_wake(heard) == (True, rest)


@pytest.mark.parametrize("heard", ["I told Vyasa about it", "hello there", "open chrome", "", "the visa office",
                                   "Visa card expired", "a visa is needed"])
def test_other_speech_does_not_wake(heard):
    assert heard_wake(heard)[0] is False


def test_spoken_wake_returns_one_burst_after_the_pause():
    w = SpokenWake(eos(), min_s=0.3)
    out = [w.feed(f) for f in [QUIET] * 3 + [SPEECH] * 20 + [QUIET] * 15]
    bursts = [b for b in out if b is not None]
    assert len(bursts) == 1 and bursts[0].size >= 20 * FRAME_SAMPLES


def test_spoken_wake_skips_long_talk_and_tiny_noises():
    w = SpokenWake(eos(), min_s=0.3, max_s=1.0)
    assert all(w.feed(f) is None for f in [SPEECH] * 60 + [QUIET] * 20)       # 1.8 s of talk: not checked
    w = SpokenWake(eos(), min_s=0.3)
    assert all(w.feed(f) is None for f in [SPEECH] * 6 + [QUIET] * 20)        # a click or a cough


def test_wake_chime_is_clear_and_short():
    audio = bell(CHIMES["wake"])
    assert 0.3 < audio.size / 22050 < 0.5                 # under half a second, so you don't wait for it
    assert 0.25 < np.abs(audio).max() / 32767 < 0.4       # louder than the old 0.18 beep, not harsh


def test_custom_wake_sound_wav(tmp_path):
    p = tmp_path / "ding.wav"
    with wave.open(str(p), "wb") as w:
        w.setnchannels(2), w.setsampwidth(2), w.setframerate(16000)
        w.writeframes(np.full(3200, 1000, dtype=np.int16).tobytes())
    audio, rate = load_wav(p)
    assert rate == 16000 and audio.size == 1600
    assert load_wav(tmp_path / "missing.wav") is None


# ---------- the voice loop, with a fake microphone and a fake whisper ----------
class FakeSTT:
    def __init__(self, text):
        self.text, self.prompts = text, []

    def transcribe(self, audio, prompt=None):
        self.prompts.append(prompt)
        return self.text if prompt is not None else "open chrome"


class Media:
    playing = False


class Lat:
    def mark(self, *_):
        pass


class Speaker:
    def __init__(self):
        self.played = []

    def chime(self, kind, sound=None):
        self.played.append((kind, sound))


def voice(heard="Hey Vyasa"):
    io = VoiceIO.__new__(VoiceIO)
    io.bus, io.latency, io.stt = EventBus(), Lat(), FakeSTT(heard)
    io.wake, io.spoken = None, SpokenWake(eos(), min_s=0.3)
    io.spoken_prompt, io.spoken_while_media, io.media = "Hey Vyasa.", True, Media()
    io._checking, io._carry, io._pending, io._chiming, io._trigger = False, None, None, False, None
    io._queued, io._after = None, None
    io.mode, io.q, io.preroll = "off", asyncio.Queue(), collections.deque(maxlen=10)
    io.eos, io.ducker, io._record_done, io._rec = eos(700), None, None, []
    io._level_tick, io.max_utt_s, io.default_timeout = 0, 15, 5
    io.turn, io.listening, io._turn_next_ms = None, None, 0
    io.speaker, io.wake_sound, io.wake_sound_on = Speaker(), None, True
    return io


async def feed(io, frames):
    for f in frames:
        io.q.put_nowait(f)
    for _ in range(len(frames) + 50):
        await asyncio.sleep(0)


async def test_saying_hey_vyasa_wakes_it_and_the_next_words_are_the_command():
    io = voice("Hey Vyasa.")
    task = asyncio.create_task(io._dispatch())
    trig = asyncio.create_task(io.wait_for_trigger())
    await asyncio.sleep(0)                                  # now waiting for the wake word
    await feed(io, [SPEECH] * 20 + [QUIET] * 16)           # "Hey Vyasa", pause
    await asyncio.sleep(0.05)
    assert trig.done() and trig.result() == "wake"
    assert io.stt.prompts == ["Hey Vyasa."]
    await feed(io, [SPEECH] * 20 + [QUIET] * 25)           # "open chrome", said right away
    assert await asyncio.wait_for(io.listen(), 2) == "open chrome"
    task.cancel()


async def test_one_breath_command_is_not_asked_twice():
    io = voice("Hey Vyasa, what's the time?")
    task = asyncio.create_task(io._dispatch())
    trig = asyncio.create_task(io.wait_for_trigger())
    await asyncio.sleep(0)                                  # now waiting for the wake word
    await feed(io, [SPEECH] * 40 + [QUIET] * 16)
    await asyncio.sleep(0.05)
    assert trig.result() == "wake"
    assert await io.listen() == "what's the time?"
    task.cancel()


async def test_other_talk_does_not_wake_it():
    io = voice("pass me the salt")
    task = asyncio.create_task(io._dispatch())
    trig = asyncio.create_task(io.wait_for_trigger())
    await asyncio.sleep(0)                                  # now waiting for the wake word
    await feed(io, [SPEECH] * 20 + [QUIET] * 16)
    await asyncio.sleep(0.05)
    assert not trig.done() and io._carry is None
    trig.cancel()
    task.cancel()


async def test_wake_plays_the_chime_and_the_mic_ignores_it():
    io = voice()
    seen = []
    io.bus.subscribe("wake_heard", lambda e: seen.append(e))
    await io.chime("wake")
    assert io.speaker.played == [("wake", None)] and seen and io._chiming is False
    io._chiming, io._carry = True, []
    task = asyncio.create_task(io._dispatch())
    await feed(io, [SPEECH] * 3)
    assert all(not f.any() for f in io._carry)              # the chime itself is recorded as silence
    task.cancel()


async def test_wake_sound_can_be_turned_off():
    io = voice()
    io.wake_sound_on = False
    await io.chime("wake")
    assert io.speaker.played == []


# ---------- fixes: Vyasa stopped hearing, and commands came through garbled ----------
async def test_one_bad_frame_does_not_stop_the_microphone():
    io = voice("Hey Vyasa.")
    calls = {"n": 0}
    real = io.spoken.feed

    def flaky(frame):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("detector hiccup")
        return real(frame)

    io.spoken.feed = flaky
    task = asyncio.create_task(io._dispatch())
    trig = asyncio.create_task(io.wait_for_trigger())
    await asyncio.sleep(0)
    await feed(io, [SPEECH] * 20 + [QUIET] * 16)
    await asyncio.sleep(0.05)
    assert trig.done() and trig.result() == "wake"            # before the fix the dispatcher died on frame 1
    task.cancel()


async def test_hey_vyasa_said_while_whisper_is_busy_is_not_dropped():
    io = voice("Hey Vyasa.")
    io._checking = True                                       # still transcribing some earlier talk
    task = asyncio.create_task(io._dispatch())
    trig = asyncio.create_task(io.wait_for_trigger())
    await asyncio.sleep(0)
    await feed(io, [SPEECH] * 20 + [QUIET] * 16)
    assert io._queued is not None and not trig.done()
    io.stt = FakeSTT("pass the salt")
    await io._check_spoken(np.concatenate([SPEECH] * 20))     # the earlier talk: not the wake word...
    io.stt = FakeSTT("Hey Vyasa.")
    await asyncio.sleep(0.05)                                 # ...so the queued burst is checked next
    assert trig.done() and trig.result() == "wake"
    task.cancel()


async def test_no_chime_over_your_words():
    import types
    io = voice()
    io.listening = types.SimpleNamespace(make_vad=lambda a=2: LoudVad(), boost_on=False)
    io._pending = "write a poem for me"                       # "Hey Vyasa, write a poem for me" in one breath
    await io.chime("wake")
    assert io.speaker.played == []
    io._pending, io._carry = None, [SPEECH] * 12              # went straight on talking after "Hey Vyasa"
    await io.chime("wake")
    assert io.speaker.played == []
    io._carry = [QUIET] * 12                                  # waiting for the chime: it plays
    await io.chime("wake")
    assert io.speaker.played == [("wake", None)]


@pytest.mark.parametrize("text, cut", [("Write a poem about", True), ("Set a timer for", True), ("Open", True),
                                       ("Can you tell me", True), ("Write a poem for me.", False),
                                       ("Play", False), ("What's the time?", False)])
def test_cut_off_sentences_are_noticed(text, cut):
    from vyasa.voice.io import dangling
    assert dangling(text) is cut


async def test_a_cut_off_sentence_waits_for_the_rest():
    io = voice()
    said = iter(["Write a poem about", "the monsoon in Kanpur."])

    async def once(timeout=None, carry_on=False):
        return next(said)

    io._listen_once = once
    assert await io.listen() == "Write a poem about the monsoon in Kanpur."


async def test_vyasa_does_not_interrupt_itself_without_a_trained_model():
    import threading
    io = voice()
    io.barge_enabled, io.barge_mode, io._cancel = True, "wake", threading.Event()
    io.mode = "speak"
    for _ in range(60):                                       # its own voice, heard back through the speakers
        io._handle_frame(SPEECH)
    assert not io._cancel.is_set()
    io._on_ptt()                                              # the push-to-talk hotkey still stops it
    assert io._cancel.is_set()
