"""Upgrading and reusing IDs must not let a retained run target a different plan reference."""
from sqlalchemy import create_engine, text

from app import db
from app.models import TestPlanCase as Membership
from test_execution_center import batch, client, isolate_testing_governance, path, post


def test_execution_key_upgrade_is_idempotent(monkeypatch):
    engine = create_engine("sqlite://")
    tables = ("test_plans", "execution_batches")
    with engine.begin() as conn:
        for name in tables:
            conn.execute(text(f"CREATE TABLE {name} (id INTEGER PRIMARY KEY)"))
            conn.execute(text(f"INSERT INTO {name} VALUES (1)"))
    monkeypatch.setattr(db, "engine", engine)
    db.ensure_schema()
    with engine.begin() as conn:
        for name in tables:
            conn.execute(text(f"INSERT INTO {name} (id,execution_key) VALUES (2,'second')"))
    db.ensure_schema()
    with engine.connect() as conn:
        for name in tables:
            assert conn.execute(text(f"SELECT execution_key FROM {name} ORDER BY id")).scalars().all() == ["", "second"]


def test_retest_cannot_follow_a_recreated_membership_with_the_same_id(client, batch):
    run = path(batch)
    post(client, run + "/manual", outcome="blocked", actual="缺少账号")
    post(client, run + "/confirm", confirmed=True)
    with db.SessionLocal() as session:
        ref = session.query(Membership).filter_by(plan_id=batch["plan_id"], case_id=batch["runs"][0]["case_id"]).one()
        replacement = Membership(id=ref.id, plan_id=ref.plan_id, case_id=ref.case_id, case_revision=ref.case_revision)
        session.delete(ref)
        session.flush()
        session.add(replacement)
        session.commit()
    post(client, run + "/retest", 409, version="V1.1")
