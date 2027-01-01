"""Current-task exclusions must survive retries, review and generation without becoming evidence."""
import json
from types import SimpleNamespace

import pytest

from test_core import client
from test_jobs import checked_coverage, turn, story_turn

KEEP = "邮件发送"
SKIP = "环境切换"
QUESTION = "短信回归是否需要测试？"


@pytest.fixture
def decision(client, monkeypatch):
    from app.agent import loop
    from app.agent.tools import ask_user_decision, TurnContext

    def analysis(db, user, *args, **kwargs):
        ctx = TurnContext(db=db, user=user, library_id=1, module_id=None, attachment_ids=[])
        ask_user_decision(ctx, "确认范围", product="消息平台", scope_options=[KEEP, SKIP], questions=[
            dict(id="q1", question=QUESTION, options=["默认包含", "只测邮件"]),
            dict(id="q2", question="接收方范围？", multi=True, options=["员工", "客户"]),
        ])
        yield dict(type="card", card=ctx.decision_card)

    monkeypatch.setattr(loop, "run_chat", analysis)
    return story_turn(client, message="邮件发送。环境切换。短信回归。")[0]


def confirmation(**kwargs):
    return dict(dict(type="confirm_generation", selected_scopes=[KEEP, SKIP],
                     ignored_scopes=[SKIP], ignored_question_ids=["q1"],
                     answers=[dict(id="q1", question=QUESTION, answer="默认包含"),
                              dict(id="q2", question="接收方范围？", answer="员工、客户")]), **kwargs)


def test_exclusions_filter_confirmation_coverage_and_drafts(client, decision, monkeypatch):
    from app.agent import loop
    from app.services import coverage

    requests = []

    def extract(*args, **kwargs):
        requests.append(json.loads(kwargs["messages"][-1]["content"]))
        result = [dict(source_id=requests[-1]["sources"][0]["id"], quote=term, point="验证" + term)
                  for term in (KEEP, SKIP, "短信回归")]
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(dict(points=result))))])

    monkeypatch.setattr(coverage.llm, "chat_client", lambda: object())
    monkeypatch.setattr(coverage.gateway, "complete", extract)
    _, cards = turn(client, job_id=decision, card_action=confirmation())
    saved = client.get("/api/jobs/" + decision).json()
    card = next(c for m in saved["messages"] for c in m["cards"] if c["type"] == "decision_card")
    assert card["_ignoredScopes"] == [SKIP] and card["_ignoredQuestionIds"] == ["q1"]
    assert card["_answers"] == {"q2": ["员工", "客户"]}
    assert card["_selectedScopes"] == [KEEP]
    assert requests[0]["confirmed_scopes"] == [KEEP]
    assert requests[0]["ignored_scopes"] == [SKIP]
    assert requests[0]["ignored_questions"] == [QUESTION]
    assert "默认包含" not in str(requests[0]["sources"])
    items = cards[0]["items"]
    assert [p["point"] for p in items] == ["验证邮件发送"]
    captured = []

    def drafts(*args, **kwargs):
        captured.append(loop._format_card_action(kwargs["card_action"])[0])
        yield dict(type="card", card=dict(type="case_drafts", items=[
            dict(title=title, steps=[dict(step="操作", expected="成功")], point_ids=["T01"])
            for title in ("正常邮件发送", "验证环境切换", "短信回归")]))

    monkeypatch.setattr(loop, "run_chat", drafts)
    _, cards = turn(client, job_id=decision, card_action=checked_coverage(client, cards[0]))
    assert "默认包含" not in captured[0] and "本次忽略" in captured[0]
    assert QUESTION in captured[0] and SKIP in captured[0]
    assert [d["title"] for d in cards[0]["items"]] == ["正常邮件发送"]


def test_matrix_cannot_silently_reintroduce_an_exclusion(client, decision):
    _, cards = turn(client, job_id=decision, card_action=confirmation())
    review = cards[0]
    review["items"][0]["point"] = "验证环境切换"
    res = client.post(f"/api/jobs/{decision}/matrix", json=dict(
        items=review["items"], revision=review["revision"]))
    assert res.status_code == 200
    updated = res.json()
    updated["items"][0]["selected"] = True
    submit = client.post("/api/chat/stream", json=dict(job_id=decision, card_action=dict(
        type="confirm_coverage", items=updated["items"], revision=updated["revision"])))
    assert submit.status_code == 422 and "已忽略" in submit.json()["detail"]
    assert client.get("/api/jobs/" + decision).json()["status"] == "coverage"


def test_analysis_retry_uses_saved_exclusions(client, decision, monkeypatch):
    from app.services import jobs

    with monkeypatch.context() as patch:
        def interrupted(*args, **kwargs):
            raise RuntimeError("分析中断")

        patch.setattr(jobs, "build_coverage", interrupted)
        client.post("/api/chat/stream", json=dict(job_id=decision, card_action=confirmation()))
    assert client.get("/api/jobs/" + decision).json()["retryable"]
    _, cards = turn(client, job_id=decision, card_action=dict(type="retry"))
    points = [p["point"] for p in cards[0]["items"]]
    assert KEEP in points and all(SKIP not in p and "短信回归" not in p for p in points)


def test_ignored_question_does_not_become_a_gap_or_default(client, decision):
    _, cards = turn(client, job_id=decision, card_action=confirmation(
        ignored_scopes=[], answers=[dict(id="q1", question=QUESTION, answer="")]))
    points = [p["point"] for p in cards[0]["items"]]
    assert KEEP in points and SKIP in points and not any("短信回归" in p for p in points)
    # The same subject in a different task is not globally excluded.
    jid, _ = story_turn(client, message="短信回归")
    _, other = turn(client, job_id=jid, card_action=dict(type="confirm_generation"))
    assert "短信回归" in other[0]["items"][0]["point"]


def test_explicit_skip_all_never_falls_back_to_full_document(client, decision, monkeypatch):
    from app.services import jobs

    monkeypatch.setattr(jobs, "build_coverage", lambda *a, **kw: pytest.fail("must skip extraction"))
    _, cards = turn(client, job_id=decision, card_action=confirmation(ignored_scopes=[KEEP, SKIP]))
    job = client.get("/api/jobs/" + decision).json()
    assert job["status"] == "completed" and not cards
    assert "未生成" in job["messages"][-1]["text"]


@pytest.mark.parametrize("changes", [
    {"ignored_scopes": ["来自其他任务"]}, {"ignored_question_ids": ["bad"]},
    {"ignored_scopes": "非法"}, {"ignored_question_ids": [{}]},
])
def test_server_checks_card_membership(client, decision, changes):
    resp = client.post("/api/chat/stream", json=dict(job_id=decision, card_action=confirmation(**changes)))
    assert resp.status_code == 422
    assert client.get("/api/jobs/" + decision).json()["status"] == "decision"
