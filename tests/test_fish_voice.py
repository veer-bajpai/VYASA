"""The online Fish Audio voice: key from FISH_API_KEY only, the request it sends, and the local fallback."""
import io
import wave

import numpy as np

from vyasa.voice import presets
from vyasa.voice.tts import FishTTS, build_tts

KEY = "sk-fish-test0000000000000000"


def wav_bytes(n=2400, rate=24000):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(rate)
        w.writeframes(np.full(n, 500, dtype=np.int16).tobytes())
    return buf.getvalue()


class Resp:
    def __init__(self, status, content=b""):
        self.status_code, self.content = status, content


class Client:
    def __init__(self, status=200):
        self.status, self.calls = status, []

    def post(self, url, json, headers):
        self.calls.append((url, json, headers))
        return Resp(self.status, wav_bytes() if self.status == 200 else b"")


class Local:
    def __init__(self):
        self.said = []

    def synth(self, text):
        self.said.append(text)
        yield np.zeros(10, dtype=np.int16), 22050


def test_fish_request_uses_the_key_and_returns_audio():
    c = Client()
    tts = FishTTS(KEY, reference_id="abc123", model="s2.1-pro-free", speed=1.25, client=c)
    (audio, rate), = list(tts.synth("Hello sir."))
    assert rate == 24000 and audio.size == 2400
    url, body, headers = c.calls[0]
    assert url == "https://api.fish.audio/v1/tts" and headers["Authorization"] == f"Bearer {KEY}"
    assert headers["model"] == "s2.1-pro-free"
    assert body == {"text": "Hello sir.", "format": "wav", "sample_rate": 24000, "latency": "balanced",
                    "normalize": True, "reference_id": "abc123", "prosody": {"speed": 1.25}}


def test_default_voice_and_model_send_nothing_extra():
    c = Client()
    list(FishTTS(KEY, client=c).synth("Hi."))
    _, body, headers = c.calls[0]
    assert "reference_id" not in body and "prosody" not in body and "model" not in headers


def test_fish_failure_speaks_with_the_local_voice_and_never_logs_the_key(caplog):
    local = Local()
    tts = FishTTS(KEY, client=Client(402), fallback=local)
    assert len(list(tts.synth("One."))) == 1 and len(list(tts.synth("Two."))) == 1
    assert local.said == ["One.", "Two."]
    assert "no Fish Audio credit" in caplog.text and KEY not in caplog.text and KEY not in repr(tts)
    assert caplog.text.count("Fish Audio voice unavailable") == 1          # warned once, not every sentence


def test_fish_preset_needs_the_key_from_the_environment(monkeypatch):
    sapi = lambda: Local()                                                 # noqa: E731
    sapi_obj = type("S", (), {"load": lambda self: None, "synth": Local().synth})
    monkeypatch.delenv("FISH_API_KEY", raising=False)
    tts, used = build_tts("fish", sapi_factory=sapi_obj, ensure=lambda k: (_ for _ in ()).throw(OSError("offline")))
    assert used == "windows" and not isinstance(tts, FishTTS)             # no key: a local voice, never mute
    monkeypatch.setenv("FISH_API_KEY", KEY)
    tts, used = build_tts("fish", sapi_factory=sapi_obj, ensure=lambda k: (_ for _ in ()).throw(OSError("offline")),
                          fish={"reference_id": "abc", "model": "s2.1-pro-free"})
    assert used == "fish" and isinstance(tts, FishTTS) and tts.reference_id == "abc" and tts.fallback is not None
    assert presets.public("fish")["presets"][-1] == {"key": "fish", "name": "Fish Audio", "desc": "Fish Audio, online",
                                                     "downloaded": True, "online": True}


def test_saying_fish_picks_the_fish_preset():
    for said in ("fish", "the Fish Audio", "fishaudio", "online"):
        assert presets.resolve(said) == "fish"
