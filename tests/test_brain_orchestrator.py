import json

import numpy as np

from vyasa.brain import Brain, parse_router_output
from vyasa.core.latency import LatencyLog, report
from vyasa.core.orchestrator import Vyasa
from vyasa.persona import Persona
from vyasa.tools import ToolError, registry
from vyasa.voice.stt import clean_transcript
from vyasa.voice.vad import BargeIn, EndOfSpeech, rms_level

from .conftest import FakeIO, FakeLLM


def test_router_parsing():
    assert parse_router_output('{"tool":"set_volume","args":{"level":"40"}}', registry) == \
        ("set_volume", {"level": "40"})
    assert parse_router_output('sure: {"tool": "open_app", "args": {"name": "chrome"}} ok', registry) == \
        ("open_app", {"name": "chrome"})
    assert parse_router_output('{"tool":"none","args":{}}', registry) is None
    assert parse_router_output('{"tool":"format_disk","args":{}}', registry) is None   # unknown tool
    assert parse_router_output("not json", registry) is None


def test_coerce_types_and_required():
    tool = registry.get("set_volume")
    assert registry.coerce(tool, {"level": "40", "junk": 1}) == {"level": 40}
    try:
        registry.coerce(tool, {})
        raise AssertionError("expected ToolError")
    except ToolError as e:
        assert "level" in str(e)


async def test_rules_route_skips_llm(cfg):
    llm = FakeLLM()
    brain = Brain(cfg, registry, Persona(), llm)
    d = await brain.decide("open notepad")
    assert (d.kind, d.route, d.tool) == ("tool", "rules", "open_app") and llm.calls == []


async def test_router_route(cfg):
    llm = FakeLLM(route_json=json.dumps({"tool": "set_volume", "args": {"level": 25}}))
    d = await Brain(cfg, registry, Persona(), llm).decide("make it way softer, like a quarter")
    assert (d.kind, d.route, d.tool, d.args) == ("tool", "router", "set_volume", {"level": 25})


async def test_chat_reply_is_filtered_and_short(cfg):
    llm = FakeLLM(reply="Certainly! The sky scatters blue light. That's Rayleigh scattering. A third sentence. A fourth one.")
    brain = Brain(cfg, registry, Persona(), llm)
    out = [s async for s in brain.reply_stream("why is the sky blue")]
    assert len(out) == 3 and "Certainly" not in " ".join(out) and "!" not in " ".join(out)
    assert len(brain.history) == 2


async def test_end_to_end_tool_turn(cfg, bus):
    io = FakeIO()
    v = Vyasa(cfg, io, bus, Brain(cfg, registry, Persona("sir"), FakeLLM()))
    events = []
    bus.subscribe("*", lambda e: events.append(e["type"]))
    await v.handle("take a note: test the mic")
    assert io.spoken == ["Noted."]
    assert "heard" in events and "action" in events and "say" in events
    assert (cfg.data_dir / "notes.md").read_text(encoding="utf-8").strip().endswith("test the mic")
    assert v.safety.recent()[-1]["outcome"] == "done"


async def test_risky_tool_needs_confirm_and_can_be_declined(cfg, bus):
    io = FakeIO(answers=["no"])
    v = Vyasa(cfg, io, bus, Brain(cfg, registry, Persona("sir"), FakeLLM()))
    await v.handle("shut down in 10 minutes")
    assert "Say confirm to proceed" in io.spoken[0] and io.spoken[-1] == "Cancelled."
    assert io.chimes == ["confirm"]
    assert v.safety.recent()[-1]["outcome"] == "declined"


async def test_tool_error_is_spoken(cfg, bus):
    io = FakeIO()
    v = Vyasa(cfg, io, bus, Brain(cfg, registry, Persona("sir"), FakeLLM()))
    await v.handle("complete_todo nothing")          # not a rule -> router says none -> chat
    io.spoken.clear()
    await v.run_tool("complete_todo", {"text": "does not exist"})
    assert io.spoken == ["I couldn't find that on your list."] and "error" in io.chimes


async def test_kill_switch_blocks_everything(cfg, bus):
    io = FakeIO()
    v = Vyasa(cfg, io, bus, Brain(cfg, registry, Persona("sir"), FakeLLM()))
    await bus.emit("kill")
    await v.handle("what's the time")
    assert "paused" in io.spoken[-1]
    await bus.emit("kill")
    io.spoken.clear()
    await v.handle("what's the time")
    assert io.spoken and io.spoken[0].startswith("It's")


async def test_todo_roundtrip(cfg, bus):
    io = FakeIO()
    v = Vyasa(cfg, io, bus, Brain(cfg, registry, Persona("sir"), FakeLLM()))
    await v.handle("add buy an SSD to my todo list")
    await v.handle("what's on my todo list")
    assert io.spoken[-1].startswith("You have 1") and "ssd" in io.spoken[-1].lower()


def test_latency_log_and_report(tmp_path):
    log = LatencyLog(tmp_path / "lat.jsonl")
    for _ in range(3):
        log.start_turn(); log.mark("speech_end"); log.mark("transcript"); log.mark("first_audio")
        assert log.finish_turn("hi", "rules")["first_audio_ms"] >= 0
    assert "p50" in report(tmp_path / "lat.jsonl")


def test_transcript_cleanup():
    assert clean_transcript(" [BLANK_AUDIO] ") == ""
    assert clean_transcript("Thank you.") == ""
    assert clean_transcript(" Open  Chrome (music) ") == "Open Chrome"


class FakeVad:
    def __init__(self, pattern):
        self.pattern = iter(pattern)

    def is_speech(self, buf, rate):
        return next(self.pattern)


def test_end_of_speech():
    frame = np.zeros(480, dtype=np.int16)
    eos = EndOfSpeech(end_silence_ms=90, min_speech_ms=60, vad=FakeVad([True, True, True, False, False, False]))
    events = [eos.update(frame) for _ in range(6)]
    assert events[1] == "start" and events[-1] == "end"


def test_barge_in_respects_grace():
    frame = np.zeros(480, dtype=np.int16)
    b = BargeIn(EndOfSpeech(vad=FakeVad([True] * 50)), grace_ms=90, min_speech_ms=60)
    hits = [b.update(frame) for _ in range(6)]
    assert hits[:3] == [False, False, False] and hits[-1] is True


def test_rms_level_bounds():
    assert rms_level(np.zeros(480, dtype=np.int16)) == 0.0
    assert 0 < rms_level((np.ones(480) * 30000).astype(np.int16)) <= 1.0
