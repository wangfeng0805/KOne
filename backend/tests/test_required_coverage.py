"""AC01: two processed parts can still be missing a confirmed requirement."""
import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.models import Attachment
from app.services import coverage, delegation, jobs, matrix
from test_coverage_matrix import matrix as stored

HOLDER = "转赠成功后持有人变更为接收人"
BALANCE = "转赠后剩余次数保持不变"
NOTICE = "转赠操作完成后展示成功提示"
# Independent expectations, not derived from the proposed points or T/R numbering.
RULES = {"CARD-HOLDER": (1, HOLDER), "CARD-BALANCE": (1, BALANCE), "CARD-NOTICE": (3, NOTICE)}


@pytest.fixture(params=["zentao", "review"])
def task(request, stored, monkeypatch):
    _, db = stored
    job = jobs.create(db, "qa", "整卡转赠", "coverage", [1, 3])
    job.state.update(library_id=1, confirmed={}, message="", delegation=dict(sources=[]))
    first = f"{HOLDER}。{BALANCE}。"
    second = f"## 验收标准\n{NOTICE}。"
    if request.param == "review":
        job.state.update(attachment_ids=[], delivery_review=dict(project_id=1, story_id=8, round_id=2))
        monkeypatch.setattr("app.services.delivery_review.is_current_round", lambda *a, **kw: True)
        # The authorized, locked round resolved by delivery_analysis.sources, no live documents.
        job._review_sources = {1: ("研发需求 SR #8 · 第 2 轮", "整卡转赠\n验收标准：" + first),
                               3: ("PRD《提示》修订 4", second)}
    else:
        doc = db.get(Attachment, 1)
        doc.filename, doc.source_type = "禅道需求 #8 整卡转赠", "zentao_story"
        doc.extracted_text = "## 验收标准\n" + first
        db.add(Attachment(id=3, filename="提示.md", stored_path="3", uploaded_by="qa", extracted_text=second))
    db.flush()
    monkeypatch.setattr(coverage.llm, "chat_client", lambda: object())
    return db, job


def build(task, monkeypatch, variant):
    db, job = task
    calls = []

    def extract(client, scene, **kwargs):
        assert scene == "kasiqa.coverage"
        docs = json.loads(kwargs["messages"][-1]["content"])["sources"]
        calls.append([d["id"] for d in docs])
        points = [dict(source_id=sid, quote=text, point="验证" + text) for sid, text in RULES.values()]
        if variant == "missing":
            points.pop(1)
        elif variant == "wrong":
            points[1]["quote"] = "转赠后剩余次数减少"
        elif variant == "empty":
            points.clear()
        elif variant == "broad":
            points.pop(1)
            points[0]["quote"] = HOLDER + "。" + BALANCE
        elif variant == "excerpt":
            points[1]["expected"] = "剩余次数保持不变"
        elif variant == "bad_expected":
            points[1]["expected"] = "转赠后剩余次数减少"
        elif variant == "opposite":
            points[1]["point"] = "转赠后剩余次数减少"
        message = SimpleNamespace(content=json.dumps(dict(points=points)))
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])

    monkeypatch.setattr(coverage.gateway, "complete", extract)
    card = matrix.draft_card(db, job, coverage.build_coverage)
    assert calls == [[1, 3]]
    assert [p["status"] for p in card["parts"]] == ["已分析", "已分析"]
    return card


@pytest.mark.parametrize("variant", ["missing", "wrong", "broad", "opposite", "bad_expected"])
def test_ac01_incomplete_cannot_advance(task, monkeypatch, variant):
    db, job = task
    card = build(task, monkeypatch, variant)
    if variant == "wrong":
        assert len(card["items"]) == 2  # Real citation filter discarded the invented quote.
    action, reason = delegation.next_action(db, job, card)
    assert action is None, "2/2 parts is not 3/3 confirmed requirements"
    assert "2/3" in reason
    summary = matrix.display(db, job, card)["required_coverage"]
    assert (summary["covered"], summary["total"]) == (2, 3)
    missing, = summary["missing"]
    assert missing["part_index"] == 0 and missing["text"] == BALANCE and missing["id"]
    if variant in ("wrong", "missing"):
        assert BALANCE not in str(card["items"])


@pytest.mark.parametrize("variant", ["complete", "excerpt"])
def test_ac01_complete_keeps_automatic_path(task, monkeypatch, variant):
    db, job = task
    card = build(task, monkeypatch, variant)
    action, reason = delegation.next_action(db, job, card)
    assert not reason and action["type"] == "confirm_coverage"
    assert matrix.display(db, job, card)["required_coverage"] == dict(covered=3, total=3, missing=[])


def test_ac01_empty_candidates_require_manual_review(task, monkeypatch):
    db, job = task
    card = build(task, monkeypatch, "empty")
    action, reason = delegation.next_action(db, job, card)
    assert not action and "本地规则" in reason
    # Local suggestions may already quote every clause. Do not require duplicating them by hand.
    assert matrix.display(db, job, card)["required_coverage"] == dict(total=3, covered=3, missing=[])
    checked = matrix.review(db, job, card, card["items"], 1)
    assert [p["id"] for p in checked] == [p["id"] for p in card["items"]]


def test_ac01_repair_is_bound_to_original_clause_and_revision(task, monkeypatch):
    db, job = task
    card = build(task, monkeypatch, "missing")
    with pytest.raises(HTTPException) as blocked:
        matrix.review(db, job, card, card["items"], 1)
    assert blocked.value.status_code == 409
    missing, = matrix.display(db, job, card)["required_coverage"]["missing"]
    new = dict(id="new-ac01", point=BALANCE, expected=BALANCE, required_id=missing["id"])
    for change in (dict(required_id="forged"), dict(expected="转赠后剩余次数减少")):
        with pytest.raises(HTTPException):
            matrix.review(db, job, card, [*card["items"], dict(new, **change)], 1, refresh=True)
    card["items"] = matrix.review(db, job, card, [*card["items"], new], 1, refresh=True)
    card["revision"] = 2
    assert matrix.display(db, job, card)["required_coverage"]["covered"] == 3
    assert len(matrix.review(db, job, card, card["items"], 2)) == 3
    with pytest.raises(HTTPException) as stale:
        matrix.review(db, job, card, card["items"], 1)
    assert stale.value.status_code == 409
    deselected = [*card["items"][:-1], dict(card["items"][-1], selected=False)]
    with pytest.raises(HTTPException) as incomplete:
        matrix.review(db, job, card, deselected, 2)
    assert incomplete.value.status_code == 409


def test_ignored_scope_and_old_cards(task, monkeypatch):
    db, job = task
    job.state["confirmed"]["ignored_scopes"] = [BALANCE]
    card = build(task, monkeypatch, "missing")
    assert matrix.display(db, job, card)["required_coverage"] == dict(total=2, covered=2, missing=[])
    assert "required_coverage" not in matrix.display(db, job, {"items": []})


def test_deselection_points_back_to_existing_row(task, monkeypatch):
    db, job = task
    card = build(task, monkeypatch, "complete")
    row = card["items"][1]
    row["selected"] = False
    gap, = matrix.display(db, job, card)["required_coverage"]["missing"]
    assert gap["point_id"] == row["id"]
    row.update(selected=True, expected="减少")
    assert matrix.display(db, job, card)["required_coverage"]["covered"] == 2


def test_source_revision_is_rechecked(task, monkeypatch):
    db, job = task
    card = build(task, monkeypatch, "complete")
    if job.state.get("delivery_review"):
        title, body = job._review_sources[1]
        job._review_sources[1] = (title, body.replace(BALANCE, "转赠后次数减少"))
    else:
        db.get(Attachment, 1).extracted_text = "## 验收条件\n转赠后次数减少"
        db.flush()
    assert matrix.display(db, job, card)["required_coverage"]["stale"]
    with pytest.raises(HTTPException) as stale:
        matrix.review(db, job, card, card["items"], 1)
    assert stale.value.status_code == 409


def test_redacted_repair_and_no_ocr_or_unrelated_headings(stored, monkeypatch):
    _, db = stored
    doc = db.get(Attachment, 1)
    doc.extracted_text = ("## 验收条件\n1. 新用户验证邮箱 test@example.test。\n"
                          "## 设计备注\n旧版功能已下线。\n[正文图片1 识别文字]\n验收标准：屏幕示例")
    db.flush()
    job = jobs.create(db, "qa", "邮箱", "coverage", [1])
    job.state.update(library_id=1, confirmed={}, message="", delegation=dict(sources=[]))
    monkeypatch.setattr(coverage, "_model_points", lambda *_: [("功能", "旧版功能", "上传规则.docx", False)])
    card = matrix.draft_card(db, job, coverage.build_coverage)
    gap, = matrix.display(db, job, card)["required_coverage"]["missing"]
    assert "test@example.test" not in str(gap)
    new = dict(id="new-private", point=gap["text"], expected=gap["text"], required_id=gap["id"])
    card["items"] = matrix.review(db, job, card, [*card["items"], new], 1, refresh=True)
    assert matrix.display(db, job, card)["required_coverage"]["covered"] == 1
    assert "test@example.test" not in str(card)


def test_same_confirm_request_does_not_enqueue_twice(stored, monkeypatch):
    from app.ai_platform import dispatch
    from app.schemas import ChatRequest

    _, db = stored
    job = jobs.create(db, "qa", "整卡", "coverage", [1, 3])
    job.state.update(library_id=1, confirmed={}, message="", delegation=dict(sources=[]))
    jobs.append(job, "确认范围", [dict(type="zentao_story", story=dict(id=8))])
    db.get(Attachment, 1).extracted_text = f"## 验收标准\n{HOLDER}。{BALANCE}。"
    db.add(Attachment(id=3, filename="提示.md", stored_path="3", uploaded_by="qa",
                      extracted_text=f"## 验收标准\n{NOTICE}。"))
    db.flush()
    monkeypatch.setattr(coverage.llm, "chat_client", lambda: object())
    card = build((db, job), monkeypatch, "missing")
    gap, = matrix.display(db, job, card)["required_coverage"]["missing"]
    new = dict(id="new-ac", point=BALANCE, expected=BALANCE, required_id=gap["id"])
    card["items"] = matrix.review(db, job, card, [*card["items"], new], 1, refresh=True)
    card["revision"] = 2
    jobs.append(job, "核对必测要求", [card])
    db.commit()
    queue = []
    monkeypatch.setattr(dispatch, "enqueue", lambda db, saved, **kwargs: queue.append(saved.id))
    request = ChatRequest(job_id=job.id, card_action=dict(type="confirm_coverage", revision=2, items=card["items"]))
    jobs.prepare(db, "qa", request)
    with pytest.raises(HTTPException) as replay:
        jobs.prepare(db, "qa", request)
    assert replay.value.status_code == 409 and queue == [job.id]


def test_overlong_clause_cannot_be_truncated_into_a_pass(stored):
    _, db = stored
    db.get(Attachment, 1).extracted_text = "验收标准：" + "超" * 2001
    db.flush()
    job = jobs.create(db, "qa", "长条款", "coverage", [1])
    job.state.update(library_id=1, confirmed={}, message="", delegation=dict(sources=[]))
    card = matrix.draft_card(db, job, coverage.build_coverage)
    gap, = matrix.display(db, job, card)["required_coverage"]["missing"]
    assert "2000" in gap["blocked"]
    with pytest.raises(HTTPException):
        matrix.review(db, job, card, card["items"], 1)


def test_duplicate_insert_rejected(task, monkeypatch):
    db, job = task
    card = build(task, monkeypatch, "missing")
    gap, = matrix.display(db, job, card)["required_coverage"]["missing"]
    add = dict(id="new-a", point=BALANCE, expected=BALANCE, required_id=gap["id"])
    with pytest.raises(HTTPException):
        matrix.review(db, job, card, [*card["items"], add, dict(add, id="new-b")], 1, refresh=True)


def test_later_window_cannot_be_repaired_before_processing(stored, monkeypatch):
    _, db = stored
    db.get(Attachment, 1).extracted_text = "## 验收要求\n" + "展示原来的持有人。\n" * 24 + BALANCE
    db.flush()
    job = jobs.create(db, "qa", "续批", "coverage", [1])
    job.state.update(library_id=1, confirmed={}, message="", delegation=dict(sources=[]))
    monkeypatch.setattr(coverage, "_model_points", lambda *_: [("功能", "核对标题", "上传规则.docx", False)])
    card = matrix.draft_card(db, job, coverage.build_coverage)
    assert (card["cursor"], card["total_parts"]) == (1, 2)
    gap = matrix.display(db, job, card)["required_coverage"]["missing"][-1]
    assert gap["part_index"] == 1 and "分析" in gap["blocked"]
    extra = dict(id="new-unread", point=BALANCE, expected=BALANCE, required_id=gap["id"])
    with pytest.raises(HTTPException):
        matrix.review(db, job, card, [*card["items"], extra], 1, refresh=True)
    matrix.extend(db, job, card, coverage.build_coverage, automatic=True)
    ready = matrix.display(db, job, card)["required_coverage"]["missing"][-1]
    assert "blocked" not in ready and ready["id"] == gap["id"]


def test_repeated_quote_resolves_to_the_explicit_section(stored, monkeypatch):
    _, db = stored
    db.get(Attachment, 1).extracted_text = f"{HOLDER}。\n## 验收标准\n{HOLDER}。{BALANCE}。"
    db.add(Attachment(id=3, filename="提示.md", stored_path="3", uploaded_by="qa",
                      extracted_text=f"## 验收标准\n{NOTICE}。"))
    db.flush()
    job = jobs.create(db, "qa", "重复正文", "coverage", [1, 3])
    job.state.update(library_id=1, confirmed={}, message="", delegation=dict(sources=[]))
    monkeypatch.setattr(coverage.llm, "chat_client", lambda: object())
    card = build((db, job), monkeypatch, "complete")
    assert matrix.display(db, job, card)["required_coverage"]["covered"] == 3
    assert "第 3 行" in card["items"][0]["source"]


def test_story_reference_is_not_a_section_break():
    from app.services.required_coverage import clauses

    body = f"## 验收标准\n{HOLDER}。\n#1234 相关约束\n{BALANCE}。\n## 参考\n{NOTICE}"
    rules = clauses([(1, "需求", 0, len(body), body)], {})
    assert {r.text for r in rules.values()} >= {HOLDER, BALANCE}
    assert NOTICE not in {r.text for r in rules.values()}
