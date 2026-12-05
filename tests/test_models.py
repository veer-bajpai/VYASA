"""Milestone 4: model router — retries, fallback, streaming rules, local-only, cloud approval."""
import pytest

from vyasa.brain.llm import LLMUnavailable
from vyasa.models.provider import CloudBlocked, ModelRouter, redact_messages


class Fake:
    def __init__(self, fails=None, retryable=True, stream_break_after=None):
        self.fails = dict(fails or {})
        self.retryable = retryable
        self.calls = []
        self.sent = []
        self.stream_break_after = stream_break_after

    def _maybe_fail(self, model):
        if self.fails.get(model, 0) > 0:
            self.fails[model] -= 1
            raise LLMUnavailable("boom", self.retryable)

    async def chat(self, model, msgs, **k):
        self.calls.append(model)
        self.sent.append(msgs)
        self._maybe_fail(model)
        return f"from {model}"

    async def stream(self, model, msgs, **k):
        self.calls.append(model)
        self._maybe_fail(model)
        for i, w in enumerate(["one ", "two ", "three"]):
            if self.stream_break_after is not None and i == self.stream_break_after:
                raise LLMUnavailable("dropped", True)
            yield w

    async def models(self):
        return ["qwen-3b"]


def router(cfg, local=None, cloud=None, settings=None):
    cfg.settings = {**cfg.settings, **(settings or {})}
    r = ModelRouter(cfg, local=local or Fake(), cloud=cloud)
    r.backoff_s = 0
    return r


async def test_retry_then_success(cfg):
    f = Fake({"qwen-3b": 2})
    r = router(cfg, f)
    assert await r.chat("qwen-3b", []) == "from qwen-3b" and f.calls == ["qwen-3b"] * 3


async def test_fallback_after_retries(cfg):
    f = Fake({"qwen-3b": 9})
    r = router(cfg, f)
    assert await r.chat("qwen-3b", []) == "from qwen-0.5b" and r.stats["fallbacks"] == 1


async def test_non_retryable_skips_retries(cfg):
    f = Fake({"qwen-3b": 9}, retryable=False)
    r = router(cfg, f)
    await r.chat("qwen-3b", [])
    assert f.calls == ["qwen-3b", "qwen-0.5b"]


async def test_all_fail_raises(cfg):
    r = router(cfg, Fake({"qwen-3b": 9, "qwen-0.5b": 9}))
    with pytest.raises(LLMUnavailable):
        await r.chat("qwen-3b", [])


async def test_stream_retries_only_before_first_token(cfg):
    f = Fake({"qwen-3b": 1})
    r = router(cfg, f)
    assert "".join([d async for d in r.stream("qwen-3b", [])]) == "one two three"
    f2 = Fake(stream_break_after=1)
    r2 = router(cfg, f2)
    assert "".join([d async for d in r2.stream("qwen-3b", [])]) == "one "     # no repeated half answer
    assert f2.calls == ["qwen-3b"]


async def test_cloud_blocked_by_default(cfg):
    cloud = Fake()
    r = router(cfg, cloud=cloud)
    with pytest.raises(CloudBlocked, match="local-only"):
        await r.chat("cloud:big-model", [{"role": "user", "content": "hi"}])
    assert cloud.calls == []


async def test_cloud_needs_approval_and_is_redacted(cfg):
    cloud = Fake()
    r = router(cfg, cloud=cloud, settings={"cloud": {"enabled": True, "require_approval": True}})
    audits, previews = [], []
    r.audit = lambda name, args: audits.append(args["outcome"])

    async def decline(p):
        previews.append(p)
        return False
    r.approver = decline
    msgs = [{"role": "user", "content": "my key is sk-abcdefghijklmnop1234 please help"}]
    with pytest.raises(CloudBlocked):
        await r.chat("cloud:big", msgs)
    assert cloud.calls == [] and audits == ["declined"] and "sk-abcdefghijklmnop1234" not in previews[0].describe()

    async def accept(p):
        return True
    r.approver = accept
    assert await r.chat("cloud:big", msgs) == "from big"
    assert "sk-abcdefghijklmnop1234" not in str(cloud.sent[-1]) and audits[-1] == "sent"


def test_images_never_sent_to_cloud():
    out = redact_messages([{"role": "user", "content": [{"type": "text", "text": "what is this"},
                                                        {"type": "image_url", "image_url": {"url": "data:..."}}]}])
    assert out[0]["content"] == "what is this"


async def test_health(cfg):
    r = router(cfg)
    h = await r.health()
    assert h["local"]["ok"] and h["local"]["missing"] == ["qwen-0.5b"] and h["cloud"]["enabled"] is False


async def test_unreachable_server_fails_fast(cfg):
    class Down(Fake):
        async def chat(self, model, msgs, **k):
            self.calls.append(model)
            raise LLMUnavailable("ConnectError", True, unreachable=True)
    f = Down()
    r = router(cfg, f)
    with pytest.raises(LLMUnavailable):
        await r.chat("qwen-3b", [])
    assert f.calls == ["qwen-3b", "qwen-3b"]            # one retry, no pointless fallback on the same server
    with pytest.raises(LLMUnavailable):
        await r.chat("qwen-0.5b", [])
    assert len(f.calls) == 2                            # within the grace period: fails without calling
