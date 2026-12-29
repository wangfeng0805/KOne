"""Risk estimates never change the source review or generate cases."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from app import services
from app.ai_platform.records import Profile, Run
from app.db import SessionLocal
from app.models import GenerationJob, Operation, User
from app.services import jobs
from app.services.auth import create_token
from test_core import add_tester, client
from test_flows_api import staged
from test_refinement_api import apply, evaluator


@pytest.fixture
def draft(client, staged, monkeypatch):
    url, _, _ = staged
    card = apply(client, url, 5)

    def assess(groups, scenes, items):
        assert groups == card["scenarios"]["flows"]["groups"]
        assert scenes == card["scenarios"]["groups"]
        assert [x["id"] for x in items] == [x["id"] for x in card["items"]]
        return dict(
            original=2,
            ratings={"F001": dict(minimum="smoke", reason="主流程"),
                     "F002": dict(minimum="standard", reason="重要异常")},
            strategies={
                "smoke": dict(title="冒烟测试", summary="主流程", total=1, ready=1, pending=0,
                              point_count=2, ready_points=2),
                "standard": dict(title="标准测试", summary="重要异常", total=2, ready=1, pending=1,
                                 point_count=3, ready_points=2),
                "full": dict(title="完整测试", summary="全部", total=2, ready=1, pending=1,
                             point_count=3, ready_points=2),
            })

    engine = SimpleNamespace(assess=assess)
    monkeypatch.setattr(services, "risk_scope", engine, raising=False)
    return url.removesuffix("/flows") + "/risk", card, engine


def test_persist_reopen_and_undo_only_risk(client, draft):
    url, original, engine = draft
    expected = deepcopy(original)
    scenes = expected["scenarios"]
    scenes["flows"]["risk"] = engine.assess(scenes["flows"]["groups"], scenes["groups"], expected["items"])
    expected["revision"] = 7
    assert apply(client, url, 6) == expected
    assert client.get(url.removesuffix("/matrix/risk")).json()["messages"][-1]["cards"][0] == expected
    engine.assess = lambda *args: pytest.fail("重复请求和撤销不应重新评估")
    assert apply(client, url, 7) == expected
    assert client.post(url, json={"revision": 6, "undo": True}).status_code == 409
    assert apply(client, url, 7, undo=True) == dict(original, revision=8)
    assert apply(client, url, 8, undo=True) == dict(original, revision=8)
    with SessionLocal() as db:
        job = db.get(GenerationJob, original["job_id"])
        assert job.status == "coverage" and not jobs.card_of(job, "case_drafts")
        assert db.query(Run).filter_by(trace=job.id).count() == 0
        assert db.query(Operation).filter_by(target=job.id).count() == 5


def test_owner_qa_and_revision_required(client, draft):
    url, _, _ = draft
    for data in ({}, {"revision": True}, {"revision": 6, "ratings": {}}, {"revision": 6, "undo": 1}):
        assert client.post(url, json=data).status_code == 422
    with SessionLocal() as db:
        other = User(username="risk-viewer", password_hash="unused")
        add_tester(db, other)
        db.commit()
        auth = {"Authorization": f"Bearer {create_token(other)}"}
        assert client.post(url, headers=auth, json={"revision": 6}).status_code == 404
        db.merge(Profile(user_id=other.id, jobs=["PM"]))
        db.commit()
        assert client.post(url, headers=auth, json={"revision": 6}).status_code == 403


@pytest.mark.parametrize("broken", ["flow", "scenario", "submitted"])
def test_validate_both_indices_before_assessment(client, draft, broken):
    url, saved, engine = draft
    with SessionLocal() as db:
        job = db.get(GenerationJob, saved["job_id"])
        card = jobs.card_of(job, "coverage")
        if broken == "flow":
            card["scenarios"]["flows"]["groups"][0]["scene_ids"] = ["S001", "S002"]
        elif broken == "scenario":
            card["scenarios"]["groups"][0]["point_ids"] = ["T05"]
        else:
            card["_submitted"] = True
        jobs.save(job)
        db.commit()
    engine.assess = lambda *args: pytest.fail("不能评估失效的审核项")
    assert client.post(url, json={"revision": 6}).status_code == 409


def test_concurrent_undo_invalidates_report(client, draft):
    url, _, engine = draft
    assess = engine.assess

    def concurrent(*args):
        apply(client, url.removesuffix("/risk") + "/flows", 6, undo=True)
        return assess(*args)

    engine.assess = concurrent
    for revision in [6, 7]:
        assert client.post(url, json={"revision": revision}).status_code == 409


def test_edits_clear_risk_assessment(client, draft):
    url, _, _ = draft
    rows = apply(client, url, 6)["items"]
    rows[0]["selected"] = False
    card = apply(client, url.removesuffix("/risk"), 7, items=rows)
    assert card["refinement"]["stale"] and not card.get("scenarios")
    assert client.post(url, json={"revision": 8}).status_code == 409


@pytest.mark.parametrize("mutate", [
    lambda r: r["ratings"].pop("F002"),
    lambda r: r["ratings"]["F001"].update(minimum="unknown"),
    lambda r: r["ratings"]["F002"].update(reason=""),
    lambda r: r["strategies"].pop("standard"),
    lambda r: r["strategies"]["smoke"].update(point_count=1),
    lambda r: r["strategies"]["full"].update(ready_points=3),
    lambda r: r["strategies"]["standard"].update(ready=2, pending=0),
])
def test_missing_ratings_or_wrong_counts_rejected(client, draft, mutate):
    url, card, engine = draft
    view = card["scenarios"]
    result = engine.assess(view["flows"]["groups"], view["groups"], card["items"])
    mutate(result)
    engine.assess = lambda *args: result
    assert client.post(url, json={"revision": 6}).status_code == 409
    assert client.get(url.removesuffix("/matrix/risk")).json()["messages"][-1]["cards"][0] == card


def test_real_assessment_counts_the_whole_flow_and_keeps_pending_separate(client, staged):
    url, _, _ = staged
    original = apply(client, url, 5)
    assessed = apply(client, url.removesuffix("/flows") + "/risk", 6)
    assert assessed["items"] == original["items"]
    risk = assessed["scenarios"]["flows"]["risk"]
    assert set(risk["ratings"]) == {"F001", "F002"}
    totals = [risk["strategies"][key] for key in ("smoke", "standard", "full")]
    assert [s["title"] for s in totals] == ["冒烟测试", "标准测试", "完整测试"]
    assert 0 <= totals[0]["total"] <= totals[1]["total"] <= totals[2]["total"] == 2
    assert (totals[2]["ready"], totals[2]["pending"]) == (1, 1)
    assert (totals[2]["point_count"], totals[2]["ready_points"]) == (3, 2)
