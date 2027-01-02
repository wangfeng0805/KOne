"""关联任务：慢请求、单项异常、取消、重试及重启的持久化边界。"""
from collections import Counter
from pathlib import Path
from threading import Event
from time import monotonic, sleep

import httpx
import pytest

from app.config import settings
from app.db import SessionLocal
from app.services import jobs, external_docs
from app.services.zentao import ZentaoClient
from test_core import client


@pytest.fixture
def batch(client, monkeypatch):
    monkeypatch.setattr(settings, "ZENTAO_BASE_URL", "https://example.chandao.net/")
    monkeypatch.setattr(settings, "ZENTAO_ACCOUNT", "test")
    monkeypatch.setattr(external_docs, "_transport", httpx.MockTransport(lambda req: pytest.fail("unexpected request")))
    monkeypatch.setattr(settings, "ZENTAO_PASSWORD", "test")
    monkeypatch.setattr(ZentaoClient, "login", lambda self: None)
    ids = list(range(4443, 4431, -1))
    monkeypatch.setattr(ZentaoClient, "get_story", lambda self, sid, eid: self._story_out(
        dict(id=sid, title="对接", spec="需求", files=[dict(id=1, title="手册.docx", size=10600000)]),
        "", "", [self._task_brief(dict(id=i, name="开发")) for i in ids]))
    story = client.post("/api/zentao/story", json={"url": "1225"}).json()
    return dict(base_url=story["base_url"], job_id=story["job_id"], story_id=1225,
                task_ids=ids, background=True)


API = "/api/zentao/tasks"


def poll(client, batch, until=lambda r: r["status"] != "running"):
    deadline = monotonic() + 6
    while monotonic() < deadline:
        response = client.get(API + "/" + batch["job_id"])
        assert response.status_code == 200
        data = response.json()
        if until(data["task_read"]):
            return data
        sleep(.03)
    pytest.fail("读取进度未按期更新")


def test_partial_read_retry_only_failed(client, batch, monkeypatch):
    calls = Counter()
    gate = Event()

    def task(self, tid):
        calls[tid] += 1
        if tid == 4443:
            assert gate.wait(6)
        if tid == 4441 and calls[tid] == 1:
            raise ValueError("DO_NOT_SHOW_RESPONSE")
        return dict(id=tid, name="开发", desc="正文", files=[dict(id=52, title="设计.pdf", size=120)])

    monkeypatch.setattr(ZentaoClient, "get_task", task)
    url = API + "/" + batch["job_id"]
    assert client.get(url).status_code == 404
    assert client.post(API, json=dict(batch, task_ids=[999])).status_code == 409
    try:
        start = client.post(API, json=batch)
        assert start.status_code == 202
        run = start.json()["task_read"]["run_id"]
        live = poll(client, batch, lambda r: r["completed"] >= 3)["task_read"]
        assert live["status"] == "running" and live["total"] == 12
        assert live["items"][0]["status"] == "running"
        assert any("#4443" in e["label"] for e in live["process"])
        assert "DO_NOT_SHOW" not in str(live) and "正文" not in str(live)
        restored = client.get("/api/jobs/" + batch["job_id"]).json()["messages"][0]["cards"][0]
        assert restored["_phase"] == "reading" and len(restored["taskSources"]) >= 3
        assert client.post(API, json=batch).status_code == 409
        assert client.get("/api/jobs/" + batch["job_id"] + "/deletion").status_code == 409
        assert client.post(url + "/cancel", json={"run_id": "0"*32}).status_code == 409
        with SessionLocal() as db, pytest.raises(Exception) as exc:
            jobs.load(db, "different-user", batch["job_id"])
        assert exc.value.status_code == 404
    finally:
        gate.set()
    first = poll(client, batch)
    card = first["review"]
    assert first["task_read"]["status"] == "partial" and card["_phase"] == "done"
    assert [s["task_id"] for s in card["taskSources"]] == batch["task_ids"]
    assert len(card["attachment_ids"]) == 12 and "DO_NOT_SHOW" not in str(card)
    assert card["sources"][0]["files"][0]["status"] == "pending"
    retry = dict(batch, retry=True, run_id=run, task_ids=[4441])
    assert client.post(API, json=dict(retry, task_ids=[4443])).status_code == 409
    assert client.post(API, json=dict(retry, run_id="0"*32)).status_code == 409
    assert client.post(API, json=retry).status_code == 202
    result = poll(client, batch)
    assert result["task_read"]["status"] == "done"
    assert result["task_read"]["completed"] == 12
    assert calls == Counter(batch["task_ids"] + [4441])
    saved = result["review"]
    assert len(saved["taskSources"]) == 12 and len(set(saved["attachment_ids"])) == 13
    assert set(card["attachment_ids"]) < set(saved["attachment_ids"])
    assert sum(len(s["files"]) for s in saved["taskSources"]) == 1


@pytest.mark.parametrize("mode", ["cancel", "timeout", "single", "restart"])
def test_stopped_requests_cannot_write_late(client, batch, monkeypatch, mode):
    from app.services import zentao_task_read as reader
    gate = Event()
    late = Event()
    batch["task_ids"] = [4443, 4442]

    def task(self, tid):
        if tid == 4442 and not gate.is_set():
            gate.wait(5)
            late.set()
            return dict(id=tid, name="迟到的旧结果")
        return dict(id=tid, name="开发")

    monkeypatch.setattr(ZentaoClient, "get_task", task)
    if mode in ("single", "timeout"):
        monkeypatch.setattr(reader, "TASK_SECONDS" if mode == "single" else "BATCH_SECONDS", .65)
    try:
        run = client.post(API, json=batch).json()["task_read"]["run_id"]
        poll(client, batch, lambda r: r["completed"] == 1)
        if mode == "cancel":
            assert client.post(API + "/" + batch["job_id"] + "/cancel", json={"run_id": run}).status_code == 200
        if mode == "restart":
            with SessionLocal() as db:
                reader.recover(db)
                db.commit()
        data = poll(client, batch)
        assert data["task_read"]["status"] == dict(cancel="cancelled", timeout="timeout",
                                                   single="partial", restart="interrupted")[mode]
        assert len(data["review"]["attachment_ids"]) == 2
        monkeypatch.setattr(ZentaoClient, "get_task", lambda self, tid: dict(id=tid, name="重试"))
        assert client.post(API, json=dict(batch, retry=True, run_id=run, task_ids=[4442])).status_code == 202
        assert poll(client, batch)["task_read"]["status"] == "done"
    finally:
        gate.set()
    assert late.wait(1)
    saved = poll(client, batch)["review"]
    assert "重试" in saved["taskSources"][1]["title"]
    assert "迟到" not in str(saved) and len(saved["attachment_ids"]) == 3


def test_save_failure_and_shared_document(client, batch, monkeypatch):
    fetched = []
    link = "https://www.yuque.com/team/book/page"
    monkeypatch.setattr(external_docs, "fetch_yuque", lambda url, user: fetched.append(url) or
                        dict(title="共享设计", text="范围"))
    monkeypatch.setattr(ZentaoClient, "get_task", lambda self, tid: dict(id=tid, name="开发", desc=link))
    discarded = []
    original = external_docs.save_source

    def save(*args, **kwargs):
        att = original(*args, **kwargs)
        if "#4442 " in kwargs["title"]:
            discarded.append(Path(att.stored_path))
            raise RuntimeError("DO_NOT_SHOW")
        return att

    monkeypatch.setattr(external_docs, "save_source", save)
    batch.update(task_ids=[4443, 4442, 4441])
    assert client.post(API, json=batch).status_code == 202
    data = poll(client, batch)
    assert data["task_read"]["status"] == "partial" and "DO_NOT_SHOW" not in str(data)
    assert fetched == [link]
    assert len(discarded) == 1 and not discarded[0].exists()
    assert len(data["review"]["attachment_ids"]) == 4
    monkeypatch.setattr(external_docs, "save_source", original)
    retry = dict(batch, task_ids=[4442], run_id=data["task_read"]["run_id"], retry=True)
    assert client.post(API, json=retry).status_code == 202
    card = poll(client, batch)["review"]
    rows = [s for s in card["taskSources"] if s["source_type"] == "yuque"]
    assert len(rows) == 1 and len(rows[0]["parents"]) == 3
    assert fetched == [link] and len(card["attachment_ids"]) == 5


def test_cancel_while_site_is_loading_and_resume_only_stopped(client, batch, monkeypatch):
    def login(self):
        self.on_loading(5)
        pytest.fail("cancel must stop the backoff")

    monkeypatch.setattr(ZentaoClient, "login", login)
    batch.update(task_ids=[4443, 4442])
    start = client.post(API, json=batch).json()["task_read"]
    assert "连接禅道" in start["detail"]
    data = poll(client, batch, lambda r: "站点正在加载" in r.get("detail", ""))
    assert "站点正在加载" in data["task_read"]["process"][0]["detail"]
    run = start["run_id"]
    cancelled = client.post(API + "/" + batch["job_id"] + "/cancel", json={"run_id": run}).json()
    assert all(item["status"] == "stopped" for item in cancelled["task_read"]["items"])
    monkeypatch.setattr(ZentaoClient, "login", lambda self: None)
    monkeypatch.setattr(ZentaoClient, "get_task", lambda self, tid: dict(id=tid, name="开发"))
    assert client.post(API, json=dict(batch, retry=True, run_id=run)).status_code == 202
    assert poll(client, batch)["task_read"]["status"] == "done"


def test_retry_multiple_excludes_successful_tasks(client, batch, monkeypatch):
    calls = Counter()
    def task(self, tid):
        calls[tid] += 1
        if tid in (4443, 4441) and calls[tid] == 1:
            raise ValueError("bad response")
        return dict(id=tid, name="开发")
    monkeypatch.setattr(ZentaoClient, "get_task", task)
    batch.update(task_ids=[4443, 4442, 4442, 4441])
    run = client.post(API, json=batch).json()["task_read"]["run_id"]
    result = poll(client, batch)
    assert result["task_read"]["total"] == 3 and result["task_read"]["status"] == "partial"
    assert client.post(API, json=dict(batch, retry=True, run_id=run)).status_code == 409
    assert client.post(API, json=dict(batch, retry=True, run_id=run, task_ids=[4443, 4441])).status_code == 202
    result = poll(client, batch)
    assert result["task_read"]["status"] == "done" and len(result["review"]["taskSources"]) == 3
    assert calls == Counter({4443: 2, 4442: 1, 4441: 2})


def test_late_network_thread_counts_against_concurrency_limit(client, batch, monkeypatch):
    from app.services import zentao_task_read as reader
    from threading import Lock

    gate = Event()
    monkeypatch.setattr(reader, "TASK_SECONDS", 1.0)
    lock = Lock()
    active = peak = 0

    def task(self, tid):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        try:
            if tid in (4443, 4442, 4441):
                gate.wait(6)
            return dict(id=tid, name="开发")
        finally:
            with lock:
                active -= 1

    monkeypatch.setattr(ZentaoClient, "get_task", task)
    batch.update(task_ids=batch["task_ids"][:6])
    assert client.post(API, json=batch).status_code == 202
    try:
        poll(client, batch, lambda r: all(i["status"] == "running" for i in r["items"][3:]))
        assert active == 3
    finally:
        gate.set()
    data = poll(client, batch)
    assert peak == 3
    assert [item["status"] for item in data["task_read"]["items"]] == ["error"] * 3 + ["ok"] * 3


def test_inline_image_download_time_cannot_consume_task_body(client, batch, monkeypatch):
    from app.services import zentao_task_read as reader
    attempts = []
    def image(request):
        attempts.append(request.extensions["timeout"]["read"])
        sleep(.12)
        raise httpx.ReadTimeout("DO_NOT_SHOW")
    monkeypatch.setattr(external_docs, "_transport", httpx.MockTransport(image))
    monkeypatch.setattr(reader, "IMAGE_SECONDS", .09)
    monkeypatch.setattr(reader, "TASK_SECONDS", 1.2)
    monkeypatch.setattr(ZentaoClient, "get_task", lambda self, tid: dict(
        id=tid, name="开发", desc="已有需求正文" + ("<img src='file-read-33.png'><img src='file-read-44.png'>" if tid == 4443 else "")))
    batch.update(task_ids=[4443, 4442])
    assert client.post(API, json=batch).status_code == 202
    result = poll(client, batch)
    rows = result["review"]["taskSources"]
    assert len(attempts) == 1 and 0 < attempts[0] <= .09
    assert len(rows) == 2 and all(r["attachment_id"] and r["status"] == "ok" for r in rows)
    assert "部分正文图片未读全" in rows[0]["message"] and not rows[1]["message"]
    assert any("部分正文图片未读全" in row["detail"] and row["status"] == "warning"
               for row in result["task_read"]["process"])
    assert "DO_NOT_SHOW" not in str(result)
