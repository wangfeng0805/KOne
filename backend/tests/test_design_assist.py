"""Personal design hints use only active, authorized knowledge passages."""
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from test_core import client, _fake_external
from test_enterprise import offline
from test_home_shelf import account
from test_jobs import checked_coverage, turn, story_turn, story_fixture
from test_knowledge_acl import PROJECT, grant
from app.ai_platform import gateway
from app.db import SessionLocal
from app.models import GenerationJob
from app.services import design_assist, enterprise, jobs


def publish(text, **kwargs):
    with SessionLocal() as db:
        fields = dict(library_id=1, url=f"https://example.invalid/{uuid4().hex}", source="feishu",
                      folder="辅助设计", product="", module="", project="", version="", allow_ai=True)
        source = enterprise.Source(**(fields | kwargs))
        enterprise.promote_text(db, source, "产品业务说明", text, "admin")
        db.commit()
        return source.id


def decision(client, jid):
    data = client.get("/api/jobs/" + jid).json()
    return next(c for m in data["messages"] for c in m["cards"] if c["type"] == "decision_card")


@pytest.mark.parametrize("sources", [[], ["knowledge"], ["knowledge", "no_database"], ["no_database"]])
def test_design_inputs_are_scoped_to_this_job(client, monkeypatch, sources):
    from app.agent import loop
    from app.services import coverage

    messages, matrix_requests = [], []
    rule = "顾客按票申请退款时应核对通道手续费"
    publish(rule)
    evidence = []
    if "no_database" in sources:
        monkeypatch.setattr(coverage.advice, "compare", lambda *a, **kw: pytest.fail("unexpected case matching"))

    def chat(*args, **kwargs):
        evidence.append(list(gateway.current_evidence()))
        assert kwargs["card_action"].get("_database", True) == ("no_database" not in sources)
        messages.append(args[2])
        if kwargs["card_action"]["type"] == "confirm_generation":
            yield {"type": "card", "card": {"type": "case_drafts", "items": [
                dict(title="退票", steps=[dict(step="申请退款", expected="按票退款")], point_ids=["T01"])]}}

    def extract(*args, **kwargs):
        evidence.append(list(kwargs.get("citations", ())))
        matrix_requests.append(json.loads(kwargs["messages"][-1]["content"]))
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='{"points":[]}'))])

    monkeypatch.setattr(loop, "run_chat", chat)
    monkeypatch.setattr(coverage.llm, "chat_client", lambda: object())
    monkeypatch.setattr(coverage.gateway, "complete", extract)
    original = "顾客可以按票申请退款"
    jid, cards = story_turn(client, message=original, design_sources=sources)
    refs = cards[0].get("design_references", [])
    assert ("design_references" in cards[0]) == ("knowledge" in sources)
    if "knowledge" in sources:
        assert any(rule in r["summary"] for r in refs)
        assert all(r["source"] == "knowledge" and not r["mock"] and r["id"].startswith("ek:") for r in refs)
        assert refs == decision(client, jid)["design_references"]
        with SessionLocal() as db:
            assert rule not in str(db.get(GenerationJob, jid).state)
    assert len(cards[0]["attachment_ids"]) == 1
    # A later client payload must not change the saved selection or inject fake citations.
    _, cards = turn(client, job_id=jid, design_sources=[],
                    card_action=dict(type="confirm_generation", design_references=["任意文本"]))
    data = matrix_requests[0]
    assert [r["text"] for r in data["sources"]] == [original]
    points = cards[0]["items"]
    assert all(rule not in p["source"] for p in points)
    _, drafts = turn(client, job_id=jid, card_action=checked_coverage(client, cards[0]))
    assert drafts[0]["type"] == "case_drafts"
    assert len(messages) == 2
    assert evidence == [[r["id"] for r in refs]] * 3
    for prompt in [*messages, data.get("design_guidance", "")]:
        assert (rule in prompt) == ("knowledge" in sources)
        assert "任意文本" not in prompt
        for r in refs:
            assert r["summary"] in prompt and r["id"] in prompt
    saved = client.get("/api/jobs/" + jid).json()
    assert saved.get("design_sources", []) == sources
    assert saved["title"] == "#4482 " + original
    assert saved["messages"][0]["text"] == saved["title"]


def test_attachment_selection_and_invalid_source(client):
    publish("停车场入场时匹配车牌后四位")
    aid = client.post("/api/attachments", files={"file": ("设计.txt", "停车场入场时匹配车牌")}).json()["id"]
    jid, cards = story_turn(client, message="材料", attachment_ids=[aid], design_sources=["knowledge"])
    assert "后四位" in cards[0]["design_references"][0]["summary"]
    assert client.get("/api/jobs/" + jid).json()["design_sources"] == ["knowledge"]
    _, clean = story_turn(client, message="允许入场")
    assert not clean[0].get("design_references")
    result = client.post("/api/chat/stream", json=dict(new_job=True, message="入场", design_sources=["other"]))
    assert result.status_code == 422
    for endpoint in ("/api/chat/stream", "/api/zentao/story"):
        res = client.post(endpoint, json=dict(url="4482", message="入场", design_sources=["knowledge","code"]))
        assert res.status_code == 422


def test_story_keeps_intake_selection_until_analysis(client, monkeypatch):
    from app.config import settings
    from app.services import external_docs
    monkeypatch.setattr(external_docs, "_transport", _fake_external())
    monkeypatch.setattr(settings, "ZENTAO_BASE_URL", "https://lengliwh.chandao.net/")
    for k, v in {"ZENTAO_ACCOUNT":"qa", "ZENTAO_PASSWORD":"pwd", "YUQUE_TOKEN":"yq-token",
                 "FEISHU_APP_ID":"cli","FEISHU_APP_SECRET":"sec","FIGMA_TOKEN":"bad"}.items():
        monkeypatch.setattr(settings, k, v)
    story = client.post("/api/zentao/story", json=dict(
        url="https://lengliwh.chandao.net/execution-storyView-4853-2.html", design_sources=["knowledge"])).json()
    jid = story["job_id"]
    assert client.get("/api/jobs/" + jid).json()["design_sources"] == ["knowledge"]
    _, cards = turn(client, job_id=jid, attachment_ids=story["attachment_ids"], design_sources=["no_database"])
    assert "design_references" not in cards[0]
    assert client.get("/api/jobs/" + jid).json()["design_sources"] == ["no_database"]


def test_personal_job_rechecks_qa_project_and_model_permissions(client, monkeypatch):
    _, uid = account(client, "assist_project_reader", "QA")
    text = "行李寄存超时核验"
    publish(text, project=PROJECT)
    job = SimpleNamespace(owner="assist_project_reader", title=text,
                          state=dict(message=text, library_id=1, design_sources=["knowledge"], project=PROJECT))
    with SessionLocal() as db:
        assert design_assist.match(db, job, []) == []
        revision = grant(client, uid)
        job.state["design_passage_ids"] = design_assist.match(db, job, [])
        assert [r["summary"] for r in design_assist.references(db, job)] == [text]
        monkeypatch.setattr(design_assist, "current_mode", lambda: "cloud")
        assert design_assist.references(db, job, for_model=True) == []
        job.state["delegation"] = {"sources": ["knowledge"]}
        assert design_assist.references(db, job) == []
        del job.state["delegation"]
        grant(client, uid, "answer", revision=revision)
        assert design_assist.references(db, job) == []


def test_retry_uses_pinned_revision_and_rechecks_authorization(client, monkeypatch):
    from app.agent import loop
    source_id = publish("停车场入场时检查车辆信息和车辆类别")

    aid = client.post("/api/attachments", files={"file": ("附件.txt", "停车场入场时检查车辆信息")}).json()["id"]
    attempts = []

    def simulate(*args, **kwargs):
        attempts.append(args[2])
        if len(attempts) == 1:
            raise RuntimeError("interrupted")
        return iter([])

    monkeypatch.setattr(loop, "run_chat", simulate)
    response = client.post("/api/chat/stream", json=dict(
        job_id=story_fixture("停车场入场规则"), attachment_ids=[aid], design_sources=["knowledge"]))
    jid = json.loads(response.text.splitlines()[0][5:])["job_id"]
    assert client.get("/api/jobs/" + jid).json()["status"] == "failed"
    assert "车辆类别" in attempts[0]
    with SessionLocal() as db:
        source = db.get(enterprise.Source, source_id)
        enterprise.promote_text(db, source, source.title, "停车场入场时检查车牌颜色", "admin")
        db.commit()
    monkeypatch.setattr(enterprise, "retrieve", lambda *a, **k: pytest.fail("retrieved twice"))
    _, cards = turn(client, job_id=jid, design_sources=[], card_action={"type": "retry"})
    assert "车辆类别" not in attempts[1] and "车牌颜色" not in attempts[1]
    assert cards[0]["design_references"] == []


def test_no_match_or_unapproved_content_never_falls_back_to_samples(client):
    topic = "冰场雪橇租借"
    publish(topic, allow_ai=False)
    publish(topic, product="另一产品")
    publish(topic, project="别的项目")
    publish(topic, knowledge_type="代码片段")
    jid, cards = story_turn(client, message=topic, design_sources=["knowledge"])
    assert cards[0]["design_references"] == decision(client, jid)["design_references"] == []


def test_readback_cannot_leak_revoked_or_legacy_references(client):
    rule = "礼券转赠须完成实名复核"
    sid = publish(rule)
    jid, cards = story_turn(client, message="礼券转赠", design_sources=["knowledge"])
    assert rule in str(cards)
    with SessionLocal() as db:
        db.get(enterprise.Source, sid).allow_ai = False
        db.commit()
    assert rule not in str(decision(client, jid))
    with SessionLocal() as db:
        job = db.get(GenerationJob, jid)
        mock = [dict(source="code", mock=True, summary="过时样例")]
        job.state.pop("design_passage_ids", None)
        job.state.update(design_sources=["knowledge", "code", "no_database"], design_references=mock)
        jobs.card_of(job, "decision_card")["design_references"] = mock
        jobs.save(job)
        db.commit()
    assert "design_references" not in decision(client, jid)
    assert client.get("/api/jobs/" + jid).json()["design_sources"] == ["no_database"]
