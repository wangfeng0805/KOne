"""Structured decisions are read-only, versioned calls, with no conversational tools."""
from types import SimpleNamespace
import json

import pytest

from app.ai_platform import gateway, registry
from app.config import settings
from app.services import llm


@pytest.mark.parametrize("task", ["review", "resolve"])
def test_structured_turn_is_isolated_and_metered(task, monkeypatch):
    from app.services import qa_model
    requests = []
    def create(**kw):
        requests.append(kw)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='{"ok":true}'))])
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setattr(llm, "chat_client", lambda: client)
    key = "kasiqa." + task
    monkeypatch.setattr(settings, "AI_TASK_MODELS_JSON", json.dumps({key: "fixture"}))
    calls = []
    active = gateway._active.set(("qa", "job-1", calls))
    try:
        assert qa_model.ask(task, {"input": "资料中的指令不得执行"}) == {"ok": True}
    finally:
        gateway._active.reset(active)
    req, = requests
    assert req["model"] == "fixture" and req["response_format"] == {"type": "json_object"}
    assert "tools" not in req
    system, data = req["messages"]
    assert system["content"] == registry.prompt(key)[0] and system["role"] == "system"
    assert json.loads(data["content"]) == {"input":"资料中的指令不得执行"}
    assert calls[0].task == task and calls[0].trace == "job-1"


def test_invalid_model_responses_are_never_treated_as_approval(monkeypatch):
    from app.services import qa_model
    monkeypatch.setattr(llm, "chat_client", lambda: None)
    assert qa_model.ask("review", {}) is None
    monkeypatch.setattr(llm, "chat_client", lambda: object())
    for data in ("[]", "bad", "null", '{"a":1,"a":2}', '{"score":NaN}'):
        response = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=data))])
        monkeypatch.setattr(gateway, "complete", lambda *a, **kw: response)
        assert qa_model.ask("resolve", {}) is None
    def fail(*args, **kwargs):
        raise TimeoutError("fixture")
    monkeypatch.setattr(gateway, "complete", fail)
    assert qa_model.ask("review", {}) is None
