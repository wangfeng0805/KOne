"""Exercise real scheduling and stop requests without tracker or model traffic."""
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event

from test_core import client
from test_delegate import URL, assign, detail, queue, report
from test_jobs import story_fixture
from app.ai_platform import dispatch
from app.ai_platform.records import Profile
from app.api import chat
from app.db import SessionLocal
from app.models import Ticket, User
from app.services import jobs
from app.services.auth import create_token
from app.services.zentao import ZentaoClient


def stop(client, key, run, **kwargs):
    return client.post(f"/api/jobs/{key}/interrupt", json={"interrupt_id": run}, **kwargs)


def test_owner_queue_and_stale_request(client, queue, monkeypatch):
    with SessionLocal() as db:
        other = User(username="interrupt_peer", password_hash="unused")
        db.add(other)
        db.flush()
        db.add(Profile(user_id=other.id, jobs=["QA"]))
        db.commit()
        headers = {"Authorization": "Bearer " + create_token(other)}
    with monkeypatch.context() as hold:
        hold.setattr(dispatch, "pump", lambda: None)
        key = assign(client)
    job = detail(client, key)
    token = job["interrupt_id"]
    assert job["status"] == "queued" and token
    assert stop(client, key, token, headers=headers).status_code == 404
    assert stop(client, key, token + "0").status_code == 409
    assert stop(client, key, token).json()["status"] == "interrupted"
    with SessionLocal() as db:
        assert not db.query(Ticket).filter_by(job_id=key).count()
    assert next(x for x in report(client)["tasks"] if x["id"] == key)["retry_read"]
    # A queue entry stopped before intake has no analysis stage to resume.
    invalid = client.post("/api/chat/stream", json={"job_id": key, "card_action": {"type": "retry"}})
    assert invalid.status_code == 422 and invalid.json()["detail"] == jobs.STORY_REQUIRED
    assert client.post(f"{URL}/{key}/retry").status_code == 202
    assert detail(client, key)["interrupt_id"] != token
    assert stop(client, key, token).status_code == 409
    queue.pop()()
    assert detail(client, key)["status"] == "drafts"
    assert stop(client, key, token).status_code == 409


def test_interrupt_before_read_isolated(client, queue, monkeypatch):
    first, second = assign(client), assign(client)
    info = next(row for row in client.get("/api/jobs").json() if row["id"] == first)
    token = info["interrupt_id"]
    assert stop(client, first, token).json()["interrupting"]
    assert stop(client, first, token).json()["interrupting"]
    assert detail(client, first)["interrupting"]
    with monkeypatch.context() as check:
        check.setattr(ZentaoClient, "get_story", lambda *a: (_ for _ in ()).throw(AssertionError()))
        queue.pop(0)()
    queue.pop()()
    assert detail(client, first)["status"] == "interrupted"
    assert detail(client, second)["status"] == "drafts"


def test_interrupt_delegated_segments_resume_at_checkpoint(client, queue, monkeypatch):
    monkeypatch.setattr(ZentaoClient, "get_story", lambda self, sid, eid: self._story_out(
        dict(id=sid, title="查看场次", spec="展示可用场次。" * 60, verify="展示可用场次"), "场次", "", []))
    entered, release = Event(), Event()
    calls = []
    build = jobs.build_coverage

    def paused(*args, **kwargs):
        calls.append(str(kwargs["documents"]))
        if len(calls) == 2:
            entered.set()
            assert release.wait(10)
        return build(*args, **kwargs)

    monkeypatch.setattr(jobs, "build_coverage", paused)
    from app.agent import loop
    generate = loop.run_chat
    def all_points(*args, **kwargs):
        for event in generate(*args, **kwargs):
            event["card"]["items"][0]["point_ids"] = [f"T{i:02d}" for i in range(1, 7)]
            yield event
    monkeypatch.setattr(loop, "run_chat", all_points)
    key = assign(client)
    with ThreadPoolExecutor(1) as pool:
        result = pool.submit(queue.pop())
        try:
            assert entered.wait(8)
            running = detail(client, key)
            assert running["status"] == "analysis"
            assert stop(client, key, running["interrupt_id"]).json()["interrupting"]
            assert client.post("/api/chat/stream", json={"job_id": key, "card_action": {"type": "retry"}}).status_code == 409
        finally:
            release.set()
        result.result(timeout=8)
    stopped = detail(client, key)
    assert stopped["status"] == "interrupted" and stopped["retryable"]
    assert not stopped.get("interrupt_id") and len(calls) == 2
    assert "已中断" in stopped["messages"][-1]["text"]
    with SessionLocal() as db:
        job = jobs.load(db, "admin", key)
        assert job.state["coverage_progress"]["cursor"] == 1
        assert not db.query(Ticket).filter_by(job_id=key).count()
    monkeypatch.setattr(chat.workers, "submit", lambda fn, *args: fn(*args))
    response = client.post("/api/chat/stream", json={"job_id": key, "card_action": {"type": "retry"}})
    assert response.status_code == 200 and '"type": "error"' not in response.text
    done = detail(client, key)
    card = next(c for m in done["messages"] for c in m["cards"] if c["type"] == "coverage")
    assert card["cursor"] == card["total_parts"] == len(calls)-1 > 2
    assert calls[1] == calls[2] and len(set(calls)) == len(calls)-1
    assert done["status"] == "drafts"


def test_personal_stream_stops_without_publishing_decision(client, queue, monkeypatch):
    key = story_fixture()
    entered, release = Event(), Event()
    real = jobs.decision

    def paused(*args):
        entered.set()
        assert release.wait(10)
        return real(*args)

    monkeypatch.setattr(jobs, "decision", paused)
    with ThreadPoolExecutor(2) as pool:
        monkeypatch.setattr(chat.workers, "submit", pool.submit)
        request = pool.submit(client.post, "/api/chat/stream", json={"job_id": key})
        try:
            assert entered.wait(8)
            token = detail(client, key)["interrupt_id"]
            assert stop(client, key, token).json()["interrupting"]
        finally:
            release.set()
        events = [json.loads(line[6:]) for line in request.result().text.splitlines() if line.startswith("data: ")]
    assert events[0]["interrupt_id"] == token
    # Reopening the chat must show the same stop result as the live timeline.
    timeline = {e["event"]["id"]: e["event"] for e in events if e["type"] == "process"}
    saved = detail(client, key)["messages"][-1]["process"]
    assert saved == list(timeline.values())
    assert saved[-1]["status"] == "stopped"
    assert not any(step["status"] in ("running", "error") for step in saved)
    assert [event["type"] for event in events][-2:] == ["interrupted", "done"]
    assert not any(event["type"] in ("card", "error") for event in events)
    assert detail(client, key)["status"] == "interrupted"


def test_personal_read_can_be_resumed(client, queue):
    from test_personal_story import submit
    key = submit(client)
    assert stop(client, key, detail(client, key)["interrupt_id"]).json()["interrupting"]
    queue.pop()()
    job = detail(client, key)
    assert job["personal_read"] and job["status"] == "interrupted"
    assert client.post(f"/api/zentao/story/{key}/retry").status_code == 202
    queue.pop()()
    assert detail(client, key)["status"] == "tasks"


def test_interrupt_during_review_does_not_regenerate_drafts(client, queue, monkeypatch):
    from app.services import self_review
    from app.agent import loop
    key = assign(client)
    calls = []

    def stop_review(*args, **kwargs):
        running = detail(client, key)
        calls.append(running["status"])
        assert stop(client, key, running["interrupt_id"]).json()["interrupting"]
        raise TimeoutError("late error after stop")

    with monkeypatch.context() as mock:
        mock.setattr(self_review, "review", stop_review)
        queue.pop()()
    assert calls == ["reviewing"]
    assert detail(client, key)["status"] == "interrupted"
    with SessionLocal() as db:
        drafts = jobs.load(db, "admin", key).state["generated"]
        assert len(drafts) == 1
    monkeypatch.setattr(loop, "run_chat", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("repeated generation")))
    monkeypatch.setattr(chat.workers, "submit", lambda fn, *args: fn(*args))
    response = client.post("/api/chat/stream", json={"job_id": key, "card_action": {"type": "retry"}})
    assert response.status_code == 200 and '"type": "error"' not in response.text
    job = detail(client, key)
    assert job["status"] == "drafts"
    restored = next(c for m in job["messages"] for c in m["cards"] if c["type"] == "case_drafts")
    assert [item["draft_id"] for item in restored["items"]] == [drafts[0]["draft_id"]]


def test_stop_interrupts_backoff_and_does_not_cancel_next_call():
    import pytest
    from app.ai_platform import interrupts
    interrupts.register(-1)
    try:
        with interrupts.bind(-1):
            assert interrupts.request(-1)
            with pytest.raises(interrupts.Interrupted):
                interrupts.wait(0)
            with pytest.raises(interrupts.Interrupted):
                interrupts.seal()
        assert not interrupts.request(-1)
        interrupts.checkpoint()
    finally:
        interrupts.release(-1)
