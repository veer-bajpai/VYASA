"""The Kali-style terminal face (vyasa/tui/face.py), the --tui front end, and the Ghostty window (/app, /term)."""
import asyncio
import io
import json
import re
import socket
import time

import pytest
from fastapi.testclient import TestClient

from vyasa.tui.face import VIEWS, KaliFace, fit, parse_keys, width
from vyasa.tui.hive import KALI, STYLE, HiveRenderer

from .conftest import FakeIO, FakeLLM

ANSI = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]")


def visible(s: str) -> str:
    return ANSI.sub("", s)


def frame_lines(frame: str) -> list[str]:
    return visible(frame.replace("\x1b[H", "")).split("\r\n")


# ---------- the hive ----------
def test_frames_have_exact_size_and_move():
    h = HiveRenderer("kali")
    a, b = h.frame(0.0, 60, 30), h.frame(1.0, 60, 30)
    assert len(a) == 30 and {len(visible(l)) for l in a} == {60}
    assert a != b
    assert 300 < sum(ch != " " for l in a for ch in visible(l)) < 60 * 30


def test_palettes_and_states():
    def mean_rgb(palette, state):
        h = HiveRenderer(palette)
        h.set_state(state, 0)
        for i in range(60):
            lines = h.frame(i * .05, 40, 20)
        cols = [tuple(map(int, m)) for l in lines for m in re.findall(r"38;2;(\d+);(\d+);(\d+)m", l)]
        return [sum(c[k] for c in cols) / len(cols) for k in range(3)]
    idle, confirm = mean_rgb("kali", "idle"), mean_rgb("kali", "confirm")
    assert idle[2] > idle[0] + 60                                    # Kali blue
    assert confirm[0] > idle[0] + 80                                 # amber while waiting for you
    assert set(KALI) == set(STYLE)


def test_dot_aspect_keeps_the_hive_round():
    def extent(aspect):
        lines = [visible(l) for l in HiveRenderer("kali").frame(3.0, 80, 40, aspect)]
        cols = [i for l in lines for i, ch in enumerate(l) if ch != " "]
        return max(cols) - min(cols)
    assert extent(1.15) < extent(1.0) * .92                           # squeezed sideways for wide dots


# ---------- the screen ----------
def face(**kw):
    f = KaliFace(user="Veer Bajpai", **kw)
    f.connected = True
    f.data = {"settings": {"version": "0.9.1", "tools": 41, "agents": 5, "toggles": {"memory.enabled": True,
              "vision.save_captures": False, "computer.enabled": True}, "locked": {"api": "127.0.0.1:8765"},
              "models": {"agent": "qwen-3b", "router": "qwen-0.5b"}}, "memory_count": 2, "pending": [], "memories": [],
              "tasks": {"active": [], "recent": []}, "runs": [], "agents": [], "audit": []}
    return f


def test_kali_prompt_and_history():
    f = face(edex=False)                                     # the plain screen (small terminals, or Kali colours)
    f.on_event({"type": "heard", "text": "what's on my to-do list"})
    f.on_event({"type": "say", "text": "You have 2:"})
    f.on_event({"type": "say", "text": "milk, eggs."})
    lines = frame_lines(f.render(0.5, 120, 40))
    text = "\n".join(lines)
    assert "┌──(veer㉿vyasa)-[~]" in text and "└─$ what's on my to-do list" in text
    assert "[*] You have 2: milk, eggs." in text                    # one reply, one line
    assert "veer@vyasa" in text and "● IDLE" in text and "127.0.0.1 only" in text
    assert len(lines) == 40 and max(width(l) for l in lines) <= 120


def test_approval_line_keys_and_outcome():
    f = face()
    f.on_event({"type": "heard", "text": "click delete"})
    f.on_event({"type": "approval", "status": "pending", "id": "a1", "prompt": "Click “Delete”. Say confirm to proceed.", "expires_in": 30})
    f.on_event({"type": "say", "text": "Click “Delete”."})                                  # the spoken prompt: not repeated
    text = "\n".join(frame_lines(f.render(0, 120, 40)))
    assert "[!] Click “Delete”. · approve? [y/N]" in text and text.count("Click “Delete”") == 1
    assert "approve? [y/N] · 3" in text or "approve? [y/N] · 2" in text                   # the countdown
    assert f.key("y") == ("decide", "a1", True)
    f.line = "x"
    assert f.key("n") is None and f.line == "xn"                                           # typing wins over shortcuts
    f.line = ""
    f.on_event({"type": "approval", "status": "used", "id": "a1"})
    assert "[+] approved: Click “Delete”." in "\n".join(frame_lines(f.render(0, 120, 40)))


def test_plan_steps_and_no_duplicate_lines():
    f = face()
    f.on_event({"type": "heard", "text": "a then b"})
    f.on_event({"type": "log", "text": "Plan (rules): first a, then b"})
    run = {"id": "r1", "source": "rules", "steps": [{"id": "s1", "agent": "notes", "say": "add milk", "tool": "add_todo", "status": "running"}]}
    f.on_event({"type": "agent_run", **run})
    run["steps"][0]["status"] = "succeeded"
    f.on_event({"type": "agent_run", **run})
    f.on_event({"type": "agent_run", **run})
    text = "\n".join(frame_lines(f.render(0, 120, 40)))
    assert "Plan (rules)" not in text and text.count("[+] notes: add milk") == 1
    assert "[*] plan: 1 steps, from your words" in text and "-[~/agents]" in text


def test_views_tabs_and_keys():
    f = face()
    assert [f.key("tab")[1] for _ in VIEWS] == VIEWS[1:] + VIEWS[:1]
    assert f.key("backtab") == ("view", "settings")
    assert f.key("1") == ("setting", "memory.enabled", False)
    f.key("view:memory")
    f.data["pending"] = [{"id": 7, "text": "I'm allergic to peanuts", "sensitivity": "sensitive"}]
    assert f.key("k") == ("memory", 7, "keep") and f.key("d") == ("memory", 7, "discard")
    for v in VIEWS:
        f.key("view:" + v)
        lines = frame_lines(f.render(1.0, 100, 30))
        assert len(lines) == 30 and max(width(l) for l in lines) <= 100, v
        assert f"-[~/{v}]" in "\n".join(lines) or v == "home"
    for k in "add milk":
        f.key(k)
    assert f.key("enter") == ("command", "add milk") and f.line == ""


def test_parse_keys():
    assert parse_keys("hi\r") == ["h", "i", "enter"]
    assert parse_keys("\x1b[20~\t\x1b[Z\x7f\x0b") == ["kill", "tab", "backtab", "backspace", "kill"]
    assert parse_keys("\x1b3") == ["view:tasks"] and parse_keys("\x1b[A\x1b[1;5C") == []
    assert parse_keys("\x1b") == ["esc"]


def test_width_and_fit_handle_wide_characters():
    assert width("veer㉿vyasa") == 11 and width("\x1b[1mab\x1b[0m") == 2
    assert width(fit("ab" * 40, 10)) <= 10 and fit("short", 10) == "short"


# ---------- --tui against a real server ----------
def _port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close()
    return p


async def _server(v, port):
    import uvicorn

    from vyasa.api.server import create_app
    srv = uvicorn.Server(uvicorn.Config(create_app(v, port), host="127.0.0.1", port=port, log_level="warning", lifespan="off"))
    task = asyncio.create_task(srv.serve())
    while not srv.started:
        await asyncio.sleep(0.05)
    return srv, task


def _vyasa(cfg, bus):
    from vyasa.brain import Brain
    from vyasa.core.orchestrator import Vyasa
    from vyasa.persona import Persona
    from vyasa.tools import registry
    return Vyasa(cfg, FakeIO(), bus, Brain(cfg, registry, Persona(), FakeLLM()))


async def test_tui_live_against_a_real_server(cfg, bus):
    from vyasa.tui.app import run
    v = _vyasa(cfg, bus)
    port = _port()
    srv, task = await _server(v, port)
    out = io.StringIO()
    try:
        face_task = asyncio.create_task(run(port, out=out, keys=False, duration=2.0))
        await asyncio.sleep(0.8)
        await v.handle("add milk to my to-do list")
        await face_task
    finally:
        srv.should_exit = True
        await task
    text = out.getvalue()
    assert text.startswith("\x1b[?1049h") and text.endswith("\x1b[?1049l")
    frames = text.split("\x1b[H")[1:]
    assert len(frames) >= 6 and len(set(frames)) >= 5
    last = visible(frames[-1])
    assert "[*] Added. That's 1 on your list." in last and ("1 home" in last or "1 HOME" in last) and "offline" not in last


# ---------- the Ghostty window ----------
def test_app_page_and_vendored_engine(cfg, bus):
    from vyasa.api.server import create_app
    with TestClient(create_app(_vyasa(cfg, bus), allowed_hosts={"testserver"})) as c:
        page = c.get("/app")
        assert "ghostty-web" in page.text and "/term" in page.text
        csp = page.headers["content-security-policy"]
        assert "'wasm-unsafe-eval'" in csp and "font-src 'self'" in csp and "'unsafe-eval'" not in csp.replace("'wasm-unsafe-eval'", "")
        js = c.get("/vendor/ghostty-web/ghostty-web.js")
        assert js.status_code == 200 and js.headers["content-type"].startswith("text/javascript") and "FitAddon" in js.text
        assert c.get("/vendor/fonts/jetbrains-mono-latin-400-normal.woff2").headers["content-type"] == "font/woff2"
        for bad in ("/vendor/ghostty-web/LICENSE", "/vendor/../vyasa/__init__.py", "/vendor/fonts/..%2F..%2Fconfig%2Fsettings.yaml",
                    "/vendor/other/x.js", "/vendor/ghostty-web/missing.js"):
            assert c.get(bad).status_code == 404, bad
        assert "ws-settings" in c.get("/classic").text                 # the previous app is still there


def test_term_socket_streams_the_screen_and_takes_keys(cfg, bus):
    from vyasa.api.server import create_app
    v = _vyasa(cfg, bus)
    with TestClient(create_app(v, allowed_hosts={"testserver"})) as c:
        with c.websocket_connect("/term") as ws:
            assert ws.receive_text().startswith("\x1b[?25l")
            ctl = ws.receive_text()
            assert ctl[0] == "\x00" and json.loads(ctl[1:])["view"] == "home"
            ws.send_text(json.dumps({"type": "resize", "cols": 100, "rows": 30}))
            ws.send_text(json.dumps({"type": "input", "data": "add milk to my to-do list\r"}))
            seen, end = "", time.monotonic() + 6
            while time.monotonic() < end and "Added. That's 1 on your list." not in seen:
                msg = ws.receive_text()
                if msg[0] != "\x00":
                    seen = visible(msg)
            assert "Added. That's 1 on your list." in seen and "└─$ add milk to my to-do list" in seen
            ws.send_text(json.dumps({"type": "view", "view": "tasks"}))
            ws.send_text("not json")                                  # ignored, the session closes cleanly
        assert v.memory is not None
        assert c.get("/audit").json()[-1]["tool"] == "add_todo"        # through the same gateway


def test_term_socket_refuses_other_sites(cfg, bus):
    from starlette.websockets import WebSocketDisconnect

    from vyasa.api.server import create_app
    with TestClient(create_app(_vyasa(cfg, bus), allowed_hosts={"testserver"})) as c:
        with pytest.raises(WebSocketDisconnect):
            with c.websocket_connect("/term", headers={"origin": "https://evil.example"}) as ws:
                ws.receive_text()


async def test_ghostty_window_in_a_real_browser(cfg, bus, chromium):
    """Ghostty's engine (WebAssembly) loads under the content policy, draws the Kali screen, and
    keystrokes typed into it run a command."""
    from playwright.async_api import async_playwright
    v = _vyasa(cfg, bus)
    port = _port()
    srv, task = await _server(v, port)
    try:
        async with async_playwright() as p:
            b = await p.chromium.launch()
            pg = await b.new_page(viewport={"width": 1280, "height": 800})
            errors = []
            pg.on("pageerror", lambda e: errors.append(str(e)))
            pg.on("console", lambda m: m.type == "error" and errors.append(m.text))
            await pg.goto(f"http://127.0.0.1:{port}/app")
            await pg.wait_for_selector("text=live", timeout=15000)
            await pg.keyboard.type("add milk to my to-do list", delay=10)
            await pg.keyboard.press("Enter")
            for _ in range(50):
                if any(r["tool"] == "add_todo" for r in v.safety.recent()):
                    break
                await asyncio.sleep(0.1)
            assert any(r["tool"] == "add_todo" for r in v.safety.recent())
            await pg.click(".tab[data-view='tasks']")
            await pg.wait_for_timeout(300)
            assert await pg.get_attribute(".tab[data-view='tasks']", "class") == "tab on"
            assert errors == []
            await b.close()
    finally:
        srv.should_exit = True
        await task


def test_tasks_view_fits_narrow_terminals():
    f = face()
    f.data["tasks"] = {"active": [{"status": "running", "title": "Timer: 5 minutes for tea", "progress": .3, "message": "4:49 left",
                                   "started": time.time() - 11, "owner": "orchestrator"}], "recent": []}
    f.key("view:tasks")
    for cols in (85, 140):
        lines = frame_lines(f.render(0, cols, 20))
        assert max(width(l) for l in lines) <= cols and any("11." in l for l in lines), cols      # TIME fits
    for cols in (40, 60):                                                                        # too narrow: cut, never wrapped
        assert max(width(l) for l in frame_lines(f.render(0, cols, 20))) <= cols


def test_horizon_theme_recolours_the_screen():
    k, h = face(theme="kali"), face(theme="horizon")
    for f in (k, h):
        f.on_event({"type": "heard", "text": "hi"})
        f.on_event({"type": "say", "text": "Hello."})
    fk, fh = k.render(0, 100, 30), h.render(0, 100, 30)
    assert "38;2;54;123;240m" in fk and "38;2;54;123;240m" not in fh and "38;2;38;187;217m" in fh   # Kali blue -> Horizon blue
    assert visible(fk).replace(" ", "") != "" and frame_lines(fk)[-6:] == frame_lines(fh)[-6:]       # same text, other colours
    braille = lambda fr: sum(0x2800 <= ord(c) <= 0x28FF for c in fr)
    assert braille(face().render(1, 100, 30)) > 100 and braille(face(home_hive=False).render(1, 100, 30)) == 0  # window: no hive


def test_edex_panel_layout_in_big_terminals(monkeypatch):
    # A fixed clock: at times made only of 1, 4, 5, 6 and 7 (like 14:17:56) no digit has the ┏━┓ top bar.
    fixed = time.struct_time((2026, 12, 10, 12, 30, 8, 3, 344, 0))
    monkeypatch.setattr("vyasa.tui.face.time.localtime", lambda *a: fixed)
    f = face()
    f.data["agents"] = [{"name": n} for n in ("desktop", "browser", "notes", "research", "system")]
    f.on_event({"type": "heard", "text": "add milk to my to-do list"})
    f.on_event({"type": "say", "text": "Added. That's 1 on your list."})
    for cols, rows in ((150, 32), (200, 50), (260, 70)):
        lines = frame_lines(f.render(2.0, cols, rows))
        text = "\n".join(lines)
        assert len(lines) == rows and max(width(l) for l in lines) <= cols, (cols, rows)
        for need in ("PANEL", "SYSTEM", "HIVE", "MAIN SHELL", "CPU USAGE", "MEMORY", "RUNNING TASKS", "NETWORK STATUS",
                     "AGENTS", "research", "SAFETY GATEWAY", "1 HOME", "└─$ add milk to my to-do list", "[*] Added."):
            assert need in text, (need, cols)
        assert "┏━┓" in text and sum(0x2800 <= ord(c) <= 0x28FF for c in text) > 80          # clock digits, hive
        assert "127.0.0.1:8765" in text and "OFF" in text
    mid = "\n".join(frame_lines(f.render(2.0, 120, 30)))                                     # medium: hive panel + terminal
    assert "HIVE" in mid and "CPU USAGE" not in mid and "MAIN SHELL" in mid
    assert max(width(l) for l in frame_lines(f.render(2.0, 120, 30))) <= 120
    assert "PANEL" not in "\n".join(frame_lines(f.render(2.0, 109, 40)))                   # small: the plain screen
    assert "PANEL" not in "\n".join(frame_lines(face(theme="kali").render(2.0, 200, 50)))   # Kali colours: plain screen
    assert "PANEL" not in "\n".join(frame_lines(face(tabs=False).render(2.0, 200, 50)))     # the window has HTML panels
    f.key("view:tasks")
    assert "STATUS" in "\n".join(frame_lines(f.render(2.0, 200, 50)))                        # views show in the right column
