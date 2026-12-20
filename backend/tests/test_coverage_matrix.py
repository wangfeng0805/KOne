"""Coverage is grounded in this job's evidence, including during offline fallback."""
from types import SimpleNamespace
import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session


@pytest.fixture
def matrix(monkeypatch):
    from app.db import Base
    from app.models import Attachment, Library, TestCase
    from app.services import coverage

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(Library(id=1, name="验收用例"))
        db.add_all([
            Attachment(id=1, filename="上传规则.docx", stored_path="1", uploaded_by="qa",
                       extracted_text="仅允许管理员上传图片。单张图片不超过 10 MB。"),
            Attachment(id=2, filename="其他项目.docx", stored_path="2", uploaded_by="other",
                       extracted_text="未发布的其他业务规则"),
            TestCase(id=42, library_id=1, title="仅允许管理员上传图片",
                     steps=[{"step": "非管理员上传", "expected": "操作被拒绝"}]),
        ])
        db.commit()
        monkeypatch.setattr(coverage.llm, "chat_client", lambda: None)
        monkeypatch.setattr(coverage.cases, "search", lambda *a, **kw: [])
        yield coverage, db
    engine.dispose()


def test_fallback_reuse_boundary_and_selection(matrix):
    coverage, db = matrix
    points = coverage.build_coverage(db, "qa", 1, [1], {}, "")
    reuse = next(p for p in points if p["action"] == "复用")
    assert reuse["case_id"] == 42 and not reuse["selected"]
    limit = next(p for p in points if p["dimension"] == "边界值")
    assert "10 MB" in limit["point"] and "上传规则.docx" in limit["source"]
    assert limit["action"] == "新增" and limit["selected"]
    assert len({p["id"] for p in points}) == len(points)
    prompt = coverage.coverage_prompt(points)
    assert limit["id"] in prompt and reuse["id"] not in prompt
    assert "point_ids" in prompt
    limit["selected"] = False
    assert limit["id"] not in coverage.coverage_prompt(points)


def test_restrict_attachments_to_owner(matrix):
    coverage, db = matrix
    points = coverage.build_coverage(db, "qa", 1, [2], {"selected_scopes": ["会员积分兑换"]}, "")
    assert any("会员积分兑换" in p["point"] for p in points)
    assert "未发布" not in str(points)


def test_grounded_llm_points_and_candidate(matrix, monkeypatch):
    coverage, db = matrix

    def create(**kwargs):
        assert "仅允许管理员" in kwargs["messages"][-1]["content"]
        result = {"points": [
            {"source_id": 1, "dimension": "权限", "quote": "仅允许管理员上传图片",
             "point": "禁止非管理员上传图片"},
            {"source_id": 1, "dimension": "边界值", "quote": "单张图片不超过 10 MB",
             "point": "文件上限 99 MB"},
            {"source_id": 1, "dimension": "兼容性", "quote": "安卓专用", "point": "仅安卓可用"},
        ]}
        message = SimpleNamespace(content=json.dumps(result))
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])

    fake = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setattr(coverage.llm, "chat_client", lambda: fake)
    monkeypatch.setattr(coverage.cases, "search", lambda *args, **kwargs: [
        {"id": 42, "similarity": .92, "title": "仅允许管理员上传图片", "status": "active"}])
    points = coverage.build_coverage(db, "qa", 1, [1], {}, "")
    assert "99 MB" not in str(points) and "安卓" not in str(points)
    match = next(p for p in points if "禁止非管理员" in p["point"])
    assert match["case_id"] == 42 and match["action"] == "补充" and match["selected"]


def test_unanswered_rules_and_failure_are_not_invented(matrix, monkeypatch):
    coverage, db = matrix
    monkeypatch.setattr(coverage.llm, "chat_client", lambda: SimpleNamespace(chat=None))
    points = coverage.build_coverage(db, "qa", 1, [], {"answers": [
        {"question": "撤销后是否可重试？", "answer": ""},
    ]}, "")
    assert any("撤销" in p["point"] and p["action"] == "待确认" for p in points)
    assert not coverage.coverage_prompt(points)



def test_uncertain_gaps_remain_reviewable(matrix):
    coverage, db = matrix
    points = coverage.build_coverage(db, "qa", 1, [1], {}, "")
    retry = next(p for p in points if "中断" in p["point"])
    assert retry["action"] == "待确认" and not retry["selected"]
    assert retry["id"] not in coverage.coverage_prompt(points)


def test_uncovered_scope_and_long_input_are_visible(matrix, monkeypatch):
    from app.models import Attachment

    coverage, db = matrix
    db.get(Attachment, 1).extracted_text += "内容" * 20000
    db.flush()
    monkeypatch.setattr(coverage, "_model_points", lambda *_: [
        ("权限", "上传权限校验", "上传规则.docx · 仅允许管理员上传图片", False),
    ])
    points = coverage.build_coverage(db, "qa", 1, [1], {"selected_scopes": ["上传权限", "图片删除"]}, "")
    assert any(p["point"] == "图片删除" for p in points)
    assert any("截断" in p["point"] and p["action"] == "待确认" for p in points)


def test_manual_new_scope_requires_confirmation(matrix):
    from fastapi import HTTPException
    from app.services.matrix import review

    _, db = matrix
    job = SimpleNamespace(state={"confirmed": {}})
    original = [dict(id=f"T{i}", point=f"核对配置项{i}", unclear=True,
                     selected=False, action="待确认") for i in range(20)]
    card = {"items": original}
    rows = [dict(p, selected=True, action="新增") for p in original]
    with pytest.raises(HTTPException, match="澄清"):
        review(db, job, card, rows)
    for row in rows:
        row["confirm_new"] = True
    result = review(db, job, card, rows)
    assert len(result) == 20
    assert all(p["selected"] and p["action"] == "新增" and p["confirm_new"] for p in result)
    rows[0]["action"] = "待确认"
    with pytest.raises(HTTPException, match="澄清"):
        review(db, job, card, rows)
