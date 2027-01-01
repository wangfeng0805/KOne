"""No model network. Test streaming and atomic limits with a real isolated app."""
import json
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace as NS

import pytest
from app.ai_platform import gateway, interactive, model_settings as ms
from app.config import settings
from app.services import llm
from test_core import client

GOAL = "帮我设计一个会员次卡转赠功能"
BODY = dict(question=GOAL, skill_ids=["brainstorm"], history={})
PATH = "/api/home/assistant"
STREAM = {"Accept": "text/event-stream"}


def test_defaults_and_overrides(monkeypatch):
    monkeypatch.setattr(ms, "chat_provider", lambda: "deepseek")
    monkeypatch.setattr(settings, "AI_ALLOW_CLOUD_DATA", True)
    monkeypatch.setattr(settings, "CHAT_API_KEY", "test-key")
    monkeypatch.setattr(settings, "LOCAL_CHAT_MODEL", "local-test")
    for scene in ms.INTERACTIVE:
        assert ms.choice(ms.State(), "hybrid", scene) == ms.FLASH
        assert ms.choice(ms.State(choices={"hybrid": {scene: "auto"}}), "hybrid", scene) == "auto"
        assert ms.choice(ms.State(), "local", scene).startswith("local:")
        assert ms.choice(ms.State(), "chatgpt", scene) == ms.CHATGPT_DEFAULTS[scene]
    monkeypatch.setattr(settings, "AI_TASK_MODELS_JSON", '{"workspace.methods":"deepseek-v4-pro"}')
    assert ms.choice(ms.State(), "hybrid", "workspace.methods") == "deepseek:deepseek-v4-pro"
    monkeypatch.setattr(settings, "AI_ALLOW_CLOUD_DATA", False)
    assert ms.choice(ms.State(), "hybrid", "workspace.methods") == "auto"


def test_atomic_day_and_turn_limits(client, monkeypatch):
    from app.ai_platform.interactive_quota import reserve, estimate, QuotaExceeded
    params = dict(messages=[{"role":"user", "content":GOAL}], max_tokens=100)
    cap = estimate(params)
    monkeypatch.setattr(settings, "AI_INTERACTIVE_DAILY_TOKENS", cap)
    monkeypatch.setattr(settings, "AI_INTERACTIVE_REQUEST_TOKENS", cap)
    def attempt(index):
        try:
            return reserve("limit-test", params)
        except QuotaExceeded:
            return None
    with ThreadPoolExecutor(max_workers=4) as pool:
        saved = [x for x in pool.map(attempt, range(6)) if x]
    assert len(saved) == 1
    assert reserve("another-user", params)
    with pytest.raises(QuotaExceeded):
        reserve("another-user", {**params, "max_tokens":101})
    saved[0].settle(10, 10)
    with pytest.raises(QuotaExceeded):
        reserve("limit-test", params)
    assert reserve("limit-test", {**params, "max_tokens":80})


def events(response):
    return [json.loads(line[6:]) for line in response.iter_lines() if line.startswith("data: ")]


def test_filtered_stream(client, monkeypatch):
    monkeypatch.setattr(llm, "chat_client", lambda: object())
    def complete(*a, **kw):
        turn = gateway.data_safety.Turn("admin", (), allow_cloud=True, allow_image=False)
        chunks = ["第一种方案，整卡转赠。\n", "password: se", "cret-123456\n", "第二种方案，部分转赠。\n"]
        class Stream:
            def __iter__(self):
                for content in chunks:
                    yield NS(choices=[NS(delta=NS(content=content),finish_reason=None)])
                yield NS(choices=[NS(delta=NS(content=None),finish_reason="stop")])
                yield NS(choices=[], usage=NS(prompt_tokens=100, completion_tokens=40))
            def close(self):
                pass
        return turn.finish(interactive.read_cloud(Stream(), turn, "workspace.methods"))
    monkeypatch.setattr(gateway, "complete", complete)
    frames = events(client.post(PATH, json=BODY, headers=STREAM))
    assert frames[-1]["type"] == "done"
    assert "secret-123456" not in str(frames)
    assert "整卡转赠" in "".join(x["text"] for x in frames if x["type"]=="delta")
    assert frames[-1]["result"]["thread"]["key"]
    assert client.post(PATH, json={**BODY, "skill_ids":["invalid"]}, headers=STREAM).status_code == 422


def test_quota_applies_before_cloud_but_not_local(client, monkeypatch):
    from app.services import ollama
    monkeypatch.setattr(settings, "CHAT_API_KEY", "test-key")
    monkeypatch.setattr(settings, "LOCAL_CHAT_MODEL", "test-local")
    monkeypatch.setattr(settings, "AI_INTERACTIVE_DAILY_TOKENS", 0)
    monkeypatch.setattr(llm, "cloud_client", lambda *a: pytest.fail("over quota"))
    monkeypatch.setattr(ms, "chat_provider", lambda: "deepseek")
    for history in ({}, None):
        response = client.post(PATH, headers=STREAM, json={**BODY, "history":history})
        frame = events(response)[-1]
        assert frame["type"] == "error" and frame["status"] == 429
    monkeypatch.setattr(ollama, "complete", lambda **kw: NS(
        choices=[NS(message=NS(content="本地处理。",tool_calls=[]))]))
    with gateway.track("private"):
        result = gateway.complete(gateway.MANAGED, "workspace.methods", allow_cloud=False,
                                  messages=[dict(role="user",content=GOAL)], max_tokens=100)
        assert result.choices[0].message.content == "本地处理。"


def test_deadline_no_partial_history(client, monkeypatch):
    from app.api.home_context import HomeTask
    from app.db import SessionLocal
    from threading import Event
    release, stopped = Event(), Event()

    def slow(*args, **kwargs):
        release.wait(3)
        try:
            interactive.check()
        finally:
            stopped.set()
    with SessionLocal() as db:
        before = db.query(HomeTask).count()
        monkeypatch.setattr(llm, "chat_client", lambda: object())
        monkeypatch.setattr(gateway, "complete", slow)
        monkeypatch.setattr(interactive, "TIMEOUT", 0.3)
        try:
            frames = events(client.post(PATH, json=BODY, headers=STREAM))
            assert frames[-1]["type"] == "error" and frames[-1]["status"] == 504
        finally:
            release.set()
        assert stopped.wait(2)
        assert db.query(HomeTask).count() == before


def test_disconnect_closes_upstream_and_suppresses_evidence(client):
    import asyncio
    from threading import Event
    from app.db import SessionLocal
    from app.models import User

    closed, exited = Event(), Event()

    def respond(db, actor, step):
        class Stream:
            def __iter__(self):
                yield NS(choices=[NS(delta=NS(content="未复核的产品规则。\n"), finish_reason=None)])
                closed.wait(3)
                yield NS(choices=[NS(delta=NS(content=None), finish_reason="stop")])

            def close(self):
                closed.set()

        turn = gateway.data_safety.Turn(actor.username, (), allow_cloud=True, allow_image=False)
        try:
            interactive.read_cloud(Stream(), turn, "product.answer")
        finally:
            exited.set()

    async def disconnect():
        with SessionLocal() as db:
            user = db.query(User).filter_by(username="admin").one()
            stream = interactive.stream_response(db, user, NS(metrics_actor="admin"), respond)
        it = stream.body_iterator
        try:
            first = await asyncio.wait_for(anext(it), timeout=2)
            assert '"writing"' in first and "未复核" not in first
        finally:
            await it.aclose()
        assert await asyncio.to_thread(closed.wait, 1)
        assert await asyncio.to_thread(exited.wait, 1)

    asyncio.run(disconnect())


def test_provider_timeout_is_single_attempt_and_reservation_survives(client, monkeypatch):
    from contextlib import contextmanager
    from app.db import SessionLocal
    from app.models.platform import InteractiveUsage
    from app.ai_platform.interactive_quota import estimate

    def spent():
        with SessionLocal() as db:
            return sum(r.tokens for r in db.query(InteractiveUsage).filter_by(actor="admin"))
    calls = []

    def send(**params):
        calls.append(params)
        raise TimeoutError()

    @contextmanager
    def mock_client(*args):
        yield NS(chat=NS(completions=NS(create=send)))

    monkeypatch.setattr(settings, "CHAT_API_KEY", "test-key")
    monkeypatch.setattr(ms, "chat_provider", lambda: "deepseek")
    monkeypatch.setattr(llm, "cloud_client", mock_client)
    before = spent()
    frames = events(client.post(PATH, json=BODY, headers=STREAM))
    assert frames[-1]["status"] == 504
    assert len(calls) == 1 and calls[0]["stream"] is True
    assert spent() == before + estimate(calls[0])
