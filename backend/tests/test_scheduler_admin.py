"""Live scheduling policy, private worker views and turn-based metrics."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta
from threading import Event
from types import SimpleNamespace

from test_core import add_tester, client
from test_delegate import assign, queue
from app.ai_platform import dispatch, scheduling, workforce
from app.config import settings
from app.db import SessionLocal, engine
from app.models import GenerationJob, Operation, User
from app.services.auth import create_token


URL = "/api/platform/scheduler"
LEGACY = dict(global_limit=10, user_limit=5, queue_limit=50, aging_minutes=15, revision=0)
DEFAULT = dict(LEGACY, resident_count=5, burst_limit=10, borrowing_enabled=True)


def member(actor):
    with SessionLocal() as db:
        user = User(username=actor, password_hash="unused", display_name="测试同事")
        add_tester(db, user)
        db.commit()
        return {"Authorization": "Bearer " + create_token(user)}


def test_admin_only_and_validation(client, monkeypatch):
    auth = member("policy_qa")
    assert client.get(URL, headers=auth).status_code == 403
    assert client.put(URL, headers=auth, json=DEFAULT).status_code == 403
    monkeypatch.setattr(settings, "AI_WORKER_CONCURRENCY", 8)
    assert client.get(URL).json()["config"] == dict(DEFAULT, global_limit=8)
    for invalid in ({"global_limit": 33}, {"global_limit": False}, {"user_limit": 0},
                    {"resident_count": 0}, {"resident_count": 33}, {"resident_count": True},
                    {"burst_limit": 0}, {"burst_limit": 33}, {"burst_limit": 4},
                    {"burst_limit": True}, {"borrowing_enabled": 1}, {"borrowing_enabled": "false"},
                    {"borrowing_enabled": None}, {"queue_limit": 501}, {"aging_minutes": 121}, {"unmanaged": 1}, {"revision": -1}):
        assert client.put(URL, json={**DEFAULT, **invalid}).status_code == 422
    assert client.put(URL, json={"revision": 0}).status_code == 422


def test_policy_lock_wait_leaves_connections_for_dispatch(client, monkeypatch):
    # Dispatch holds the policy lock before taking a DB connection. Admin requests
    # must not hold the entire connection pool while waiting for the same lock.
    policy_lock = dispatch.policy_lock
    waiting = Event()

    @contextmanager
    def observe_wait():
        waiting.set()
        with policy_lock:
            yield

    monkeypatch.setattr(dispatch, "policy_lock", observe_wait())
    with ThreadPoolExecutor(max_workers=1) as pool:
        with policy_lock:
            before = engine.pool.checkedout()
            future = pool.submit(client.put, URL, json=dict(DEFAULT, revision=999))
            assert waiting.wait(5)
            assert engine.pool.checkedout() == before
        assert future.result(timeout=5).status_code == 409


def test_concurrent_changes_apply_once_and_wake_dispatcher(client, monkeypatch):
    with SessionLocal() as db:
        previous = db.query(Operation).filter_by(actor="admin", action="调整数字员工调度").count()
    observed = []

    def inspect_policy():
        with SessionLocal() as db:
            observed.append(scheduling.get_config(db).revision)

    monkeypatch.setattr(dispatch, "pump", inspect_policy)
    try:
        for revision in (0, 1):
            def change(limit):
                return client.put(URL, json=dict(DEFAULT, global_limit=limit, revision=revision))
            with ThreadPoolExecutor(max_workers=2) as pool:
                responses = list(pool.map(change, [2, 3]))
            assert sorted(r.status_code for r in responses) == [200, 409]
            saved = next(r.json() for r in responses if r.status_code == 200)
            assert saved["config"]["revision"] == revision + 1
            assert saved["config"] == client.get(URL).json()["config"]
        assert observed == [1, 2]
        with SessionLocal() as db:
            assert db.query(Operation).filter_by(actor="admin", action="调整数字员工调度").count() == previous + 2
    finally:
        with SessionLocal() as db:
            db.query(scheduling.Policy).delete()
            db.commit()


def test_dashboard_refreshes_if_policy_changes_during_snapshot(client, monkeypatch):
    observed = []

    def race(db, config, actor=None):
        observed.append(config.revision)
        if not config.revision:
            with SessionLocal() as writer:
                assert scheduling.save_config(writer, config.model_copy(update={"global_limit": 2}))
                writer.commit()
        return []

    monkeypatch.setattr(dispatch, "snapshot", race)
    try:
        result = client.get(URL).json()
        assert observed == [0, 1]
        assert result["config"]["revision"] == 1
        assert result["summary"]["available"] == 2
    finally:
        with SessionLocal() as db:
            db.query(scheduling.Policy).delete()
            db.commit()


def task(actor, job_id, status="queued"):
    return dict(id=job_id, role="kasiqa", actor=actor, stage="analysis", worker_name="小卡 01",
                status=status, priority=2, effective_priority=1, wait_seconds=970,
                run_seconds=30 if status == "running" else 0, reason="等待空闲员工",
                origin="private value", title="private value")


def test_scheduler_metadata_and_private_report(client, monkeypatch):
    actor = "scheduler_report_qa"
    auth = member(actor)
    rows = [task(actor, "queue-demo"), task(actor, "run-demo", "running"),
            task("other_account", "someone-else", "running")]
    rows[-1]["wait_seconds"] = 1200

    viewers = []

    def snapshot(db, config, actor=None):
        viewers.append(actor)
        return [r for r in rows if actor is None or actor == r["actor"]]

    monkeypatch.setattr(dispatch, "snapshot", snapshot)
    status = client.get(URL).json()
    assert "private value" not in str(status)
    assert status["summary"]["running"] == 2 and status["summary"]["queued"] == 1
    assert status["summary"]["active_users"] == 2
    assert status["summary"]["max_wait_seconds"] == 970
    assert status["summary"]["available"] == status["config"]["global_limit"] - 2
    assert {u["display_name"] for u in status["users"]} == {"测试同事", "other_account"}
    assert status["tasks"][0]["display_name"] == "测试同事"

    worker = client.get("/api/platform/workers", headers=auth).json()["workers"][0]
    with SessionLocal() as db:
        for row, state in zip(rows, ["queued", "analysis"]):
            db.add(GenerationJob(id=row["id"], owner=actor, title="个人需求", status=state,
                                 state={"delegation": {"employee": "kasiqa", "worker_id": worker["id"]}}))
        db.commit()
    try:
        report = client.get("/api/platform/work-report", headers=auth).json()["delegated"]
        assert viewers == [None, actor]
        assert "someone-else" not in str(report) and "private value" not in str(report)
        for view in (report, report["workers"][0]):
            assert view["queued"][0]["reason"] == "等待空闲员工"
            assert view["queued"][0]["wait_seconds"] == 970
            assert view["queued"][0]["effective_priority"] == 1
            assert view["running"][0]["run_seconds"] == 30
            assert view["running"][0]["priority"] == 2
    finally:
        with SessionLocal() as db:
            db.query(GenerationJob).filter_by(owner=actor).delete()
            db.commit()


def test_daily_aggregate_atomic_and_weighted(client, monkeypatch):
    end = datetime(2040, 12, 20, 16, 0, 0)
    monkeypatch.setattr(scheduling, "_today", lambda: (end + timedelta(hours=8)).date())

    def finish(index):
        when = end if index else end - timedelta(seconds=1)
        started = when - timedelta(seconds=index)
        ticket = SimpleNamespace(actor=f"timer_{index % 2}", enqueued_at=started - timedelta(seconds=index * 2),
                                 started_at=started)
        with SessionLocal() as db:
            scheduling.record_finish(db, ticket, when)
            db.commit()

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(finish, range(12)))
    summary = client.get(URL).json()["summary"]
    assert summary["finished_today"] == 11
    assert summary["avg_run_seconds"] == 6
    assert summary["avg_wait_seconds"] == 12

    # Interrupted legacy data may not include queue timing. Do not dilute measured waits.
    with SessionLocal() as db:
        legacy = SimpleNamespace(actor="timer_0", enqueued_at=None, started_at=None)
        scheduling.record_finish(db, legacy, end)
        legacy.started_at = end - timedelta(seconds=6)
        scheduling.record_finish(db, legacy, end)
        db.commit()
    summary = client.get(URL).json()["summary"]
    assert summary["finished_today"] == 12
    assert summary["avg_wait_seconds"] == 12
    assert summary["avg_run_seconds"] == 6


def test_adjust_limits_while_jobs_running(client, queue):
    """Use a real queue, pausing only execution, to observe dispatch after each save."""
    def set_limit(limit):
        saved = client.put(URL, json=dict(client.get(URL).json()["config"], global_limit=limit))
        assert saved.status_code == 200
        return saved.json()["summary"]

    try:
        before = set_limit(1)
        ids = [assign(client) for _ in range(3)]
        live = client.get(URL).json()
        assert len(queue) == 1 and live["summary"]["queued"] == 2
        assert {t["id"] for t in live["tasks"]} == set(ids)
        assert all(t["reason"] for t in live["tasks"] if t["status"] == "queued")
        assert set_limit(2)["running"] == len(queue) == 2
        reduced = set_limit(1)
        assert reduced["running"] == 2 and reduced["available"] == 0
        queue.pop(0)()
        assert len(queue) == 1 and client.get(URL).json()["summary"]["queued"] == 1
        queue.pop(0)()
        assert len(queue) == 1 and not client.get(URL).json()["summary"]["queued"]
        queue.pop(0)()
        final = client.get(URL).json()["summary"]
        assert final["finished_today"] == before["finished_today"] + 3
        assert final["running"] == 0 and final["available"] == 1
    finally:
        while queue:
            queue.pop(0)()
        with SessionLocal() as db:
            db.query(scheduling.Policy).delete()
            db.commit()


def test_elastic_policy_round_trip_and_legacy_update(client, monkeypatch):
    from fastapi import HTTPException

    resized = []

    def resize(db, body):
        assert scheduling.get_config(db).resident_count == body.resident_count
        if body.resident_count == 1:
            raise HTTPException(409, "simulated roster conflict")
        resized.append(body.resident_count)

    monkeypatch.setattr(workforce, "resize_residents", resize)
    try:
        initial = dict(DEFAULT, resident_count=15, global_limit=3, user_limit=7, burst_limit=14, borrowing_enabled=False)
        saved = client.put(URL, json=initial)
        assert saved.status_code == 200, saved.text
        assert saved.json()["config"] == dict(initial, revision=1)
        assert client.put(URL, json=dict(LEGACY, user_limit=16, revision=1)).status_code == 422
        # A stale client must not restore defaults or switch borrowing back on.
        assert client.put(URL, json=LEGACY).status_code == 409
        updated = client.put(URL, json=dict(LEGACY, user_limit=11, revision=1))
        assert updated.status_code == 200, updated.text
        assert updated.json()["config"] == dict(DEFAULT, resident_count=15, user_limit=11, burst_limit=14,
                                                  borrowing_enabled=False, revision=2)
        assert client.get(URL).json()["config"] == updated.json()["config"]
        partial = client.put(URL, json=dict(LEGACY, revision=2, borrowing_enabled=True))
        assert partial.json()["config"] == dict(DEFAULT, resident_count=15, revision=3, burst_limit=14)
        assert resized == [15]
        # A failed roster update must roll back the revision as well.
        assert client.put(URL, json=dict(DEFAULT, revision=3, resident_count=1)).status_code == 409
        assert client.get(URL).json()["config"] == partial.json()["config"]
        with SessionLocal() as db:
            row = db.query(Operation).filter_by(actor="admin", action="调整数字员工调度").order_by(
                Operation.id.desc()).first()
            assert "14" in row.detail and "借用开启" in row.detail and "常驻员工 15" in row.detail
    finally:
        with SessionLocal() as db:
            db.query(scheduling.Policy).delete()
            db.commit()


def test_first_legacy_save_can_use_high_limit(client):
    try:
        response = client.put(URL, json=dict(LEGACY, user_limit=12))
        assert response.status_code == 200, response.text
        assert response.json()["config"] == dict(DEFAULT, revision=1, user_limit=12, burst_limit=12)
    finally:
        with SessionLocal() as db:
            db.query(scheduling.Policy).delete()
            db.commit()


def test_resource_events_are_transactional_scoped_and_limited(client):
    actor = "event_history_qa"
    headers = member(actor)
    worker = SimpleNamespace(name="临时小卡", temporary=True)
    when = datetime(2032, 2, 28, 17, 30, 0)
    ticket = SimpleNamespace(actor=actor, role="kasiqa", borrowed=True, job_id="rollback",
                             origin="secret reader", title="secret content")
    with SessionLocal() as db:
        scheduling.record_resource(db, ticket, worker, "borrow", when)
        db.flush()
        db.rollback()
        assert db.query(scheduling.ResourceEvent).filter_by(actor=actor).count() == 0
        for i in range(52):
            ticket.job_id = f"t{i}"
            scheduling.record_resource(db, ticket, worker if i < 51 else None,
                                       ("recover", "borrow", "return")[i % 3], when + timedelta(seconds=i))
        db.commit()

    data = client.get(URL).json()
    events = data["events"]
    assert len(events) == 50
    assert [e["job_id"] for e in events] == [f"t{i}" for i in range(51, 1, -1)]
    assert events[0]["action"] == "recover" and not events[0]["temporary"]
    assert events[1] == dict(actor=actor, display_name="测试同事", role="kasiqa", job_id="t50",
                             worker_name="临时小卡", action="return", temporary=True,
                             borrowed=True, at="2032-02-28T17:30:50Z")
    assert "secret" not in str(events)
    assert not any(u["actor"] == actor for u in data["users"])
    assert client.get(URL, headers=headers).status_code == 403


def test_borrowed_and_temporary_are_independent_during_drain(client, monkeypatch):
    rows = [
        dict(task("owner", "base", "running"), temporary=False, borrowed=False, reclaiming=False),
        dict(task("owner", "loan", "running"), temporary=True, borrowed=True, reclaiming=True),
        dict(task("owner", "personal", "running"), temporary=False, borrowed=True, reclaiming=False),
        dict(task("other", "resumed", "running"), temporary=True, borrowed=False, reclaiming=False),
        dict(task("other", "wait"), temporary=True),
    ]
    monkeypatch.setattr(dispatch, "snapshot", lambda db, config: rows)
    monkeypatch.setattr(settings, "AI_WORKER_CONCURRENCY", 3)
    data = client.get(URL).json()
    summary = data["summary"]
    assert summary["running"] == 4 and summary["queued"] == 1 and summary["available"] == 0
    assert summary["utilization"] == 133.3
    assert summary["base_running"] == 2 and summary["borrowed"] == 2
    assert summary["reclaiming"] == 1 and summary["temporary_running"] == 2
    by_actor = {u["actor"]: u for u in data["users"]}
    assert by_actor["owner"]["borrowed"] == 2 and by_actor["owner"]["temporary_running"] == 1
    assert by_actor["other"]["borrowed"] == 0 and by_actor["other"]["temporary_running"] == 1
    assert data["tasks"][1]["reclaiming"] and not data["tasks"][-1]["borrowed"]


def test_temporary_workers_cannot_be_renamed_or_forged(client):
    path = "/api/platform/workers"
    actor = "temporary_policy_owner"
    headers = member(actor)
    assert client.post(path, headers=headers, json={"name": "fake", "temporary": True}).status_code == 422
    staff = client.post(path, headers=headers, json={"name": "专员"})
    assert staff.status_code == 201 and staff.json()["temporary"] is False
    with SessionLocal() as db:
        temp = workforce.Worker(actor=actor, role="kasiqa", number=20, name="小卡 20", temporary=True)
        db.add(temp)
        db.commit()
        url = path + "/" + temp.id
    assert client.patch(url, json={"name": "新名字"}).status_code == 404
    assert client.patch(url, headers=headers, json={"name": "新名字"}).status_code == 409
    with SessionLocal() as db:
        assert db.get(workforce.Worker, temp.id).name == "小卡 20"


def test_legacy_policy_migrates_repeatedly_without_changing_saved_values(monkeypatch):
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import Session
    from app import db as database

    scratch = create_engine("sqlite://")
    monkeypatch.setattr(database, "engine", scratch)
    with scratch.begin() as conn:
        conn.execute(text("CREATE TABLE ai_scheduler_policy (id INTEGER PRIMARY KEY, "
                          "global_limit INTEGER NOT NULL, user_limit INTEGER NOT NULL, "
                          "queue_limit INTEGER NOT NULL, aging_minutes INTEGER NOT NULL, revision INTEGER NOT NULL)"))
        conn.execute(text("INSERT INTO ai_scheduler_policy VALUES (1, 27, 16, 97, 11, 25)"))
    database.ensure_schema()
    with Session(scratch) as db:
        config = scheduling.get_config(db)
        assert config.model_dump() == dict(global_limit=27, user_limit=16, queue_limit=97,
                                           aging_minutes=11, revision=25, resident_count=5, burst_limit=16, borrowing_enabled=True)
        changed = config.model_copy(update=dict(burst_limit=22, borrowing_enabled=False))
        assert scheduling.save_config(db, changed)
        db.commit()
    database.ensure_schema()
    with Session(scratch) as db:
        assert scheduling.get_config(db).model_dump() == dict(changed.model_dump(), revision=26)
    scratch.dispose()


def test_concurrent_legacy_and_new_put_keep_one_complete_configuration(client):
    initial = dict(DEFAULT, user_limit=3, burst_limit=17, borrowing_enabled=False)
    try:
        assert client.put(URL, json=initial).status_code == 200
        for revision in range(1, 4):
            old = dict(LEGACY, global_limit=8, revision=revision)
            new = dict(DEFAULT, user_limit=4, burst_limit=10 + revision,
                       borrowing_enabled=bool(revision % 2), revision=revision)
            previous = client.get(URL).json()["config"]
            with ThreadPoolExecutor(max_workers=8) as pool:
                attempts = list(pool.map(lambda cfg: client.put(URL, json=cfg), [old, new] * 4))
            assert sorted(r.status_code for r in attempts) == [200] + [409] * 7
            saved = next(r.json()["config"] for r in attempts if r.status_code == 200)
            assert saved in ({**previous, **old, "revision": revision + 1}, dict(new, revision=revision + 1))
            assert client.get(URL).json()["config"] == saved
    finally:
        with SessionLocal() as db:
            db.query(scheduling.Policy).delete()
            db.commit()


def test_temporary_allocation_and_rename_share_numbered_names(client, queue):
    from test_fair_dispatch import submit

    path = "/api/platform/workers"
    headers = member("scheduler_name_race")
    try:
        for _ in range(5):
            submit(client, headers)
        first = client.get(path, headers=headers).json()["workers"][0]
        with ThreadPoolExecutor(2) as pool:
            rename = pool.submit(client.patch, path + "/" + first["id"], headers=headers, json={"name": "小卡 06"})
            task_id = submit(client, headers)
            assert rename.result().status_code in (200, 409)
        roster = client.get(path, headers=headers).json()["workers"]
        assert len(roster) == len({w["name"] for w in roster}) == 6
        temp, = [w for w in roster if w["temporary"]]
        assert temp["name"] in ("小卡 06", "小卡 07")
        task = client.get("/api/jobs/" + task_id, headers=headers).json()
        assert task["worker_id"] == temp["id"]
    finally:
        while queue:
            queue.pop(0)()
