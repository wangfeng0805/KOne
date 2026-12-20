"""The submitter chooses the model route, never the worker that frees a slot."""
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from app.ai_platform import dispatch
from app.ai_platform.model_mode import current_mode, use_mode
from app.api import chat
from app.config import settings
from app.db import SessionLocal
from app.models import GenerationJob
from app.schemas import ChatRequest
from app.services import jobs, ollama
from test_core import client
from test_delegate import URL, detail, queue
from test_matrix_batches import payload, response, seed


def test_queue_pins_each_request_across_recovery_and_retry(client, queue, monkeypatch):
    seen = []
    run = dispatch._handlers["kasiqa"]

    def handler(ticket, events):
        seen.append((ticket.job_id, current_mode()))
        run(ticket, events)

    monkeypatch.setitem(dispatch._handlers, "kasiqa", handler)
    first = client.post(URL, json={"url": "4482", "request_id": uuid4().hex},
                        headers={"X-AI-Mode": "cloud"}).json()["job_id"]
    worker = detail(client, first)["worker_id"]
    request = {"url": "4482", "request_id": uuid4().hex, "worker_id": worker}
    response = client.post(URL, json=request, headers={"X-AI-Mode": "local"})
    assert response.status_code == 202
    second = response.json()["job_id"]
    assert detail(client, second)["status"] == "queued"
    # A repeated submission in another mode must not mutate a pending ticket.
    again = client.post(URL, json=request, headers={"X-AI-Mode": "cloud"})
    assert again.json()["job_id"] == second
    queue.clear()
    with SessionLocal() as db:
        chat.recover_interrupted(db)
    dispatch.pump()
    assert client.post(f"{URL}/{first}/retry", headers={"X-AI-Mode": "hybrid"}).status_code == 202
    with ThreadPoolExecutor(1) as pool:
        initial = pool.submit(current_mode).result()
        while queue:
            pool.submit(queue.pop(0)).result()
            assert pool.submit(current_mode).result() == initial
    assert seen == [(second, "local"), (first, "hybrid")]


def test_legacy_ticket_does_not_inherit_pumping_users_mode(client, queue, monkeypatch):
    seen = []
    monkeypatch.setitem(dispatch._handlers, "kasiqa", lambda *_: seen.append(current_mode()))
    with SessionLocal() as db:
        job = jobs.create(db, "admin", "历史测试", "analysis", [])
        job.state["ai_mode"] = "cloud"
        with use_mode("local"):
            dispatch.enqueue(db, job, personal_role="kasiqa")
        # Only the request context decides the mode. Simulate an old row by removing it.
        assert job.state.pop("ai_mode") == "local"
        jobs.save(job)
        db.commit()
        jid = job.id
    with use_mode("local"):
        dispatch.pump()
        queue.pop()()
        assert current_mode() == "local"
    with SessionLocal() as db:
        db.get(GenerationJob, jid).status = "completed"
        db.commit()
    assert seen == ["cloud"]


def test_stream_resumes_in_reserved_mode_across_contexts(client, monkeypatch):
    def reply(*args, **kwargs):
        yield {"type": "token", "text": current_mode()}
        yield {"type": "token", "text": current_mode()}

    monkeypatch.setattr(chat, "run_chat", reply)
    with use_mode("local"):
        live = dispatch.reserve_question("admin", "kasiqa")
        stream = chat.conversation("admin", ChatRequest(message="测试"), live)
    try:
        with use_mode("cloud"):
            one = next(stream)
            assert current_mode() == "cloud"
        with ThreadPoolExecutor(1) as pool:
            two = pool.submit(next, stream).result()
        assert [one["text"], two["text"]] == ["local", "local"]
    finally:
        stream.close()
        live.close()


def test_personal_batches_follow_submission_and_explicit_resume(client, monkeypatch):
    pending, seen = [], []

    def cloud(**kwargs):
        seen.append(("cloud", current_mode()))
        return response(kwargs)

    def local(packet):
        seen.append(("local", current_mode()))
        return {"message": {"content": response(packet).choices[0].message.content}}

    monkeypatch.setattr(settings, "EMBED_PROVIDER", "off")
    monkeypatch.setattr(ollama, "_send", local)
    url, card = seed(client, monkeypatch, create=cloud)
    seen.clear()  # Only inspect batches submitted after the initial coverage card.
    monkeypatch.setattr(settings, "LOCAL_CHAT_MODEL", "fixture-local")
    monkeypatch.setattr(chat.workers, "submit", lambda fn, *args: pending.append(lambda: fn(*args)))
    result = client.post(url, json=payload(card), headers={"X-AI-Mode": "local"})
    assert result.status_code == 202
    with use_mode("cloud"):
        pending.pop()()
        pending.pop()()
    run = result.json()["analysis"]["run_id"]
    assert client.post(url + "/pause", json={"run_id": run}).is_success
    pending.pop()()
    paused = client.get(url).json()
    assert paused["analysis"]["status"] == "paused"
    result = client.post(url, json=payload(paused), headers={"X-AI-Mode": "cloud"})
    assert result.status_code == 202
    with use_mode("local"):
        pending.pop()()
    assert client.get(url).json()["analysis"]["status"] == "completed"
    assert seen == [("local", "local"), ("local", "local"), ("cloud", "cloud")]
