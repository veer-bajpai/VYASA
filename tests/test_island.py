"""The voice features taken from jarvis (MIT) (presets, wake word, barge-in pieces, ducking, "One moment") and the urPal-style
island (its API, task history, file previews, Autopilot)."""
import asyncio
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from vyasa import desktop
from vyasa.api.server import ISLAND, create_app
from vyasa.brain import Brain, rules
from vyasa.computer.controller import Plan
from vyasa.core.orchestrator import Vyasa
from vyasa.core.turns import TurnLog
from vyasa.persona import Persona
from vyasa.safety import Tier
from vyasa.safety.autopilot import Autopilot
from vyasa.tools import registry
from vyasa.tools.base import Tool
from vyasa.voice import presets
from vyasa.voice.io import strip_wake
from vyasa.voice.media import Ducker
from vyasa.voice.tts import build_tts, clean_for_speech
from vyasa.voice.wakeword import WakeWord, phrase_for

from .conftest import FakeIO, FakeLLM


def make(cfg, bus, io=None, llm=None):
    return Vyasa(cfg, io or FakeIO(), bus, Brain(cfg, registry, Persona(), llm or FakeLLM()))


@pytest.fixture
def allowed(cfg):
    p = Path(cfg.allowlists["folders"][0])
    p.mkdir(parents=True, exist_ok=True)
    cfg.aliases = {**cfg.aliases, "folders": {"documents": str(p)}}
    return p


# ---------- voices ----------
@pytest.mark.parametrize("said, key", [("the female voice", "friday"), ("male", "vyasa"), ("Amy", "amy"),
                                       ("American", "amy"), ("windows voice", "windows"), ("robot", None)])
def test_voice_names_resolve(said, key):
    assert presets.resolve(said) == key


def test_voice_downloads_once_then_stays_local(tmp_path, monkeypatch):
    monkeypatch.setattr(presets, "VOICE_DIR", str(tmp_path / "piper"))
    fetched = []

    def fetch(url, dest):
        fetched.append(url)
        Path(dest).write_bytes(b"x")
    p = presets.ensure("friday", fetch)
    assert p.name == "en_GB-jenny_dioco-medium.onnx" and p.exists() and p.with_suffix(".onnx.json").exists()
    assert fetched[0].startswith("https://huggingface.co/rhasspy/piper-voices/") and len(fetched) == 2
    presets.ensure("friday", fetch)
    assert len(fetched) == 2                              # no second download
    assert presets.ensure("windows", fetch) is None


def test_voice_choice_survives_restart(tmp_path):
    assert presets.load_choice(tmp_path, "vyasa") == "vyasa"
    presets.save_choice(tmp_path, "amy")
    assert presets.load_choice(tmp_path, "vyasa") == "amy"
    (tmp_path / "voice.json").write_text("{bad", encoding="utf-8")
    assert presets.load_choice(tmp_path, "vyasa") == "vyasa"


def test_voice_falls_back_to_windows_so_vyasa_never_goes_mute():
    class FakeSapi:
        loaded = False

        def load(self):
            FakeSapi.loaded = True

    def broken(_):
        raise OSError("no internet")
    tts, used = build_tts("friday", ensure=broken, configured_path="/nope/voice.onnx", sapi_factory=FakeSapi)
    assert used == "windows" and FakeSapi.loaded


def test_speech_is_cleaned():
    assert clean_for_speech("**Done** — see [docs](http://x.y) at 30% 🙂") == "Done — see docs at 30 percent"
    assert clean_for_speech("```py\nprint(1)\n```") == "(code omitted)"
    assert clean_for_speech("<think>hmm</think>Hello.") == "Hello."


# ---------- wake word ----------
@pytest.mark.parametrize("heard, left", [("Hey Vyasa, open notepad", "open notepad"), ("...yasa open chrome", "open chrome"),
                                         ("Vyasa", ""), ("yasa", ""), ("open vyasa notes", "open vyasa notes"),
                                         ("hey via sa what's the time", "what's the time"),
                                         ("as a reminder buy milk", "as a reminder buy milk")])
def test_wake_word_leftovers_are_dropped(heard, left):
    assert strip_wake(heard) == left


class FakeModel:
    def __init__(self, scores):
        self.scores = list(scores)
        self.resets = 0

    def predict(self, chunk):
        return {"hey_vyasa": self.scores.pop(0) if self.scores else 0.0}

    def reset(self):
        self.resets += 1


def test_wake_word_threshold_can_be_stricter_while_music_plays():
    frame = np.zeros(1280, dtype=np.int16)
    w = WakeWord("models/hey_vyasa.onnx", 0.5, cooldown_s=0, model=FakeModel([0.6, 0.6]))
    assert w.detect(frame, 0.7) is False                 # music playing: 0.6 isn't enough
    assert w.last_score == pytest.approx(0.6)
    assert w.detect(frame) is True                       # normal threshold
    assert w.model.resets == 1


def test_wake_word_cooldown_stops_double_triggers():
    frame = np.zeros(1280, dtype=np.int16)
    w = WakeWord("models/hey_vyasa.onnx", 0.5, cooldown_s=60, model=FakeModel([0.9, 0.9]))
    assert w.detect(frame) is True and w.detect(frame) is False


def test_wake_phrases():
    assert phrase_for("models/hey_vyasa.onnx") == "Hey Vyasa"
    assert phrase_for("hey_mycroft") == "Hey Mycroft"
    assert phrase_for("hey_mycroft_v0.1") == "Hey Mycroft"           # pretrained files carry a version


def test_ducking_is_a_no_op_without_windows_audio():
    d = Ducker(0.3)
    d.duck()
    d.restore()
    assert not d.active


# ---------- rules ----------
@pytest.mark.parametrize("said, tool, args", [
    ("Hey Vyasa, switch to the female voice", "switch_voice", {"voice": "female"}),
    ("use the male voice", "switch_voice", {"voice": "male"}),
    ("what voices do you have", "list_voices", {}),
    ("switch to chrome", "switch_to", {"name": "chrome"}),
    ("write a packing list for goa in notepad", "write_file", {"about": "packing list for goa", "name": "", "open": True}),
    ("Vyasa, open notepad", "open_app", {"name": "notepad"}),
])
def test_new_rules(said, tool, args):
    assert rules.match(said) == (tool, args)


async def test_switching_voice_needs_voice_mode(cfg, bus):
    v = make(cfg, bus)
    await v.handle("switch to the female voice")
    assert "typing mode" in v.io.spoken[-1]


async def test_switching_voice_through_the_bus(cfg, bus):
    v = make(cfg, bus)

    async def fake_voice_io(e):                          # what VoiceIO does: load it, then save the choice
        presets.save_choice(cfg.data_dir, e["preset"])
    bus.subscribe("voice_switch", fake_voice_io)
    await v.handle("switch to the female voice")
    assert presets.load_choice(cfg.data_dir, "vyasa") == "friday"
    assert "Friday" in v.io.spoken[-1]


# ---------- writing files ----------
async def test_write_new_file_runs_and_existing_file_asks_with_old_and_new(cfg, bus, allowed):
    v = make(cfg, bus, FakeIO(["confirm"]))
    out = await v.run_tool("write_file", {"name": "plan.md", "content": "# Plan\n- one\n", "folder": "documents"})
    assert out.ok and (allowed / "plan.md").read_text(encoding="utf-8") == "# Plan\n- one\n"
    seen = []
    bus.subscribe("approval", lambda e: seen.append(e))
    out = await v.run_tool("write_file", {"name": "plan.md", "content": "# Plan\n- two\n", "folder": "documents"})
    assert out.ok and (allowed / "plan.md").read_text(encoding="utf-8") == "# Plan\n- two\n"
    assert seen and seen[0]["tool"] == "write_file" and seen[0]["args"]["mode"] == "replace"
    backups = list((cfg.data_dir / "file-backups").iterdir())
    assert len(backups) == 1 and backups[0].read_text(encoding="utf-8") == "# Plan\n- one\n"


async def test_write_file_refuses_scripts_and_other_folders(cfg, bus, allowed, tmp_path):
    v = make(cfg, bus)
    out = await v.run_tool("write_file", {"name": "run.bat", "content": "del *", "folder": "documents"})
    assert not out.ok and "plain text" in out.say
    out = await v.run_tool("write_file", {"name": str(tmp_path / "outside.txt"), "content": "x"})
    assert not out.ok and not (tmp_path / "outside.txt").exists()


async def test_write_file_about_uses_the_local_model(cfg, bus, allowed):
    class Writer(FakeLLM):
        async def chat(self, model, messages, **kw):
            return "- sunscreen\n- charger" if "packing" in messages[-1]["content"] else '{"tool": "none", "args": {}}'
    v = make(cfg, bus, llm=Writer())
    out = await v.run_tool("write_file", {"about": "packing list for goa", "folder": "documents"})
    assert out.ok and (allowed / "packing-list-for-goa.txt").read_text(encoding="utf-8") == "- sunscreen\n- charger\n"


# ---------- Autopilot ----------
def test_autopilot_only_skips_routine_confirmations(tmp_path):
    a = Autopilot(tmp_path / "autopilot.json")
    a.set_trust("Notepad", True)
    ok = Plan(Tier.RISKY, "Press ENTER", "pin", "notepad", "enter")
    assert a.allows("press_keys", ok)
    assert not a.allows("press_keys", Plan(Tier.RISKY, "x", "pin", "chrome", "enter"))        # not trusted
    for why in ("destructive", "xy", "keys"):
        assert not a.allows("click", Plan(Tier.RISKY, "x", "pin", "notepad", why))
    assert not a.allows("run_command", ok)                                                     # never commands
    assert Autopilot(tmp_path / "autopilot.json").trusted.keys() == {"notepad"}                # saved


async def test_autopilot_lets_a_trusted_enter_through_and_tags_it(cfg, bus):
    v = make(cfg, bus)
    calls = []

    async def plan(ctx, keys):
        return Plan(Tier.RISKY, f"Press {keys}", "", "notepad", "enter")

    async def fn(ctx, keys, _pin=""):
        calls.append(keys)
        return {"say": "Pressed it."}
    registry.tools["fake_keys"] = Tool("fake_keys", "x", int(Tier.REVERSIBLE), fn, {"keys": {"type": "string"}, "_pin": {"type": "string"}},
                                       ["keys"], plan=plan)
    try:
        from vyasa.safety import autopilot as ap
        ap.COMPUTER_TOOLS.add("fake_keys")
        out = await v.run_tool("fake_keys", {"keys": "enter"})             # not trusted: asks, nobody answers
        assert not out.ok and calls == []
        v.autopilot.set_trust("notepad", True)
        out = await v.run_tool("fake_keys", {"keys": "enter"})
        assert out.ok and calls == ["enter"]
        assert "[autopilot]" in v.safety.recent(1)[0]["detail"]
        v.safety.paused = True                                            # the kill switch still wins
        out = await v.run_tool("fake_keys", {"keys": "enter"})
        assert not out.ok and calls == ["enter"]
    finally:
        registry.tools.pop("fake_keys", None)
        ap.COMPUTER_TOOLS.discard("fake_keys")


# ---------- "One moment." ----------
async def test_slow_model_gets_an_acknowledgement(cfg, bus):
    class SlowIO(FakeIO):
        wants_ack = True

    v = make(cfg, bus, SlowIO())
    v.ack_after_s = 0.05

    async def slow():
        await asyncio.sleep(0.2)
        yield "Here you go."
    await v.speak(slow())
    assert v.io.spoken == ["One moment.", "Here you go."]

    async def fast():
        yield "Quick."
    v.io.spoken.clear()
    await v.speak(fast())
    assert v.io.spoken == ["Quick."]


# ---------- history ----------
def test_turn_log_groups_steps_by_request(tmp_path):
    t = TurnLog(tmp_path / "turns.jsonl")
    t.begin("open notepad")
    t.step("open_app", "succeeded", "Opened Notepad.", "notepad")
    assert t.end()["outcome"] == "done"
    t.begin("delete old.txt")
    t.step("delete_file", "declined", "You declined that step.")
    t.end()
    t.begin("why is the sky blue")
    t.end()
    rows = t.history()
    assert [r["outcome"] for r in rows] == ["answered", "declined", "done"]
    assert t.history(q="notepad")[0]["text"] == "open notepad"
    assert t.get(rows[2]["id"])["steps"][0]["kind"] == "apps"


# ---------- the island's API ----------
@pytest.fixture
def island(cfg, bus):
    v = make(cfg, bus)
    with TestClient(create_app(v, allowed_hosts={"testserver"})) as c:
        yield c, v


def test_island_page_and_assets(island):
    c, _ = island
    r = c.get("/island")
    assert r.status_code == 200 and "/island/island.js" in r.text and "<script>" not in r.text
    assert "script-src 'self'" in r.headers["content-security-policy"]
    assert c.get("/island/island.js").headers["content-type"].startswith("text/javascript")
    assert c.get("/island/island.css").status_code == 200
    assert c.get("/island/..%2Fface%2Findex.html").status_code == 404
    assert c.get("/island/secret.txt").status_code == 404


def test_island_never_inserts_html():
    js = (ISLAND.parent / "island.js").read_text(encoding="utf-8")
    for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
        assert bad not in js


def test_glance_history_and_run_again(island):
    c, v = island
    g = c.get("/api/island/glance").json()
    assert g["voice"]["mode"] == "text" and "ram_free_gb" in g["system"] and g["greeting"]
    assert c.get("/api/island/glance", headers={"origin": "https://evil.example"}).status_code == 403
    asyncio.run(v.handle("take a note: buy milk"))
    h = c.get("/api/island/history").json()
    assert h["items"][0]["text"] == "take a note: buy milk" and h["items"][0]["steps"][0]["tool"] == "add_note"
    assert h["counts"]["today"] == 1
    assert c.post(f"/api/island/history/{h['items'][0]['id']}/again").json()["ok"] is True
    assert c.post("/api/island/history/nope/again").status_code == 404


def test_voice_and_mic_buttons_need_voice_mode(island):
    c, _ = island
    assert c.get("/api/island/voices").json()["voice_mode"] is False
    assert c.post("/api/island/voice", json={"preset": "friday"}).status_code == 409
    assert c.post("/api/island/voice", json={"preset": "robot"}).status_code == 400
    assert c.post("/api/island/listen").status_code == 409
    assert c.post("/api/island/wake-meter", json={"seconds": 30}).json()["ok"]


def test_autopilot_api(island):
    c, v = island
    r = c.post("/api/island/autopilot", json={"app": "Notepad", "trusted": True}).json()
    assert r["apps"][0] == {**r["apps"][0], "app": "notepad", "trusted": True}
    assert v.safety.recent(1)[0]["tool"] == "autopilot"
    assert c.post("/api/island/autopilot", json={"app": "notepad", "trusted": True},
                  headers={"origin": "https://evil.example"}).status_code == 403


async def test_file_change_preview_shows_old_and_new(cfg, bus, allowed):
    v = make(cfg, bus)
    (allowed / "todo.md").write_text("- old\n", encoding="utf-8")
    from vyasa.tools.files import _plan_write
    p = await _plan_write(v.ctx, name="todo.md", content="- new\n", folder="documents")
    args = {"name": "todo.md", "content": "- new\n", "folder": "documents", **p.args, "_pin": p.pin}
    a = v.safety.approvals.request("write_file", args, p.preview)
    with TestClient(create_app(v, allowed_hosts={"testserver"})) as c:
        r = c.get(f"/api/island/approvals/{a.id}/preview").json()
        assert r["file"]["old"] == "- old\n" and r["file"]["new"] == "- new\n" and r["file"]["exists"]
        assert c.get(f"/api/island/approvals/{a.id}/preview", headers={"origin": "https://evil.example"}).status_code == 403
        assert c.get("/api/island/approvals/nope/preview").status_code == 404


# ---------- the native window ----------
def test_island_window_api_is_small_and_checks_its_input():
    class Win:
        def __init__(self):
            self.calls = []

        def resize(self, w, h):
            self.calls.append(("size", w, h))

        def move(self, x, y):
            self.calls.append(("move", x, y))

        def show(self):
            self.calls.append(("show",))

        def destroy(self):
            self.calls.append(("destroy",))
    api = desktop.IslandApi(1920)
    assert api.setup() is False and api.shape("[]") is False and api.quit() is False      # no window yet
    api._window = Win()
    api.setup()                                           # off Windows: a plain window at the top centre
    assert api._window.calls == [("size", *desktop.STAGE), ("move", 460, 0), ("show",)]
    assert api.shape("not json") is False
    boxes = desktop._parse_boxes('[{"t":"shell","x":10,"y":0,"w":300,"h":50,"r":22,"s":12},{"t":"evil"},'
                                 '{"t":"pill","x":1e9,"y":2,"w":3,"h":4}]' )
    assert [b["t"] for b in boxes] == ["shell", "pill"] and boxes[1]["x"] == 8000
    assert len(desktop._parse_boxes([{"t": "pill", "x": 0, "y": 0, "w": 9, "h": 9}] * 50)) == desktop.MAX_BOXES
    api.fit(5000, 10)                                     # the fallback: the window shrinks to the island
    assert api._window.calls[-2:] == [("size", desktop.STAGE[0], 32), ("move", 460, 0)]
    assert {n for n in dir(api) if not n.startswith("_")} == {"setup", "shape", "fit", "quit"}   # all the page can call
    api.quit()
    assert api._window.calls[-1] == ("destroy",)


def test_vyasa_command_knows_the_island():
    from vyasa.__main__ import translate
    assert translate(["island"]) == ["island"] and translate(["wake-test"]) == ["wake-test"]


async def test_island_in_a_real_browser(cfg, bus, chromium, allowed):
    import uvicorn
    from playwright.async_api import async_playwright

    from .test_desktop import _free_port
    v = make(cfg, bus, FakeIO(["confirm"]))
    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(create_app(v, port), host="127.0.0.1", port=port, log_level="warning"))
    task = asyncio.create_task(srv.serve())
    while not srv.started:
        await asyncio.sleep(0.05)
    try:
        async with async_playwright() as p:
            b = await p.chromium.launch()
            pg = await b.new_page(viewport={"width": 1100, "height": 800})
            errors = []
            pg.on("pageerror", lambda e: errors.append(str(e)))
            await pg.goto(f"http://127.0.0.1:{port}/island")
            await pg.click("#region .row")
            await pg.wait_for_selector("#cmd")
            await pg.fill("#cmd", "add milk to my to-do list")
            await pg.press("#cmd", "Enter")
            await pg.wait_for_selector(".reply")
            await pg.click("nav button[title='History']")
            await pg.wait_for_selector("text=add milk to my to-do list")
            await pg.click("nav button[title='Library']")
            await pg.wait_for_selector("text=Voice & wake word")
            assert errors == []
            await b.close()
    finally:
        srv.should_exit = True
        await task

