"""Flow review is an optional index over saved scenarios, never a submission."""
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
def staged(client, evaluator, monkeypatch):
    url, _ = seed()
    url = url.removesuffix("/refine")
    apply(client, url + "/refine", 3)
    card = apply(client, url + "/scenarios", 4)
    scenes = card["scenarios"]["groups"]
    assert [scene["point_ids"] for scene in scenes] == [["T01"], ["T05"], ["T07"]]

    def aggregate(groups, items):
        assert groups == scenes and [r["id"] for r in items] == [r["id"] for r in card["items"]]
        return dict(original=3, total=2, ready=1, pending=1, grouped=1, singles=1, protected=1, groups=[
            dict(id="F001", title="流程", kind="业务流程", system="系统", decision="保留", priority="P1",
                 scene_ids=["S001", "S003"]),
            dict(id="F002", title="异常", kind="异常", system="系统", decision="待确认", priority="P1",
                 scene_ids=["S002"]),
        ])

    engine = SimpleNamespace(aggregate=aggregate)
    monkeypatch.setattr(services, "business_flows", engine, raising=False)
    monkeypatch.setattr(jobs, "generate", lambda *a: pytest.fail("流程审核不应生成用例"))
    return url + "/flows", card, engine


def test_only_adds_reversible_persisted_index(client, staged):
    url, original, engine = staged
    expected = engine.aggregate(original["scenarios"]["groups"], original["items"])
    grouped = apply(client, url, 5)
    assert grouped == dict(original, revision=6, scenarios=dict(original["scenarios"], flows=expected))
    assert client.get(url.removesuffix("/matrix/flows")).json()["messages"][-1]["cards"][0] == grouped
    engine.aggregate = lambda *args: pytest.fail("已聚合或撤销时不应重复计算")
    assert apply(client, url, 6) == grouped
    assert client.post(url, json={"revision": 5, "undo": True}).status_code == 409
    undone = apply(client, url, 6, undo=True)
    assert undone == dict(original, revision=7)
    assert apply(client, url, 7, undo=True) == undone
    with SessionLocal() as db:
        job = db.get(GenerationJob, original["job_id"])
        assert job.status == "coverage" and not jobs.card_of(job, "case_drafts")
        assert db.query(Run).filter_by(trace=job.id).count() == 0
        assert db.query(Operation).filter_by(target=job.id).count() == 4


def test_owner_qa_only_and_no_custom_groups(client, staged):
    url, _, _ = staged
    for data in ({}, {"revision": True}, {"revision": 5, "groups": []}, {"revision": 5, "undo": 1}):
        assert client.post(url, json=data).status_code == 422
    with SessionLocal() as db:
        other = User(username="flows-viewer", password_hash="unused")
        add_tester(db, other)
        db.commit()
        auth = {"Authorization": f"Bearer {create_token(other)}"}
        assert client.post(url, headers=auth, json={"revision": 5}).status_code == 404
        db.merge(Profile(user_id=other.id, jobs=["PM"]))
        db.commit()
        assert client.post(url, headers=auth, json={"revision": 5}).status_code == 403


@pytest.mark.parametrize("invalid", [
    {"scene_ids": ["S001"]}, {"scene_ids": ["S001", "S001"]}, {"scene_ids": ["S001", "S009"]},
    {"scene_ids": ["S001", "S002", "S003"]}, {"decision": "待确认"}, {"system": "其他系统"},
    {"priority": "P2"}, {"id": "F002"}, {"kind": "边界"},
])
def test_reject_invalid_flow_assignments(client, staged, invalid):
    url, card, engine = staged
    result = engine.aggregate(card["scenarios"]["groups"], card["items"])
    result["groups"][0].update(invalid)
    engine.aggregate = lambda *args: result
    assert client.post(url, json={"revision": 5}).status_code == 409
    assert client.get(url.removesuffix("/matrix/flows")).json()["messages"][-1]["cards"][0] == card


@pytest.mark.parametrize("invalid", [
    {"point_ids": ["T05"]}, {"point_ids": ["T02"]}, {"point_ids": []}, {"id": "S002"},
    {"decision": "待确认"}, {"system": "其他系统"},
])
def test_validate_persisted_scene_partition_before_computing(client, staged, invalid):
    url, card, engine = staged
    with SessionLocal() as db:
        job = db.get(GenerationJob, card["job_id"])
        jobs.card_of(job, "coverage")["scenarios"]["groups"][0].update(invalid)
        jobs.save(job)
        db.commit()
    engine.aggregate = lambda *args: pytest.fail("不能聚合无效场景")
    assert client.post(url, json={"revision": 5}).status_code == 409


def test_concurrent_change_takes_priority(client, staged):
    url, _, engine = staged
    aggregate = engine.aggregate

    def concurrent(groups, items):
        apply(client, url.removesuffix("/flows") + "/scenarios", 5, undo=True)
        return aggregate(groups, items)

    engine.aggregate = concurrent
    assert client.post(url, json={"revision": 5}).status_code == 409
    assert client.post(url, json={"revision": 6}).status_code == 409


def test_manual_change_invalidates_both_indices(client, staged):
    url, _, _ = staged
    rows = apply(client, url, 5)["items"]
    rows[0]["selected"] = False
    card = apply(client, url.removesuffix("/flows"), 6, items=rows)
    assert card["refinement"]["stale"] and not card.get("scenarios")
    assert client.post(url, json={"revision": 7}).status_code == 409


@pytest.mark.parametrize("broken", [None, {"total": 17}, {"protected": 0}, {"groups": []}])
def test_malformed_or_miscounted_report_is_not_saved(client, staged, broken):
    url, card, engine = staged
    result = engine.aggregate(card["scenarios"]["groups"], card["items"])
    engine.aggregate = lambda *args: None if broken is None else dict(result, **broken)
    assert client.post(url, json={"revision": 5}).status_code == 409
    assert client.get(url.removesuffix("/matrix/flows")).json()["messages"][-1]["cards"][0] == card


def test_reserved_space_lifecycle_through_real_aggregators(client, evaluator):
    url, saved = seed()
    with SessionLocal() as db:
        job = db.get(GenerationJob, saved["job_id"])
        items = jobs.card_of(job, "coverage")["items"]
        items[0].update(point="取消车位预约", source="停车接口说明")
        items[4].update(point="重复通知时幂等处理")
        items[6].update(point="车位预约成功", source="停车接口说明", selected=True)
        jobs.save(job)
        db.commit()
    apply(client, url, 3)
    matrix = url.removesuffix("/refine")
    original = apply(client, matrix + "/scenarios", 4)
    grouped = apply(client, matrix + "/flows", 5)
    assert grouped["items"] == original["items"]
    result = grouped["scenarios"]["flows"]
    assert (result["original"], result["grouped"], result["protected"]) == (3, 1, 1)
    assert result["groups"][0]["scene_ids"] == ["S003", "S001"]
    assert result["groups"][1]["kind"] == "异常"
