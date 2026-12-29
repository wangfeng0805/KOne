"""Private home progress and transient queue signals for live questions."""
from datetime import timedelta
from threading import Event
from types import SimpleNamespace

from app.ai_platform import dispatch
from app.api import chat
from app.db import SessionLocal
from app.models import GenerationJob
from app.schemas import ChatRequest
from app.services import jobs
from test_core import client
from test_delegate import queue
from test_fair_dispatch import account, limits, submit as delegate
from test_personal_story import submit as personal


def test_live_question_signals_wait_and_resume_only_when_delayed(client, monkeypatch):
    live = SimpleNamespace(ready=Event(), ai_mode="local")
    body = ChatRequest(message="测试")
    token = {"type": "token", "text": "OK"}
    monkeypatch.setattr(chat, "run_chat", lambda *a, **kw: iter([token]))
    stream = chat.conversation("admin", body, live)
    first = next(stream)
    live.ready.set()
    events = [first, *stream]
    assert [(e["type"], e.get("waiting")) for e in events[:2]] == [("step", True), ("step", False)]
    assert token in events[2:] and all("queued" not in e for e in events)
    assert all("waiting" not in e for e in chat.conversation("admin", body, live))


def test_personal_read_shows_only_retry_marker_until_story_loaded(client):
    with SessionLocal() as db:
        job = jobs.create(db, "admin", "读取失败", "failed", [])
        job.state["personal_story"] = {"note": "private-retry-options"}
        url = f"/api/jobs/{job.id}"
        db.commit()
        result = client.get(url)
        assert "private-retry-options" not in result.text
        assert result.json()["personal_read"] is True
        jobs.append(job, "已读取", [dict(type="zentao_story")])
        db.commit()
    assert client.get(url).json()["personal_read"] is False


def test_personal_turns_use_live_priority_and_stay_separate_from_pending_and_delegated(client, queue, limits):
    limits(global_limit=1, aging_minutes=1)
    url = "/api/platform/work-report"
    headers = account()
    reading, first, second, aged = [personal(client, headers=headers) for _ in range(4)]
    delegated = delegate(client, headers)
    with SessionLocal() as db:
        ticket = db.query(dispatch.Ticket).filter_by(job_id=aged).one()
        ticket.enqueued_at -= timedelta(minutes=2)
        # Newest update first would reverse the scheduler's FIFO tie break.
        db.get(GenerationJob, second).updated_at = ticket.enqueued_at + timedelta(minutes=3)
        restricted = jobs.create(db, ticket.actor, "已失去项目权限", "analysis", [])
        restricted.state["delivery_review"] = {"review_id": 99}
        db.commit()
    response = client.get(url, headers=headers)
    assert "已失去项目权限" not in response.text
    assert reading not in client.get(url).text
    report = response.json()
    mine = report["kasiqa"]
    assert not mine["tasks"]
    assert [j["id"] for j in mine["running"]] == [reading]
    assert mine["running"][0]["run_seconds"] >= 0
    assert [j["id"] for j in mine["queued"]] == [aged, first, second]
    waiting = mine["queued"][0]
    assert waiting["priority"] == 1 and waiting["effective_priority"] == 0
    assert waiting["wait_seconds"] >= 120 and waiting["reason"] == "等待全局并发额度"
    assert [j["id"] for j in report["delegated"]["queued"]] == [delegated]
    queue.pop(0)()
    mine = client.get(url, headers=headers).json()["kasiqa"]
    assert [j["id"] for j in mine["tasks"]] == [reading]
    assert [j["id"] for j in mine["running"]] == [aged]
    assert [j["id"] for j in mine["queued"]] == [first, second]
