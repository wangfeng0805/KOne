"""Synthetic execution snapshots. All HTTP calls stay inside MockTransport."""
import json
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import settings
from app.db import get_db
from app.models import Operation, User
from app.services import external_docs as ext
from app.services.auth import require_qa

ROOT = "/api/execution/runs/47/defect"
CONFIRM = {"revision": 1, "confirmed": True}
EDIT = dict(title="退款重复", steps="退款\n<重复>\n预期一次", priority=2, severity=1,
            opened_build="23", product_id=7, revision=1)


@pytest.fixture
def pilot(monkeypatch):
    from app.services import execution_center, pilot_defects as defects
    # Keep this module independent from the runner and its unrelated tables.
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Session = sessionmaker(engine, expire_on_commit=False)
    Operation.__table__.create(engine)
    defects.PilotDefect.__table__.create(engine)
    run = SimpleNamespace(
        id=47, batch_id=9, case_id=11, case_revision=2, case_title="连续点击退款",
        product="测试产品", module_name="售后", environment="隔离环境", version="v1", mode="manual",
        steps=[{"step": "点退款", "expected": "扣一次"}], actual="扣两次", requirement_ids="88",
        evidence=[{"title": "返回记录", "detail": "金额异常 token=hide-me", "ok": False, "kind": "assert",
                   "image": "private-image", "path": "/private/log"}])
    app = FastAPI()
    app.include_router(defects.router)

    def get_session():
        with Session() as db:
            yield db

    def permit(db, user, run_id):
        if run_id != run.id or user.username != "tester":
            raise HTTPException(403, "无权限")
        return run

    app.dependency_overrides[get_db] = get_session
    app.dependency_overrides[require_qa] = lambda: User(username="tester")
    monkeypatch.setattr(execution_center, "failed_run", permit)
    monkeypatch.setattr(defects.llm, "chat_client", lambda: None)
    for key, value in dict(BASE_URL="https://example.test/zentao/", ACCOUNT="reader", PASSWORD="dummy",
                           BUG_PRODUCTS={"测试产品": 7}, BUG_ACCOUNT="writer", BUG_PASSWORD="dummy").items():
        monkeypatch.setattr(settings, "ZENTAO_" + key, value)
    zt = SimpleNamespace(requests=[], bug=dict(id=73, product=7, status="active", openedBuild="23"),
                         code=201, timeout=False)

    def handler(req):
        assert req.url.host == "example.test" and req.url.path.startswith("/zentao/api.php/v1/")
        zt.requests.append(req)
        if req.url.path.endswith("/tokens"):
            return httpx.Response(201, json={"token": json.loads(req.content)["account"]})
        if req.method == "POST":
            assert req.url.path.endswith("/products/7/bugs") and req.headers["Token"] == "writer"
            if zt.timeout:
                raise httpx.ReadTimeout("private-error")
            return httpx.Response(zt.code, json=zt.bug)
        assert req.url.path.endswith("/bugs/73") and req.headers["Token"] == "reader"
        return httpx.Response(200, json=zt.bug)

    monkeypatch.setattr(ext, "_transport", httpx.MockTransport(handler))
    with TestClient(app) as client:
        yield SimpleNamespace(client=client, run=run, zt=zt, session=Session, defects=defects)
    engine.dispose()


def test_offline_draft_and_unavailable_writes(pilot, monkeypatch):
    c = pilot.client
    monkeypatch.setattr(settings, "ZENTAO_BUG_PRODUCTS", {})
    monkeypatch.setattr(settings, "ZENTAO_BUG_PASSWORD", "")
    result = c.post(ROOT + "/draft").json()
    assert result["status"] == "draft" and result["source"] == "rules" and not result["submit_enabled"]
    assert all(s in result["steps"] for s in ("扣一次", "扣两次", "点退款", "金额异常", "隔离环境"))
    assert not any(s in result["steps"] for s in ("private-image", "hide-me", "/private/log"))
    assert c.put(ROOT, json=dict(EDIT, product_id=None)).status_code == 200
    assert c.post(ROOT + "/submit", json=dict(CONFIRM, revision=2)).status_code == 503
    assert not pilot.zt.requests


def test_submit_is_confirmed_pinned_and_idempotent(pilot):
    c = pilot.client
    original = c.post(ROOT + "/draft").json()
    assert original == c.post(ROOT + "/draft").json()
    assert c.put(ROOT, json=dict(EDIT, product_id=8)).status_code == 409
    assert c.put(ROOT, json=EDIT).json()["revision"] == 2
    assert c.post(ROOT + "/submit", json=CONFIRM).status_code == 409
    for bad in ({}, {"confirmed": False}, {"confirmed": 1}, {"confirmed": "true"}):
        assert c.post(ROOT + "/submit", json=dict(bad, revision=2)).status_code == 422
    assert not pilot.zt.requests
    submit = dict(CONFIRM, revision=2)
    linked = c.post(ROOT + "/submit", json=submit).json()
    assert linked["status"] == "linked" and linked["url"] == "https://example.test/zentao/bug-view-73.html"
    assert linked["bug_id"] == 73 and not linked["fix_version"]
    assert c.post(ROOT + "/submit", json=submit).json() == linked
    assert c.put(ROOT, json=dict(EDIT, revision=linked["revision"])).status_code == 409
    assert len(pilot.zt.requests) == 2
    payload = json.loads(pilot.zt.requests[-1].content)
    assert payload["openedBuild"] == ["23"] and payload["pri"] == 2 and payload["severity"] == 1
    assert "&lt;重复&gt;" in payload["steps"] and "<重复>" not in payload["steps"]
    with pilot.session() as db:
        assert pilot.defects.public_for_run(db, 47) == linked
        assert pilot.defects.public_for_run(db, 48) is None
        assert all("扣两次" not in row.detail for row in db.query(Operation))


def test_manual_link_and_refresh_do_not_guess_a_fix(pilot):
    c = pilot.client
    c.post(ROOT + "/draft")
    link = dict(CONFIRM, bug_id=73)
    assert c.post(ROOT + "/link", json=dict(link, confirmed=False)).status_code == 422
    pilot.zt.bug["product"] = 8
    assert c.post(ROOT + "/link", json=link).status_code == 502
    pilot.zt.bug.update(product=7, status="resolved", resolution="duplicate", resolvedBuild="44")
    assert c.post(ROOT + "/link", json=link).json()["fix_version"] == ""
    pilot.zt.bug.update(resolution="fixed")
    assert c.post(ROOT + "/refresh").json()["fix_version"] == "44"
    pilot.zt.bug.update(status="active")
    assert c.post(ROOT + "/refresh").json()["fix_version"] == ""
    assert not any(r.method == "POST" and "/products/" in r.url.path for r in pilot.zt.requests)


@pytest.mark.parametrize("fault", ["timeout", "bad_id", "server_error"])
def test_ambiguous_write_never_reposts(pilot, fault):
    c = pilot.client
    c.post(ROOT + "/draft")
    pilot.zt.timeout = fault == "timeout"
    if fault == "bad_id":
        pilot.zt.bug["id"] = None
    if fault == "server_error":
        pilot.zt.code = 500
    failure = c.post(ROOT + "/submit", json=CONFIRM)
    assert failure.status_code == 502 and "private-error" not in failure.text
    current = c.post(ROOT + "/draft").json()
    assert current["status"] == "unknown" and current["error"]
    confirm = dict(CONFIRM, revision=current["revision"])
    assert c.post(ROOT + "/submit", json=confirm).status_code == 409
    assert len(pilot.zt.requests) == 2
    pilot.zt.bug["id"] = 73
    assert c.post(ROOT + "/link", json=dict(confirm, bug_id=73)).json()["status"] == "linked"


def test_every_action_checks_the_execution_scope(pilot):
    c = pilot.client
    assert c.post(ROOT + "/draft").status_code == 200
    other = ROOT.replace("/47/", "/48/")
    for action, data in [("/draft", {}), ("/submit", CONFIRM), ("/refresh", {}), ("/link", dict(CONFIRM, bug_id=73))]:
        assert c.post(other + action, json=data).status_code == 403
    assert c.put(other, json=EDIT).status_code == 403
    pilot.run.mode = "demo"
    assert c.post(ROOT + "/submit", json=CONFIRM).status_code == 409
    assert not pilot.zt.requests


def test_ai_only_suggests_draft_content(pilot, monkeypatch):
    d = pilot.defects

    def complete(client, key, **kwargs):
        assert key == "kasiqa.analyze" and kwargs["allow_cloud"] is False and "tools" not in kwargs
        assert "hide-me" not in str(kwargs["messages"]) and "private-image" not in str(kwargs["messages"])
        text = json.dumps(dict(title="连续退款重复扣款", summary="应扣一次却扣两次"), ensure_ascii=False)
        return SimpleNamespace(choices=[SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content=text))])

    monkeypatch.setattr(d.llm, "chat_client", lambda: object())
    monkeypatch.setattr(d.gateway, "complete", complete)
    draft = pilot.client.post(ROOT + "/draft").json()
    assert draft["source"] == "ai" and draft["title"] == "连续退款重复扣款"
    assert "应扣一次却扣两次" in draft["steps"] and "金额异常" in draft["steps"]
    assert draft["status"] == "draft" and not pilot.zt.requests


def test_admin_mapping_change_requires_review_again(pilot, monkeypatch):
    c = pilot.client
    c.post(ROOT + "/draft")
    monkeypatch.setattr(settings, "ZENTAO_BUG_PRODUCTS", {"测试产品": 8})
    assert c.post(ROOT + "/submit", json=CONFIRM).status_code == 409
    current = c.post(ROOT + "/draft").json()
    assert current["product_id"] == 8 and not current["submit_enabled"]
    assert c.put(ROOT, json=dict(EDIT, product_id=8)).json()["submit_enabled"]
    assert c.post(ROOT + "/submit", json=CONFIRM).status_code == 409
    assert not pilot.zt.requests


def test_denied_write_needs_new_confirmation(pilot):
    c = pilot.client
    c.post(ROOT + "/draft")
    pilot.zt.code = 403
    assert c.post(ROOT + "/submit", json=CONFIRM).status_code == 502
    result = c.post(ROOT + "/draft").json()
    assert result["status"] == "draft" and result["error"]
    assert c.post(ROOT + "/submit", json=CONFIRM).status_code == 409
    assert len(pilot.zt.requests) == 2
    pilot.zt.code = 201
    confirmed = dict(CONFIRM, revision=result["revision"])
    assert c.post(ROOT + "/submit", json=confirmed).json()["status"] == "linked"


def test_submission_in_progress_and_lost_reply(pilot):
    c = pilot.client
    c.post(ROOT + "/draft")
    d = pilot.defects
    with pilot.session() as db:
        row = db.get(d.PilotDefect, 47)
        row.status, row.submitted_at = "submitting", int(d.time.time())
        db.commit()
        confirm = dict(CONFIRM, revision=row.revision)
        assert c.post(ROOT + "/submit", json=confirm).status_code == 409
        assert c.post(ROOT + "/link", json=dict(confirm, bug_id=73)).status_code == 409
        row.submitted_at = 1
        db.commit()
    state = c.post(ROOT + "/draft").json()
    assert state["status"] == "unknown" and not pilot.zt.requests
    link = dict(CONFIRM, revision=state["revision"], bug_id=73)
    assert c.post(ROOT + "/link", json=link).json()["status"] == "linked"


@pytest.mark.parametrize("base", ["http://example.test", "https://user@example.test", "https://example.test:x"])
def test_malformed_or_unsafe_site_blocks_credentials(pilot, monkeypatch, base):
    c = pilot.client
    monkeypatch.setattr(settings, "ZENTAO_BASE_URL", base)
    draft = c.post(ROOT + "/draft").json()
    assert not draft["submit_enabled"]
    assert c.post(ROOT + "/submit", json=CONFIRM).status_code == 503
    assert not pilot.zt.requests


def test_link_without_generating_a_draft_never_invokes_ai(pilot, monkeypatch):
    def unexpected(*args):
        pytest.fail("直接关联不应调用模型")

    monkeypatch.setattr(pilot.defects, "_suggest", unexpected)
    body = dict(revision=0, confirmed=True, bug_id=73)
    assert pilot.client.post(ROOT + "/link", json=dict(body, confirmed=False)).status_code == 422
    assert not pilot.zt.requests
    linked = pilot.client.post(ROOT + "/link", json=body).json()
    assert linked["status"] == "linked" and linked["bug_id"] == 73
    assert pilot.client.post(ROOT + "/link", json=body).json() == linked
    assert len(pilot.zt.requests) == 2


def test_competing_session_cannot_replay_a_reviewed_revision(pilot):
    c = pilot.client
    c.post(ROOT + "/draft")
    d = pilot.defects
    with pilot.session() as db:
        stale = db.get(d.PilotDefect, 47)
        assert c.put(ROOT, json=EDIT).status_code == 200
        with pytest.raises(HTTPException) as error:
            d.submit(47, d.Confirm(**CONFIRM), db, User(username="tester"))
        assert error.value.status_code == 409
        assert stale.revision == 2
    assert all(r.url.path.endswith("/tokens") for r in pilot.zt.requests)
    assert c.post(ROOT + "/draft").json()["title"] == EDIT["title"]
