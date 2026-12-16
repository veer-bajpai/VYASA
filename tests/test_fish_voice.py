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


class Sapi:
    def load(self):
        pass

    def synth(self, text):
        yield np.zeros(1, dtype=np.int16), 22050


SEVEN = {n: {"reference_id": f"id-{n}"} for n in ("sarah", "harry", "maya", "leo", "zara", "arjun", "nora")}


def test_only_your_voices_exist(monkeypatch):
    presets.register(SEVEN)
    try:
        assert presets.ORDER == list(SEVEN) and len(presets.PRESETS) == 7
        for old in ("vyasa", "friday", "amy", "windows", "fish", "female"):
            assert presets.resolve(old) is None
        assert presets.resolve("the Sarah voice") == "sarah" and presets.is_voice_name("Harry") == "harry"
        assert presets.is_voice_name("chrome") is None
    finally:
        presets.register({})


def test_each_voice_has_its_own_key_variable(monkeypatch):
    presets.register({"sarah": {"reference_id": "s1"}, "harry": {"reference_id": "h1", "api_key_env": "FISH_API_KEY"},
                      "mary jane": {"reference_id": "m1"}})
    try:
        assert presets.key_env("sarah") == "FISH_API_KEY_SARAH"
        assert presets.key_env("harry") == "FISH_API_KEY"                    # shares the main key
        assert presets.key_env("mary jane") == "FISH_API_KEY_MARY_JANE"
        monkeypatch.setenv("FISH_API_KEY_SARAH", "sk-fish-sarah00000000000")
        monkeypatch.setenv("FISH_API_KEY", "sk-fish-harry00000000000")
        s, used = build_tts("sarah", sapi_factory=Sapi, fish={"model": "s2.1-pro-free", "latency": "low"})
        h, _ = build_tts("harry", sapi_factory=Sapi)
        assert used == "sarah" and s._key.endswith("sarah00000000000") and h._key.endswith("harry00000000000")
        assert s.reference_id == "s1" and s.model == "s2.1-pro-free" and s.latency == "low"
        monkeypatch.delenv("FISH_API_KEY_SARAH")
        tts, used = build_tts("sarah", sapi_factory=Sapi)                     # no key: the hidden local voice
        assert used == "local" and not isinstance(tts, FishTTS)
    finally:
        presets.register({})


def test_a_key_pasted_into_settings_is_ignored(caplog):
    presets.register({"sarah": {"reference_id": "s1", "api_key": "sk-fish-pasted000000000"}})
    try:
        assert "api_key" not in presets.PRESETS["sarah"]["fish"] and "FISH_API_KEY_SARAH" in caplog.text
        assert "sk-fish-pasted" not in caplog.text
    finally:
        presets.register({})


def test_bad_names_are_skipped():
    assert presets.register({"local": {}, "": {}, "9lives": {}, "ok name": {}}) == ["ok name"]
    presets.register({})


def test_saying_just_the_name_switches_voice():
    from vyasa.brain import rules
    presets.register(SEVEN)
    try:
        assert rules.match("switch to sarah") == ("switch_voice", {"voice": "sarah"})
        assert rules.match("Hey Vyasa, switch to Nora") == ("switch_voice", {"voice": "nora"})
        assert rules.match("use arjun") == ("switch_voice", {"voice": "arjun"})
        assert rules.match("switch to chrome") == ("switch_to", {"name": "chrome"})     # windows still switch
    finally:
        presets.register({})


def test_settings_have_your_seven_voices_on_one_key():
    from vyasa.config import load_config
    cfg = load_config()
    presets.register(cfg.get("voice.voices"), cfg.get("voice.fish.api_key_env"))
    try:
        assert presets.ORDER == ["selene", "hannah", "adrian", "sarah", "ethan", "laura", "jordan"]
        assert {presets.key_env(k) for k in presets.ORDER} == {"FISH_API_KEY"}
        assert all(len(presets.PRESETS[k]["fish"]["reference_id"]) == 32 for k in presets.ORDER)
        assert presets.default_voice(cfg.get("voice.preset")) == "jordan"
    finally:
        presets.register({})
