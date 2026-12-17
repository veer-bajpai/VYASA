"""`python -m vyasa wake-test`: a live wake-word score meter in the terminal, to tune the threshold for
your microphone (after jarvis's --wake-test, MIT, Muhammad / Theycallmeinsane). Say the wake word a few
times from where you usually sit; if it misses you, lower voice.wake_word.threshold in config/settings.yaml,
and if it wakes by itself, raise it. Ctrl+C stops.
"""
from __future__ import annotations

import queue
import sys
import time

from ..config import load_config
from .wakeword import CHUNK, WakeWord


def bar(score: float, threshold: float, width: int = 40) -> str:
    filled = int(round(min(1.0, max(0.0, score)) * width))
    mark = int(round(threshold * width))
    cells = ["#" if i < filled else "-" for i in range(width)]
    if 0 <= mark < width:
        cells[mark] = "|"
    return "[" + "".join(cells) + "]"


def _chime(cfg) -> None:
    """Play the wake sound, so the test also checks that you can hear it."""
    try:
        from ..config import expand
        from .tts import Speaker, load_wav
        sound = str(cfg.get("voice.wake_sound", "chime") or "none")
        if sound.lower() in ("none", "off", "false"):
            return
        Speaker(cfg.get("voice.output_device")).chime("wake", load_wav(expand(sound)) if sound.lower().endswith(".wav") else None)
    except Exception as e:
        print(f"\n(couldn't play the wake sound: {e})")


def run_spoken(cfg, seconds: float | None = None) -> int:
    """No trained model: test the whisper "Hey Vyasa" check, printing what it heard each time you speak."""
    import sounddevice as sd
    from .stt import STT
    from .vad import FRAME_SAMPLES, EndOfSpeech
    from .wakeword import SpokenWake, heard_wake
    v = lambda k, d=None: cfg.get(f"voice.{k}", d)  # noqa: E731
    stt = STT(v("stt.model", "base.en"), v("stt.threads", 4))
    print("Loading whisper...")
    stt.load()
    from .listening import Listening, boost
    listening = Listening(cfg)
    print(f"Listening with {listening.summary()}.")
    aggr = v("vad.aggressiveness", 2)
    spoken = SpokenWake(EndOfSpeech(aggr, int(v("wake_word.spoken_pause_ms", 450)), vad=listening.make_vad(aggr)),
                        max_s=float(v("wake_word.spoken_max_s", 6)))
    prompt = str(v("wake_word.spoken_prompt", "Hey Vyasa."))
    frames: queue.Queue = queue.Queue()
    print(f"No trained model, so “{spoken.phrase}” is checked with whisper. Say it, then pause. Ctrl+C to stop.\n")
    end = time.monotonic() + seconds if seconds else None
    hits = 0
    with sd.InputStream(samplerate=16000, channels=1, dtype="int16", blocksize=FRAME_SAMPLES,
                        device=cfg.get("voice.input_device"), callback=lambda d, *_: frames.put(d[:, 0].copy())):
        try:
            while end is None or time.monotonic() < end:
                burst = spoken.feed(frames.get())
                if burst is None:
                    continue
                text = stt.transcribe(boost(burst) if listening.boost_on else burst, prompt=prompt)
                hit, rest = heard_wake(text)
                print(f"  heard: {text!r:50}" + ("  WAKE!" + (f"  command: {rest!r}" if rest else "") if hit else ""))
                if hit:
                    hits += 1
                    _chime(cfg)
                while not frames.empty():            # skip what was said while whisper was busy
                    frames.get_nowait()
                spoken.reset()
        except KeyboardInterrupt:
            pass
    print(f"\nWoke {hits} time(s). If it misses you, say it a little slower: “Hey, Vyasa”.")
    return 0


def run(seconds: float | None = None) -> int:
    cfg = load_config()
    wake = WakeWord(cfg.get("voice.wake_word.model_path", "models/hey_vyasa.onnx"), cfg.get("voice.wake_word.threshold", 0.5))
    if not wake.available:
        if str(cfg.get("voice.wake_word.spoken", "auto")).lower() != "off":
            return run_spoken(cfg, seconds)
        print("The wake word model didn't load; see the message above.")
        return 1
    import sounddevice as sd
    frames: queue.Queue = queue.Queue()
    print(f"Say “{wake.phrase}”. Trigger at {wake.threshold:.2f} (the | mark). Ctrl+C to stop.\n")
    end = time.monotonic() + seconds if seconds else None
    peak = 0.0
    with sd.InputStream(samplerate=16000, channels=1, dtype="int16", blocksize=CHUNK,
                        device=cfg.get("voice.input_device"), callback=lambda d, *_: frames.put(d[:, 0].copy())):
        try:
            while end is None or time.monotonic() < end:
                fired = wake.detect(frames.get())
                peak = max(peak, wake.last_score)
                line = f"\r{bar(wake.last_score, wake.threshold)} {wake.last_score:0.2f}  best {peak:0.2f}"
                sys.stdout.write(line + ("   WAKE!" if fired else "        "))
                sys.stdout.flush()
                if fired:
                    _chime(cfg)
        except KeyboardInterrupt:
            pass
    print(f"\n\nBest score: {peak:.2f}. A good threshold sits a little under the scores you get when you say it.")
    return 0
