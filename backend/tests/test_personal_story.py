"""首页「自己测试」只把读取工作交给共享队列，均使用临时库和模拟禅道。"""
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from app.ai_platform import dispatch
from app.ai_platform.model_mode import current_mode
from app.ai_platform.records import Profile
from app.ai_platform.workforce import Assignment
from app.api import chat
from app.db import SessionLocal
from app.models import GenerationJob, TraceEvent, User
from app.services import yuque_agent
from app.services.auth import create_token
from app.services.zentao import ZentaoClient, ZentaoError
from test_core import add_tester, client
from test_delegate import assign, detail, queue
from test_fair_dispatch import limits


URL = "/api/zentao/story"


def submit(client, *, headers=None, **options):
    payload = dict({"url": "4482", "request_id": uuid4().hex}, **options)
    response = client.post(URL, json=payload, headers=headers)
    assert response.status_code == 202, response.text
    assert set(response.json()) == {"job_id", "status"}
    return response.json()["job_id"]


def test_personal_story_waits_for_confirmation_and_preserves_manual_reads(client, queue, monkeypatch):
    reads = []
    progress = []

    def story(self, sid, eid):
        reads.append(sid)
        if sid == 4482:
            assert client.get(f"/api/jobs/{jid}/process").json()["running_process"][0]["status"] == "running"
            running = client.get("/api/platform/work-report").json()["kasiqa"]["running"]
            progress.extend(t for t in running if t["id"] == jid)
        return self._story_out(dict(id=sid, title="查看场次", spec="显示数据"), "场次", "",
                               [dict(id=88, name="研发")])

    monkeypatch.setattr(ZentaoClient, "get_story", story)
    monkeypatch.setattr(ZentaoClient, "get_task", lambda *args: reads.append("task"))
    jid = submit(client, note="检查查询", design_sources=["knowledge"], library_id=1)
    assert not reads and len(queue) == 1
    assert detail(client, jid)["status"] == "reading"
    queue.pop()()
    data = detail(client, jid)
    assert reads == [4482] and not queue
    assert progress[0]["status"] == "reading" and progress[0]["run_seconds"] >= 0
    assert data["messages"][-1]["process"][-1]["status"] == "ok"
    assert "需求已读取，请确认资料" in data["messages"][-1]["text"]
    assert data["status"] == "tasks" and data["library_id"] == 1
    assert not data["delegated"] and not data["delegation"] and not data["worker_id"]
    assert data["design_sources"] == ["knowledge"]
    card, = [card for msg in data["messages"] for card in msg["cards"]]
    assert card["type"] == "zentao_story" and card["home_note"] == "检查查询"
    assert card["_phase"] == "confirm" and card["_taskChecked"] == [88] and not card["taskSources"]
    with SessionLocal() as db:
        assert db.query(TraceEvent).filter_by(job_id=jid, kind="stage").one().status == "ok"
        assert db.get(Assignment, jid) is None
        assert db.query(dispatch.Ticket).filter_by(job_id=jid).count() == 0
    manual = client.post(URL, json={"url": "4483"})
    assert manual.status_code == 200 and manual.json()["story"]["id"] == 4483
    assert reads == [4482, 4483] and not queue


def test_shared_capacity_recovery_mode_and_reader(client, queue, limits, monkeypatch):
    limits(global_limit=1, queue_limit=1)
    delegated = assign(client)
    headers = {"X-Kasiqa-Reader": "tab-a", "X-AI-Mode": "local"}
    key = uuid4().hex
    jid = submit(client, request_id=key, headers=headers)
    assert len(queue) == 1 and detail(client, jid)["status"] == "queued"
    assert submit(client, request_id=key, headers={"X-AI-Mode": "cloud"}) == jid
    rejected = uuid4().hex
    with SessionLocal() as db:
        before = db.query(GenerationJob).count()
    assert client.post(URL, json=dict(url="99", request_id=rejected)).status_code == 429
    with SessionLocal() as db:
        assert before == db.query(GenerationJob).count()
        queue.clear()
        chat.recover_interrupted(db)
    dispatch.pump()
    assert detail(client, delegated)["status"] == "failed"
    assert detail(client, jid)["status"] == "reading"
    observed = []
    original = ZentaoClient.get_story

    def read(*args):
        observed.append((current_mode(), yuque_agent.reader_id()))
        return original(*args)

    monkeypatch.setattr(ZentaoClient, "get_story", read)
    queue.pop()()
    assert observed == [("local", "tab-a")]
    assert detail(client, jid)["status"] == "tasks"
    assert submit(client, request_id=rejected, url="99") != jid


def test_incomplete_documents_flag_attention_without_exposing_source_in_progress(client, queue, monkeypatch):
    monkeypatch.setattr(ZentaoClient, "get_story", lambda self, sid, eid: self._story_out(
        dict(id=sid, title="资料样例", spec="https://example.invalid/private-doc"), "场次", "", []))
    jid = submit(client)
    queue.pop()()
    job = detail(client, jid)
    final = job["messages"][-1]
    assert job["status"] == "tasks" and final["cards"][0]["sources"][-1]["status"] == "skipped"
    assert "1 项资料未读完整" in final["text"]
    assert final["process"][-1]["status"] == "warning"
    assert "private-doc" not in str(final["process"])
    assert "private-doc" not in final["text"]
    with SessionLocal() as db:
        event = db.query(TraceEvent).filter_by(job_id=jid, kind="stage").one()
        assert event.status == "warning" and "private-doc" not in event.summary


def test_finish_out_of_order_returns_results_to_each_personal_job(client, queue, limits):
    limits(global_limit=2)
    first, second, third = [submit(client, url=sid, note=f"核对 {sid}") for sid in ("51", "52", "53")]
    assert len(queue) == 2 and detail(client, third)["status"] == "queued"
    queue.pop(1)()
    assert detail(client, third)["status"] == "reading"
    queue.pop(1)()
    assert detail(client, first)["status"] == "reading"
    queue.pop(0)()
    for number, jid in enumerate((first, second, third), 51):
        job = detail(client, jid)
        assert job["status"] == "tasks" and not job["delegated"]
        card = job["messages"][-1]["cards"][0]
        assert card["story"]["id"] == number and card["home_note"] == f"核对 {number}"


def test_parallel_submissions_and_deleted_requests(client, queue):
    key = uuid4().hex
    with ThreadPoolExecutor(4) as pool:
        ids = list(pool.map(lambda _: submit(client, request_id=key), range(4)))
    assert len(set(ids)) == 1 and len(queue) == 1
    for changes in ({"url": "4483"}, {"note": "另一项任务"}, {"design_sources": ["knowledge"]}):
        assert client.post(URL, json=dict({"url": "4482", "request_id": key}, **changes)).status_code == 409
    queue.pop()()
    assert submit(client, request_id=key) == ids[0] and not queue
    path = "/api/jobs/" + ids[0]
    version = client.get(path + "/deletion").json()["version"]
    assert client.request("DELETE", path, json={"version": version}).is_success
    assert client.post(URL, json=dict(url="4482", request_id=key)).status_code == 409
    assert not queue


def test_read_retry_is_personal_and_keeps_job(client, queue, monkeypatch):
    def fail(*args):
        raise ZentaoError("上游错误详情")

    jid = submit(client, note="测试重试")
    retry = f"{URL}/{jid}/retry"
    assert client.post(retry).status_code == 409
    with monkeypatch.context() as patch:
        patch.setattr(ZentaoClient, "get_story", fail)
        queue.pop()()
    failed = detail(client, jid)
    with SessionLocal() as db:
        event = db.query(TraceEvent).filter_by(job_id=jid, kind="error").one()
        assert event.story_id == "4482"
    assert failed["status"] == "failed" and failed["retryable"] and failed["personal_read"]
    assert "上游错误详情" not in str(failed)
    proc = failed["messages"][-1]["process"]
    assert any("story-view-4482.html" in e.get("detail", "") for e in proc if e["label"] == "读取禅道需求和关联资料")
    assert any("story-view-4482.html" in e.get("detail", "") for e in proc if e["label"] == "禅道需求读取失败")
    assert client.post(f"/api/zentao/delegate/{jid}/retry").status_code == 409
    retried = client.post(retry)
    assert retried.status_code == 202 and retried.json() == dict(job_id=jid, status="reading")
    assert client.post(retry).status_code == 409
    queue.pop()()
    done = detail(client, jid)
    assert done["status"] == "tasks" and not done["personal_read"]
    assert done["messages"][-1]["cards"][0]["home_note"] == "测试重试"
    assert done["messages"][-1]["cards"][0]["_phase"] == "done"
    assert client.post(retry).status_code == 409


def test_read_restart_does_not_run_stale_callback(client, queue):
    jid = submit(client)
    old = queue.pop()
    with SessionLocal() as db:
        chat.recover_interrupted(db)
    assert detail(client, jid)["status"] == "failed"
    assert client.post(f"{URL}/{jid}/retry").status_code == 202
    old()
    assert detail(client, jid)["status"] == "reading"
    queue.pop()()
    assert detail(client, jid)["status"] == "tasks"


def test_revalidate_account_before_reading_and_restrict_retry(client, queue, monkeypatch):
    with SessionLocal() as db:
        user = User(username="self_" + uuid4().hex[:12], password_hash="unused")
        add_tester(db, user)
        db.commit()
        auth = {"Authorization": "Bearer " + create_token(user)}
    key = uuid4().hex
    jid = submit(client, request_id=key, headers=auth)
    assert client.get("/api/jobs/" + jid).status_code == 404
    with SessionLocal() as db:
        db.merge(Profile(user_id=user.id, jobs=["PM"]))
        db.commit()
    reads = []
    monkeypatch.setattr(ZentaoClient, "get_story", lambda *args: reads.append(1))
    queue.pop()()
    assert not reads
    with SessionLocal() as db:
        assert db.get(GenerationJob, jid).status == "failed"
    assert client.post(URL, json=dict(url="99", request_id=key), headers=auth).status_code == 403
    assert client.post(f"{URL}/{jid}/retry", headers=auth).status_code == 403
    assert client.post(f"{URL}/{jid}/retry").status_code == 404
    assert not queue


def test_invalid_personal_submission_never_starts(client, queue):
    for changes, status in (({"library_id": 999999}, 404), ({"note": "字" * 4001}, 422),
                            ({"url": "1" * 2050}, 422), ({"note": "备注\x00"}, 422),
                            ({"request_id": ""}, 422), ({"url": "BUG-2"}, 400)):
        payload = dict({"url": "4482", "request_id": uuid4().hex}, **changes)
        assert client.post(URL, json=payload).status_code == status
    assert not queue
