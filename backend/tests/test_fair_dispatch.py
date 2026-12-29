"""Exercise the actual API and scheduler. Only worker completion is controlled."""
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.ai_platform import dispatch, scheduling
from app.db import SessionLocal
from app.models import GenerationJob, User
from app.services.auth import create_token
from test_core import add_tester, client
from test_delegate import URL, assign, queue

ADMIN = "/api/platform/scheduler"


def account():
    with SessionLocal() as db:
        user = User(username="fair_" + uuid4().hex[:12], password_hash="unused")
        add_tester(db, user)
        db.commit()
        return {"Authorization": "Bearer " + create_token(user)}


def submit(client, headers, priority=1):
    r = client.post(URL, headers=headers, json=dict(url="4482", request_id=uuid4().hex, priority=priority))
    assert r.status_code == 202, r.text
    return r.json()["job_id"]


def running(client):
    return {t["id"] for t in client.get(ADMIN).json()["tasks"] if t["status"] == "running"}


@pytest.fixture
def limits(client, queue):
    def save(**changes):
        config = client.get(ADMIN).json()["config"]
        result = client.put(ADMIN, json=dict(config, **changes))
        assert result.is_success, result.text
    yield save
    while queue:
        queue.pop(0)()
    with SessionLocal() as db:
        db.query(scheduling.Policy).delete()
        db.commit()


def test_ten_global_five_each_and_share_reclaimed(client, queue, limits):
    assert client.get(ADMIN).json()["config"]["global_limit"] == 10
    limits(borrowing_enabled=False)
    a, b, c = account(), account(), account()
    first = [submit(client, a) for _ in range(12)]
    assert running(client) == set(first[:5])
    second = [submit(client, b) for _ in range(6)]
    assert len(queue) == 10
    third = [submit(client, c) for _ in range(3)]
    for n, idx in enumerate((0, 4, 0)):
        queue.pop(idx)()
        assert third[n] in running(client) and len(queue) == 10
    # A and C now have three each, B four. When B releases one slot,
    # all three have equal load, and A has waited longest since its last turn.
    queue.pop(3)()
    assert first[5] in running(client) and second[5] not in running(client)


def test_account_round_robin_before_priority_and_no_static_reservations(client, queue, limits):
    limits(global_limit=1)
    a, b = account(), account()
    a1, a2, a3 = [submit(client, a, 1) for _ in range(3)]
    b1, b2 = [submit(client, b, 3) for _ in range(2)]
    for jid in (a1, b1, a2, b2, a3):
        assert running(client) == {jid}
        queue.pop(0)()
    limits(global_limit=3)
    for _ in range(4):
        submit(client, a)
    assert len(queue) == 3


def test_priority_aging_and_idempotency(client, queue, limits):
    limits(borrowing_enabled=False, user_limit=1, aging_minutes=1)
    first = assign(client)
    old = assign(client, priority=3)
    low = assign(client, priority=2)
    key = uuid4().hex
    normal = assign(client, priority=1, request_id=key)
    assert assign(client, request_id=key) == normal
    for p in (0, 4, False, "2"):
        assert client.post(URL, json=dict(url="4482", request_id=uuid4().hex, priority=p)).status_code == 422
    with SessionLocal() as db:
        ticket = db.query(dispatch.Ticket).filter_by(job_id=old).one()
        ticket.enqueued_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=4)
        db.commit()
    rows = {r["id"]: r for r in client.get(ADMIN).json()["tasks"]}
    assert rows[old]["priority"] == 3 and rows[old]["effective_priority"] == 0
    assert rows[old]["wait_seconds"] >= 240 and "个人" in rows[old]["reason"]
    for jid in (first, old, normal, low):
        assert running(client) == {jid}
        queue.pop(0)()


def test_queue_cap_atomic_and_per_account(client, queue, limits):
    limits(borrowing_enabled=False, user_limit=1, queue_limit=1)
    assign(client)
    assign(client)
    with SessionLocal() as db:
        before = db.query(GenerationJob).count()
    response = client.post(URL, json=dict(url="4482", request_id=uuid4().hex))
    assert response.status_code == 429
    with SessionLocal() as db:
        assert db.query(GenerationJob).count() == before
    assert submit(client, account()) in running(client)


def test_personal_generation_also_respects_global_capacity(client, queue, limits, monkeypatch):
    from test_jobs import story_fixture
    from app.services import jobs
    from app.ai_platform.workforce import Assignment

    limits(global_limit=1)
    assigned = submit(client, account())
    jid = story_fixture()
    from app.api import chat
    submitted = chat.workers.submit
    def check_queue(fn, *args):
        assert fn != chat.process, "personal work bypasses the shared queue"
        return submitted(fn, *args)
    monkeypatch.setattr(chat.workers, "submit", check_queue)
    res = client.post("/api/chat/stream", json={"job_id": jid})
    assert "排队" in res.text and len(queue) == 1 and running(client) == {assigned}
    queue.pop()()
    assert running(client) == {jid}
    def done(db, job, emit):
        job.status = "completed"
        db.commit()
    monkeypatch.setattr(jobs, "execute", done)
    queue.pop()()
    with SessionLocal() as db:
        assert db.get(Assignment, jid) is None
        assert db.get(GenerationJob, jid).status == "completed"


def test_queued_continuation_has_interactive_priority(client, queue, limits):
    from test_jobs import story_fixture
    from app.services import jobs
    from app.ai_platform.workforce import list_workers
    limits(global_limit=1)
    assign(client)
    normal = assign(client)
    jid = story_fixture()
    with SessionLocal() as db:
        job = db.get(GenerationJob, jid)
        wid = list_workers(db, "admin")[0]["id"]
        job.state["library_id"] = 1
        job.state["delegation"] = dict(employee="kasiqa", worker_id=wid, note="", sources=[])
        jobs.save(job)
        db.commit()
    res = client.post("/api/chat/stream", json={"job_id":jid})
    assert "排队" in res.text
    queued = {t["id"]: t for t in client.get(ADMIN).json()["tasks"] if t["status"] == "queued"}
    assert queued[jid]["priority"] == 0 and queued[normal]["priority"] == 1
    queue.pop(0)()
    assert running(client) == {jid}


def test_live_questions_wait_at_p0_and_disconnect_releases(client, queue, limits):
    limits(global_limit=1)
    assign(client)
    regular = assign(client)
    live = dispatch.reserve_question("admin", "kasiqa")
    try:
        assert not live.ready.is_set()
        task, = [t for t in client.get(ADMIN).json()["tasks"] if t["stage"] == "question"]
        assert task["priority"] == 0 and task["status"] == "queued"
        queue.pop()()
        assert live.ready.is_set() and not queue
        waiting = dispatch.reserve_question("admin", "kasiqa")
        waiting.close()
        assert not waiting.ready.is_set()
    finally:
        live.close()
    assert running(client) == {regular}
    live.close()
    assert len(queue) == 1


def test_multiple_roles_share_user_capacity(client, queue, limits, monkeypatch):
    from app.ai_platform import workforce
    from app.services import jobs
    limits(borrowing_enabled=False, user_limit=1)
    assign(client)
    monkeypatch.setitem(workforce.DEFAULTS, 'product', ('产品助手', 2))
    def run(ticket, events):
        with SessionLocal() as db:
            db.get(GenerationJob,ticket.job_id).status = "completed"
            db.commit()
    monkeypatch.setitem(dispatch._handlers, "product", run)
    with SessionLocal() as db:
        job = jobs.create(db, "admin", "另一个角色", "analysis", [])
        job.state["delegation"] = {"employee":"product"}
        dispatch.enqueue(db, job)
        db.commit()
    dispatch.pump()
    assert len(queue) == 1 and job.id not in running(client)
    queue.pop()()
    assert running(client) == {job.id}


def test_queued_question_stream_and_private_body(client, queue, limits, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from app.api import chat

    limits(global_limit=1)
    assign(client)
    normal = assign(client)
    waiting = Event()
    reserve = dispatch.reserve_question

    def reserve_and_notify(*args):
        live = reserve(*args)
        waiting.set()
        return live

    def answer(*args, **kwargs):
        yield {"type": "token", "text": "answer-stream"}

    monkeypatch.setattr(dispatch, "reserve_question", reserve_and_notify)
    monkeypatch.setattr(chat, "run_chat", answer)
    with ThreadPoolExecutor(1) as pool:
        result = pool.submit(client.post, "/api/chat/stream", json={"message": "ask-secret-refund"})
        try:
            assert waiting.wait(5)
            body = client.get(ADMIN).json()
            assert "ask-secret-refund" not in str(body)
            assert any(t["stage"] == "question" and t["status"] == "queued" for t in body["tasks"])
        finally:
            queue.pop(0)()
        assert "answer-stream" in result.result(10).text
    assert running(client) == {normal}


def test_parallel_queue_limit_does_not_over_admit(client, queue, limits):
    from concurrent.futures import ThreadPoolExecutor

    limits(global_limit=1, queue_limit=2)
    assign(client)
    actor = account()
    def send(_):
        return client.post(URL, headers=actor, json=dict(url="4482", request_id=uuid4().hex)).status_code
    with ThreadPoolExecutor(max_workers=6) as pool:
        statuses = list(pool.map(send, range(6)))
    assert sorted(statuses) == [202, 202, 429, 429, 429, 429]
    assert client.get(ADMIN).json()["summary"]["queued"] == 2


def test_question_cancelled_before_first_byte_releases_capacity(client, queue, limits):
    import asyncio
    from app.api import chat
    from app.schemas import ChatRequest
    from starlette.requests import ClientDisconnect

    limits(global_limit=1)
    with SessionLocal() as db:
        user = db.query(User).filter_by(username="admin").one()
        stream = chat.chat_stream(ChatRequest(message="我有哪些场次用例"), user, db)
    assert len(running(client)) == 1

    async def broken_send(_):
        raise OSError("disconnected before headers")

    async def disconnect():
        with pytest.raises((ClientDisconnect, OSError)):
            await stream({"type":"http","asgi":{"spec_version":"2.4"}}, None, broken_send)

    try:
        asyncio.run(disconnect())
        assert not running(client)
    finally:
        for q in list(dispatch._questions.values()):
            q.close()
