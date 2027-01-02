"""Local execution runner, real browser subprocess and isolated DB only."""
from datetime import datetime, timedelta, timezone

from app.db import SessionLocal
from app.models import User
from app.services.auth import create_token
from test_execution_center import ROOT, batch, client, event, isolate_testing_governance, pair, path, post


def test_demo_and_run_simulation_are_review_only(client, batch):
    run = path(batch)
    post(client, run + "/simulate", 422, fail=False, url="https://invalid.invalid")
    post(client, path(batch, 2) + "/simulate", 422, fail=True)
    detail = post(client, run + "/simulate", fail=True)
    assert (detail["mode"], detail["state"], detail["outcome"]) == ("simulation", "review", "failed")
    assert any(row["kind"] == "api" and "410" in row["detail"] and not row["ok"] for row in detail["evidence"])
    post(client, run + "/pair", 409, mode="live")
    post(client, run + "/simulate", 409, fail=False)
    post(client, run + "/confirm", 409, confirmed=True, sync_plan=True)
    demo = post(client, "/demo", library_id=1, fail=False)
    assert demo["metrics"]["verified"] == 0
    saved = client.get(ROOT + path(demo)).json()
    assert saved["mode"] == "simulation" and saved["outcome"] == "passed"
    assert len([row for row in saved["evidence"] if row.get("image")]) == 5
    assert any(row.get("notice") is True and row.get("readback") is True and row.get("image")
               for row in saved["evidence"])


def test_pairing_secrets_are_one_time_bound_and_expire(client, batch):
    from app.services.execution_center import ExecutionRun
    run = path(batch)
    post(client, path(batch, 2) + "/pair", 422, mode="simulation")
    old = post(client, run + "/pair", mode="simulation")["code"]
    post(client, run + "/pair", 409, mode="live")
    code = post(client, run + "/pair", mode="simulation")["code"]
    post(client, "/runner/claim", 401, code=old, mode="simulation")
    with SessionLocal() as db:
        row = db.get(ExecutionRun, batch["runs"][0]["id"])
        assert row.code_hash and code not in row.code_hash
        row.expires_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=10)
        db.commit()
    post(client, "/runner/claim", 401, code=code, mode="simulation")
    auth = pair(client, run, "simulation")
    event(client, auth, "heartbeat")
    event(client, auth, "finish", 422, outcome="passed", actual="无截图", evidence=[
        dict(kind="manual", title="假报告", detail="手工凭据", ok=True)])
    with SessionLocal() as db:
        row = db.get(ExecutionRun, batch["runs"][0]["id"])
        assert not row.code_hash and row.token_hash and row.token_hash not in auth["Authorization"]
        row.expires_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=10)
        db.commit()
    event(client, auth, "heartbeat", 401)


def test_revoked_qa_access_denies_claim_and_events(client, batch, monkeypatch):
    from app.ai_platform import registry
    active = pair(client, path(batch), "live")
    code = post(client, path(batch, 1) + "/pair", mode="live")["code"]
    with monkeypatch.context() as revoked:
        revoked.setattr(registry, "visible", lambda *_: {})
        post(client, "/runner/claim", 401, code=code, mode="live")
        event(client, active, "heartbeat", 401)
        post(client, "/demo", 403, library_id=1, fail=False)
    post(client, "/runner/claim", 401, code=code, mode="live")
    event(client, active, "heartbeat", 401)


def test_pairing_is_owner_scoped_and_session_cannot_change_mode(client, batch):
    run = path(batch)
    with SessionLocal() as db:
        peer = User(username="qa_reviewer2", password_hash="unused", role="admin")
        db.add(peer)
        db.commit()
        headers = {"Authorization": "Bearer " + create_token(peer)}
    for action, payload in [("pair", {"mode": "simulation"}), ("simulate", {"fail": True})]:
        response = client.post(ROOT + run + "/" + action, json=payload, headers=headers)
        assert response.status_code == 404
    auth = pair(client, run, "simulation")
    event(client, auth, "heartbeat", 422, mode="live")
    event(client, auth, "pause", message="接管")
    event(client, auth, "pause", 409)
    event(client, auth, "finish", 409, outcome="passed", actual="接管未结束")
    event(client, auth, "finish", outcome="blocked", actual="已停止接管")
    event(client, auth, "resume", 401)
    detail = client.get(ROOT + run).json()
    assert detail["state"] == "review" and detail["mode"] == "simulation"
    assert not detail["verified"] and not detail["can_sync"]


def test_demo_is_limited_and_failures_leave_original_state(client, batch, monkeypatch):
    from app.api import execution_runner as runner
    run = path(batch)
    before = client.get(ROOT + run).json()
    monkeypatch.setattr(runner, "_slots", runner.BoundedSemaphore(0))
    post(client, run + "/simulate", 429, fail=True)
    monkeypatch.setattr(runner, "_slots", runner.BoundedSemaphore(1))

    def broken(command, **kwargs):
        assert command[-1] == "--fail"
        assert "NODE_OPTIONS" not in kwargs["env"] and "DATABASE_URL" not in kwargs["env"]
        raise OSError("not for display")

    monkeypatch.setenv("NODE_OPTIONS", "unused")
    monkeypatch.setattr(runner.subprocess, "run", broken)
    error = post(client, run + "/simulate", 503, fail=True)
    assert "not for display" not in error["detail"]
    assert client.get(ROOT + run).json()["state"] == before["state"]


def test_simulation_cannot_overwrite_an_intervening_manual_pause(client, batch, monkeypatch):
    from app.api import execution_runner as runner
    run = path(batch)

    original = runner._offline

    def delayed(fail):
        post(client, run + "/pause", message="暂存手工核验", actual="临时核对数据")
        post(client, run + "/resume")
        return original(fail)

    monkeypatch.setattr(runner, "_offline", delayed)
    post(client, run + "/simulate", 409, fail=False)
    detail = client.get(ROOT + run).json()
    assert detail["mode"] == "manual" and detail["actual"] == "临时核对数据"


def test_pilot_pass_requires_notice_and_same_card_readback_on_the_page(client, batch):
    from test_execution_center import png
    run = path(batch)
    auth = pair(client, run, "live")
    page = dict(kind="page", title="回读", detail="整卡转赠", ok=True, png=png())
    api = dict(kind="api", title="响应", detail="业务码正常", ok=True)
    for change in ({}, {"notice": True}, {"readback": True}, {"notice": False, "readback": True},
                   {"notice": True, "readback": False}, {"notice": None, "readback": True}):
        event(client, auth, "finish", 422, outcome="passed", actual="旧或矛盾的证据", evidence=[page | change, api])
    proof = {"notice": True, "readback": True}
    event(client, auth, "finish", 422, outcome="passed", actual="仅接口", evidence=[page, api | proof])
    event(client, auth, "finish", outcome="passed", actual="保存提示及回读符合", evidence=[page | proof, api])
    detail = client.get(ROOT + run).json()
    assert detail["state"] == "review"
    assert detail["evidence"][0]["notice"] is True and detail["evidence"][0]["readback"] is True


def test_pilot_missing_notice_is_failure_but_unobserved_notice_is_blocked(client, batch):
    from test_execution_center import png
    for index, (notice, verdict) in enumerate([(False, "failed"), (None, "blocked")]):
        run = path(batch, index)
        auth = pair(client, run, "live")
        event(client, auth, "finish", outcome=verdict, actual="成功提示未核实", evidence=[
            dict(kind="page", title="保存与回读", detail="同卡次数正确", ok=False,
                 png=png(), notice=notice, readback=True),
            dict(kind="api", title="接口", detail="200", ok=True)])
        detail = client.get(ROOT + run).json()
        assert detail["outcome"] == verdict and detail["evidence"][0]["notice"] is notice


def test_legacy_pilot_success_cannot_be_confirmed_or_reused_as_proof(client, batch):
    from app.services.execution_center import ExecutionRun
    from test_execution_center import png
    run = path(batch)
    auth = pair(client, run, "live")
    event(client, auth, "finish", outcome="passed", actual="保存成功且已回读", evidence=[
        dict(kind="page", title="回读页面", detail="归属", ok=True, png=png(), notice=True, readback=True),
        dict(kind="api", title="转赠接口", detail="HTTP 200", ok=True)])
    with SessionLocal() as db:
        row = db.get(ExecutionRun, batch["runs"][0]["id"])
        row.evidence = [{k: v for k, v in e.items() if k not in ("readback", "notice")} for e in row.evidence]
        db.commit()
    legacy = client.get(ROOT + run).json()
    assert legacy["transfer_proof_missing"] and not legacy["can_sync"]
    post(client, run + "/confirm", 409, confirmed=True)
    with SessionLocal() as db:
        row = db.get(ExecutionRun, batch["runs"][0]["id"])
        row.state = "done"
        db.commit()
    post(client, run + "/assets/preview", 409, kind="script")
    assert client.get(ROOT + run).json()["state"] == "done"


def test_offline_interrupted_notice_remains_blocked(client, batch, monkeypatch):
    import json
    from types import SimpleNamespace

    from app.api import execution_runner as runner
    from test_execution_center import png

    evidence = [dict(kind="page", title="保存回读", detail="提示取证中断", ok=False,
                     png=png(), notice=None, readback=True),
                dict(kind="api", title="接口", detail="200", ok=True)]
    response = json.dumps(dict(outcome="blocked", actual="提示取证中断", evidence=evidence)).encode()
    monkeypatch.setattr(runner.subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout=response))
    result = post(client, path(batch) + "/simulate", fail=False)
    assert result["outcome"] == "blocked" and result["evidence"][0]["notice"] is None
