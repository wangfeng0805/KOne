"""Business scenarios are a disposable view of a completed refinement."""
from types import SimpleNamespace

import pytest

from app import services
from app.ai_platform.records import Profile, Run
from app.db import SessionLocal
from app.models import GenerationJob, Operation, User
from app.services import jobs
from app.services.auth import create_token
from test_core import add_tester, client
from test_refinement_api import apply, evaluator, seed


@pytest.fixture
def prepared(client, evaluator, monkeypatch):
    url, _ = seed()
    card = apply(client, url, 3)

    def aggregate(items):
        assert [r["id"] for r in items] == [r["id"] for r in card["items"]]
        assert items[1]["exclusion"] and items[5]["exclusion"] == "已人工排除"
        return dict(original=3, total=2, ready=1, pending=1, grouped=1, singles=1, groups=[
            dict(id="S001", title="业务一", system="系统", decision="保留", priority="P1",
                 point_ids=["T01", "T07"]),
            dict(id="S002", title="业务二", system="系统", decision="待确认", priority="P1",
                 point_ids=["T05"]),
        ])

    engine = SimpleNamespace(aggregate=aggregate)
    monkeypatch.setattr(services, "business_scenarios", engine, raising=False)
    monkeypatch.setattr(jobs, "generate", lambda *a: pytest.fail("场景聚合不应生成用例"))
    return url.removesuffix("/refine") + "/scenarios", card, engine


def test_reversible_view_only_and_idempotent(client, prepared):
    url, original, engine = prepared
    grouped = apply(client, url, 4)
    assert grouped == dict(original, revision=5, scenarios=engine.aggregate(original["items"]))
    assert client.get(url.removesuffix("/matrix/scenarios")).json()["messages"][-1]["cards"][0] == grouped
    engine.aggregate = lambda rows: pytest.fail("已聚合或撤销时不应重复计算")
    assert apply(client, url, 5) == grouped
    assert client.post(url, json={"revision": 4, "undo": True}).status_code == 409
    undone = apply(client, url, 5, undo=True)
    assert not undone.get("scenarios") and undone["revision"] == 6
    assert undone["items"] == original["items"] and undone["refinement"] == original["refinement"]
    assert apply(client, url, 6, undo=True) == undone
    with SessionLocal() as db:
        job = db.get(GenerationJob, original["job_id"])
        assert job.status == "coverage" and not jobs.card_of(job, "case_drafts")
        assert db.query(Run).filter_by(trace=job.id).count() == 0
        assert db.query(Operation).filter_by(target=job.id).count() == 3


def test_owner_role_and_strict_revision(client, prepared):
    url, _, _ = prepared
    for payload in ({}, {"revision": True}, {"revision": 4, "items": []}):
        assert client.post(url, json=payload).status_code == 422
    with SessionLocal() as db:
        other = User(username="scenario-viewer", password_hash="unused")
        add_tester(db, other)
        db.commit()
        headers = {"Authorization": f"Bearer {create_token(other)}"}
        assert client.post(url, headers=headers, json={"revision": 4}).status_code == 404
        db.merge(Profile(user_id=other.id, jobs=["PM"]))
        db.commit()
        assert client.post(url, headers=headers, json={"revision": 4}).status_code == 403


@pytest.mark.parametrize("changes", [
    {}, {"refinement": {"stale": True}}, {"_submitted": True}, {"cursor": 1},
])
def test_requires_fresh_completed_refinement(client, changes):
    url, _ = seed(**changes)
    url = url.removesuffix("/refine") + "/scenarios"
    assert client.post(url, json={"revision": 3}).status_code == 409


@pytest.mark.parametrize("undo", [False, True])
def test_reassessment_or_undo_drops_view(client, prepared, undo):
    url, _, _ = prepared
    apply(client, url, 4)
    card = apply(client, url.removesuffix("/scenarios") + "/refine", 5, undo=undo)
    assert card["revision"] == 6 and not card.get("scenarios")


def test_manual_change_clears_view_and_blocks_stale_rebuild(client, prepared):
    url, _, _ = prepared
    rows = apply(client, url, 4)["items"]
    rows[0]["selected"] = False
    card = apply(client, url.removesuffix("/scenarios"), 5, items=rows)
    assert card["refinement"]["stale"] and not card.get("scenarios")
    assert client.post(url, json={"revision": 6}).status_code == 409


def test_concurrent_review_wins(client, prepared):
    url, original, engine = prepared
    aggregate = engine.aggregate

    def concurrent(items):
        original["items"][0]["exclusion"] = "人工改为忽略"
        apply(client, url.removesuffix("/scenarios"), 4, items=original["items"])
        return aggregate(items)

    engine.aggregate = concurrent
    assert client.post(url, json={"revision": 4}).status_code == 409
    with SessionLocal() as db:
        card = jobs.card_of(db.get(GenerationJob, original["job_id"]), "coverage")
        assert not card.get("scenarios") and card["items"][0]["exclusion"] == "人工改为忽略"


def test_invalid_grouping_cannot_double_count_or_drop_points(client, prepared):
    url, original, engine = prepared
    invalid = engine.aggregate(original["items"])
    invalid["groups"][1]["point_ids"] = ["T01"]
    engine.aggregate = lambda rows: invalid
    assert client.post(url, json={"revision": 4}).status_code == 409
