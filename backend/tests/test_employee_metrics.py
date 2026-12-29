"""Attribution stays with the original employee, including after a retry or rename."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import create_engine, text

from app import db as database
from app.ai_platform import work_report as wr
from app.ai_platform.records import WorkEvent
from app.ai_platform.workforce import Assignment
from app.db import SessionLocal
from app.models import GenerationJob, Operation, User
from app.services.auth import create_token
from test_core import add_tester, client
from test_delegate import assign, queue, report


def test_legacy_event_upgrade_is_repeatable(monkeypatch):
    engine = create_engine("sqlite://")
    monkeypatch.setattr(database, "engine", engine)
    with engine.begin() as tx:
        tx.execute(text("CREATE TABLE ai_work_events (id INTEGER PRIMARY KEY, actor VARCHAR(64), "
                        "day DATE, kind VARCHAR(32), amount INTEGER)"))
        tx.execute(text("INSERT INTO ai_work_events (actor, day, kind, amount) VALUES "
                        "('tester','2026-12-20','delegated.generated',3),"
                        "('tester','2026-12-20','delegated.generated',5)"))
    database.ensure_schema()
    database.ensure_schema()
    with engine.connect() as tx:
        rows = tx.execute(text("SELECT job_id, worker_id, amount FROM ai_work_events ORDER BY id")).all()
        assert rows == [(None, None, 3), (None, None, 5)]


def test_employee_report_groups_jobs_events_and_queues(client, monkeypatch):
    clock = datetime(2026, 12, 20, 23, 59, tzinfo=ZoneInfo("Asia/Shanghai"))
    monkeypatch.setattr(wr, "now", lambda: clock)
    current = clock.astimezone(timezone.utc).replace(tzinfo=None)
    yesterday = current - timedelta(days=1)
    actor = "employee_report"
    with SessionLocal() as db:
        user = User(username=actor, password_hash="unused")
        add_tester(db, user)
        db.commit()
        headers = {"Authorization": "Bearer " + create_token(user)}

    def report():
        return client.get("/api/platform/work-report", headers=headers).json()["delegated"]

    initial = report()
    assert len(initial["workers"]) == 5
    first, second = initial["workers"][:2]

    with SessionLocal() as db:
        def add(key, status, worker=None, when=current, card=None):
            state = dict(delegation={"employee": "kasiqa", "note": "confidential"},
                         messages=[dict(cards=[card] if card else [])])
            if worker:
                state["delegation"]["worker_id"] = worker["id"]
                db.add(Assignment(actor=actor, job_id=key, role="kasiqa",
                                  worker_id=worker["id"], assigned_at=when))
            job = GenerationJob(owner=actor, id=key, title=key, status=status, updated_at=when, state=state)
            db.add(job)
            return job

        add("staff-review", "decision", first, card=dict(type="decision_card", questions=[dict(id="q")]))
        add("staff-running", "analysis", second)
        add("staff-old", "completed", first, yesterday)
        completed = add("staff-done", "completed", second)
        pinned = add("staff-queue-pinned", "queued", second, yesterday)
        automatic = add("staff-queue-auto", "queued")
        pinned.state["delegation"]["queue_order"] = 2
        automatic.state["delegation"]["queue_order"] = 1
        add("staff-legacy", "failed")
        for key, at in [("staff-review", current), ("staff-review", current),
                        ("staff-done", current), ("staff-old", yesterday), ("staff-old", current),
                        ("staff-legacy", current)]:
            db.add(Operation(actor=actor, action="提交需求分析", target=key, created_at=at,
                             detail=wr.DELEGATED_ANALYSIS))
        for _ in range(2):
            wr.record_work(db, actor, delegated=True, job=completed, generated=3, reused=2)
        wr.record_work(db, actor, delegated=True, generated=5)
        wr.record_work(db, actor, generated=10)
        db.commit()
        events = db.query(WorkEvent).filter_by(actor=actor, job_id=completed.id).all()
        assert len(events) == 2 and all(e.worker_id == second["id"] for e in events)
    result = report()
    assert "confidential" not in str(result)
    assert "staff-review" not in client.get("/api/platform/work-report").text
    assert (result["assigned"], result["analyses"], result["generated"], result["reused"]) == (3, 3, 8, 2)
    one, two = result["workers"][:2]
    assert (one["assigned"], one["analyses"], one["generated"], one["clarifications"]) == (1, 1, 0, 1)
    assert (two["assigned"], two["analyses"], two["generated"], two["reused"]) == (2, 1, 3, 2)
    assert [t["id"] for t in two["running"]] == ["staff-running"]
    assert [t["id"] for t in two["completed"]] == ["staff-done"]
    assert [t["id"] for t in one["tasks"]] == ["staff-review"]
    assert [t["id"] for t in two["queued"]] == ["staff-queue-pinned"]
    assert [t["id"] for t in result["queued"]] == ["staff-queue-auto", "staff-queue-pinned"]
    assert result["queued"][0]["worker_id"] is None
    assert next(t for t in result["tasks"] if t["id"] == "staff-legacy")["worker_id"] is None
    rename = client.patch("/api/platform/workers/" + second["id"],
                          json={"role": "kasiqa", "name": "订单小卡"}, headers=headers)
    assert rename.is_success
    renamed = report()["workers"][1]
    assert renamed["name"] == renamed["completed"][0]["worker_name"] == "订单小卡"
    assert renamed["generated"] == 3 and renamed["id"] == second["id"]
    with SessionLocal() as db:
        db.delete(db.get(GenerationJob, "staff-done"))
        db.commit()
    after_deletion = report()["workers"][1]
    assert not after_deletion["completed"]
    assert (after_deletion["assigned"], after_deletion["analyses"], after_deletion["generated"]) == (2, 1, 3)
    clock += timedelta(minutes=1)
    tomorrow = report()
    assert not tomorrow["completed"] and len(tomorrow["tasks"]) == len(tomorrow["queued"]) == 2
    assert all(not worker[key] for worker in tomorrow["workers"]
               for key in ("assigned", "analyses", "generated", "reused", "completed"))


def test_real_delegation_attributes_all_output_to_the_named_worker(client, queue):
    before = next(w for w in reversed(report(client)["workers"]) if not w["temporary"])
    job_id = assign(client, worker_id=before["id"])
    queue.pop()()
    after = next(w for w in report(client)["workers"] if w["id"] == before["id"])
    assert [j["id"] for j in after["tasks"] if j["id"] == job_id] == [job_id]
    for metric in ("assigned", "analyses", "generated", "reviews"):
        assert after[metric] == before[metric] + 1
