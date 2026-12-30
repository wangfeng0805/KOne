"""演示材料通过真实的版本、查询与统计链路展示，生成过程不消耗模型。"""
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import settings
from app.demo import ROLES
from app.main import app
from app.models import (
    BusinessRule, FeaturePrdRevision, FeatureSpecDocument, Library, Profile,
    Run, Space, SupportTicket, User, UserRequirement, WorkEvent,
)
from app.services import feature_specs, llm
from app.services.auth import create_token
from test_delivery_bugs import engine  # noqa: F401


@pytest.fixture
def product(engine, monkeypatch):
    from app.demo import product, testing

    monkeypatch.setattr(settings, "EMBED_PROVIDER", "off")
    monkeypatch.setattr(llm, "chat_client", lambda *a, **kw: None)
    monkeypatch.setattr(llm, "embed", lambda *a, **kw: pytest.fail("演示不应调用向量模型"))
    with Session(engine, autoflush=False, expire_on_commit=False) as db:
        library = Library(name="演示用例库")
        users = {k: User(username=k, display_name=label, role="admin" if k == "admin" else "member",
                         password_hash="!") for k, (label, _) in ROLES.items()}
        db.add_all([library, *users.values()])
        db.flush()
        db.add_all([Profile(user_id=user.id, jobs=ROLES[k][1]) for k, user in users.items()])
        db.flush()
        testing.seed(db, users, library, date.today())
        specs = product.seed(db, users, library, date.today())
        db.commit()
        yield db, specs, users


def test_prds_have_revision_history_and_source_material(product):
    db, specs, _ = product
    assert [spec.product for spec in specs] == ["星港票务", "青禾会员"]
    assert {row.external for row in db.query(UserRequirement)} == {"8501", "8502", "8601", "8602"}
    for spec in specs:
        assert spec.module_id
        directory = feature_specs.list_features(db, library_id=spec.library_id, product=spec.product)
        assert directory["items"][0]["has_prd"]
        revisions = db.query(FeaturePrdRevision).filter_by(feature_id=spec.id).order_by(FeaturePrdRevision.id).all()
        assert len(revisions) == 2
        assert revisions[0].current_prd != revisions[1].current_prd == spec.current_prd
        assert db.query(FeatureSpecDocument).filter_by(feature_id=spec.id).count() == 1
        assert db.query(BusinessRule).filter_by(product=spec.product, deployed=1).count() == 1


def test_product_answers_without_remote_models(product):
    db, _, users = product
    client = TestClient(app, headers={"Authorization": "Bearer " + create_token(users["pm"])})
    response = client.post("/api/platform/product", json={"space_id": "*", "question": "星港票务锁座多久释放？"})
    assert response.is_success, response.text
    assert "5 分钟" in response.text and response.json()["mode"] == "extract"
    citation = next(hit for hit in response.json()["sources"] if hit["product"] == "星港票务")
    assert "5 分钟" in client.get(citation["local_url"]).json()["body_text"]
    response = client.post("/api/platform/product", json={
        "space_id": db.query(Space).one().id, "product": "青禾会员", "question": "消费券部分退款会退券吗？",
    })
    assert response.is_success, response.text
    assert "部分退款不自动退券" in response.text
    assert any(row["id"].startswith("br:") for row in response.json()["sources"])
    files = client.get("/api/enterprise/features/files").json()["items"]
    assert {row["product"] for row in files} == {"星港票务", "青禾会员"}
    dev = TestClient(app, headers={"Authorization": "Bearer " + create_token(users["dev"])})
    assert dev.get("/api/platform/traces").status_code == 403
    learning = dev.post("/api/platform/product/learn", json={"question": "会员系统的优惠券退款规则"})
    assert learning.is_success and "部分退款不自动退券" in learning.text, learning.text


def test_admin_samples_and_role_shortcuts(product):
    db, _, users = product
    assert db.query(Run).filter(Run.cost > 0).count() > 0
    assert db.query(WorkEvent).filter_by(kind="delegated.generated").count() >= 7
    assert {row.status for row in db.query(SupportTicket)} >= {"processing", "resolved"}
    for role in ("admin", "pm", "qa"):
        client = TestClient(app, headers={"Authorization": "Bearer " + create_token(users[role])})
        items = client.get("/api/home/items").json()
        assert {"skill", "prompt", "document"} <= {row["kind"] for row in items}


def test_admin_trace_links_feedback_and_usage_once(product):
    _, _, users = product
    client = TestClient(app, headers={"Authorization": "Bearer " + create_token(users["admin"])})
    response = client.get("/api/platform/traces", params={"story_id": "8601", "actor": "qa"})
    assert response.is_success, response.text
    job, = response.json()["items"]
    trace = client.get("/api/platform/traces/" + job["job_id"]).json()
    assert trace["feedback"][0]["status"] == "processing"
    assert len(trace["events"]) == job["calls"] == 2
    assert all(event["has_detail"] and event["input_tokens"] > 0 for event in trace["events"])
    assert client.get("/api/insights/evaluate").json()[0]["fixed_count"] == 1
    for days in (7, 30, 90):
        report = client.get("/api/insights/efficiency", params={"days": days}).json()
        assert report["current"]["generated"] and report["previous"]["generated"]


def test_admin_event_filters_and_access(product):
    _, _, users = product
    admin = TestClient(app, headers={"Authorization": "Bearer " + create_token(users["admin"])})
    pm = TestClient(app, headers={"Authorization": "Bearer " + create_token(users["pm"])})
    for path in ("/api/platform/security", "/api/platform/runtime-logs"):
        assert pm.get(path).status_code == 403
    events = admin.get("/api/platform/security").json()
    assert events["total"] >= 4
    assert all(row["actor"].startswith("演示模拟") for row in events["items"])
    row, = admin.get("/api/platform/security", params={
        "channel": "gateway", "outcome": "blocked", "actor": "演示模拟-产品",
    }).json()["items"]
    assert row["reason"] == "cloud_denied"


def test_runtime_samples_only_in_new_demo_directory(product, tmp_path, monkeypatch):
    from types import SimpleNamespace
    from app import config
    from app.api import runtime_logs
    from app.demo.product import _runtime_samples

    _, _, users = product
    admin = TestClient(app, headers={"Authorization": "Bearer " + create_token(users["admin"])})
    path = "/api/platform/runtime-logs"
    isolated = tmp_path / "runtime-logs"
    elsewhere = tmp_path / "other"
    monkeypatch.setattr(runtime_logs, "ROOT", isolated)
    _runtime_samples()
    assert not isolated.exists()
    monkeypatch.setattr(config, "demo_dir", SimpleNamespace(name=str(tmp_path)))
    monkeypatch.setattr(runtime_logs, "ROOT", elsewhere)
    _runtime_samples()
    assert not elsewhere.exists()
    monkeypatch.setattr(runtime_logs, "ROOT", isolated)
    _runtime_samples()
    _runtime_samples()  # Never append samples to an existing log directory.
    slow = admin.get(path, params={"kind": "slow", "q": "DEMO-SEAT"}).json()
    assert slow["slow"] == 2
    assert {row["kind"] for row in slow["items"]} == {"browser", "http"}
    assert len({row["rid"] for row in slow["items"]}) == 1
    for kind in ("business", "resource", "script", "network"):
        result = admin.get(path, params={"kind": kind, "actor": "演示模拟"}).json()
        assert result["errors"] == 1
        assert result["items"][0]["rid"].startswith("DEMO-")
