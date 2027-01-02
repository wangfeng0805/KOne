"""Execution assets are private references, tested entirely in temporary SQLite."""
import json
from types import SimpleNamespace

import pytest

from app.db import SessionLocal
from app.models import TestCase as Case, TestPlan as Plan, User
from app.services.auth import create_token
from app.services.execution_assets import ExecutionAsset, ExecutionAssetUse
from app.services.execution_center import ExecutionBatch, ExecutionImage, ExecutionRun
from test_execution_center import (ROOT, batch, client, event, isolate_testing_governance,
                                   pair, path, png, post)


@pytest.fixture(autouse=True)
def isolate_assets(client):
    # Plan fixtures remove cases after a test. SQLite may reuse their numeric IDs.
    with SessionLocal() as db:
        original = db.query(ExecutionBatch.id).order_by(ExecutionBatch.id.desc()).first()
        mark = original[0] if original else 0
    yield
    with SessionLocal() as db:
        ids = [r.id for r in db.query(ExecutionRun.id).filter(ExecutionRun.batch_id > mark)]
        for model in (ExecutionAssetUse, ExecutionAsset, ExecutionImage):
            db.query(model).filter(model.run_id.in_(ids)).delete()
        db.query(ExecutionRun).filter(ExecutionRun.batch_id > mark).delete()
        db.query(ExecutionBatch).filter(ExecutionBatch.id > mark).delete()
        db.commit()


def get(client, route, **params):
    response = client.get(ROOT + route, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def finish(client, run, mode="manual", passed=True, confirm=True):
    result = "passed" if passed else "failed"
    if mode == "manual":
        post(client, run + "/manual", outcome=result, actual="已确认次数", reference="脱敏单据-9")
    else:
        auth = pair(client, run, mode)
        event(client, auth, "finish", outcome=result, actual="已核对归属", evidence=[
            dict(kind="page", title="回读页面", detail="归属", ok=True, png=png(), notice=True, readback=True),
            dict(kind="api", title="转赠接口", detail="HTTP 200", ok=passed)])
    if confirm:
        post(client, run + "/confirm", confirmed=True)


def route(asset):
    return f"/assets/{asset['id']}"


def save_rule(client, batch):
    run = path(batch)
    finish(client, run)
    preview = post(client, run + "/assets/preview", kind="rule")
    assert "3次" in preview["content"]["condition"]
    assert "点击转赠" in preview["content"]["assertions"]
    assert "已确认次数" in preview["content"]["assertions"]
    assert not get(client, run + "/assets")["items"]
    return post(client, run + "/assets", kind="rule", content=preview["content"])


def decide(client, asset, action="approve", status=200):
    return post(client, route(asset) + "/" + action, status, revision=asset["revision"], confirmed=True)


def reuse(client, asset, batch, status=200, **changes):
    payload = dict(revision=asset["revision"], plan_id=batch.get("plan_id", batch["id"]), plan_version=batch["version"],
                   version=batch["version"])
    return post(client, route(asset) + "/reuse", status, **{**payload, **changes})


def test_review_reuse_and_archiving_preserve_originals_and_approved_snapshot(client, batch):
    draft = save_rule(client, batch)
    run = path(batch)
    assert draft["status"] == "draft"
    assert draft["run_id"] == batch["runs"][0]["id"] and draft["version"] == "V1"
    assert draft["case_revision"] == batch["runs"][0]["case_revision"]
    assert draft["evidence_count"] == 1 and draft["product"] == "会员卡"
    post(client, run + "/assets", 409, kind="rule", content=draft["content"])
    post(client, route(draft) + "/approve", 422, confirmed=False, revision=draft["revision"])
    reuse(client, draft, batch, 409)
    approved = decide(client, draft)
    assert approved["reviewed_by"] and approved["reviewed_at"] and approved["status"] == "approved"
    assert get(client, route(approved) + "/targets")["items"][0]["id"] == batch["plan_id"]
    new = reuse(client, approved, batch)
    assert len(new["runs"]) == 1 and new["runs"][0]["state"] == "ready"
    assert new["runs"][0]["case_id"] == approved["case_id"] and new["metrics"]["verified"] == 0
    new_run = path(new)
    assert get(client, new_run)["evidence"] == []
    assert get(client, run)["verified"]
    revision = approved["revision"]
    changed = {**approved["content"], "boundary": "仅限原卡转赠"}
    edited = post(client, route(approved) + "/edit", revision=revision, content=changed)
    assert edited["status"] == "draft" and not edited["reviewed_by"]
    decide(client, approved, status=409)
    reuse(client, edited, batch, 409)
    archived = decide(client, edited, "archive")
    assert archived["status"] == "archived"
    reuse(client, archived, batch, 409)
    decide(client, archived, status=409)
    snapshot = get(client, new_run + "/assets")["used"]
    assert snapshot["content"] == approved["content"] and snapshot["revision"] == revision
    assert snapshot["run_id"] == approved["run_id"] and snapshot["id"] == approved["id"]
    assert client.get("/api/test-plans/" + str(batch["plan_id"])).json()["metrics"]["executed"] == 0


@pytest.mark.parametrize(("mode", "passed", "confirmed"), [
    ("simulation", True, True), ("live", False, True), ("manual", True, False), ("manual", False, True)])
def test_only_verified_pass_can_become_an_asset(client, batch, mode, passed, confirmed):
    run = path(batch)
    finish(client, run, mode, passed, confirmed)
    for kind in ("rule", "script"):
        post(client, run + "/assets/preview", 409, kind=kind)
        post(client, run + "/assets", 409, kind=kind)


def test_fixed_script_never_accepts_code_and_requires_live_pilot(client, batch):
    run = path(batch)
    finish(client, run, "live")
    post(client, run + "/assets", 422, kind="script", code="not allowed")
    post(client, run + "/assets", 422, kind="script",
         content=dict(condition="x", boundary="任意", assertions="x"))
    draft = post(client, run + "/assets", kind="script")
    assert draft["runner"] == "backend/runner/transfer.cjs"
    assert draft["parameters"] == dict(caseId=draft["case_id"], version="V1", environment="UAT")
    assert "持有人" in draft["content"]["assertions"] and "剩余次数" in draft["content"]["assertions"]
    assert all(key not in str(draft) for key in ("png", "token_hash", "code_hash", "selectors"))
    post(client, route(draft) + "/edit", 409, revision=draft["revision"], content=draft["content"])
    approved = decide(client, draft)
    new = reuse(client, approved, batch)
    assert new["runs"][0]["pilot"] and new["runs"][0]["state"] == "ready"
    assert get(client, path(new) + "/assets")["used"]["runner"] == draft["runner"]
    assert post(client, path(new) + "/pair", mode="live")["code"]
    other = path(batch, 2)
    finish(client, other)
    post(client, other + "/assets", 409, kind="script")
    assert post(client, other + "/assets/preview", kind="rule")["content"]


def test_owner_permission_and_scope_filters(client, batch):
    draft = save_rule(client, batch)
    approved = decide(client, draft)
    with SessionLocal() as db:
        peer = User(role="admin", username="qa_reviewer2", password_hash="unused")
        member = User(role="member", username="product_only_gov", password_hash="unused")
        db.add_all([peer, member])
        db.commit()
        other = {"Authorization": "Bearer " + create_token(peer)}
        denied = {"Authorization": "Bearer " + create_token(member)}
    endpoint = ROOT + "/assets?library_id=1"
    assert not client.get(endpoint, headers=other).json()["items"]
    assert client.get(endpoint, headers=denied).status_code == 403
    assert client.get(ROOT + path(batch) + "/assets", headers=other).status_code == 404
    assert client.get(ROOT + route(approved) + "/targets", headers=other).status_code == 404
    for headers, code in [(other, 404), (denied, 403)]:
        assert client.post(ROOT + route(approved) + "/archive", headers=headers, json={
            "revision": approved["revision"], "confirmed": True}).status_code == code
        assert client.post(ROOT + path(batch) + "/assets/preview", headers=headers,
                           json={"kind": "rule"}).status_code == code
    search = dict(library_id=1, product="会员卡", version="V1", environment="UAT", status="approved",
                  case_id=approved["case_id"])
    assert get(client, "/assets", **search)["items"] == [approved]
    for key, value in dict(library_id=2, product="其他", version="V2", project="北区", environment="SIT",
                           customer="甲方", status="archived", kind="script").items():
        assert not get(client, "/assets", **{**search, key: value})["items"]


def test_cross_version_review_and_scope_mismatch(client, batch):
    approved = decide(client, save_rule(client, batch))
    reuse(client, approved, batch, 409, version="V2")
    target = client.post("/api/test-plans", json=dict(name="次轮", environment="UAT", version="V2",
                                                     case_ids=[approved["case_id"]])).json()
    reuse(client, approved, batch, 409, plan_id=target["id"], confirm_version_change=True)
    reuse(client, approved, target, 409)
    new = reuse(client, approved, target, confirm_version_change=True)
    assert new["version"] == "V2" and new["plan_id"] == target["id"]
    assert "V2" in str(get(client, path(new))["timeline"])
    assert get(client, path(new) + "/assets")["used"]["version"] == "V1"
    for field, mismatch in (("customer", "乙"), ("project", "南区"), ("environment", "SIT"),
                            ("product", "门票"), ("status", "closed")):
        with SessionLocal() as db:
            plan = db.get(Plan, target["id"])
            value = getattr(plan, field)
            setattr(plan, field, mismatch)
            db.commit()
        reuse(client, approved, target, 409, confirm_version_change=True)
        with SessionLocal() as db:
            setattr(db.get(Plan, target["id"]), field, value)
            db.commit()
    with SessionLocal() as db:
        db.get(Case, approved["case_id"]).revision += 1
        db.commit()
    reuse(client, approved, batch, 409, confirm_version_change=True)
    assert client.get(ROOT + route(approved) + "/targets").status_code == 409
    post(client, path(batch) + "/assets/preview", 409, kind="rule")
    assert decide(client, approved, "archive")["status"] == "archived"


def test_optional_local_model_is_disconnected_from_evidence_and_falls_back(client, batch, monkeypatch):
    from app.ai_platform import data_safety, gateway
    from app.ai_platform.model_mode import current_mode
    from app.services import ollama

    run = path(batch)
    finish(client, run)
    prompts = []

    def complete(handle, scene, **kwargs):
        prompts.append(kwargs)
        if len(prompts) == 1:
            raise RuntimeError("unavailable")
        content = json.dumps(dict(condition="有效次卡", boundary="整卡", assertions="剩余次数不变"))
        return SimpleNamespace(choices=[SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content=content))])

    def inspect(handle, scene, **kwargs):
        assert handle is ollama.LOCAL_ONLY and current_mode() == "local" and data_safety.restricted()
        assert kwargs["allow_cloud"] is False and "脱敏单据" not in str(kwargs)
        return complete(handle, scene, **kwargs)

    monkeypatch.setattr(gateway, "complete", inspect)
    baseline = post(client, run + "/assets/preview", kind="rule")
    assert not prompts
    fallback = post(client, run + "/assets/preview", kind="rule", use_ai=True)
    assert fallback["source"] == "fallback" and fallback["content"] == baseline["content"]
    result = post(client, run + "/assets/preview", kind="rule", use_ai=True)
    assert result["source"] == "ai" and result["content"]["condition"] == "有效次卡"
    assert len(prompts) == 2


def test_approved_script_binds_exact_parameters_and_only_invokes_pinned_runner(client, batch, tmp_path):
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        pytest.skip("Local Node.js required for the generated Playwright launcher")
    run = path(batch)
    finish(client, run, "live")
    draft = post(client, run + "/assets", kind="script")
    assert "script" not in draft
    script = decide(client, draft)
    version = 'V2"); throw Error("should only be data"); //'
    new = reuse(client, script, batch, version=version, confirm_version_change=True)
    used = get(client, path(new) + "/assets")["used"]
    assert used["parameters"]["version"] == version and script["parameters"]["version"] == "V1"
    launcher = tmp_path / "test.cjs"
    launcher.write_text(used["script"])
    runner = tmp_path / "backend" / "runner"
    runner.mkdir(parents=True)
    (runner / "cli.cjs").write_text("exports.main = async () => console.log(JSON.stringify(process.argv.slice(2)))")
    config = tmp_path / "config.json"
    center = "https://center.example.invalid"

    def invoke(params):
        config.write_text(json.dumps(params))
        return subprocess.run([node, launcher, config, center], cwd=tmp_path, text=True,
                              capture_output=True, timeout=5)

    denied = invoke(script["parameters"])
    assert denied.returncode and not denied.stdout
    accepted = invoke(used["parameters"])
    assert accepted.returncode == 0
    assert json.loads(accepted.stdout) == ["--config", str(config), "--center", center]


def test_stale_script_is_not_offered_when_case_or_resolved_step_changes(client, batch):
    run = path(batch)
    finish(client, run, "live")
    approved = decide(client, post(client, run + "/assets", kind="script"))
    with SessionLocal() as db:
        case = db.get(Case, approved["case_id"])
        case.steps = [{**case.steps[0], "expected": "已重写预期"}]
        db.commit()
    for result in [get(client, run + "/assets"), get(client, "/assets", library_id=1, q="次卡")]:
        stale = result["items"][0]
        assert stale["stale"] and "script" not in stale
        assert stale["id"] == approved["id"] and stale["run_id"] == approved["run_id"]
    reuse(client, approved, batch, 409)
    decide(client, approved, "archive")


def test_stale_review_and_invalid_content_do_not_approve(client, batch):
    run = path(batch)
    draft = save_rule(client, batch)
    for content in [{"condition":"有效", "boundary":" ", "assertions":"次数不变"},
                    {**draft["content"], "script":"untrusted"}]:
        post(client, route(draft) + "/edit", 422, revision=draft["revision"], content=content)
    with SessionLocal() as db:
        db.get(Case, draft["case_id"]).product = "其他"
        db.commit()
    decide(client, draft, status=409)
    assert get(client, run + "/assets")["items"][0]["status"] == "draft"


def test_sidebar_shows_only_current_personal_approved_references(client, batch, monkeypatch):
    from app.services import context_policy
    from datetime import datetime, timedelta, timezone

    folder = client.post('/api/home/contexts/folders?library_id=1', json={'name':'会员卡'}).json()
    thread = client.post('/api/home/assistant', json={'question':'查研发进度', 'history':{'folder_id':folder['id']}}).json()['thread']
    url = '/api/home/contexts/' + thread['key'] + '?library_id=1'
    def references():
        return client.get(url).json()['experiences']
    draft = save_rule(client, batch)
    assert not references()
    decide(client, draft)
    with SessionLocal() as db:
        db.get(ExecutionAsset, draft['id']).reviewed_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=730)
        db.commit()
    assert references() == [dict(id=draft['id'],kind='rule',title='次卡转赠正常',version='V1')]
    policy = dict(active_days=180,history_days=365,knowledge_days=0,experience_days=365)
    monkeypatch.setattr(context_policy,'get_policy',lambda db:policy)
    assert not references()
    policy['experience_days']=0
    assert references()
    assert client.put(url,json=dict(revision=thread['revision'],version='V2')).is_success
    assert not references()
