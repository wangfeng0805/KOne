"""Administrator API and UTC boundaries on an isolated SQLite database."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base, get_db
from app.models import Operation, SystemParameter, User
from app.services import context_policy
from app.services.auth import create_token
from app.services.context_policy import get_policy, router, stage, within_days


URL = "/api/home/context-policy"
DEFAULT = dict(active_days=180, history_days=365, knowledge_days=0, experience_days=0)
INITIAL = {**DEFAULT, "revision": 0}


@pytest.fixture
def policy(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'policy.db'}")
    Base.metadata.create_all(engine, tables=[User.__table__, Operation.__table__, SystemParameter.__table__])
    session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    app = FastAPI()
    app.include_router(router)

    def db_for_request():
        with session() as db:
            yield db

    app.dependency_overrides[get_db] = db_for_request
    with session() as db:
        roles = [User(username=r, role=r, password_hash="unused") for r in ("admin", "member")]
        db.add_all(roles)
        db.add(SystemParameter(key="max_upload_mb", value=21))
        db.commit()
        headers = {u.role: {"Authorization": f"Bearer {create_token(u)}"} for u in roles}
    with TestClient(app) as client:
        yield client, session, headers
    engine.dispose()


def test_permissions_and_read_only_defaults(policy):
    client, session, headers = policy
    for auth, expected in [({}, 401), (headers["member"], 403)]:
        assert client.get(URL, headers=auth).status_code == expected
        assert client.put(URL, json=INITIAL, headers=auth).status_code == expected
    response = client.get(URL, headers=headers["admin"])
    assert response.json() == INITIAL
    assert "no-store" in response.headers["cache-control"]
    with session() as db:
        assert get_policy(db) == DEFAULT
        assert db.query(SystemParameter).count() == 1
        assert db.query(Operation).count() == 0


def test_validation(policy):
    client, session, headers = policy
    invalid = [
        DEFAULT, dict(INITIAL, revision=-1), dict(INITIAL, active_days=0),
        dict(INITIAL, history_days=179), dict(INITIAL, history_days=3651),
        dict(INITIAL, knowledge_days=-1), dict(INITIAL, experience_days=3651),
        dict(INITIAL, active_days=True), dict(INITIAL, history_days=365.5),
        dict(INITIAL, experience_days="0"), dict(INITIAL, role="admin"),
    ]
    for body in invalid:
        assert client.put(URL, json=body, headers=headers["admin"]).status_code == 422
    with session() as db:
        assert get_policy(db) == DEFAULT
        assert db.query(Operation).count() == 0


def test_updates_are_atomic_audited_and_reject_stale_revision(policy):
    client, session, headers = policy
    client.headers.update(headers["admin"])
    first = dict(INITIAL, active_days=1, history_days=1, knowledge_days=3650, experience_days=180)
    saved = dict(first, revision=1)
    assert client.put(URL, json=first).json() == saved
    assert client.put(URL, json=INITIAL).status_code == 409
    assert client.get(URL).json() == saved
    assert client.put(URL, json=saved).json() == saved
    second = dict(saved, history_days=3650, knowledge_days=0)
    assert client.put(URL, json=second).json() == dict(second, revision=2)
    assert client.put(URL, json=saved).status_code == 409
    with session() as db:
        assert get_policy(db) == {k: second[k] for k in DEFAULT}
        assert db.get(SystemParameter, "max_upload_mb").value == 21
        logs = db.query(Operation).order_by(Operation.id).all()
        assert len(logs) == 2
        assert logs[0].actor == "admin" and "180" in logs[0].detail
        assert "3650" in logs[1].detail and "长期" in logs[1].detail


def test_stage_boundaries_and_long_lived_references():
    now = datetime(2028, 3, 1, 10, tzinfo=timezone(timedelta(hours=8)))
    naive = now.astimezone(timezone.utc).replace(tzinfo=None)
    for days, state in [(0, "active"), (180, "active"), (181, "history"), (365, "history"), (366, "archived")]:
        assert stage(naive - timedelta(days=days), DEFAULT, now=now) == state
    assert within_days(now - timedelta(days=4000), 0, now=naive)
    assert not within_days(naive - timedelta(days=180, microseconds=1), 180, now=now)
    assert not within_days(None, 1, now=now)


def test_simultaneous_saves_claim_only_one_revision(policy, monkeypatch):
    client, session, headers = policy
    # Ensure two real transactions read the same revision before either tries to write.
    snapshot = context_policy._snapshot
    barrier = Barrier(2, timeout=5)

    def simultaneous_read(db):
        result = snapshot(db)
        barrier.wait()
        return result

    with monkeypatch.context() as patch, ThreadPoolExecutor(max_workers=2) as pool:
        patch.setattr(context_policy, "_snapshot", simultaneous_read)
        for revision in (0, 1):
            requests = [pool.submit(client.put, URL, headers=headers["admin"],
                                    json=dict(INITIAL, revision=revision, active_days=days + revision))
                        for days in (10, 20)]
            assert sorted(r.result().status_code for r in requests) == [200, 409]
    with session() as db:
        assert db.query(Operation).count() == 2
        assert get_policy(db)["active_days"] in (11, 21)
