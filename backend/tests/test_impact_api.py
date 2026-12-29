"""The change preview narrows the saved standard scope without submitting a review."""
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
from test_risk_api import draft


@pytest.fixture
def baseline(client, draft, monkeypatch):
    url, _, _ = draft
    saved = apply(client, url, 6)
    report = dict(baseline=2, total=1, ready=1, pending=0, point_count=2, ready_points=2,
                  deferred=1, summary="按需求确认范围评估", ratings={
                      "F001": dict(included=True, category="核心保障", reason="冒烟流程"),
                      "F002": dict(included=False, category="暂缓", reason="与变更无关"),
                  })

    def assess(groups, scenes, items, risk, state):
        assert state["confirmed"]["selected_scopes"] == ["验收"]
        assert groups == saved["scenarios"]["flows"]["groups"]
        assert scenes == saved["scenarios"]["groups"]
        assert [r["id"] for r in items] == [r["id"] for r in saved["items"]]
        assert risk == saved["scenarios"]["flows"]["risk"]
        return report

    engine = SimpleNamespace(assess=assess)
    monkeypatch.setattr(services, "change_impact", engine, raising=False)
    return url.removesuffix("/risk") + "/impact", saved, engine, report


def test_impact_saved_reopened_and_undone_without_applying(client, baseline):
    url, saved, engine, report = baseline
    expected = deepcopy(saved)
    expected["scenarios"]["flows"]["risk"]["impact"] = report
    expected["revision"] = 8
    assert apply(client, url, 7) == expected
    assert client.get(url.removesuffix("/matrix/impact")).json()["messages"][-1]["cards"][0] == expected
    engine.assess = lambda *args: pytest.fail("重复请求和撤销不应重新评估")
    assert apply(client, url, 8) == expected
    assert client.post(url, json={"revision": 7, "undo": True}).status_code == 409
    for rev in (8, 9):
        assert apply(client, url, rev, undo=True) == dict(saved, revision=9)
    with SessionLocal() as db:
        job = db.get(GenerationJob, saved["job_id"])
        assert job.status == "coverage" and not jobs.card_of(job, "case_drafts")
        assert db.query(Run).filter_by(trace=job.id).count() == 0
        assert db.query(Operation).filter_by(target=job.id).count() == 6


def test_owner_qa_and_strict_revision(client, baseline):
    url, _, _, _ = baseline
    for data in ({}, {"revision": True}, {"revision": 7, "ratings": {}}, {"revision": 7, "undo": 1}):
        assert client.post(url, json=data).status_code == 422
    with SessionLocal() as db:
        other = User(username="impact-viewer", password_hash="unused")
        add_tester(db, other)
        db.commit()
        auth = {"Authorization": f"Bearer {create_token(other)}"}
        assert client.post(url, headers=auth, json={"revision": 7}).status_code == 404
        db.merge(Profile(user_id=other.id, jobs=["PM"]))
        db.commit()
        assert client.post(url, headers=auth, json={"revision": 7}).status_code == 403


@pytest.mark.parametrize("broken", ["missing", "risk", "flow", "scenario", "submitted"])
def test_invalid_sources_rejected_before_assessment(client, baseline, broken):
    url, saved, engine, _ = baseline
    with SessionLocal() as db:
        job = db.get(GenerationJob, saved["job_id"])
        card = jobs.card_of(job, "coverage")
        flows = card["scenarios"]["flows"]
        if broken == "missing":
            flows.pop("risk")
        elif broken == "risk":
            flows["risk"]["strategies"]["standard"]["total"] -= 1
        elif broken == "flow":
            flows["groups"][0]["scene_ids"] = ["S002"]
        elif broken == "scenario":
            card["scenarios"]["groups"][0]["point_ids"] = ["T05"]
        else:
            card["_submitted"] = True
        jobs.save(job)
        db.commit()
    engine.assess = lambda *args: pytest.fail("失效的审核项不能评估")
    assert client.post(url, json={"revision": 7}).status_code == 409


def test_concurrent_undo_invalidates_impact(client, baseline):
    url, _, engine, report = baseline

    def concurrent(*args):
        apply(client, url.removesuffix("/impact") + "/risk", 7, undo=True)
        return report

    engine.assess = concurrent
    for revision in (7, 8):
        assert client.post(url, json={"revision": revision}).status_code == 409


def test_edits_invalidate_preview(client, baseline):
    url, _, _, _ = baseline
    rows = apply(client, url, 7)["items"]
    rows[0]["selected"] = False
    updated = apply(client, url.removesuffix("/impact"), 8, items=rows)
    assert updated["refinement"]["stale"] and "scenarios" not in updated
    assert client.post(url, json={"revision": 9}).status_code == 409


@pytest.mark.parametrize("mutate", [
    lambda r: r["ratings"].pop("F002"),
    lambda r: r["ratings"]["F001"].update(included=1),
    lambda r: r["ratings"]["F001"].update(category="暂缓"),
    lambda r: r["ratings"]["F002"].update(category="完整测试"),
    lambda r: r["ratings"]["F002"].update(reason=" "),
    lambda r: r.update(deferred=0),
    lambda r: r.update(baseline=1),
    lambda r: r.update(total=True),
    lambda r: r.update(ready=0, pending=1),
    lambda r: r.update(ready_points=0),
    lambda r: r.update(point_count=3),
    lambda r: r.update(summary=""),
])
def test_wrong_classification_or_counts_rejected(client, baseline, mutate):
    url, saved, _, report = baseline
    mutate(report)
    assert client.post(url, json={"revision": 7}).status_code == 409
    assert client.get(url.removesuffix("/matrix/impact")).json()["messages"][-1]["cards"][0] == saved


def make_full_only(risk):
    risk["ratings"]["F002"]["minimum"] = "full"
    risk["strategies"]["standard"].update(total=1, pending=0, point_count=2)


@pytest.mark.parametrize("full_only", [True, False])
def test_pending_may_be_included_without_being_checked_and_full_only_is_not_deferred(client, baseline, full_only):
    url, saved, _, report = baseline
    report.update(deferred=0)
    if full_only:
        with SessionLocal() as db:
            job = db.get(GenerationJob, saved["job_id"])
            make_full_only(jobs.card_of(job, "coverage")["scenarios"]["flows"]["risk"])
            jobs.save(job)
            db.commit()
        make_full_only(saved["scenarios"]["flows"]["risk"])
        report["ratings"]["F002"].update(category="完整测试")
        report.update(baseline=1)
    else:
        report["ratings"]["F002"].update(included=True, category="关联回归")
        report.update(total=2, pending=1, point_count=3)
    result = apply(client, url, 7)
    assert result["scenarios"]["flows"]["risk"]["impact"] == report
    assert result["items"] == saved["items"]


@pytest.mark.parametrize("violation", ["smoke", "p0", "full"])
def test_protected_and_full_only_flow_boundaries(client, baseline, violation):
    url, saved, engine, report = baseline
    engine.assess = lambda *args: report
    if violation == "smoke":
        report["ratings"]["F001"].update(included=False, category="暂缓")
        report.update(total=0, ready=0, deferred=2, ready_points=0, point_count=0)
    else:
        with SessionLocal() as db:
            job = db.get(GenerationJob, saved["job_id"])
            card = jobs.card_of(job, "coverage")
            flows = card["scenarios"]["flows"]
            if violation == "p0":
                card["items"][4]["refinement"]["priority"] = "P0"
                card["scenarios"]["groups"][1]["priority"] = "P0"
                flows["groups"][1]["priority"] = "P0"
            else:
                make_full_only(flows["risk"])
                report["ratings"]["F002"].update(included=True, category="直接影响")
                report.update(baseline=1, total=2, pending=1, deferred=0, point_count=3)
            jobs.save(job)
            db.commit()
    assert client.post(url, json={"revision": 7}).status_code == 409

def test_impact_local_sources_owned_and_card_scoped(client, draft):
    from app.models import Attachment

    url, _, _ = draft
    saved = apply(client, url, 6)
    with SessionLocal() as db:
        job = db.get(GenerationJob, saved["job_id"])
        def attach(owner, kind, text):
            doc = Attachment(uploaded_by=owner, filename="sample", stored_path="", source_type=kind, extracted_text=text)
            db.add(doc)
            db.flush()
            return doc.id

        card = jobs.card_of(job, "coverage")
        card["items"][4].update(point="车辆预约", source="接口文档")
        job.state["confirmed"]["selected_scopes"] = ["停车场对接与查费"]
        ids = [attach("another", "zentao_story", "车辆预约"),
               attach(job.owner, "zentao_file", "车辆预约"),
               attach(job.owner, "zentao_story", "车牌查费")]
        card["attachment_ids"] = ids
        job.state["attachment_ids"] = ids + [attach(job.owner, "zentao_story", "车辆预约")]
        jobs.save(job)
        db.commit()
    target = url.removesuffix("/risk") + "/impact"
    result = apply(client, target, 7)
    report = result["scenarios"]["flows"]["risk"]["impact"]
    assert report["deferred"] == 1 and "1 份需求" in report["summary"]
    apply(client, target, 8, undo=True)
    with SessionLocal() as db:
        job = db.get(GenerationJob, saved["job_id"])
        card = jobs.card_of(job, "coverage")
        card["attachment_ids"] = job.state["attachment_ids"]
        jobs.save(job)
        db.commit()
    report = apply(client, target, 9)["scenarios"]["flows"]["risk"]["impact"]
    assert report["total"] == 2 and report["ratings"]["F002"]["category"] == "直接影响"
    with SessionLocal() as db:
        assert "_impact_sources" not in db.get(GenerationJob, saved["job_id"]).state
