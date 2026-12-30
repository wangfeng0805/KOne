"""The screenshots' home prompts and cockpit use the real membership and release gates."""
from datetime import datetime, timedelta

import pytest
from sqlalchemy.orm import Session

from app.config import settings
from app.demo import ROLES, delivery, product, testing
from app.models import EnterpriseSource, Library, Profile, User
from app.services import (
    collaboration, delivery as rd, delivery_patrol, delivery_products, desk_delivery, insights, story_impact,
)
from test_delivery_bugs import engine  # noqa: F401


@pytest.fixture
def rehearsal(engine, monkeypatch):
    # This fixture's DB is separate from the ordinary TestClient users and the demo server.
    clock = datetime(2027, 12, 30, 15)
    monkeypatch.setattr(delivery_patrol, "now", lambda: clock)
    monkeypatch.setattr(settings, "EMBED_PROVIDER", "off")
    with Session(engine, autoflush=False, expire_on_commit=False) as db:
        library = Library(name="演示用例库")
        users = {name: User(username=name, display_name=label, role="admin" if name == "admin" else "member",
                            password_hash="!") for name, (label, _) in ROLES.items()}
        db.add_all([library, *users.values()])
        db.flush()
        db.add_all(Profile(user_id=user.id, jobs=ROLES[k][1]) for k, user in users.items())
        db.flush()
        plans = testing.seed(db, users, library, clock.date())
        specs = product.seed(db, users, library, clock.date())
        db.flush()
        delivery.seed(db, users, library, clock.date(), plans, specs)
        db.flush()
        yield db, users, plans, specs
        db.rollback()
        assert not db.query(rd.Project).count()


def test_all_roles_have_actionable_home_cards_and_release_risks(rehearsal):
    db, users, _, _ = rehearsal
    for user in users.values():
        for intent, question in (("progress", "查研发进度"), ("release", "近一周发版风险"),
                                 ("today", "今天待办"), ("bugs", "我的 Bug")):
            result = desk_delivery.answer(db, user, intent, question)
            assert result["items"], (user.username, question, result)
            assert all(db.get(rd.Entry, item["id"]).kind == item["kind"] for item in result["items"])
            if intent == "release":
                assert result["total"] == 5
            if intent == "progress":
                assert any(item["kind"] == "stories" for item in result["items"])
        assert collaboration.inbox(db, user, brief=True)["flows"]
        assert delivery_patrol.inbox(db, user)
        projects = insights.cockpit(db, user)["projects"]
        assert {team["name"] for team in projects} == {"星港票务", "青禾会员", "星光剧院票务升级", "青禾商场会员改造"}
        versions = [v for team in projects for v in team["versions"]]
        assert {v["level"] for v in versions} == {"受阻", "关注", "就绪"}
        assert any(issue["code"] == "bug_open" for v in versions for issue in v["issues"])


def test_project_reports_and_qa_evidence_follow_real_plans(rehearsal):
    db, users, plans, specs = rehearsal
    teams = desk_delivery.projects(db, users["pmo"])
    portfolio = delivery_products.portfolio(db, teams, users["pmo"])
    assert sum(bool(row["stats"]["current_version"]) for row in portfolio) == 2
    assert sum(row["stats"]["testing"] for row in portfolio) == 2
    clock = delivery_patrol.now()
    counts = insights.delivery_stats(db, users["pmo"], clock - timedelta(days=30), clock)
    assert all(counts[k] for k in ("accepted", "production", "iteration", "nonproduction", "returns"))
    for plan, spec in zip(plans, specs, strict=True):
        project = next(p for p in teams if p["kind"] == "delivery" and p["product"] == spec.product)
        story = next(entry for entry in db.query(rd.Entry).filter_by(project_id=project["id"], kind="stories")
                     if entry.fields["title"] == spec.name)
        assert db.get(EnterpriseSource, spec.promoted_source_id).allow_product
        report = story_impact.inspect(db, users["qa"], project["id"], story.id)
        assert report["round_id"] and report["can_bind"] and report["plan_id"] == plan.id
        assert report["coverage"] == dict(total=3, missing=1, verified=2, stale=0, manual=0)
        assert all(item["proof"]["execution_id"] for item in report["criteria"][:2])
        pm_view = story_impact.inspect(db, users["pm"], project["id"], story.id)
        assert not pm_view["restricted"] and not pm_view["executions"]


def test_pmo_can_open_followup_and_register_ready_release(rehearsal):
    from app.api.delivery import workspace

    db, users, _, _ = rehearsal
    pmo = users["pmo"]
    project = db.query(rd.Project).filter_by(product="青禾会员", title="日常研发").one()
    team = workspace(project.id, db, pmo)["patrol"]["projects"][0]
    assert team["history"][0]["choice"] == "优先修复"
    assert team["followups"][0]["stage"] == "已执行"
    ready = next(version for version in team["versions"] if version["level"] == "就绪")
    body = dict(op="version_release", revision=project.revision, id=ready["id"], confirm_release=True,
                evidence_token=ready["evidence_token"], note="演示发布，已核对验收依据。")
    result = rd.apply_entry(rd.Context(db, pmo, body, project))
    assert result["status"] == "已发布" and not result["release_gaps"]
    db.flush()
    releases = desk_delivery.answer(db, pmo, "release", "近一周发版风险")
    assert all(row["id"] != ready["id"] for row in releases["items"])
