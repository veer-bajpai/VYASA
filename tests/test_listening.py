"""Better listening: Silero VAD, Smart Turn, volume boost, name hints, and quiet fallback when models are missing."""
import io
import json
import zipfile

import numpy as np

from vyasa.voice import listening as L
from vyasa.voice.vad import FRAME_SAMPLES, EndOfSpeech


class FakeSession:
    """Silero-shaped: probability = loudness of the window."""
    def __init__(self):
        self.calls = 0

    def run(self, _, feeds):
        self.calls += 1
        x = feeds["input"]
        assert x.shape == (1, L.SileroVad.WINDOW + L.SileroVad.CONTEXT)
        p = min(1.0, float(np.abs(x).mean()) * 20)
        return np.array([[p]], dtype=np.float32), feeds["state"]


def frame(level):
    return np.full(FRAME_SAMPLES, level, dtype=np.int16)


def test_silero_works_as_a_drop_in_vad_with_hysteresis():
    vad = L.SileroVad(None, threshold=0.5, session=FakeSession())
    eos = EndOfSpeech(2, 120, vad=vad)
    events = [eos.update(frame(3000)) for _ in range(12)] + [eos.update(frame(0)) for _ in range(12)]
    assert "start" in events and "end" in events
    vad.speaking, vad.prob = True, 0.0
    eos.reset()
    assert vad.speaking is False and not vad.buf.size                     # EndOfSpeech.reset clears Silero


def test_boost_raises_quiet_speech_and_leaves_loud_alone():
    quiet = (np.sin(np.arange(16000) / 5) * 1000).astype(np.int16)        # peak ~0.03: capped at 8x
    assert 0.2 < np.abs(L.boost(quiet)).max() / 32768 < 0.27
    soft = (np.sin(np.arange(16000) / 5) * 3300).astype(np.int16)         # peak ~0.1: raised to ~0.5
    assert 0.45 < np.abs(L.boost(soft)).max() / 32768 < 0.55
    loud = (quiet.astype(np.int32) * 20).clip(-32768, 32767).astype(np.int16)
    assert L.boost(loud) is loud
    hiss = np.full(16000, 1, dtype=np.int16)                               # near silence: capped at 8x
    assert np.abs(L.boost(hiss)).max() <= 8


def test_turn_audio_trims_to_your_last_sound_plus_200ms():
    frames = [frame(3000)] * 10 + [frame(0)] * 20
    a = L.turn_audio(frames)
    assert a.size == 10 * FRAME_SAMPLES + 3200


class Cfg:
    aliases = {"apps": {"vs code": {}, "chrome": {}}, "folders": {"projects": "~"}}

    def get(self, k, d=None):
        return {"voice.voices": {"selene": {}, "jordan": {}},
                "voice.listening.extra_hints": ["Kanpur"]}.get(k, d)


def test_name_hints_add_voices_apps_and_folders():
    h = L.name_hints(Cfg(), "Vyasa, Hey Vyasa, VS Code, GitHub.")
    for w in ("Vyasa", "GitHub", "Selene", "Jordan", "Chrome", "Projects", "Kanpur"):
        assert w in h
    assert h.count("VS Code") == 1 and h.endswith(".")
    assert len(L.name_hints(Cfg(), "x, " * 400, limit=100)) <= 101


def test_smart_turn_features_shape_and_range():
    f = L.log_mel(np.random.default_rng(0).normal(0, 0.1, 16000 * 3))
    assert f.shape == (80, 800) and f.dtype == np.float32 and -2 < f.min() and f.max() <= 1.6


def test_fetch_takes_silero_from_pypi_and_smart_turn_from_hugging_face(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "MODEL_DIR", str(tmp_path / "listening"))
    whl = io.BytesIO()
    with zipfile.ZipFile(whl, "w") as z:
        z.writestr("silero_vad/data/silero_vad.onnx", b"silero")
    pages = {L.SILERO_PYPI: json.dumps({"urls": [{"filename": "silero_vad-6.3-py3-none-any.whl", "url": "W"}]}).encode(),
             "W": whl.getvalue(), L.TURN_URL: b"turn"}
    seen = []

    def opener(url, timeout=0):
        seen.append(url)
        return io.BytesIO(pages[url])
    got = L.fetch(opener=opener)
    assert got["silero"].read_bytes() == b"silero" and got["smart_turn"].read_bytes() == b"turn"
    L.fetch(opener=opener)
    assert len(seen) == 3                                                   # downloaded once


def test_missing_models_fall_back_to_the_old_way(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "MODEL_DIR", str(tmp_path / "none"))

    class C:
        def get(self, k, d=None):
            return {"voice.listening.auto_download": False}.get(k, d)
    li = L.Listening(C())
    assert li.silero_path is None and li.turn is None
    assert "WebRTC" in li.summary() and "fixed pause" in li.summary()
    assert li.make_vad(2).__class__.__name__ == "Vad"                       # webrtcvad
