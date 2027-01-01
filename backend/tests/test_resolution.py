"""Only grounded, authorized decisions can leave an assigned review card unattended."""
from types import SimpleNamespace

import pytest

from app.models import Attachment, TestCase as SavedCase
from app.services import delegation, matrix, qa_model
from test_coverage_matrix import matrix as stored


@pytest.fixture
def job():
    story = dict(type="zentao_story", story=dict(id=42, product="图库"))
    state = dict(messages=[dict(cards=[story])], delegation=dict(sources=[]), library_id=1,
                 attachment_ids=[1, 2], confirmed={}, message="", project="")
    return SimpleNamespace(owner="qa", state=state, status="decision")


def model(monkeypatch, *decisions):
    calls = []

    def answer(task, payload):
        assert task == "resolve"
        assert "未发布的其他业务规则" not in str(payload)
        calls.append(payload)
        return {"decisions": list(decisions)}

    monkeypatch.setattr(qa_model, "ask", answer)
    return calls


def question(*extra):
    q = dict(id="q1", question="哪个角色允许上传图片？", options=["管理员", "普通会员"])
    return dict(questions=[q, *extra], hierarchy=dict(product="图库"), meta={}, scope_options=["图片上传"])


CITE = dict(source="doc:1", quote="仅允许管理员上传图片")
ANSWER = dict(CITE, id="q1", answer="管理员")


def test_partial_decisions_preserve_human_choice(stored, job, monkeypatch):
    _, db = stored
    card = question(dict(id="q2", question="是否纳入本次测试范围？", options=["管理员", "普通会员"]))
    model(monkeypatch, ANSWER, dict(ANSWER, id="q2"))
    action, reason = delegation.next_action(db, job, card)
    assert action is None and reason
    assert card["pending_ids"] == ["q2"] and card["_answers"] == {"q1": "管理员"}
    assert "上传规则.docx" in card["auto_decisions"][0]["basis"]
    complete, _ = delegation.next_action(db, job, question())
    assert complete["answers"] == [dict(id="q1", question=card["questions"][0]["question"], answer="管理员")]
    assert complete["selected_scopes"] == ["图片上传"]


@pytest.mark.parametrize("bad", [
    dict(source="doc:2"), dict(quote="管理员可以上传"), dict(answer="普通会员"),
    dict(answer="仅允许管理员上传图片"), dict(answer=["管理员"]), dict(source=["doc:1"]),
    dict(quote="单张图片不超过 10 MB"), dict(quote="管理员"), dict(id="unknown"),
])
def test_bad_options_or_unverified_evidence_cannot_decide(stored, job, monkeypatch, bad):
    _, db = stored
    model(monkeypatch, dict(ANSWER, **bad))
    card = question()
    assert delegation.next_action(db, job, card)[0] is None
    assert not card.get("_answers")


def test_conflicting_documents_keep_question_open(stored, job, monkeypatch):
    _, db = stored
    db.get(Attachment, 1).extracted_text += "普通会员允许上传图片。"
    model(monkeypatch, ANSWER)
    assert delegation.next_action(db, job, question())[0] is None


def point_card(job, row):
    job.status = "coverage"
    return dict(items=[row], revision=1)


def pending(**changes):
    row = dict(id="T01", point="哪个角色允许上传图片？", unclear=True, selected=False,
               action="待确认", dimension="权限", source="风险提示 · 需确认规则")
    return dict(row, **changes)


def test_real_clarification_passes_matrix_review(stored, job, monkeypatch):
    _, db = stored
    model(monkeypatch, dict(CITE, id="T01", action="新增"))
    card = point_card(job, pending())
    action, _ = delegation.next_action(db, job, card)
    checked, = matrix.review(db, job, card, action["items"])
    assert checked["selected"] and checked["action"] == "新增" and not checked["confirm_new"]
    assert CITE["quote"] in checked["clarification"] and not card["pending_ids"]


@pytest.mark.parametrize("action", ["复用", "补充"])
def test_live_case_and_authorized_revision_required(stored, job, monkeypatch, action):
    coverage, db = stored
    job.state["delegation"]["sources"] = ["database"]
    # Test live reuse after a successful extraction. Offline fallback requires human review.
    monkeypatch.setattr(coverage, "_model_points", lambda *_: [
        ("权限", CITE["quote"], "上传规则.docx · 第 1 行 · " + CITE["quote"], False),
    ])
    row = next(p for p in coverage.build_coverage(db, "qa", 1, [1], {}, "") if p["action"] == "复用")
    if action == "补充":
        row["operation"] = "管理员上传图片"
        row["expected"] = "允许管理员上传图片"
        coverage.match_point(db, 1, row, {})
    model(monkeypatch, dict(CITE, id=row["id"], action=action, case_id=42))
    card = point_card(job, row)
    result, _ = delegation.next_action(db, job, card)
    checked, = matrix.review(db, job, card, result["items"])
    assert checked["action"] == action and checked["references"][0]["id"] == 42
    assert "操作被拒绝" not in str(card["auto_decisions"])
    db.get(SavedCase, 42).revision += 1
    db.flush()
    assert delegation.next_action(db, job, point_card(job, row))[0] is None


def test_knowledge_checked_again_and_never_copied(stored, job, monkeypatch):
    _, db = stored
    rule = dict(id="pin", text="仅允许管理员上传图片。仅内部使用", revision=1)
    monkeypatch.setattr(matrix.enterprise, "resolve", lambda *a, **kw: [rule])
    calls = model(monkeypatch, dict(CITE, source="rule:pin", id="T01", action="新增"))
    assert delegation.next_action(db, job, point_card(job, pending(suggestions=["pin"])))[0] is None
    assert not calls
    job.state["delegation"]["sources"] = ["knowledge"]
    card = point_card(job, pending(suggestions=["pin"]))
    action, _ = delegation.next_action(db, job, card)
    checked, = matrix.review(db, job, card, action["items"])
    assert checked["evidence_ids"] == ["pin"]
    assert "仅内部使用" in str(calls) and CITE["quote"] not in str(card)
    answers = iter([[rule], []])
    monkeypatch.setattr(matrix.enterprise, "resolve", lambda *a, **kw: next(answers))
    assert delegation.next_action(db, job, point_card(job, pending(suggestions=["pin"])))[0] is None


def test_partial_keeps_unresolved_points_out_of_selection(stored, job, monkeypatch):
    _, db = stored
    model(monkeypatch, dict(CITE, id="T01", action="新增"),
          dict(CITE, id="T02", action="新增"), dict(CITE, id="T03", action="排除"))
    card = point_card(job, pending())
    card["items"].extend([pending(id="T02", point="退款失败如何处理？"), pending(id="T03")])
    assert delegation.next_action(db, job, card)[0] is None
    assert card["pending_ids"] == ["T02", "T03"]
    assert [p["selected"] for p in card["items"]] == [True, False, False]


@pytest.mark.parametrize("extra", [
    "禁止管理员上传图片。", "管理员不能上传图片。", "小程序禁止管理员上传图片。",
])
def test_opposite_rules_with_same_terms_need_human_resolution(stored, job, monkeypatch, extra):
    _, db = stored
    db.get(Attachment, 1).extracted_text += extra
    model(monkeypatch, ANSWER)
    assert delegation.next_action(db, job, question())[0] is None
    model(monkeypatch, dict(CITE, id="T01", action="新增"))
    assert delegation.next_action(db, job, point_card(job, pending()))[0] is None


def test_same_topic_does_not_answer_a_different_risk(stored, job, monkeypatch):
    _, db = stored
    model(monkeypatch, dict(CITE, id="T01", action="新增"))
    row = pending(point="上传中断或超时后，允许怎样重试？")
    assert delegation.next_action(db, job, point_card(job, row))[0] is None


def test_conflicting_rule_and_requirement_with_unpriced_question(stored, job, monkeypatch):
    _, db = stored
    job.state["delegation"]["sources"] = ["knowledge"]
    rule = dict(id="pin", text="单张图片不超过 20 MB。", revision=1)
    monkeypatch.setattr(matrix.enterprise, "resolve", lambda *a, **kw: [rule])
    model(monkeypatch, dict(source="rule:pin", quote="单张图片不超过 20 MB", id="T01", action="新增"))
    row = pending(point="单张图片大小上限？", suggestions=["pin"])
    assert delegation.next_action(db, job, point_card(job, row))[0] is None


def test_unreviewed_supplements_never_selected(stored, job, monkeypatch):
    _, db = stored
    calls = model(monkeypatch)
    card = point_card(job, pending())
    card["items"] = [pending(id=f"T{i}", action="补充", selected=True) for i in range(70)]
    assert delegation.next_action(db, job, card)[0] is None
    assert not calls
    assert not any(row["selected"] for row in card["items"])


def test_no_database_grant_never_sends_earlier_matches(stored, job, monkeypatch):
    coverage, db = stored
    row = next(p for p in coverage.build_coverage(db, "qa", 1, [1], {}, "") if p["action"] == "复用")
    calls = model(monkeypatch, dict(CITE, id=row["id"], action="复用", case_id=42))
    assert delegation.next_action(db, job, point_card(job, row))[0] is None
    assert not calls


def test_unavailable_model_preserves_clear_new_without_waiving_others(stored, job, monkeypatch):
    _, db = stored
    model(monkeypatch)
    card = point_card(job, pending(point="管理员上传图片", unclear=False, action="新增", selected=True))
    assert delegation.next_action(db, job, card)[0]
    card["items"].append(pending(id="T02", selected=False))
    assert delegation.next_action(db, job, card)[0] is None
    assert card["pending_ids"] == ["T02"] and card["items"][0]["selected"]


@pytest.mark.parametrize("value", [
    "管理员禁止上传图片", "管理员不允许上传图片", "管理员上传图片尚未明确", "选择管理员上传图片或允许访客上传图片",
])
def test_negated_or_indeterminate_answer_does_not_become_permission(stored, job, monkeypatch, value):
    _, db = stored
    db.get(Attachment, 1).extracted_text = value
    model(monkeypatch, dict(ANSWER, quote=value))
    assert delegation.next_action(db, job, question())[0] is None


def test_unsupported_historical_difference_requires_manual_review(stored, job, monkeypatch):
    coverage, db = stored
    job.state["delegation"]["sources"] = ["database"]
    row = next(p for p in coverage.build_coverage(db, "qa", 1, [1], {}, "") if p["action"] == "复用")
    row.update(operation="管理员上传图片", expected="当天允许上传 45 次")
    coverage.match_point(db, 1, row, {})
    model(monkeypatch, dict(CITE, id=row["id"], action="补充", case_id=42))
    assert delegation.next_action(db, job, point_card(job, row))[0] is None


def test_duplicates_and_extra_fields_cannot_approve(stored, job, monkeypatch):
    _, db = stored
    for answers in [[ANSWER, ANSWER], [dict(ANSWER, status="conflict")], [dict(ANSWER, ignore=True)]]:
        model(monkeypatch, *answers)
        assert delegation.next_action(db, job, question())[0] is None
    model(monkeypatch, dict(CITE, id="T01", action="新增", selected=False))
    assert delegation.next_action(db, job, point_card(job, pending()))[0] is None


def test_valid_multi_answer_preserves_current_card_format(stored, job, monkeypatch):
    _, db = stored
    quote = "仅允许管理员和普通会员上传图片"
    db.get(Attachment, 1).extracted_text = quote
    card = question()
    card["questions"][0]["multi"] = True
    values = ["管理员", "普通会员"]
    model(monkeypatch, dict(ANSWER, quote=quote, answer=values))
    action, _ = delegation.next_action(db, job, card)
    assert action["answers"][0]["answer"] == "管理员、普通会员"
    assert card["_answers"] == {"q1": values}


@pytest.mark.parametrize("statement,answer,expected", [
    ("订单支持退款", "是", True), ("订单不支持退款", "否", True),
    ("订单不支持退款", "是", False), ("订单支持退款", "否", False),
    ("订单在发货前支持退款", "是", False), ("订单支持退款或转赠", "是", False),
])
def test_binary_question_requires_the_same_entire_proposition(stored, job, monkeypatch, statement, answer, expected):
    _, db = stored
    db.get(Attachment, 1).extracted_text = statement
    card = question()
    card["questions"] = [dict(id="q1", question="订单是否支持退款？", options=["是", "否"])]
    model(monkeypatch, dict(ANSWER, quote=statement, answer=answer))
    action, _ = delegation.next_action(db, job, card)
    assert bool(action) is expected


def test_plain_new_with_visible_conflict_or_manual_tradeoff_stops_job(stored, job, monkeypatch):
    _, db = stored
    db.get(Attachment, 1).extracted_text = "单张图片不超过 10 MB。单张图片不超过 20 MB。"
    clear = pending(id="T00", point="预览图正常展示", unclear=False, action="新增", selected=True)
    card = point_card(job, clear)
    card["items"].extend([
        pending(point="单张图片不超过 10 MB", action="新增", unclear=False, selected=True),
        pending(point="本次测试范围是否纳入退款", id="T02", action="新增", unclear=False, selected=True),
    ])
    calls = model(monkeypatch)
    assert delegation.next_action(db, job, card)[0] is None
    assert card["pending_ids"] == ["T01", "T02"]
    assert not calls and clear["selected"]


def test_unresolved_other_source_does_not_erase_matching_points(stored, job, monkeypatch):
    _, db = stored
    model(monkeypatch, dict(CITE, id="T01", action="新增"))
    card = point_card(job, pending())
    card["parts"] = [dict(status="已分析"), dict(status="未提取测试点")]
    action, reason = delegation.next_action(db, job, card)
    assert action is None and "资料" in reason
    assert card["items"][0]["selected"] and card["auto_decisions"]


def test_unrelated_or_conflicting_case_cannot_be_auto_linked(stored, job, monkeypatch):
    coverage, db = stored
    job.state["delegation"]["sources"] = ["database"]
    case = db.get(SavedCase, 42)
    quote = "单张图片不超过 10 MB"
    case.title = quote
    case.steps = [dict(step="查看单张图片上传上限", expected="单张图片不超过 30 MB")]
    db.flush()
    row = pending(point=quote, unclear=False)
    coverage.match_point(db, 1, row, {})
    assert row["action"] == "复用"
    model(monkeypatch, dict(source="doc:1", quote=quote, id=row["id"], action="复用", case_id=42))
    assert delegation.next_action(db, job, point_card(job, row))[0] is None


def test_case_changed_during_inference_requires_manual_review(stored, job, monkeypatch):
    coverage, db = stored
    job.state["delegation"]["sources"] = ["database"]
    row = next(p for p in coverage.build_coverage(db, "qa", 1, [1], {}, "") if p["action"] == "复用")

    def change_revision(task, payload):
        db.get(SavedCase, 42).revision += 1
        db.flush()
        return dict(decisions=[dict(CITE, id=row["id"], action="复用", case_id=42)])

    monkeypatch.setattr(qa_model, "ask", change_revision)
    card = point_card(job, row)
    assert delegation.next_action(db, job, card)[0] is None
    assert not row["selected"] and not card["auto_decisions"]


def test_removing_or_changing_auto_evidence_requires_new_clarification(stored,job,monkeypatch):
    from fastapi import HTTPException
    _, db=stored
    rule=dict(id="pin",text="仅允许管理员上传图片。",revision=1)
    monkeypatch.setattr(matrix.enterprise,"resolve",lambda *a,**kw:[rule])
    monkeypatch.setattr(matrix.enterprise,"retrieve",lambda *a,**kw:[rule])
    job.state["delegation"]["sources"]=["knowledge"]
    model(monkeypatch,dict(CITE,source="rule:pin",id="T01",action="新增"))
    card=point_card(job,pending(suggestions=["pin"]))
    action,_=delegation.next_action(db,job,card)
    row=action["items"][0]
    assert row["auto_rule_id"]=="pin"
    with pytest.raises(HTTPException) as exc:
        matrix.review(db,job,card,[dict(row,evidence_ids=[])])
    assert exc.value.status_code==409
    for edit in (dict(evidence_ids=[]),dict(point="新的限制")):
        saved,=matrix.review(db,job,card,[dict(row,**edit)],refresh=True)
        assert saved["action"]=="待确认" and not saved["selected"] and not saved["clarification"]
    saved,=matrix.review(db,job,card,[dict(row,clarification="已确认可以上传")],refresh=True)
    assert "auto_rule_id" not in saved and saved["clarification"]=="已确认可以上传"


def test_late_points_in_large_document_checked_without_truncating_conflicts(stored,job,monkeypatch):
    from app.services import coverage
    _,db=stored
    doc=db.get(Attachment,1)
    doc.extracted_text=("配送进度可在订单列表中查看。" * 3000) + "仅允许管理员上传图片。"
    def answer(task,payload):
        assert sum(len(s["text"]) for s in payload["sources"]) <= coverage._SOURCE_BUDGET
        assert any(CITE["quote"] in s["text"] for s in payload["sources"])
        return {"decisions":[dict(CITE,id=p["id"],action="新增") for p in payload["items"]]}
    monkeypatch.setattr(qa_model,"ask",answer)
    card=point_card(job,pending())
    card["items"]=[pending(id=f"T{i}") for i in range(49)]
    assert delegation.next_action(db,job,card)[0] and not card["pending_ids"]
    doc.extracted_text+="禁止管理员上传图片。"
    assert delegation.next_action(db,job,point_card(job,pending()))[0] is None
