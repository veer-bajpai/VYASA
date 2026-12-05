import asyncio
from typing import AsyncIterator

import pytest

from vyasa.config import Config, load_config
from vyasa.core.events import EventBus


@pytest.fixture
def cfg(tmp_path) -> Config:
    c = load_config()
    c.settings = {**c.settings, "paths": {"data_dir": str(tmp_path / "data")}}
    c.allowlists = {**c.allowlists, "folders": [str(tmp_path / "allowed")]}
    return c


class FakeIO:
    """Scripted IO: feeds answers to listen() and records everything spoken."""
    supports_follow_up = False

    def __init__(self, answers=None):
        self.answers = list(answers or [])
        self.spoken: list[str] = []
        self.chimes: list[str] = []

    async def start(self): ...
    async def stop(self): ...

    async def wait_for_trigger(self):
        return "text"

    async def listen(self, no_speech_timeout=None):
        return self.answers.pop(0) if self.answers else None

    async def speak(self, sentences: AsyncIterator[str]) -> bool:
        async for s in sentences:
            self.spoken.append(s)
        return False

    async def chime(self, kind):
        self.chimes.append(kind)


class FakeLLM:
    """Stands in for llama-swap: returns canned router JSON and streamed chat text."""

    def __init__(self, route_json='{"tool": "none", "args": {}}', reply="Hello there. How can I help? Extra sentence."):
        self.route_json = route_json
        self.reply = reply
        self.calls = []
        self.messages = []

    async def chat(self, model, messages, **kw):
        self.calls.append(("chat", model))
        self.messages.append(messages)
        return self.route_json

    async def stream(self, model, messages, **kw):
        self.calls.append(("stream", model))
        self.messages.append(messages)
        for word in self.reply.split(" "):
            await asyncio.sleep(0)
            yield word + " "

    async def models(self):
        return ["qwen-3b", "qwen-0.5b"]


@pytest.fixture
def bus():
    return EventBus()


@pytest.fixture(scope="session")
def _chromium_status():
    """Whether Playwright's Chromium is downloaded. Checked once, in a child process (the
    sync Playwright API can't run inside the test's event loop)."""
    import subprocess
    import sys
    code = ("import os\nfrom playwright.sync_api import sync_playwright\n"
            "p = sync_playwright().start()\ntry:\n    print(os.path.exists(p.chromium.executable_path))\n"
            "finally:\n    p.stop()\n")
    try:
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
        return r.stdout.strip().endswith("True")
    except Exception:
        return False


@pytest.fixture
def chromium(_chromium_status):
    """Use in tests that drive a real browser."""
    pytest.importorskip("playwright", reason="playwright not installed")
    if not _chromium_status:
        pytest.skip("Chromium for Playwright isn't downloaded: run  .\\.venv\\Scripts\\python.exe -m playwright install chromium")
