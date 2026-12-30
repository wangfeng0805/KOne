"""Read the demonstration through the same services as the testing workbench."""
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.ai_platform import pool, work_report
from app.api import cases as case_api
from app.db import Base
from app.models import (Assignment, CaseReview, GenerationJob, Library, Profile, TestCase, TestExecutionLog,
                        TestPlan, User)
from app.schemas import DraftAccept
from app.services import case_reviews, jobs, matrix, test_plans


@pytest.fixture
def seeded():
    from app.demo.testing import seed
    from app.services import delivery_analysis  # noqa: F401 – register review jobs for work_report.today

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine, autoflush=False) as db:
        users = {name: User(username=name, role="admin" if name == "admin" else "member",
                            display_name=name, password_hash="!")
                 for name in ("pm", "qa", "admin", "pmo", "dev")}
        library = Library(name="演示用例库")
        db.add_all([*users.values(), library])
        db.flush()
        db.add(Profile(user_id=users["qa"].id, jobs=["QA"]))
        db.flush()
        plans = seed(db, users, library, work_report.now().date())
        assert [p.product for p in plans] == ["星港票务", "青禾会员"]
        db.flush()
        yield db, users, library, plans
    engine.dispose()


def test_plan_details_and_independent_history(seeded):
    db, _, library, plans = seeded
    current = test_plans.get_plan(db, plans[0].id)
    assert {r["exec_status"] for r in current["items"]} >= {"passed", "failed", "blocked", "unexecuted"}
    assert all(r["applicable"] and r["module_path"] for r in current["items"])
    assert any(r["last_expectation"] and r["steps"][0]["matched_override"] for r in current["items"])
    previous = db.query(TestPlan).filter_by(library_id=library.id, status="completed").one()
    earlier = test_plans.get_plan(db, previous.id)["items"]
    assert any(a["case_id"] == b["case_id"] and a["exec_status"] != b["exec_status"]
               for a in earlier for b in current["items"])
    assert db.query(TestExecutionLog).count() > len(current["items"])
    assert case_reviews.inspect_stale_cases(db, library_id=library.id)["summary"]["never_executed"]
    for log in db.query(TestExecutionLog):
        assert db.get(TestCase, log.case_id).created_at < log.executed_at
    review = case_reviews.get_review(db, db.query(CaseReview).first().id)
    assert any(item["comments"] and item["comments"][0]["replies"] for item in review["items"])


@pytest.mark.parametrize("actor", ["qa", "admin"])
def test_seeded_jobs_can_review_drafts(seeded, actor, monkeypatch):
    db, users, library, _ = seeded
    rows = pool.collect(db, actor, library.id)
    assert all(rows[f"req:{key}"]["points"] and rows[f"req:{key}"]["case_count"] for key in (8601, 8602))
    job = db.query(GenerationJob).filter_by(owner=actor, status="partial").one()
    report = work_report.today(db, users[actor])
    delegated = report["delegated"]
    item, = delegated["tasks"]
    assert item["id"] == job.id and item["reviews"] == 1 and item["title"].startswith("#8601 ")
    assignment = db.get(Assignment, job.id)
    assert assignment.actor == actor and assignment.worker_id == item["worker_id"]
    worker = next(w for w in delegated["workers"] if w["id"] == assignment.worker_id)
    assert worker["tasks"] == [item] and item["worker_name"] == worker["name"]
    assert worker["assigned"] == worker["analyses"] == 1
    assert worker["generated"] == 2 and worker["reused"] == 1
    assert not delegated["running"] and not delegated["queued"] and not report["kasiqa"]["tasks"]
    completed = db.query(GenerationJob).filter_by(owner=actor, status="completed").one()
    assert completed.title.startswith("#8602 ") and not completed.state.get("delegation")
    assert rows["req:8601"]["doc_count"] and rows["req:8601"]["done_count"]
    points = matrix.display(db, job, jobs.card_of(job, "coverage"))["items"]
    assert all(row["operation"] and row["expected"] and not row["stale_case"] for row in points)
    assert any(row["action"] == "复用" and row["selected"] for row in points)
    drafts = [row for row in jobs.draft_map(job).values() if not row.get("accepted_case_id")]
    assert drafts and all(d["point_ids"][0] in {p["id"] for p in points} for d in drafts)
    monkeypatch.setattr(case_api.case_svc, "sync_index", lambda *args: None)
    body = DraftAccept(job_id=job.id, library_id=library.id, drafts=drafts)
    ids = case_api.accept_drafts(body, db, users[actor])["created"]
    assert len(ids) == len(drafts) and db.get(TestCase, ids[0]).product == "星港票务"
    assert job.status == "completed"
    assert not work_report.today(db, users[actor])["delegated"]["tasks"]
