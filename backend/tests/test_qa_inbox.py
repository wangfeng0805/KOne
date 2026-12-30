"""Homepage QA follow-ups are personal, actionable and live, even for admins."""
from datetime import datetime, timedelta, timezone

import pytest
from test_core import client

from app.db import SessionLocal, engine, get_db
from app.models import (CaseReview, CaseReviewComment, CaseReviewItem, Library,
                        TestCase, TestPlan, TestPlanCase, User)
from app.services.execution_center import ExecutionBatch, ExecutionRun
from app.services.pilot_defects import PilotDefect


@pytest.fixture
def qa(client, monkeypatch):
    with engine.connect() as conn:
        conn.begin()
        with SessionLocal(bind=conn) as db:
            monkeypatch.setitem(client.app.dependency_overrides, get_db, lambda: db)
            user = db.query(User).filter_by(username="admin").one()
            peer = User(username="inbox_peer", display_name="管理员", password_hash="unused")
            lib = Library(name="个人待办测试库")
            db.add_all([peer, lib])
            db.flush()

            def rows():
                from app.services.qa_inbox import inbox
                db.flush()
                result = inbox(db, user, lib.id)
                assert len({r["key"] for r in result}) == len(result)
                assert "private" not in str(result)
                return result

            yield db, user, peer, lib.id, rows


def add(db, row):
    db.add(row)
    db.flush()
    return row


def test_active_plan_assignments_and_unassigned_owner(qa):
    db, me, peer, lib, rows = qa
    plan = add(db, TestPlan(library_id=lib, owner=me.username, name="执行转赠", environment="UAT"))

    def member(assignee, status="unexecuted", **kw):
        case = add(db, TestCase(library_id=lib, title="用例", **kw))
        return add(db, TestPlanCase(plan_id=plan.id, case_id=case.id, assignee=assignee, exec_status=status))

    assigned = member(me.username)
    orphan = member("")
    member(me.username, "passed")
    member(me.username, status="blocked", environments=["Prod"])
    member(peer.username)
    other = add(db, TestCase(library_id=1, title="private"))
    add(db, TestPlanCase(plan_id=plan.id, case_id=other.id, assignee=me.username))
    todo, = rows()
    assert (todo["kind"], todo["target_id"]) == ("plan", plan.id)
    assert "1 条待执行" in todo["summary"] and "1 条待分派" in todo["summary"]
    orphan.assignee = peer.username
    assert rows()[0]["assignee"] == me.username
    assigned.exec_status = "blocked"
    assert "阻塞" in rows()[0]["summary"]
    assigned.exec_status = "passed"
    assert not rows()
    orphan.assignee = ""
    assert rows()[0]["assignee"] == "__unassigned__"
    plan.status = "completed"
    assert not rows()


def test_follow_up_owner_and_thread_author_without_duplicate_review(qa):
    db, me, peer, lib, rows = qa
    review = add(db, CaseReview(library_id=lib, title="改单", created_by=peer.username, reviewers=[peer.username]))
    case = add(db, TestCase(library_id=lib, title="用例", owner=me.username))
    item = add(db, CaseReviewItem(review_id=review.id, case_id=case.id, review_status="changes_requested"))
    comment = add(db, CaseReviewComment(review_id=review.id, case_id=case.id, item_id=item.id,
                                        author=peer.username, content="private"))
    todo, = rows()
    assert (todo["kind"], todo["target_id"], todo["case_id"]) == ("review", review.id, case.id)
    assert "1 条需修改" in todo["summary"]
    item.review_status = "modified"
    comment.resolution = "fixed"
    assert not rows()
    comment.author = me.username
    assert "待确认" in rows()[0]["summary"]
    review.reviewers = [me.username]
    assert not rows()
    review.reviewers = [peer.username]
    review.status = "completed"
    assert not rows()


def test_batch_review_defect_recheck_retest_and_plan_dedup(qa):
    db, me, peer, lib, rows = qa
    case = add(db, TestCase(library_id=lib, title="用例"))
    plan = add(db, TestPlan(library_id=lib, name="计划"))
    pc = add(db, TestPlanCase(plan_id=plan.id, case_id=case.id, assignee=me.username))
    batch = add(db, ExecutionBatch(owner_id=me.id, library_id=lib, plan_id=plan.id,
                                   name="批次", version="v1", environment="UAT"))

    def run(**kw):
        return add(db, ExecutionRun(batch_id=batch.id, case_id=case.id, case_title="用例",
                                    case_revision=1, product="", module_name="", steps=[], priority=1,
                                    version="v1", environment="UAT", pilot=False, actual="private", **kw))

    task = run(state="review", outcome="failed")
    todo, = rows()
    assert (todo["kind"], todo["target_id"], todo["batch_id"]) == ("execution", task.id, batch.id)
    assert "人工复核" in todo["summary"]
    pc.exec_status = "failed"
    task.state = "done"
    defect = add(db, PilotDefect(run_id=task.id, product="会员", title="private", steps="private", source="manual"))
    assert "缺陷草稿" in rows()[0]["summary"]
    defect.status = "unknown"
    assert "核对" in rows()[0]["summary"]
    defect.status, defect.bug_id = "linked", 123
    assert not rows()
    defect.fix_version = "v2"
    assert "复测" in rows()[0]["summary"]
    case.revision += 1
    assert not rows()
    case.revision -= 1
    retry = run(parent_id=task.id, state="ready")
    assert [r["target_id"] for r in rows()] == [retry.id]
    retry.state = "running"
    retry.expires_at = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=1)
    assert not rows()
    retry.expires_at -= timedelta(hours=2)
    assert "接管" in rows()[0]["summary"]
    retry.state = "paused"
    assert rows()[0]["target_id"] == retry.id
    batch.owner_id = peer.id
    assert not rows()
    batch.owner_id = me.id
    batch.library_id = 1
    assert not rows()


def test_governance_owner_scope_matches_drill_down(qa, client):
    db, me, peer, lib, rows = qa
    for owner in (me.username, peer.username):
        add(db, TestCase(library_id=lib, owner=owner, title="用例", created_at=datetime.now() - timedelta(days=100)))
    todo, = rows()
    assert todo["kind"] == "governance"
    url = f"/api/case-governance/stale?library_id={lib}"
    assert client.get(url).json()["total"] == 2
    mine = client.get(url + "&mine=true").json()
    assert mine["total"] == 1 and mine["items"][0]["case_id"] == todo["target_id"]
    db.get(TestCase, todo["target_id"]).status = "deprecated"
    assert not rows()


def test_work_report_scope_and_live_state(qa, client):
    from app.services.auth import create_token

    db, me, peer, lib, rows = qa
    # Having the same display name, or being named on an assignment, never
    # grants platform test permissions.
    plan = add(db, TestPlan(library_id=lib, name="待分派", owner=me.username))
    case = add(db, TestCase(library_id=lib, title="用例"))
    pc = add(db, TestPlanCase(plan_id=plan.id, case_id=case.id))
    path = f"/api/platform/work-report?library_id={lib}"
    card, = rows()
    assert card in client.get(path).json()["inbox"]
    assert card not in client.get("/api/platform/work-report?library_id=1").json().get("inbox", [])
    pc.assignee = peer.username
    db.flush()
    assert not rows()
    auth = {"Authorization": "Bearer " + create_token(peer)}
    assert not client.get(path, headers=auth).json().get("inbox")
