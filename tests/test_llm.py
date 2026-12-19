"""Provider layer (spec §7): request shape, no participant identifiers, refusals and failures degrade."""
from types import SimpleNamespace

import pytest

from app import llm
from app.content import get_content


class FakeMessages:
    def __init__(self, response=None, exc=None):
        self.response, self.exc, self.kwargs = response, exc, None

    def create(self, **kwargs):
        self.kwargs = kwargs
        if self.exc:
            raise self.exc
        return self.response


def _provider(monkeypatch, fake):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-used")
    p = llm.AnthropicProvider()
    p.client = SimpleNamespace(beta=SimpleNamespace(messages=fake))
    return p


def _resp(text, stop="end_turn"):
    return SimpleNamespace(stop_reason=stop, content=[SimpleNamespace(type="text", text=text)],
                           usage=SimpleNamespace(output_tokens=12))


def test_l3_request_carries_code_and_failing_check_but_no_identifier(monkeypatch):
    fake = FakeMessages(_resp("Look at line 1."))
    prob = get_content().problems["variables.01"]
    text, tokens = _provider(monkeypatch, fake).generate(3, prob, "total = price + quantity",
                                                         failing={"name": "t1", "description": "d", "expected": "1000", "got": "254"})
    assert text == "Look at line 1." and tokens == 12
    sent = repr(fake.kwargs)
    assert "total = price + quantity" in sent and "QDEMO" not in sent and "participant" not in sent.lower()
    assert fake.kwargs["model"] == "claude-opus-5-5"
    assert fake.kwargs["fallbacks"] == "default" and fake.kwargs["output_config"] == {"effort": "low"}


def test_refusal_and_errors_raise_provider_error(monkeypatch):
    prob = get_content().problems["variables.01"]
    with pytest.raises(llm.ProviderError):
        _provider(monkeypatch, FakeMessages(_resp("", stop="refusal"))).generate(3, prob, "x")
    import anthropic
    with pytest.raises(llm.ProviderError):
        _provider(monkeypatch, FakeMessages(exc=anthropic.APIConnectionError(request=None))).generate(3, prob, "x")


def test_chat_sends_history_and_current_code(monkeypatch):
    fake = FakeMessages(_resp("Try multiplying."))
    prob = get_content().problems["variables.01"]
    _provider(monkeypatch, fake).generate("chat", prob, "total = 0", history=[{"role": "user", "content": "hi"},
                                                                             {"role": "assistant", "content": "hello"}],
                                          message="what next?")
    msgs = fake.kwargs["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant", "user"]
    assert "total = 0" in msgs[-1]["content"] and "what next?" in msgs[-1]["content"]
    assert prob["prompt"].strip()[:30] in fake.kwargs["system"]
