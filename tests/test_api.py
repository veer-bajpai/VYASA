import time

from fastapi.testclient import TestClient

from vyasa.api.server import create_app
from vyasa.brain import Brain
from vyasa.core.orchestrator import Vyasa
from vyasa.persona import Persona
from vyasa.tools import registry

from .conftest import FakeIO, FakeLLM


def test_face_status_command_and_ws(cfg, bus):
    v = Vyasa(cfg, FakeIO(), bus, Brain(cfg, registry, Persona(), FakeLLM()))
    with TestClient(create_app(v, allowed_hosts={"testserver"})) as client:
        assert "hex" in client.get("/").text.lower() or "Vyasa" in client.get("/").text
        assert client.get("/status").json()["tools"] == len(registry.tools)
        with client.websocket_connect("/ws") as ws:
            assert ws.receive_json()["type"] == "state"
            assert client.post("/command", json={"text": "take a note: from the web"}).json()["ok"]
            seen = set()
            for _ in range(12):
                seen.add(ws.receive_json()["type"])
                if "say" in seen:
                    break
            assert {"heard", "say"} <= seen
        assert client.post("/command", json={"text": " "}).status_code == 400
        assert client.post("/kill").json()["paused"] is True
