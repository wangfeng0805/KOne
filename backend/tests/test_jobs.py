"""Exercise the production API against test_core's temporary data directory."""
import json
import pytest

from test_core import client, _fake_external


def turn(client, **payload):
    res = client.post("/api/chat/stream", json=payload)
    assert res.status_code == 200, res.text
    events = [json.loads(line[5:]) for line in res.text.splitlines() if line.startswith("data:")]
    assert not [e for e in events if e["type"] == "error"], events
    return events[0]["job_id"], [e["card"] for e in events if e["type"] == "card"]


def test_workflow(client, monkeypatch):
    from app.agent import loop

    def fake_chat(*args, **kwargs):
        yield {"type": "card", "card": {"type": "case_drafts", "items": [
            {"draft_id": "d1", "title": "仅本批", "steps": [{"step": "提交", "expected": "成功"}],
             "point_ids": ["T01"]}]}}

    ids = []
    for name in ("批次甲", "批次乙"):
        aid = client.post("/api/attachments", files={"file": (name+".txt", name+"允许上传图片")}).json()["id"]
        jid, cards = turn(client, new_job=True, attachment_ids=[aid], session_id="same")
        assert cards[0]["attachment_ids"] == [aid]
        ids.append(jid)
    assert ids[0] != ids[1]
    _, cards = turn(client, job_id=jid, card_action={"type": "confirm_generation", "hierarchy": {"product": "测试"}})
    assert cards[0]["type"] == "coverage" and "批次乙" in cards[0]["items"][0]["point"]
    monkeypatch.setattr(loop, "run_chat", fake_chat)
    _, cards = turn(client, job_id=jid, card_action={"type": "confirm_coverage", "items": cards[0]["items"]})
    stored = client.get("/api/jobs/"+jid).json()
    assert stored["status"] == "drafts"
    drafts = next(c for c in cards if c["type"] == "case_drafts")["items"]
    data = {"job_id": jid, "drafts": drafts}
    first = client.post("/api/drafts/accept", json=data).json()["created"]
    assert len(first) == 1
    assert client.post("/api/drafts/accept", json=data).json()["created"] == []
    assert client.get("/api/jobs/"+jid).json()["status"] == "completed"
    assert client.post("/api/drafts/accept", json=dict(data, job_id=ids[0])).status_code == 409


def test_story_confirmation(client, monkeypatch):
    from app.config import settings
    from app.services import external_docs
    monkeypatch.setattr(external_docs, "_transport", _fake_external())
    monkeypatch.setattr(settings, "ZENTAO_BASE_URL", "https://lengliwh.chandao.net/")
    for k, v in {"ZENTAO_ACCOUNT":"qa", "ZENTAO_PASSWORD":"pwd", "YUQUE_TOKEN":"yq-token",
                 "FEISHU_APP_ID":"cli","FEISHU_APP_SECRET":"sec","FIGMA_TOKEN":"bad"}.items():
        monkeypatch.setattr(settings, k, v)
    r = client.post("/api/zentao/story", json={"url":"https://lengliwh.chandao.net/execution-storyView-4853-2.html"}).json()
    jid = r["job_id"]
    assert client.get("/api/jobs/"+jid).json()["status"] == "tasks"
    req = dict(base_url=r["base_url"], job_id=jid, story_id=4853, task_ids=[12340])
    assert client.post("/api/zentao/tasks",json=dict(req,task_ids=[9999])).status_code == 409
    response = client.post("/api/zentao/tasks",json=req).json()
    _, cards = turn(client,job_id=jid,attachment_ids=r["attachment_ids"]+response["attachment_ids"])
    assert cards[0]["meta"]["requirement_ids"] == "#4853"
    assert cards[0]["attachment_ids"] == r["attachment_ids"]+response["attachment_ids"]


def test_task_discovery_waits_for_confirmation(monkeypatch):
    from app.services.zentao import ZentaoClient
    from types import SimpleNamespace
    client = object.__new__(ZentaoClient)
    client.base = "https://example.org/"
    client.session_param = {}
    client.client = SimpleNamespace(get=lambda *a, **kw: SimpleNamespace(text="task-view-12340.html"))
    monkeypatch.setattr(client, "get_task", lambda tid: pytest.fail("task fetched before confirmation"))
    assert client._scrape_task_ids(4853)[0]["id"] == 12340

def test_retry_keeps_finished_points_and_discard(client, monkeypatch):
    from app.agent import loop
    from app.services import jobs
    from app.db import SessionLocal
    from app.api.chat import recover_interrupted

    jid, _ = turn(client, new_job=True, message="上传图片")
    monkeypatch.setattr(jobs, "build_coverage", lambda *a: [
        dict(id=key, dimension="功能", point=key, selected=True, action="新增")
        for key in ("T01", "T02")])
    _, cards = turn(client, job_id=jid, card_action={"type": "confirm_generation"})
    calls = []

    def partial(*args, **kwargs):
        calls.append(args[2])
        key = "T01" if len(calls) == 1 else "T02"
        yield {"type": "card", "card": {"type": "case_drafts", "items": [
            dict(title=key, point_ids=[key], steps=[{"step": "提交", "expected": "成功"}])]}}
    monkeypatch.setattr(loop, "run_chat", partial)
    response = client.post("/api/chat/stream", json={"job_id": jid, "card_action": {
        "type": "confirm_coverage", "items": cards[0]["items"]}})
    assert "T02" in response.text
    assert client.get("/api/jobs/"+jid).json()["retryable"]
    with SessionLocal() as db:
        job = jobs.load(db, "admin", jid)
        job.status = "generating"
        db.commit()
        recover_interrupted(db)
    _, cards = turn(client, job_id=jid, card_action={"type": "retry"})
    assert "T01" not in calls[-1]
    assert len(cards[0]["items"]) == 2
    for draft in cards[0]["items"]:
        assert client.post(f"/api/jobs/{jid}/discard", json={"draft_id":draft["draft_id"]}).is_success
    assert client.get("/api/jobs/"+jid).json()["status"] == "completed"


def test_text_requirement_survives_scope_confirmation(monkeypatch):
    from app.services import coverage
    assert "10MB" in str(coverage._sources(None,"admin",[],{"selected_scopes":["文件大小"]},"只允许10MB"))
