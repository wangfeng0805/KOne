"""Exercise the real task and admin APIs on the isolated SQLite fixture."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.ai_platform import gateway
from app.ai_platform.records import Run
from app.api import zentao
from app.db import SessionLocal
from app.models import GenerationJob, User
from app.services.auth import create_token
from test_core import add_tester, client
from test_jobs import story_fixture, turn

BASE = "/api/platform/traces"


def _member():
    with SessionLocal() as db:
        user = User(username="qa_" + uuid4().hex, password_hash="unused")
        add_tester(db, user)
        db.commit()
        return {"Authorization": "Bearer " + create_token(user)}


def _model(**params):
    if params.get("temperature"):
        raise TimeoutError("token=DoNotRecordThisValue")
    return NS(choices=[NS(message=NS(content='{"points":["允许取消"]}', reasoning_content="private thoughts"),
                          finish_reason="stop")], usage=NS(prompt_tokens=40, completion_tokens=20))


def _call(job_id):
    llm = NS(chat=NS(completions=NS(create=_model)))
    messages = [{"role":"user", "content":"查订单 password=DoNotRecordThisValue"}]
    with gateway.track("admin", job_id):
        gateway.complete(llm, "kasiqa.coverage", messages=messages)
        with pytest.raises(TimeoutError):
            gateway.complete(llm, "kasiqa.coverage", messages=messages, temperature=0.5)


def test_admin_only_search_and_model_snapshots(client):
    key, other = story_fixture("按票取消"), story_fixture("关联资料")
    _call(key)
    auth = _member()
    assert client.get(BASE, headers=auth).status_code == 403
    assert client.get(BASE + "/" + key, headers=auth).status_code == 403
    assert client.put(BASE + "/retention", headers=auth, json={"days":1}).status_code == 403
    assert client.get(BASE, params={"story_id":"448"}).json()["total"] == 0
    assert client.get(BASE, params={"story_id":"#4482","actor":"nobody"}).json()["total"] == 0
    assert client.get(BASE, params={"start":"2026-01-01","end":"2025-01-01"}).status_code == 422
    rows = client.get(BASE, params={"story_id":"#4482","actor":"admin"}).json()["items"]
    assert {key, other}.issubset({r["job_id"] for r in rows})
    row = next(r for r in rows if r["job_id"] == key)
    assert row["calls"] == 2 and row["errors"] >= 1
    timeline = client.get(BASE+"/"+key)
    assert timeline.headers["cache-control"] == "no-store"
    assert "查订单" not in timeline.text
    events = [e for e in timeline.json()["events"] if e["kind"] == "model"]
    assert {e["status"] for e in events} == {"ok", "error"}
    for e in events:
        assert e["prompt"] and e["code_version"] and e["model"]
        suffix = "/events/" + e["id"]
        assert client.get(BASE + "/" + other + suffix).status_code == 404
        url = BASE + "/" + key + suffix
        assert client.get(url, headers=auth).status_code == 403
        resp = client.get(url)
        assert resp.status_code == 200 and "DoNotRecordThisValue" not in resp.text
        assert "private thoughts" not in resp.text and "查订单" in resp.text
        assert ("允许取消" if e["status"] == "ok" else "TimeoutError") in resp.text
    assert "查订单" not in client.get("/api/platform/metrics").text
    assert "查订单" not in client.get("/api/jobs/"+key).text


def test_detail_expires_but_jobs_and_metrics_survive(client):
    from app.ai_platform.tracing import TraceEvent
    key = story_fixture()
    _call(key)
    with SessionLocal() as db:
        old = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=3)
        db.query(TraceEvent).filter_by(job_id=key).update({"created_at":old})
        db.commit()
    assert client.put(BASE+"/retention",json={"days":0}).status_code == 422
    assert client.put(BASE+"/retention",json={"days":91}).status_code == 422
    try:
        assert client.put(BASE+"/retention",json={"days":2}).json()["days"] == 2
        with SessionLocal() as db:
            assert not db.query(TraceEvent).filter_by(job_id=key).count()
            assert db.get(GenerationJob, key)
            assert db.query(Run).filter_by(trace=key).count() == 2
        events = client.get(BASE+"/"+key).json()["events"]
        assert len([e for e in events if e["kind"]=="model" and not e["has_detail"]]) == 2
    finally:
        client.put(BASE+"/retention",json={"days":30})


def test_manual_stages_and_confirmation(client):
    key = story_fixture("允许取消预约")
    turn(client,job_id=key)
    turn(client,job_id=key,card_action={"type":"confirm_generation","hierarchy":{"product":"预约服务"}})
    events = client.get(BASE+"/"+key).json()["events"]
    details = [client.get(BASE+"/"+key+"/events/"+e["id"]).json()["detail"]
               for e in events if e["has_detail"]]
    assert any("confirmed" in d for d in details)
    assert any("coverage" in d for d in details)
    assert any("decision_card" in d for d in details)
    assert any("允许取消预约" in str(d) for d in details)


def test_failed_read_is_searchable_without_creating_a_conversation(client, monkeypatch):
    def fail(*args):
        raise HTTPException(502, "upstream failed password=DoNotRecordThisValue")
    monkeypatch.setattr(zentao, "story_info", lambda url: {"story_id":932167})
    monkeypatch.setattr(zentao, "fetch_story", fail)
    before = len(client.get("/api/jobs").json())
    assert client.post("/api/zentao/story", json={"url":"https://example.test/story-view-932167.html"}).status_code == 502
    r = client.get(BASE, params={"story_id":932167}).json()["items"][0]
    assert r["status"] == "failed" and r["errors"] == 1
    assert len(client.get("/api/jobs").json()) == before
    assert "DoNotRecordThisValue" not in client.get(BASE+"/"+r["job_id"]).text


def test_hybrid_fallback_with_same_job(client,monkeypatch):
    from app.services import ollama
    from app.config import settings
    from app.ai_platform.model_mode import use_mode
    key = story_fixture()
    def offline(**kwargs):
        raise ollama.LocalModelError("offline")
    monkeypatch.setattr(settings, "LOCAL_CHAT_MODEL", "fixture-local")
    monkeypatch.setattr(ollama, "complete", offline)
    llm = NS(chat=NS(completions=NS(create=_model)))
    with gateway.track("admin", key), use_mode("hybrid"):
        gateway.complete(llm, "kasiqa.coverage", messages=[{"role":"user","content":"票价校验"}])
    events = client.get(BASE+"/"+key).json()["events"]
    assert [e["status"] for e in events] == ["error", "warning", "ok"]
    assert "云端" in events[1]["label"]
    payloads = [client.get(BASE+"/"+key+"/events/"+e["id"]).json()["detail"] for e in events]
    assert payloads[0]["route"] == "本地模型" and payloads[-1]["route"] == "云端模型"


def test_story_deletion_removes_recorded_payloads(client):
    from app.ai_platform.tracing import TraceEvent
    key = story_fixture()
    _call(key)
    assert client.get(BASE+"/"+key).json()["events"]
    result = client.get("/api/jobs/"+key+"/deletion").json()
    res = client.request("DELETE","/api/jobs/"+key,json={"version":result["version"],"delete_cases":False})
    assert res.status_code == 200, res.text
    assert client.get(BASE+"/"+key).status_code == 404
    with SessionLocal() as db:
        assert db.query(TraceEvent).filter_by(job_id=key).count()==0


def test_linked_question_only_and_visible_reply(client,monkeypatch):
    from app.api import chat
    from app.ai_platform.tracing import TraceEvent
    def fake(*a, **kw):
        yield {"type":"token","text":"请按"}
        yield {"type":"token","text":"票退款"}
    monkeypatch.setattr(chat,"run_chat",fake)
    key=story_fixture()
    for jid in (None,key):
        resp=client.post("/api/chat/stream",json={"job_id":jid,"message":"查退款 password=MASKME",
                         "card_action":{"type":"question"}})
        assert resp.status_code==200 and "票退款" in resp.text
    with SessionLocal() as db:
        events=db.query(TraceEvent).filter_by(label="需求内追问").all()
        assert len(events)==1 and events[0].job_id==key
        assert "MASKME" not in str(events[0].detail)
        assert events[0].detail["response"]=="请按票退款"


def test_task_read_failure_traced_and_non_destructive(client,monkeypatch):
    key=story_fixture()
    with SessionLocal() as db:
        job=db.get(GenerationJob,key)
        card=job.state["messages"][0]["cards"][0]
        url=card["base_url"]
        card["tasks"]=[{"id":20202}]
        from app.services import jobs
        jobs.save(job)
        db.commit()
    def fail(*args):
        raise HTTPException(502,"读取异常")
    monkeypatch.setattr(zentao,"fetch_tasks",fail)
    resp=client.post("/api/zentao/tasks",json={"base_url":url,"story_id":4482,"job_id":key,"task_ids":[20202]})
    assert resp.status_code==502
    events = client.get(BASE+"/"+key).json()["events"]
    assert events[-1]["status"]=="error"
    assert client.get("/api/jobs/"+key).json()["status"]=="tasks"


def test_error_locations_show_code_references_without_exception_bodies(client):
    job_id = story_fixture()
    _call(job_id)
    error = next(e for e in client.get(BASE+"/"+job_id).json()["events"] if e["status"]=="error")
    response=client.get(BASE+"/"+job_id+"/events/"+error["id"])
    locations=response.json()["detail"]["error"]["locations"]
    assert any("ai_platform/gateway.py:" in frame for frame in locations)
    assert "/Users/" not in response.text and "DoNotRecordThisValue" not in response.text
