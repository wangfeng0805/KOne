"""Only server-selected sample material may inform the design steps in this job."""
import json
from types import SimpleNamespace

import pytest

from test_core import client, _fake_external
from test_jobs import turn, story_turn, story_fixture


@pytest.mark.parametrize("sources", [[], ["code"], ["knowledge"], ["code", "knowledge"], ["no_database"]])
def test_design_inputs_are_scoped_to_this_job(client, monkeypatch, sources):
    from app.agent import loop
    from app.services import coverage

    messages, matrix_requests = [], []
    samples = [s for s in sources if s != "no_database"]
    if "no_database" in sources:
        monkeypatch.setattr(coverage.advice, "compare", lambda *a, **kw: pytest.fail("unexpected case matching"))

    def chat(*args, **kwargs):
        assert kwargs["card_action"].get("_database", True) == ("no_database" not in sources)
        messages.append(args[2])
        if kwargs["card_action"]["type"] == "confirm_generation":
            yield {"type": "card", "card": {"type": "case_drafts", "items": [
                dict(title="退票", steps=[dict(step="申请退款", expected="按票退款")], point_ids=["T01"])]}}

    def extract(*args, **kwargs):
        matrix_requests.append(json.loads(kwargs["messages"][-1]["content"]))
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='{"points":[]}'))])

    monkeypatch.setattr(loop, "run_chat", chat)
    monkeypatch.setattr(coverage.llm, "chat_client", lambda: object())
    monkeypatch.setattr(coverage.gateway, "complete", extract)
    original = "顾客可以按票申请退款"
    jid, cards = story_turn(client, message=original, design_sources=sources)
    refs = cards[0].get("design_references", [])
    assert [r["source"] for r in refs] == samples
    assert all(r["mock"] and "退款" in r["title"] for r in refs)
    assert len(cards[0]["attachment_ids"]) == 1
    # A later client payload must not change the saved selection or inject fake citations.
    _, cards = turn(client, job_id=jid, design_sources=[],
                    card_action=dict(type="confirm_generation", design_references=["任意文本"]))
    data = matrix_requests[0]
    assert [r["text"] for r in data["sources"]] == [original]
    points = cards[0]["items"]
    assert all("模拟" not in p["source"] for p in points)
    _, drafts = turn(client, job_id=jid, card_action=dict(type="confirm_coverage", items=points))
    assert drafts[0]["type"] == "case_drafts"
    assert len(messages) == 2
    for prompt in [*messages, data.get("design_guidance", "")]:
        assert ("模拟" in prompt) == bool(samples)
        assert "任意文本" not in prompt
        for r in refs:
            assert r["summary"] in prompt
    saved = client.get("/api/jobs/" + jid).json()
    assert saved.get("design_sources", []) == sources
    assert saved["title"] == "#4482 " + original
    assert saved["messages"][0]["text"] == saved["title"]


def test_attachment_selection_and_invalid_source(client):
    aid = client.post("/api/attachments", files={"file": ("设计.txt", "停车场入场时匹配车牌")}).json()["id"]
    jid, cards = story_turn(client, message="停车场入场规则", attachment_ids=[aid], design_sources=["code"])
    assert "停车" in cards[0]["design_references"][0]["title"]
    assert client.get("/api/jobs/" + jid).json()["design_sources"] == ["code"]
    _, clean = story_turn(client, message="允许入场")
    assert not clean[0].get("design_references")
    result = client.post("/api/chat/stream", json=dict(new_job=True, message="入场", design_sources=["other"]))
    assert result.status_code == 422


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
    _, cards = turn(client, job_id=jid, attachment_ids=story["attachment_ids"], design_sources=["code"])
    assert [r["source"] for r in cards[0]["design_references"]] == ["code"]
    assert client.get("/api/jobs/" + jid).json()["design_sources"] == ["code"]


def test_retry_uses_original_mock_and_prioritizes_business_content(client, monkeypatch):
    from app.agent import loop
    from app.services import design_assist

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
    monkeypatch.setattr(design_assist, "retrieve", lambda *a: pytest.fail("retrieved twice"))
    _, cards = turn(client, job_id=jid, design_sources=["code"], card_action={"type": "retry"})
    assert attempts[0] == attempts[1]
    ref = cards[0]["design_references"][0]
    assert ref["source"] == "knowledge" and "停车" in ref["title"]
