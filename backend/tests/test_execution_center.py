"""Use isolated plans, no external test accounts or business systems."""
from base64 import b64encode
from io import BytesIO

import pytest
from PIL import Image

from app.db import SessionLocal
from app.models import TestCase as Case, User
from app.services.auth import create_token
from test_plans_and_reviews import _create_case, client, isolate_testing_governance

ROOT = "/api/execution"


def post(c, path, expected=200, **body):
    r = c.post(ROOT + path, json=body)
    assert r.status_code == expected, r.text[:400]
    return r.json()


@pytest.fixture
def batch(client):
    ids = [_create_case(client, title) for title in ["次卡转赠正常", "赠送失败", "储值卡登录"]]
    plan = client.post("/api/test-plans", json=dict(name="转赠验证", environment="UAT", version="V1", case_ids=ids))
    assert plan.status_code == 201
    return post(client, "/batches", name="首轮", plan_id=plan.json()["id"], environment="UAT",
                version="V1", case_ids=ids)


def path(batch, index=0):
    return "/runs/" + str(batch["runs"][index]["id"])


def png():
    f = BytesIO()
    Image.new("RGB", (110, 50), "#133f59").save(f, "PNG")
    return b64encode(f.getvalue()).decode()


def test_progress_is_not_verified_coverage_and_plan_sync_is_explicit(client, batch):
    run = path(batch)
    post(client, run + "/manual", 422, outcome="passed", actual="只提交状态")
    post(client, run + "/pause", message="等待测试账号")
    post(client, run + "/manual", 409, outcome="blocked", actual="等待账号")
    post(client, run + "/resume")
    post(client, run + "/manual", outcome="passed", actual="接收后持有人变化", reference="核对单-A-17")
    post(client, path(batch, 1) + "/manual", outcome="blocked", actual="账号未授权")
    post(client, path(batch, 2) + "/manual", outcome="skipped", actual="不在当前范围")
    for i in range(3):
        post(client, path(batch, i) + "/confirm", confirmed=True, sync_plan=(i == 0))
    updated = client.get(ROOT + "/batches/" + str(batch["id"])).json()
    assert updated["metrics"]["progress"] == 100
    assert updated["metrics"]["coverage"] == 33.3
    assert updated["metrics"]["verified"] == 1
    assert client.get("/api/test-plans/" + str(batch["plan_id"])).json()["metrics"]["executed"] == 1
    post(client, run + "/confirm", 409, confirmed=True)
    post(client, run + "/defect/draft", 409)


def pair(client, run, mode):
    code = post(client, run + "/pair", mode=mode)["code"]
    post(client, "/runner/claim", 401, code=code, mode="simulation" if mode == "live" else "live")
    info = post(client, "/runner/claim", code=code, mode=mode)
    assert info["environment"] == "UAT" and info["version"] == "V1"
    post(client, "/runner/claim", 401, code=code, mode=mode)
    return {"Authorization": "Bearer " + info["token"]}


def event(c, auth, name, expected=200, **body):
    res = c.post(ROOT + "/runner/event", headers=auth, json=dict(event=name, **body))
    assert res.status_code == expected, res.text[:200]


def test_live_requires_page_api_and_review_and_keeps_evidence_private(client, batch):
    run = path(batch)
    post(client, path(batch, 2) + "/pair", 422, mode="live")
    h = pair(client, run, "live")
    event(client, h, "pause", message="请人工完成登录")
    event(client, h, "heartbeat")
    assert client.get(ROOT + run).json()["state"] == "paused"
    event(client, h, "resume")
    event(client, h, "finish", 422, outcome="passed", actual="无证据")
    items = [dict(kind="page", title="页面", detail="转赠后页面", png=png(), ok=True),
             dict(kind="api", title="转赠响应", detail="code=410", ok=False)]
    event(client, h, "finish", 422, outcome="passed", actual="断言不一致", evidence=items)
    event(client, h, "finish", outcome="failed", actual="业务码异常", evidence=items)
    event(client, h, "heartbeat", 401)
    detail = client.get(ROOT + run).json()
    assert detail["state"] == "review" and "token" not in detail and "png" not in detail["evidence"][0]
    url = detail["evidence"][0]["image"]
    assert client.get(url).headers["content-type"] == "image/png"
    assert client.get(url, headers={"Authorization": ""}).status_code == 401
    post(client, run + "/defect/draft", 409)
    post(client, run + "/confirm", confirmed=True)
    issue = post(client, run + "/defect/draft")
    assert issue["status"] == "draft" and "410" in issue["steps"]
    retry = post(client, run + "/retest", version="V1.1")
    assert retry["runs"][0]["case_id"] == batch["runs"][0]["case_id"]
    assert retry["runs"][0]["parent_id"] == detail["id"] and retry["metrics"]["verified"] == 0
    with SessionLocal() as db:
        other = User(role="admin", username="qa_reviewer2", password_hash="unused")
        db.add(other)
        db.commit()
        headers = {"Authorization": "Bearer " + create_token(other)}
    for target in (url, ROOT + run, ROOT + run + "/defect", ROOT + "/batches/" + str(batch["id"])):
        if target.endswith("defect"):
            assert client.post(target + "/draft", headers=headers).status_code == 404
        else:
            assert client.get(target, headers=headers).status_code == 404


def test_simulation_and_stop_do_not_generate_real_results(client, batch):
    run = path(batch)
    h = pair(client, run, "simulation")
    event(client, h, "finish", outcome="failed", actual="模拟失败", evidence=[
        dict(kind="page", title="模拟", detail="模拟", png=png(), ok=True),
        dict(kind="api", title="模拟", detail="模拟", ok=False)])
    post(client, run + "/confirm", 409, confirmed=True, sync_plan=True)
    post(client, run + "/confirm", confirmed=True)
    post(client, run + "/defect/draft", 409)
    assert client.get(ROOT + "/batches/" + str(batch["id"])).json()["metrics"]["verified"] == 0
    h2 = pair(client, path(batch, 1), "live")
    post(client, path(batch, 1) + "/stop", message="中断")
    event(client, h2, "heartbeat", 401)


def test_plan_or_case_changed_cannot_overwrite(client, batch):
    run = path(batch)
    post(client, run + "/manual", outcome="failed", actual="结果与预期不符", png=png())
    with SessionLocal() as db:
        db.get(Case, batch["runs"][0]["case_id"]).revision += 1
        db.commit()
    post(client, run + "/confirm", 409, confirmed=True, sync_plan=True)
    assert client.get(ROOT + run).json()["state"] == "review"
    post(client, run + "/confirm", confirmed=True)
    post(client, run + "/retest", 409, version="new")



def test_private_oss_evidence_integrity_and_access(client, batch, monkeypatch):
    from app.config import settings
    from app.services import object_storage
    from app.services.execution_center import ExecutionImage
    from test_object_images import Bucket
    bucket = Bucket()
    monkeypatch.setattr(settings, "OBJECT_STORAGE_BACKEND", "s3")
    monkeypatch.setattr(settings, "OBJECT_STORAGE_BUCKET", "test-bucket")
    monkeypatch.setattr(object_storage, "_client", lambda: bucket)
    run = path(batch)
    post(client, run + "/manual", 422, outcome="passed", actual="不合法图片", png="bm90LXBuZw==")
    data = post(client, run + "/manual", outcome="passed", actual="次数与预期相符", png=png())
    url = data["evidence"][0]["image"]
    with SessionLocal() as db:
        image = db.query(ExecutionImage).filter_by(run_id=data["id"]).one()
        assert image.data is None and image.object_key.startswith("kone/v1/execution/")
        assert image.object_key not in str(data)
        assert client.get(url.replace(run, path(batch, 1))).status_code == 404
        assert not bucket.reads
        assert client.get(url).content == bucket.files[image.object_key]
        bucket.files[image.object_key] = b"damaged"
        assert client.get(url).status_code == 503


def test_review_can_flag_insufficient_evidence_and_retry_without_losing_it(client, batch):
    run = path(batch)
    post(client, run + "/manual", outcome="passed", actual="步骤一已完成", reference="单据 123")
    post(client, run + "/block", message="未核对受赠人可用次数")
    detail = client.get(ROOT + run).json()
    assert detail["outcome"] == "blocked" and "步骤一" in detail["actual"]
    assert "单据" in detail["evidence"][0]["detail"]
    assert detail["state"] == "done" and not detail["verified"]
    post(client, run + "/defect/draft", 409)
    retry = post(client, run + "/retest", version="V1")
    new = path(retry)
    post(client, new + "/manual", outcome="passed", actual="已核对受赠人可用次数", reference="单据 124")
    post(client, new + "/confirm", confirmed=True)
    old = client.get(ROOT + run).json()
    assert old["outcome"] == "blocked" and old["retests"][0]["outcome"] == "passed"


def test_mixed_five_case_batch_and_overlapping_plan_results(client):
    ids = [_create_case(client, f"次卡转赠 {i}") for i in range(5)]
    plan = client.post("/api/test-plans", json=dict(name="混合验证", environment="UAT", version="V1", case_ids=ids)).json()
    def fresh():
        return post(client, "/batches", name="交叉验证", plan_id=plan["id"], environment="UAT", version="V1", case_ids=ids)
    batch, later = fresh(), fresh()
    for i, outcome in enumerate(["passed", "failed", "blocked", "skipped"]):
        post(client, path(batch, i) + "/manual", outcome=outcome, actual="实操结果", reference=f"单据 {i}")
        post(client, path(batch, i) + "/confirm", confirmed=True, sync_plan=i == 0)
    h = pair(client, path(batch, 4), "simulation")
    event(client, h, "finish", outcome="passed", actual="模拟转赠", evidence=[
        dict(kind="page", title="转赠结果", detail="已转赠", ok=True, png=png(), notice=True, readback=True),
        dict(kind="api", title="转赠接口", detail="HTTP 200", ok=True)])
    post(client, path(batch, 4) + "/confirm", confirmed=True)
    metrics = client.get(ROOT + "/batches/" + str(batch["id"])).json()["metrics"]
    assert metrics == dict(progress=100, coverage=40, done=5, total=5, verified=2, passed=1, simulated=1)
    post(client, path(later) + "/manual", outcome="failed", actual="另一结果", reference="单据 6")
    post(client, path(later) + "/confirm", 409, confirmed=True, sync_plan=True)
    assert client.get("/api/test-plans/" + str(plan["id"])).json()["items"][0]["exec_status"] == "passed"
