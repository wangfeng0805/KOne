"""同一组服务端方法只影响本轮分析，不能改变授权、资料或确认流程。"""
import json
from types import SimpleNamespace as NS
from uuid import uuid4

import pytest

from app.agent import loop
from app.agent.loop import run_chat
from app.ai_platform import gateway
from app.services import llm, user_memory
from app.services.work_skills import instructions, receipt
from test_core import client
from test_delegate import detail, queue
from test_home_documents import upload
from test_home_prd_job import PRD, URL as PRD_JOB, bucket
from test_jobs import story_fixture, turn
from test_product_stream import ASK, LEARN, QUESTION, STREAM, events, offline, source

SKILLS = ["clarify", "verify"]
CHAT = "/api/chat/stream"


@pytest.fixture
def calls(monkeypatch):
    sent = []

    def complete(client, key, **options):
        sent.append((key, options))
        answer = "转赠时限为三天 [1]"
        if options.get("response_format"):
            answer = json.dumps({"points": [], "answer": "核对转赠", "lines": [1]})
        tools = []
        if key == "kasiqa.generate":
            if options["messages"][-1]["role"] == "tool":
                name, args = "final_answer", dict(card_intent="case_drafts", answer="请审核草稿")
            else:
                case = dict(point_ids=["T01"], title="核对场次", steps=[dict(step="查看", expected="展示场次")])
                name, args = "propose_cases", dict(cases=[case])
            tools.append(NS(id="example", function=NS(name=name, arguments=json.dumps(args))))
        return NS(choices=[NS(message=NS(content=answer, tool_calls=tools))])

    monkeypatch.setattr(gateway, "complete", complete)
    monkeypatch.setattr(loop, "chat_client", lambda: object())
    monkeypatch.setattr(llm, "chat_client", lambda: object())
    monkeypatch.setattr(user_memory, "record_from_turn_async", lambda *a, **kw: None)
    return sent


def check_method(call, scene):
    key, options = call
    assert key == scene
    messages = options["messages"]
    assert messages[0]["role"] == "system"
    method = instructions(SKILLS)
    assert method and method in messages[0]["content"]
    assert all(method not in (m["content"] or "") for m in messages[1:])
    return messages


@pytest.mark.parametrize("url", [ASK, LEARN])
def test_product_methods_only_change_system_prompt(client, source, calls, url):
    selected = dict(QUESTION, skill_ids=SKILLS)
    result = events(client.post(url, json=selected, headers=STREAM))[-1]["result"]
    assert result["mode"] == "model" and result["methods"] == receipt(SKILLS, "model")
    messages = check_method(calls[-1], "product.answer")
    assert json.loads(messages[1]["content"])["question"] == QUESTION["question"]
    assert "tools" not in calls[-1][1]
    if url == LEARN:
        assert client.post(url, json=dict(selected, project="其他项目")).status_code == 422
    follow = client.post(url, json=dict(QUESTION, conversation=result["conversation"]))
    assert follow.is_success and "methods" not in follow.json()
    follow_messages = calls[-1][1]["messages"]
    assert follow_messages[0] != messages[0]
    assert json.loads(follow_messages[1]["content"])["previous_questions"] == [QUESTION["question"]]


def test_product_without_model_offers_steps_for_reference(client, source):
    response = client.post(ASK, json=dict(QUESTION, skill_ids=SKILLS))
    assert response.is_success, response.text
    result = response.json()
    assert result["mode"] == "extract"
    assert result["methods"] == receipt(SKILLS, "local")


def test_qa_method_does_not_grant_tools_or_carry_into_next_question(client, calls):
    payload = dict(message="退款失败后怎么定位？", session_id=uuid4().hex)
    reply = client.post(CHAT, json=dict(payload, skill_ids=SKILLS))
    assert reply.is_success and "转赠时限" in reply.text
    assert client.post(CHAT, json=payload).is_success
    assert calls[-1][1]["messages"][0] != calls[0][1]["messages"][0]
    assert calls[-1][1]["tools"] == calls[0][1]["tools"]
    assert check_method(calls[0], "kasiqa.chat")[-1]["content"] == payload["message"]
    assert client.post(CHAT, json=dict(message="编写用例", skill_ids=SKILLS)).status_code == 422


def test_selected_methods_follow_confirmed_job_into_coverage(client, calls):
    jid = story_fixture("支持转赠后核销")
    _, cards = turn(client, job_id=jid, message="核对余额", skill_ids=SKILLS)
    assert cards[0]["type"] == "decision_card" and detail(client, jid).get("skill_ids") == SKILLS
    messages = check_method(calls[-1], "kasiqa.analyze")
    assert "核对余额" in messages[-1]["content"] and "未确认测试点前禁止生成草稿" in messages[0]["content"]
    _, cards = turn(client, job_id=jid, card_action={"type": "confirm_generation"})
    assert cards[0]["type"] == "coverage"
    check_method(calls[-1], "kasiqa.coverage")


def test_job_follow_up_honors_explicit_empty_selection_without_modifying_the_job(client, calls):
    jid = story_fixture("支持转赠")
    turn(client, job_id=jid, message="检查转赠", skill_ids=SKILLS)
    follow = dict(job_id=jid, message="哪些规则还需确认？", card_action={"type": "question"})
    assert client.post(CHAT, json=follow).is_success
    selected = check_method(calls[-1], "kasiqa.chat")[0]
    assert client.post(CHAT, json=dict(follow, skill_ids=[])).is_success
    assert calls[-1][1]["messages"][0] != selected
    assert detail(client, jid)["skill_ids"] == SKILLS


@pytest.mark.parametrize("url", ["/api/zentao/story", "/api/zentao/delegate"])
def test_zentao_selection_survives_queue_while_retry_stays_idempotent(client, queue, calls, monkeypatch, url):
    monkeypatch.setattr(loop, "run_chat", run_chat)
    body = dict(url="4482", request_id=uuid4().hex, skill_ids=SKILLS, note="检查查询")
    response = client.post(url, json=body)
    assert response.status_code == 202, response.text
    jid = response.json()["job_id"]
    assert client.post(url, json=body).json()["job_id"] == jid
    assert client.post(url, json=dict(body, skill_ids=["plan"])).status_code == 409
    assert len(queue) == 1
    queue.pop()()
    data = detail(client, jid)
    assert data["skill_ids"] == SKILLS
    if url.endswith("/story"):
        assert data["status"] == "tasks" and not calls
        assert data["messages"][-1]["cards"][0]["home_note"] == body["note"]
    else:
        assert data["delegation"]["sources"] == [] and data["status"] == "drafts"
        check_method(next(c for c in calls if c[0] == "kasiqa.generate"), "kasiqa.generate")
        messages = check_method(calls[0], "kasiqa.analyze")
        assert "未授权历史用例库" in messages[0]["content"] and body["note"] in messages[-1]["content"]


def test_document_skill_honors_opt_in_and_original_question(client, calls):
    data = dict(skill_ids=json.dumps(SKILLS), question="核对转赠条件")
    local = upload(client, "PRD.md", PRD, **data).json()
    assert local["mode"] == "local" and not calls and local.get("methods")
    result = upload(client, "PRD.md", PRD, **data, use_model=True).json()
    assert result["mode"] == "model" and result["methods"] != local["methods"]
    messages = check_method(calls[-1], "product.answer")
    assert json.loads(messages[1]["content"])["question"] == data["question"]


def test_prd_upload_waits_for_confirmation_then_applies_method(client, bucket, calls):
    response = client.post(PRD_JOB, files={"file": ("PRD.md", PRD)}, data={"skill_ids": json.dumps(SKILLS)})
    assert response.status_code == 201, response.text
    jid = response.json()["job_id"]
    job = detail(client, jid)
    assert not calls and job["status"] == "tasks" and job.get("skill_ids") == SKILLS
    turn(client, job_id=jid, attachment_ids=job["messages"][0]["cards"][0]["attachment_ids"])
    check_method(calls[-1], "kasiqa.analyze")


@pytest.mark.parametrize("bad", ['"clarify"', '["unknown"]', '[1]', '{}', '{', '', 'null',
                                 '["plan","plan"]', '["clarify","plan","tdd","verify"]'])
def test_strict_form_selection_before_upload(client, bucket, bad):
    assert upload(client, "PRD.md", PRD, skill_ids=bad).status_code == 422
    response = client.post(PRD_JOB, files={"file": ("PRD.md", PRD)}, data={"skill_ids": bad})
    assert response.status_code == 422 and bucket.writes == 0


def test_duplicate_form_selection_rejected(client, bucket):
    parts = [("file", ("PRD.md", PRD)), ("skill_ids", (None, '["clarify"]')), ("skill_ids", (None, '["plan"]'))]
    response = client.post(PRD_JOB, files=parts)
    assert response.status_code == 422 and bucket.writes == 0


def test_invalid_json_selection_rejected_before_dispatch(client, queue, calls):
    for url, data in [(CHAT, dict(message="请核对退款条件")), (ASK, QUESTION), (LEARN, QUESTION),
                      ("/api/zentao/story", dict(url="4482")),
                      ("/api/zentao/delegate", dict(url="4482", request_id=uuid4().hex))]:
        assert client.post(url, json=dict(data, skill_ids=["自定义指令"])).status_code == 422
    assert not queue and not calls
