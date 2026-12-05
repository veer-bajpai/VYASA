"""v0.13: chat stays chat (no more "sing a song" -> "Noted."), replies sound human, and web pages open in Vyasa's
own browser so the next click, scroll or read works on the same page."""
import json
import types

import pytest

from vyasa.brain import CHAT_ONLY, Brain, router_pick_allowed
from vyasa.persona import Persona
from vyasa.tools import registry

from .conftest import FakeLLM

NOTE = json.dumps({"tool": "add_note", "args": {"text": "sing a song"}})


@pytest.mark.parametrize("text", ["sing a song", "can you sing me a song", "hey vyasa, tell me a joke", "how are you",
                                  "hello", "write me a poem about rain", "what do you think about rust", "thanks"])
async def test_chat_never_reaches_the_router(cfg, text):
    llm = FakeLLM(route_json=NOTE)
    d = await Brain(cfg, registry, Persona(), llm).decide(text)
    assert d.kind == "chat" and not any(c[0] == "chat" for c in llm.calls), text


@pytest.mark.parametrize("text", ["hey vyasa open chrome", "good morning, open my mail", "open chrome", "note that milk is low"])
def test_commands_are_not_mistaken_for_chat(text):
    assert not CHAT_ONLY.match(text)


async def test_router_cannot_file_chat_as_a_note(cfg):
    llm = FakeLLM(route_json=NOTE)
    d = await Brain(cfg, registry, Persona(), llm).decide("make the evening a bit more fun")
    assert d.kind == "chat"                                     # the router said add_note; nothing asked for a note
    d = await Brain(cfg, registry, Persona(), FakeLLM(route_json=json.dumps(
        {"tool": "add_note", "args": {"text": "buy milk"}}))).decide("jot this down: buy milk")
    assert (d.kind, d.tool) == ("tool", "add_note")


def test_router_triggers():
    assert not router_pick_allowed("sing a song", "add_note")
    assert not router_pick_allowed("what a lovely day", "shutdown")
    assert router_pick_allowed("please power off the pc", "shutdown")
    assert router_pick_allowed("crank the sound up a bit", "change_volume")       # tools without triggers: as before


async def test_songs_run_longer_than_chat(cfg):
    song = "Here goes.\nFans are humming,\nscreen's aglow,\nanother line of code to go.\nCoffee's cold,\nthe build is green."
    out = [s async for s in Brain(cfg, registry, Persona(), FakeLLM(reply=song)).reply_stream("sing a song")]
    assert len(out) == 6 and out[1] == "Fans are humming,"
    out = [s async for s in Brain(cfg, registry, Persona(), FakeLLM(reply=song)).reply_stream("what's the weather like")]
    assert len(out) == 3                                         # ordinary chat: three sentences or lines


def test_persona_sounds_human():
    p = Persona("sir")
    sp = p.system_prompt()
    assert "contractions" in sp and "never sings or quotes real songs" in sp.lower()
    fs = " ".join(m["content"] for m in p.few_shot_messages() if m["role"] == "assistant")
    assert fs.count("sir") <= 1                                  # the address now and then, not every line
    assert p.limit_for("sing me something") == 10 and p.limit_for("open chrome") == 3


# ---------- web pages open where Vyasa can act on them ----------
class FakeBrowser:
    def __init__(self, fail=False):
        self.opened, self.fail = [], fail

    async def open(self, url):
        if self.fail:
            raise RuntimeError("Chromium is not installed")
        self.opened.append(url)
        return {"url": url, "title": "Google"}


def ctx_with(cfg, browser, enabled=True):
    return types.SimpleNamespace(cfg=cfg, computer=types.SimpleNamespace(enabled=enabled, browser=browser))


async def test_open_url_and_search_use_vyasas_browser(cfg, monkeypatch):
    from vyasa.tools import apps
    opened = []
    monkeypatch.setattr(apps.webbrowser, "open", lambda u: opened.append(u))
    b = FakeBrowser()
    r = await apps.open_url(ctx_with(cfg, b), "youtube.com")
    assert b.opened == ["https://youtube.com"] and r["say"] == "Opened youtube.com in my browser." and opened == []
    r = await apps.web_search(ctx_with(cfg, b), "lofi beats")
    assert b.opened[-1] == "https://www.google.com/search?q=lofi+beats" and opened == []


async def test_open_url_falls_back_and_says_why(cfg, monkeypatch):
    from vyasa.tools import apps
    opened = []
    monkeypatch.setattr(apps.webbrowser, "open", lambda u: opened.append(u))
    r = await apps.open_url(ctx_with(cfg, FakeBrowser(fail=True)), "github.com")
    assert opened == ["https://github.com"] and "didn't start (Chromium is not installed)" in r["say"]
    r = await apps.open_url(ctx_with(cfg, FakeBrowser(), enabled=False), "github.com")    # computer control off
    assert opened[-1] == "https://github.com" and r["say"] == "Opening github.com."
    cfg.settings = {**cfg.settings, "computer": {"browser": "default"}}
    b = FakeBrowser()
    await apps.open_url(ctx_with(cfg, b), "github.com")
    assert b.opened == [] and len(opened) == 3                                              # your usual browser by choice


async def test_browser_starts_itself_when_an_action_needs_it(cfg, chromium, tmp_path):
    import http.server
    import threading
    from functools import partial

    from vyasa.computer.browser import BrowserController
    (tmp_path / "index.html").write_text("<html><head><title>Home</title></head><body><button>Go</button> hello</body></html>")
    h = partial(http.server.SimpleHTTPRequestHandler, directory=str(tmp_path))
    h.log_message = lambda *a: None
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), h)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    b = BrowserController(tmp_path / "profile", headless=True, home=f"http://127.0.0.1:{srv.server_address[1]}/index.html")
    try:
        assert not b.is_open
        r = await b.read()                                      # used to fail: "Vyasa's browser isn't open."
        assert r["title"] == "Home" and "hello" in r["text"]
        await b.page.close()                                    # you closed the window
        assert [e.name for e in await b.elements()] == ["Go"]   # it comes back on its home page
        await b.scroll("down")
        await b.press("tab")
    finally:
        await b.close()
        srv.shutdown()
