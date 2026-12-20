"""Live scheduling policy, private worker views and turn-based metrics."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta
from threading import Event
from types import SimpleNamespace

from test_core import client
from test_delegate import assign, queue
from app.ai_platform import dispatch
from app.config import settings
from app.db import SessionLocal, engine
from app.models import GenerationJob, Operation, User
from app.services.auth import create_token


URL = "/api/platform/scheduler"
DEFAULT = dict(global_limit=10, user_limit=5, queue_limit=50, aging_minutes=15, revision=0)


def member(actor):
    with SessionLocal() as db:
        user = User(username=actor, password_hash="unused", display_name="测试同事")
        db.add(user)
        db.commit()
        return {"Authorization": "Bearer " + create_token(user)}


def test_admin_only_and_validation(client, monkeypatch):
    auth = member("policy_qa")
    assert client.get(URL, headers=auth).status_code == 403
    assert client.put(URL, headers=auth, json=DEFAULT).status_code == 403
    monkeypatch.setattr(settings, "AI_WORKER_CONCURRENCY", 8)
    assert client.get(URL).json()["config"] == dict(DEFAULT, global_limit=8)
    for invalid in ({"global_limit": 33}, {"global_limit": False}, {"user_limit": 0},
                    {"queue_limit": 501}, {"aging_minutes": 121}, {"unmanaged": 1}, {"revision": -1}):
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
    from app.ai_platform import scheduling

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
    from app.ai_platform import scheduling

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
    from app.ai_platform import scheduling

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
    from app.ai_platform import scheduling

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
