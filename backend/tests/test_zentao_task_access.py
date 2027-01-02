"""R-MAT-22 / R-WF-01. Real API guards, isolated ZenTao traffic and model calls."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from threading import Event
from time import monotonic, sleep

from app.agent import loop
from app.api import chat
from app.config import settings
from app.db import SessionLocal
from app.models import DraftReceipt, Profile, User
from app.services import external_docs, zentao_task_read
from app.services.auth import create_token
from app.services.zentao import ZentaoClient, ZentaoError
from test_core import add_tester, client
from test_delegate import assign, detail, queue
from test_jobs import turn
from test_zentao_task_read import API, batch, poll


def _story(client, job_id):
    return next(card for message in detail(client, job_id)["messages"] for card in message["cards"]
                if card["type"] == "zentao_story")


def _set_roles(uid, roles):
    with SessionLocal() as db:
        db.get(Profile, uid).jobs = roles
        db.commit()


def test_owner_and_live_qa_role_required_for_progress_cancel_and_retry(client, batch, monkeypatch):
    with SessionLocal() as db:
        owner = User(username="zt_task_owner", password_hash="unused")
        add_tester(db, owner)
        db.commit()
        uid = owner.id
        headers = {"Authorization": "Bearer " + create_token(owner)}
    response = client.post("/api/zentao/story", json={"url": "1225"}, headers=headers)
    assert response.status_code == 200
    body = dict(batch, job_id=response.json()["job_id"], task_ids=[4443])
    url = API + "/" + body["job_id"]
    gate, active = Event(), Event()
    calls = []

    def read(self, tid):
        calls.append(tid)
        active.set()
        assert gate.wait(8)
        return dict(id=tid, story=1225, name="开发")

    monkeypatch.setattr(ZentaoClient, "get_task", read)
    # Another QA-capable user (even the platform admin) cannot control this job.
    assert client.post(API, json=body).status_code == 404
    _set_roles(uid, ["PM"])
    assert client.post(API, json=body, headers=headers).status_code == 403
    _set_roles(uid, ["QA"])
    assert not calls
    try:
        started = client.post(API, json=body, headers=headers)
        assert started.status_code == 202 and active.wait(4)
        run_id = started.json()["task_read"]["run_id"]
        run = dict(run_id=run_id)
        progress = client.get(url, headers=headers)
        assert progress.status_code == 200 and "no-store" in progress.headers["Cache-Control"]
        assert progress.json()["task_read"]["status"] == "running"
        assert "review" not in progress.json()
        for request_headers, roles, expected in [({}, ["QA"], 404), (headers, ["PM"], 403)]:
            _set_roles(uid, roles)
            for result in (client.get(url, headers=request_headers),
                           client.post(url + "/cancel", json=run, headers=request_headers)):
                assert result.status_code == expected
                assert run_id not in result.text and "4443" not in result.text
        _set_roles(uid, ["QA"])
        cancelled = client.post(url + "/cancel", json=run, headers=headers)
        assert cancelled.status_code == 200 and cancelled.json()["task_read"]["status"] == "cancelled"
    finally:
        gate.set()
    retry = dict(body, retry=True, **run)
    assert client.post(API, json=retry).status_code == 404
    _set_roles(uid, ["PM"])
    assert client.post(API, json=retry, headers=headers).status_code == 403
    _set_roles(uid, ["QA"])
    assert calls == [4443]
    with monkeypatch.context() as auth:
        auth.setitem(client.headers, "Authorization", headers["Authorization"])
        assert poll(client, body)["task_read"]["run_id"] == run_id
        assert client.post(API, json=retry).status_code == 202
        assert poll(client, body)["task_read"]["status"] == "done"
    assert calls == [4443, 4443]


def test_running_read_blocks_changes_and_model_dispatch(client, batch, monkeypatch):
    jid = batch["job_id"]
    card = _story(client, jid)
    key = card["sources"][0]["files"][0]["key"]
    gate = Event()
    work = []

    def read(self, tid):
        assert gate.wait(8)
        return dict(id=tid, name="开发")

    def unexpected(*args, **kwargs):
        work.append("unexpected")
        raise AssertionError("Reading tasks must not dispatch a model or new material read")

    monkeypatch.setattr(ZentaoClient, "get_task", read)
    monkeypatch.setattr(external_docs, "fetch_link", unexpected)
    monkeypatch.setattr(chat.dispatch, "pump", unexpected)
    monkeypatch.setattr(loop, "run_chat", unexpected)
    batch["task_ids"] = [4443]
    try:
        assert client.post(API, json=batch).status_code == 202
        poll(client, batch, lambda r: r["items"][0]["status"] == "running")
        for url, data in [
            (API, batch),
            (f"/api/jobs/{jid}/review-files", dict(pending=[key], selected=[], skip_rest=True)),
            ("/api/documents/read", dict(job_id=jid, url="https://www.yuque.com/team/book/page")),
            ("/api/chat/stream", dict(job_id=jid)),
        ]:
            response = client.post(url, json=data)
            assert response.status_code == 409 and "正在读取关联任务" in response.text
        assert not work
        current = _story(client, jid)
        assert current["_phase"] == "reading" and current["sources"] == card["sources"]
    finally:
        gate.set()
    assert poll(client, batch)["review"]["sources"] == card["sources"]
    assert detail(client, jid)["status"] == "tasks" and not work


def test_capacity_rejection_does_not_consume_confirmation(client, batch, monkeypatch):
    jid = batch["job_id"]
    original = _story(client, jid)
    calls = []

    def login(self):
        calls.append("login")

    monkeypatch.setattr(ZentaoClient, "login", login)
    monkeypatch.setattr(ZentaoClient, "get_task", lambda self, tid: dict(id=tid, name="开发"))
    with ExitStack() as full:
        for _ in range(zentao_task_read._MAX_BATCHES):
            assert zentao_task_read._slots.acquire(timeout=2)
            full.callback(zentao_task_read._slots.release)
        assert client.post(API, json=batch).status_code == 429
    assert not calls and _story(client, jid) == original
    assert client.get(API + "/" + jid).status_code == 404
    assert client.post(API, json=dict(batch, task_ids=[4443])).status_code == 202
    assert poll(client, batch)["task_read"]["status"] == "done"
    assert calls == ["login"]


def test_delegated_21_requires_selection_and_accepts_only_20_of_this_story(client, queue, monkeypatch):
    ids = list(range(4432, 4453))
    calls = []
    monkeypatch.setattr(ZentaoClient, "get_story", lambda self, sid, eid: self._story_out(
        dict(id=sid, title="对接", spec="需求"), "", "", [dict(id=i, name="开发") for i in ids]))

    def read(self, tid):
        calls.append(tid)
        if tid == 4433:
            return dict(id=tid, story={"id": 999}, name="跨需求资料", desc="不得保存的正文")
        return dict(id=tid, story=1225, name="开发")

    monkeypatch.setattr(ZentaoClient, "get_task", read)
    jid = assign(client, url="1225")
    queue.pop()()
    assert detail(client, jid)["status"] == "tasks" and _story(client, jid)["_phase"] == "confirm"
    body = dict(base_url=settings.ZENTAO_BASE_URL, job_id=jid, story_id=1225, task_ids=ids[:20], background=True)
    for change, code in [(dict(task_ids=[]), 400), (dict(task_ids=ids), 422),
                         (dict(story_id=999), 409), (dict(task_ids=[999]), 409)]:
        assert client.post(API, json=dict(body, **change)).status_code == code
    assert not calls
    assert client.post(API, json=body).status_code == 202
    result = poll(client, body)
    assert Counter(calls) == Counter(ids[:20])
    assert result["task_read"]["completed"] == 20 and result["task_read"]["status"] == "partial"
    assert [s["task_id"] for s in result["review"]["taskSources"] if s["status"] == "failed"] == [4433]
    assert "跨需求资料" not in str(result) and "不得保存的正文" not in str(result)
    retry = dict(body, run_id=result["task_read"]["run_id"], retry=True, task_ids=[ids[-1]])
    assert client.post(API, json=retry).status_code == 409
    assert ids[-1] not in calls


def test_delegated_failure_waits_for_retry_and_explicit_analysis(client, queue, monkeypatch):
    calls, models = [], []
    slow = Event()
    monkeypatch.setattr(ZentaoClient, "get_story", lambda self, sid, eid: self._story_out(
        dict(id=sid, title="查看场次", spec="展示可用场次"), "", "", [dict(id=i, name="开发") for i in (4443, 4442)]))

    def read(self, tid):
        calls.append(tid)
        if tid == 4443:
            assert slow.wait(8)
        if tid == 4442 and calls.count(tid) == 1:
            raise ZentaoError("禅道读取超时，请稍后重试")
        return dict(id=tid, story=1225, name="开发", desc="展示可用场次")

    def analyze(*args, **kwargs):
        models.append(kwargs["card_action"]["type"])
        yield dict(type="card", card=dict(type="decision_card", hierarchy={"product": "场次"}, meta={},
                   questions=[dict(id="q", question="包含失效场次吗？", options=["是", "否"])]))

    monkeypatch.setattr(ZentaoClient, "get_task", read)
    monkeypatch.setattr(loop, "run_chat", analyze)
    jid = assign(client, url="1225")
    with ThreadPoolExecutor(1) as pool:
        intake = pool.submit(queue.pop())
        try:
            deadline = monotonic() + 5
            while True:
                response = client.get(f"/api/jobs/{jid}/process")
                assert response.status_code == 200
                rows = response.json()["running_process"]
                if any("#4442" in row["label"] and row["status"] == "error" for row in rows):
                    break
                assert monotonic() < deadline, rows
                sleep(.03)
            assert any("#4443" in row["label"] and row["status"] == "running" for row in rows)
            assert "超时" in response.text and "展示可用场次" not in response.text
        finally:
            slow.set()
        intake.result(timeout=5)
    before = detail(client, jid)
    assert before["status"] == "tasks" and before["delegation"]["reason"]
    assert not models and not queue
    card = _story(client, jid)
    assert card["task_read"]["status"] == "partial"
    prior = card["taskSources"][0]["attachment_id"]
    retry = dict(base_url=card["base_url"], job_id=jid, story_id=1225, task_ids=[4442],
                 background=True, retry=True, run_id=card["task_read"]["run_id"])
    assert client.post(API, json=retry).status_code == 202
    done = poll(client, retry)
    assert done["task_read"]["status"] == "done"
    assert prior and done["review"]["taskSources"][0]["attachment_id"] == prior
    assert Counter(calls) == Counter([4443, 4442, 4442])
    after = detail(client, jid)
    assert after["status"] == "tasks" and not models and not queue
    assert after["delegation"]["include_tasks"] and after["delegation"]["sources"] == []
    monkeypatch.setattr(chat.workers, "submit", lambda fn, *args: fn(*args))
    turn(client, job_id=jid)
    assert models == ["analyze"] and detail(client, jid)["status"] == "decision"
    assert client.post(API, json=dict(retry, run_id=done["task_read"]["run_id"])).status_code == 409
    assert poll(client, retry)["task_read"] == done["task_read"]
    with SessionLocal() as db:
        assert not db.query(DraftReceipt).filter_by(job_id=jid).count()


def test_delegated_unreadable_inline_image_keeps_body_for_review(client, queue, monkeypatch):
    monkeypatch.setattr(ZentaoClient, "get_story", lambda self, sid, eid: self._story_out(
        dict(id=sid, title="查看场次", spec="展示可用场次"), "", "", [dict(id=4442, name="开发")]))
    monkeypatch.setattr(ZentaoClient, "get_task", lambda self, tid: dict(
        id=tid, story=1225, name="开发", desc="已读正文<img src='file-read-23.png'>"))
    monkeypatch.setattr(ZentaoClient, "download_file", lambda *args: None)
    jid = assign(client, url="1225")
    queue.pop()()
    job = detail(client, jid)
    assert job["status"] == "tasks" and "部分正文图片未读全" in str(job["messages"][-1]["text"])
    source = _story(client, jid)["taskSources"][0]
    assert source["status"] == "ok" and source["attachment_id"] and source["missing_images"] == 1
