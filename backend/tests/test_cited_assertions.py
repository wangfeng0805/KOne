"""AC07. Check independently reviewed answers and cited outcomes against saved drafts."""
from copy import deepcopy

import pytest
from fastapi import HTTPException

from app.db import SessionLocal
from app.models import Attachment, DraftReceipt, GenerationJob
from app.services import draft_assertions, jobs, matrix, required_coverage
from test_core import client
from test_jobs import story_fixture

# De-identified #1225 attachment 20, characters 16,283–16,299 and T04.
QUOTE = "扫码输车牌匹配不到入场记录禁止出场"
REWRITE = "当扫码输车牌匹配不到入场记录时，系统禁止出场"
ANSWER = "分区车位必须落库"
ACCEPT = "/api/drafts/accept"


@pytest.fixture(autouse=True)
def skip_external_index(monkeypatch):
    monkeypatch.setattr("app.services.cases.sync_index", lambda *_: None)


def seed(heading="", *, body=QUOTE, quote=QUOTE, point=None):
    jid = story_fixture(heading + body)
    with SessionLocal() as db:
        job = db.get(GenerationJob, jid)
        aid, = job.state["attachment_ids"]
        job.state.update(library_id=1, message="", confirmed={}, design_sources=["no_database"])
        job.status = "drafts"

        def build(*a, **kw):
            pos = (heading + body).index(quote)
            return [dict(point=point or (QUOTE if heading else "验证" + REWRITE),
                         selected=True, action="新增", source="规范", dimension="功能",
                         _citation=[aid, pos, pos+len(quote)])]

        scope = matrix.draft_card(db, job, build)
        row, = scope["items"]
        row["id"] = "T04"
        scope["_submitted"] = True
        jobs.append(job, "已确认范围", [scope])
        draft = dict(title="出场检查", draft_id="d4", point_ids=["T04"],
                     steps=[dict(step="扫码输入车牌", expected=REWRITE)])
        draft_assertions.annotate(draft_assertions.requirements(db, job, scope), draft)
        card = dict(type="case_drafts", items=[draft])
        draft_assertions.summarize(card)
        jobs.append(job, "草稿", [card])
        db.commit()
        return jid, aid, draft


@pytest.mark.parametrize("heading", ["", "## 验收标准\n"])
def test_original_admission_probe_and_scoped_manual_review(client, heading):
    key, _, draft = seed(heading)
    def submit(value, reviews=None, **kwargs):
        steps = [dict(step="扫码输入车牌", expected=value)]
        return client.post(ACCEPT, json=dict(job_id=key, drafts=[dict(draft, steps=steps, **kwargs)],
                                             assertion_reviews={"d4": reviews or {}}))

    denied = submit("页面操作成功", point_ids=[], assertions=[])
    assert denied.status_code == 409 and "T04" in denied.text
    proof, = draft["assertions"]
    assert proof["text"] == QUOTE and not proof["covered"] and proof["reviewable"]
    assert proof["revision"] and proof["point_id"] == "T04"
    assert proof["origin"] == ("requirement" if heading else "citation")
    review = dict(revision=proof["revision"], step_index=0, basis="已对照第 1 段，无入场记录时禁止出场")
    def approved(expected, **change):
        value = dict(review, expected=expected, **change)
        return submit(expected, reviews={proof["rule_id"]: value})

    for invalid in (
        "页面操作成功", "禁止出场", "允许出场", "系统不禁止出场",
        REWRITE.replace("禁止", "允许"), REWRITE.replace("出场", "入场"),
        REWRITE.replace("扫码", "刷卡"), REWRITE.replace("匹配不到", "匹配到"),
        REWRITE.replace("入场记录", "支付记录"), REWRITE.replace("禁止", "不禁止"),
        QUOTE + "。系统允许出场", REWRITE + "。车辆允许出场",
        "无匹配时不得入场", "入场记录存在时禁止出场", "扫码输车牌匹配不到入场记录仅周末禁止出场",
    ):
        assert approved(invalid).status_code == 409, invalid
    fake = {proof["rule_id"]: dict(review, expected=REWRITE)}
    assert submit(REWRITE, assertion_reviews=fake).status_code == 409  # untrusted draft content
    assert submit(REWRITE).status_code == 409
    assert approved(REWRITE, basis="   ").status_code == 409
    assert approved(REWRITE, revision="other").status_code == 409
    assert approved(REWRITE, step_index=1).status_code == 409
    with SessionLocal() as db:
        assert not db.query(DraftReceipt).filter_by(job_id=key).count()
    saved = approved(REWRITE)
    assert saved.status_code == 200, saved.text
    final, = saved.json()["proofs"]["d4"]
    assert final["covered"] and final["step_index"] == 0 and final["expected"] == REWRITE
    assert final["review"]["reviewer"] == "admin" and final["review"]["basis"] == review["basis"]
    assert final["revision"] == proof["revision"]
    with SessionLocal() as db:
        assert db.query(DraftReceipt).filter_by(job_id=key).count() == 1
        assert jobs.card_of(db.get(GenerationJob, key), "case_drafts")["items"][0]["assertions"] == [final]


def test_short_citation_cannot_lose_condition_or_survive_change(client):
    key, aid, draft = seed(quote="禁止出场")
    proof, = draft["assertions"]
    assert proof["text"] == QUOTE and proof["start"] == 0 and proof["end"] == len(QUOTE)
    reviews = {"d4": {proof["rule_id"]: dict(revision=proof["revision"], step_index=0,
                                             basis="已核对原文禁止条件", expected=REWRITE)}}
    with SessionLocal() as db:
        db.get(Attachment, aid).extracted_text = QUOTE.replace("禁止", "允许")
        db.commit()
    assert client.post(ACCEPT, json=dict(job_id=key, drafts=[draft], assertion_reviews=reviews)).status_code == 409


def test_literal_still_accepts_without_review(client):
    key, _, draft = seed()
    draft["steps"][0]["expected"] = QUOTE
    saved = client.post(ACCEPT, json=dict(job_id=key, drafts=[draft]))
    assert saved.status_code == 200
    assert saved.json()["assertion_coverage"] == dict(total=1, covered=1, missing=[])


def test_cited_rule_is_generic_and_does_not_promote_ocr_or_uncertain_text(client):
    text = "冻结账户不得发起退款"
    _, _, draft = seed(body=text, quote=text, point="核对冻结账户")
    assert draft["assertions"][0]["text"] == text
    for prefix in ("【UI图文字识别】\n", "待确认："):
        _, _, draft = seed(body=prefix+text, quote=text, point="核对冻结账户")
        assert not draft["assertions"]


def test_answer_requires_a_deliberate_choice_from_current_options():
    card = dict(questions=[dict(id="q", question="数据要求", options=[ANSWER,"另行确认"])])
    answer = dict(id="q", question="数据要求", answer=ANSWER)
    action = dict(answers=[answer], required_answer_ids=["q"])
    body = "数据要求：" + ANSWER
    windows = [(-2, "确认卡", 0, len(body), body)]
    assert not required_coverage.clauses(windows, {"answers":[answer]})
    assert not required_coverage.clauses(windows, action)  # browser IDs alone are insufficient
    for bad in (dict(required_answer_ids=["unknown"]), dict(required_answer_ids=["q", "q"]),
                dict(answers=[]), dict(answers=[dict(answer, answer="编造的结果")]),
                dict(answers=[dict(answer, question="其他范围")]), dict(ignored_question_ids=["q"])):
        with pytest.raises(HTTPException):
            required_coverage.review_answers(dict(action, **bad), card, automatic=False)
    with pytest.raises(HTTPException):
        required_coverage.review_answers(deepcopy(action), card, automatic=True)
    required_coverage.review_answers(action, card, automatic=False)
    rule, = required_coverage.clauses(windows, action).values()
    assert rule.text == ANSWER and body[rule.start:rule.end] == ANSWER
    assert not required_coverage.clauses([(-2, "确认卡", 0, len(body), body.replace("必须","无需"))], action)


def test_conflicting_output_overrides_and_unrelated_conditions_are_blocked(client):
    key, _, draft = seed()
    for condition, expected, override in [
        ("扫码输入车牌匹配到入场记录", QUOTE, ""),
        ("", QUOTE + "。允许车辆出场", ""),
        ("", QUOTE + "。可以直接出场", ""),
        ("", QUOTE, "允许出场"),
        ("", QUOTE, "操作成功"),
    ]:
        step = dict(step="查看结果", expected=expected)
        if override:
            step["expected_overrides"] = [dict(environment="A", expected=override)]
        d = dict(draft, precondition=condition, steps=[step])
        result = client.post(ACCEPT, json=dict(job_id=key, drafts=[d]))
        assert result.status_code == 409, (condition, expected, override)


def test_confirmed_answer_binds_to_original_document_and_answer_revision(client, monkeypatch):
    from test_jobs import turn
    from app.services import coverage

    key = story_fixture("请核对分区车位")

    def suggest(*a, **kw):
        yield dict(type="card", card=dict(type="decision_card", meta={}, hierarchy={"product":"停车"},
                   questions=[dict(id="q", question="分区车位如何处理", options=[ANSWER, "无需落库"])]))
    monkeypatch.setattr(jobs.loop, "run_chat", suggest)
    turn(client, job_id=key)
    def extract(docs, *a):
        sid = next(k for k, (title, _) in docs.items() if title.startswith("确认卡"))
        start = docs[sid][1].index(ANSWER)
        return [("功能", ANSWER, "确认卡", False, dict(_citation=[sid, start, start + len(ANSWER)]))]
    monkeypatch.setattr(coverage, "_model_points", extract)
    action = dict(type="confirm_generation", answers=[dict(id="q", question="分区车位如何处理", answer=ANSWER)],
                  required_answer_ids=["q"])
    _, (card,) = turn(client, job_id=key, card_action=action)
    assert card["required_coverage"] == dict(covered=1, total=1, missing=[])
    with SessionLocal() as db:
        job = db.get(GenerationJob, key)
        scope = jobs.card_of(job, "coverage")
        assert jobs.card_of(job, "decision_card")["_requiredAnswerIds"] == ["q"]
        required = draft_assertions.requirements(db, job, scope)["T01"]
        assert required[0]["origin"] == "answer" and required[0]["text"] == ANSWER
        assert required[0]["revision"] == scope["_source_version"]
        job.state["confirmed"]["answers"][0]["answer"] = "无需落库"
        with pytest.raises(HTTPException) as error:
            draft_assertions.requirements(db, job, scope)
        assert error.value.status_code == 409
        job.state["confirmed"]["answers"][0]["answer"] = ANSWER
        db.get(Attachment, job.state["attachment_ids"][0]).extracted_text = "请核对分区价格"
        db.flush()
        with pytest.raises(HTTPException) as error:
            draft_assertions.requirements(db, job, scope)
        assert error.value.status_code == 409


def test_legacy_unaccepted_draft_reopens_with_new_proof_without_mutating_history(client):
    key, _, _ = seed()
    with SessionLocal() as db:
        job = db.get(GenerationJob, key)
        card = jobs.card_of(job, "case_drafts")
        card["items"][0].pop("assertion_version", None)
        card["items"][0]["assertions"] = []
        draft_assertions.summarize(card)
        jobs.save(job)
        db.commit()
    result = client.get(f"/api/jobs/{key}")
    assert result.status_code == 200
    card = next(c for m in result.json()["messages"] for c in m["cards"] if c["type"] == "case_drafts")
    proof, = card["items"][0]["assertions"]
    assert proof["text"] == QUOTE and proof["reviewable"]
    assert card["assertion_coverage"]["total"] == 1
    with SessionLocal() as db:
        saved = jobs.card_of(db.get(GenerationJob, key), "case_drafts")
        assert saved["items"][0]["assertions"] == []


@pytest.mark.parametrize("condition,other", [
    ("扫码输入车牌已匹配到入场记录", ""),
    ("扫码输车牌存在入场记录", ""),
    ("", "允许出场"),
    ("", "禁止手动放行，但允许出场"),
    ("", "入场记录已匹配，可以出场"),
    ("", "系统准予出场"),
    ("", "系统放行"),
])
def test_contradiction_cannot_be_hidden_by_an_exact_result(condition, other):
    steps = [dict(step="提交", expected=QUOTE), dict(step="回读", expected=other)]
    assert draft_assertions._matches(QUOTE, steps, condition) is None


def test_no_scope_promotion_or_double_count_for_unreviewed_entries():
    words = "冻结账户不得退款"
    windows = [(1, "条款", 0, len(words), words)]
    point = dict(id="T01", point=words, selected=True, action="新增", _citation=[0,0,len(words)])
    for change in [dict(selected=False), dict(exclusion="明确忽略"), dict(unclear=True), dict(action="待确认")]:
        card = dict(items=[dict(point, **change)], cursor=1)
        assert not list(required_coverage.cited_rules(windows, card, {}, {}))
    assert not list(required_coverage.cited_rules(windows, dict(items=[point]), {"ignored_scopes":[words]}, {}))
    assert not list(required_coverage.cited_rules(windows, dict(items=[point]), {}, {"T01": [1]}))
    with pytest.raises(HTTPException):
        list(required_coverage.cited_rules(windows, dict(items=[point], cursor=0), {}, {}))


@pytest.mark.parametrize("answer", ["", "待确认", "未确定", "是", "否", "暂不确定", "   "])
def test_unverified_answer_is_never_promoted(answer):
    card = dict(questions=[dict(id="q", question="退款规则", options=[answer])])
    action = dict(answers=[dict(id="q", question="退款规则", answer=answer)], required_answer_ids=["q"])
    with pytest.raises(HTTPException):
        required_coverage.review_answers(action, card, automatic=False)


def test_duplicate_replay_does_not_change_review_or_receipt(client):
    key, _, draft = seed()
    proof, = draft["assertions"]
    item = dict(step_index=0, revision=proof["revision"], basis="已核实原文禁止条件", expected=REWRITE)
    payload = dict(job_id=key, drafts=[draft], assertion_reviews={"d4": {proof["rule_id"]: item}})
    first = client.post(ACCEPT, json=payload).json()
    item["basis"] = "企图覆盖上一次审核"
    again = client.post(ACCEPT, json=payload).json()
    assert again["created"] == [] and again["accepted_ids"] == first["accepted_ids"]
    assert again["proofs"] == first["proofs"]


def test_same_answer_can_be_checked_once_without_promoting_identical_unreviewed_question():
    entries = [dict(id=i, question="校验", answer=ANSWER) for i in ["q1", "q2"]]
    card = dict(questions=[dict(id=a["id"], question=a["question"], options=[ANSWER]) for a in entries])
    action = dict(answers=entries, required_answer_ids=["q2"])
    required_coverage.review_answers(action, card, automatic=False)
    body = f"校验：{ANSWER}"
    windows = [(sid, "确认卡", 0, len(body), body) for sid in [-1, -2]]
    rules = required_coverage.clauses(windows, action)
    rule, = rules.values()
    assert rule.part_index == 1 and rule.text == ANSWER
    assert required_coverage.pin({}, windows, action) is False  # No independent document.


@pytest.mark.parametrize("expected,eligible", [
    ("扫码输入车牌未匹配到入场记录时，系统不得出场", True),
    ("若扫码输入车牌没有匹配到入场记录，系统不允许出场", True),
    ("若扫码输入车牌匹配到入场记录，系统不允许出场", False),
    ("若扫码输入车牌没有匹配到入场记录，系统不允许入场", False),
    ("若扫码输入车牌没有匹配到入场记录，收费系统不允许出场", False),
])
def test_reworded_condition_preserves_polarity_subject_and_object(expected, eligible):
    draft = dict(draft_id="d", point_ids=["T04"], steps=[dict(step="扫码输车牌", expected=expected)])
    rules = {"T04": [dict(rule_id="no_exit", text=QUOTE)]}
    draft_assertions.annotate(rules, draft)
    proof, = draft["assertions"]
    assert proof["reviewable"] is eligible and not proof["covered"]


@pytest.mark.parametrize("position", ["append", "next_step", "override", "later_override"])
@pytest.mark.parametrize("extra,valid", [
    ("出场成功", False), ("系统自动抬闸", False), ("无需禁止出场", False),
    ("必须禁止出场", True), ("系统不得自动抬闸", True), ("车辆无法成功出场", True),
    ("系统无需再禁止车辆出场", False), ("抬闸放行", False), ("禁止抬闸放行", True),
])
def test_denied_exit_checks_all_results_and_nested_prohibitions(position, extra, valid):
    steps = [dict(step="提交", expected=QUOTE), dict(step="观察闸机", expected="已显示相关记录")]
    if position == "append":
        steps[0]["expected"] += "；" + extra
    elif position == "next_step":
        steps[1]["expected"] = extra
    else:
        index = int(position == "later_override")
        steps[index]["expected_overrides"] = [
            dict(environment="甲", expected=steps[index]["expected"]),
            dict(environment="乙", expected=steps[index]["expected"] + "；" + extra),
        ]
    assert draft_assertions._matches(QUOTE, steps, "") == (0 if valid else None)
    rules = {"T04": [dict(rule_id="deny", text=QUOTE, point_id="T04", revision="v1")]}
    draft = dict(draft_id="d", point_ids=["T04"], steps=steps)
    draft_assertions.annotate(rules, draft)
    assert draft["assertions"][0]["covered"] is valid
    if valid:
        draft_assertions.validate_acceptance(None, None, draft, draft, required=rules)
    else:
        with pytest.raises(HTTPException) as denied:
            draft_assertions.validate_acceptance(None, None, draft, draft, required=rules)
        assert denied.value.status_code == 409
