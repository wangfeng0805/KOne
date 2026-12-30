"""Requirement panorama reads local snapshots only, never a real tracker."""
from datetime import datetime

import pytest
from sqlalchemy import event
from sqlalchemy.orm import Session

from test_delivery_bugs import engine, project
from test_delivery_delegate import handoff
from test_delivery_review import materials
from app.ai_platform.records import Feedback, Profile, UserRequirement
from app.models import DraftReceipt, GenerationJob, Library, Operation, TestCase as Case, User
from app.services import jobs, panorama_external


@pytest.fixture
def register(engine):
    with Session(engine, autoflush=False, expire_on_commit=False) as db:
        admin = User(username="admin", role="admin", password_hash="disabled")
        db.add_all([admin, Library(id=1, name="默认用例库")])
        db.flush()
        yield db, admin


def imported(library, external, **data):
    return UserRequirement(library_id=library, external=external, title="退款", description="已导入",
                           url=f"https://example.org/story-view-{external}.html", **data)


def story(db, owner, code, title):
    return jobs.story_job(db, owner, dict(
        story=dict(id=code, title=title, status="active", url="javascript:private"),
        tasks=[dict(id=1, name="开发", status="已完成", url="https://name:secret@example.org")],
        sources=[dict(title="退款 PRD", url="https://example.org/prd", source_type="feishu",
                      text="原始正文", files=[{"key": "私有存储路径"}])], attachment_ids=[]))


def test_merge_and_scope(register):
    db, admin = register
    reader = User(username="panorama_reader", role="member", password_hash="disabled")
    other = Library(name="独立测试库")
    db.add_all([reader, other])
    db.flush()
    db.add_all([
        imported(1, "80", kind="SR", external_links={"feishu": ["https://example.org/prd"],
                  "figma": ["https://example.org/design"], "other": ["javascript:secret"]}),
        imported(1, "801", kind="UR", stage="released"),
        imported(other.id, "81"),
        Case(library_id=1, requirement_ids="80，#80", title="退款用例", prd_doc="https://example.org/prd",
             design_doc="https://example.org/design；设计说明"),
        Case(library_id=1, requirement_ids="80", title="废弃", status="deprecated"),
        Case(library_id=1, requirement_ids="82", title="删除", status="deleted"),
        Case(library_id=other.id, requirement_ids="80", title="他库"),
    ])
    first = story(db, "admin", 80, "退款")
    first.updated_at = datetime(2026, 1, 1)
    latest = story(db, "admin", 80, "退款新")
    latest.updated_at = datetime(2026, 1, 2)
    latest.status = "completed"
    story(db, reader.username, 80, "他人分析")
    story(db, "admin", 80, "他库分析").state["library_id"] = other.id
    db.flush()
    assert not panorama_external.rows(db, reader, 1)
    records = panorama_external.rows(db, admin, 1)
    assert set(records) == {"req:80", "req:801"}
    row = records["req:80"]
    assert row["kind"] == "SR" and row["shared"] and row["mine"] and row["pending"] and row["active"]
    assert row["title"] == "退款新" and row["job_count"] == 2 and row["case_count"] == 1
    assert row["doc_count"] == 3 and "description" not in row and "documents" not in row
    assert records["req:801"]["kind"] == "UR" and records["req:801"]["released"]
    assert not records["req:801"]["mine"]
    details = panorama_external.rows(db, admin, 1, "req:80")
    assert set(details) == {"req:80"}
    detail = details["req:80"]
    assert [job["id"] for job in detail["jobs"]] == [latest.id, first.id]
    assert [case["title"] for case in detail["cases"]] == ["退款用例"]
    assert detail["description"] == "已导入"
    assert detail["tasks"][0]["name"] == "开发"
    assert {doc["kind"] for doc in detail["documents"]} == {"PRD", "设计文档"}
    assert len(detail["documents"]) == detail["doc_count"]
    for secret in ("原始正文", "私有存储路径", "他人分析", "他库", "javascript:", "secret"):
        assert secret not in str(details)


def test_personal_analyses_and_local_review_exclusion(register):
    db, admin = register
    for source, url, status in [("personal_story", "#90", "reading"),
                                ("delegation", "https://demo.chandao.net/story-view-90.html", "queued")]:
        job = jobs.create(db, "admin", "等待读取", status, [])
        job.state[source] = {"url": url}
    upload = jobs.create(db, "admin", "同标题", "analysis", [])
    jobs.append(upload, "上传", [dict(type="local_prd", filename="待分析.docx", preview="机密")])
    another = jobs.create(db, "admin", "同标题", "interrupted", [])
    jobs.append(another, "上传", [dict(type="local_prd", filename="另一份.docx")])
    local = story(db, "admin", 90, "研发管理评审")
    local.state["delivery_review"] = {"story_id": 90}
    case = Case(library_id=1, requirement_ids="90", title="本地采纳")
    db.add(case)
    jobs.create(db, "admin", "非需求", "analysis", []).state["bug_id"] = 11
    db.flush()
    db.add(DraftReceipt(job_id=local.id, draft_id="d1", case_id=case.id))
    db.flush()
    key = "job:" + upload.id
    rows = panorama_external.rows(db, admin, 1)
    assert set(rows) == {"req:90", key, "job:" + another.id}
    assert rows["req:90"]["active"] and rows["req:90"]["job_count"] == 2
    assert not rows["req:90"]["shared"] and not rows["req:90"]["case_count"]
    assert rows["job:" + another.id]["pending"]
    detail = panorama_external.rows(db, admin, 1, key)[key]
    assert not detail["external"] and "机密" not in str(detail)
    assert detail["documents"] == [dict(title="待分析.docx", kind="PRD", url="")]
    assert not panorama_external.rows(db, admin, 1, "job:" + local.id)


def test_newest_story_progress_while_dispatch_is_queued(register):
    db, admin = register
    old = story(db, "admin", 502, "已读取")
    old.updated_at = datetime(2025, 1, 1)
    old.status = "completed"
    queued = jobs.create(db, "admin", "#502 禅道需求", "queued", [])
    queued.state["personal_story"] = {"url": "#502"}
    queued.updated_at = datetime(2025, 2, 2)
    db.add_all([
        imported(1, "502", kind="SR", status="closed", stage="released", last_edited_date="2025-01-30"),
        imported(1, "503", kind="UR", status="closed", stage="developing"),
    ])
    case = Case(library_id=1, requirement_ids="502", title="下单",
                prd_doc="https://example.org/prd；http://127.0.0.1/secret",
                design_doc="https://example.org/design；https://example.org/?token=secret")
    db.add(case)
    db.flush()
    records = panorama_external.rows(db, admin, 1)
    row = records["req:502"]
    assert row["analysis"] == "queued" and row["released"] and row["active"]
    assert row["title"] == "退款" and row["task_count"] == 1
    assert not records["req:503"]["active"]
    assert row["_case_ids"] == [case.id]
    assert set(row["_doc_urls"]) == {"https://example.org/prd", "https://example.org/design"}
    assert set(row["_job_statuses"]) == {"queued", "completed"}
    detail = panorama_external.rows(db, admin, 1, row["key"])[row["key"]]
    assert detail["task_count"] == len(detail["tasks"]) == 1
    assert detail["_doc_urls"] == row["_doc_urls"] and "secret" not in str(detail)


def test_live_qa_permissions_and_bounded_query_count(register):
    db, _ = register
    tester = User(username="qa", role="member", password_hash="disabled")
    db.add(tester)
    db.flush()
    profile = Profile(user_id=tester.id, jobs=["QA"])
    db.add(profile)
    story(db, "admin", 503, "管理员私有")
    story(db, tester.username, 503, "我的分析")
    db.flush()

    def read():
        statements = []
        conn = db.connection()

        def capture(_conn, _cursor, statement, *_):
            statements.append(statement)

        event.listen(conn, "before_cursor_execute", capture)
        try:
            data = panorama_external.rows(db, tester, 1)
        finally:
            event.remove(conn, "before_cursor_execute", capture)
        assert "管理员私有" not in str(data)
        return data, len(statements)

    small, count = read()
    assert small["req:503"]["title"] == "我的分析" and not small["req:503"]["shared"]
    for number in range(100, 125):
        db.add(imported(1, str(number), kind="SR"))
        db.add(Case(library_id=1, title="退款", requirement_ids=str(number), prd_doc="需求文档"))
    db.flush()
    large, after = read()
    assert len(large) == 26 and large["req:124"]["doc_count"] == 1
    assert after <= count + 1
    profile.jobs = ["PM"]
    db.flush()
    assert panorama_external.rows(db, tester, 1, "req:503") == {}


def test_unconfirmed_upload_does_not_attach_to_guessed_requirement(register):
    db, admin = register
    db.add_all([imported(1, "91", kind="SR"), imported(1, "92", kind="SR")])
    upload = jobs.create(db, "admin", "退款", "decision", [])
    jobs.append(upload, "上传", [dict(type="local_prd", filename="退款.docx")])
    jobs.append(upload, "请确认", [dict(type="decision_card", meta={"requirement_ids": "#91"})])
    db.flush()
    before = panorama_external.rows(db, admin, 1)
    assert not before["req:91"]["mine"] and before["job:" + upload.id]["mine"]
    upload.state["confirmed"] = {"meta": {"requirement_ids": "#92"}}
    jobs.save(upload)
    db.flush()
    after = panorama_external.rows(db, admin, 1)
    assert set(after) == {"req:91", "req:92"}
    assert not after["req:91"]["mine"] and after["req:92"]["mine"]


def test_deleted_review_conversation_keeps_admitted_cases_local(handoff, materials):
    session, params, queue = handoff
    _, _, client, auth = materials
    qa = auth["qa"]
    key = client.post("/api/delivery/delegate", json=params, headers=qa).json()["job_id"]
    assert len(queue) == 1
    with session() as db:
        # Keep the worker offline. Only admission and deletion matter to this read model.
        db.get(GenerationJob, key).status = "completed"
        # A tester can edit the design label before admitting a draft.
        case = Case(library_id=1, title="保留的评审用例", source="ai",
                    requirement_ids=f"SR-{params['story_id']}", design_doc="手工修改")
        db.add(case)
        db.flush()
        cid = case.id
        db.add(DraftReceipt(job_id=key, draft_id="local", case_id=cid))
        db.add(Feedback(job_id=key, draft_id="local", actor="qa", decision="edited",
                        case_id=cid, fields=["design_doc"]))
        db.commit()
        assert not panorama_external.rows(db, db.query(User).filter_by(username="qa").one(), 1)

    path = "/api/jobs/" + key
    version = client.get(path + "/deletion", headers=qa).json()["version"]
    response = client.request("DELETE", path, headers=qa, json={"version": version, "delete_cases": False})
    assert response.is_success, response.text
    with session() as db:
        assert db.get(Case, cid) and not db.query(DraftReceipt).filter_by(case_id=cid).count()
        assert not panorama_external.rows(db, db.query(User).filter_by(username="qa").one(), 1)


def test_legacy_orphan_requires_exact_native_signature(register):
    db, admin = register
    signature = "研发需求 SR #99 · 第 1 轮 技术设计"
    for source, code, design, title in (
        ("ai", "SR-99", signature, "本地旧评审"),
        ("manual", "SR-99", signature, "手工录入"),
        ("ai", "SR-9", signature, "不同编号"),
        ("ai", "SR-99", signature + " 附录", "后缀不同"),
    ):
        db.add(Case(library_id=1, requirement_ids=code, title=title, source=source, design_doc=design))
    ext = Case(library_id=1, requirement_ids="SR-99", title="禅道委派", source="ai", design_doc=signature)
    db.add(ext)
    db.flush()
    # Positive external dispatch evidence wins over a coincidentally identical label.
    db.add(Operation(actor="admin", action="委派测试任务", target="z-job", detail="禅道 #99 · 小卡"))
    db.add(Feedback(job_id="z-job", draft_id="z-draft", actor="admin", decision="accepted",
                    case_id=ext.id, fields=[]))
    db.flush()
    detail = panorama_external.rows(db, admin, 1, "req:SR-99")["req:SR-99"]
    assert {c["title"] for c in detail["cases"]} == {"手工录入", "后缀不同", "禅道委派"}
    assert panorama_external.rows(db, admin, 1)["req:SR-9"]["case_count"] == 1
