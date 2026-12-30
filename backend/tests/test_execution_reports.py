"""Version risk must survive overlapping batches, simulation and case edits."""
from io import BytesIO
from zipfile import ZipFile

import pytest

from app.db import SessionLocal
from app.models import TestCase as Case, User
from app.services.auth import create_token
from test_execution_center import ROOT, batch, client, isolate_testing_governance, path, png, post
from test_plans_and_reviews import _create_case


def board(client, b):
    res = client.get(ROOT + f"/batches/{b['id']}/board")
    assert res.status_code == 200, res.text[:200]
    return res.json()


def subset(client, b, idx, version="V1", environment="UAT"):
    return post(client, "/batches", name="补测", plan_id=b["plan_id"], environment=environment,
                version=version, case_ids=[b["runs"][i]["case_id"] for i in idx])


def finish(client, b, i=0, outcome="passed"):
    run = path(b, i)
    post(client, run + "/manual", outcome=outcome, actual="转赠后核对 <img src=x> 实际持有人", png=png())
    post(client, run + "/confirm", confirmed=True)


def draft(client, batch):
    return post(client, "/reports", batch_id=batch["id"], fingerprint=board(client, batch)["fingerprint"])


def sign(client, d, decision="hold", expected=200):
    return post(client, f"/reports/{d['id']}/sign", expected, revision=d["revision"], confirmed=True,
                decision=decision, residual_risk="保留人工抽查记录")


def test_board_deduplicates_and_keeps_history_and_version_scope(client, batch):
    finish(client, batch, outcome="failed")
    finish(client, batch, 1, "blocked")
    finish(client, batch, 2, "skipped")
    sim = subset(client, batch, [0])
    post(client, path(sim) + "/simulate", fail=False)
    post(client, path(sim) + "/confirm", confirmed=True)
    finish(client, subset(client, batch, [0], environment="QA"))
    finish(client, subset(client, batch, [0], version="V2"))
    info = board(client, batch)
    assert len(info["batches"]) == 2
    m = info["metrics"]
    assert (m["total"], m["failed"], m["skipped"], m["blocked"], m["coverage"], m["progress"]) == (3,1,1,1,33.3,100)
    assert info["rows"][0]["result"] == "failed" and len(info["rows"][0]["attempts"]) == 2
    assert info["decision"] == "hold"
    again = subset(client, batch, [0])
    finish(client, again)
    info = board(client, again)
    assert info["rows"][0]["result"] == "passed" and len(info["rows"][0]["attempts"]) == 3
    assert info["metrics"]["passed"] == 1


def test_plan_coverage_counts_unbatched_cases_and_ignores_stale_revisions(client, batch):
    finish(client, batch)
    c = _create_case(client, "新需求次卡转赠")
    res = client.post(f"/api/test-plans/{batch['plan_id']}/cases", json={"case_ids":[c]})
    assert res.status_code == 200
    assert board(client, batch)["metrics"]["coverage"] == 25
    old = draft(client, batch)
    with SessionLocal() as db:
        db.get(Case, batch["runs"][0]["case_id"]).revision += 1
        db.commit()
    info = board(client, batch)
    assert info["rows"][0]["result"] == "unexecuted" and info["rows"][0]["attempts"]
    assert info["metrics"]["verified"] == 0
    sign(client, old, expected=409)
    post(client, "/reports", 409, batch_id=batch["id"], fingerprint=old["snapshot"]["fingerprint"])


def test_sign_and_package_are_pinned_and_authorized(client, batch, monkeypatch):
    finish(client, batch, outcome="failed")
    d = draft(client, batch)
    url = ROOT + f"/reports/{d['id']}"
    assert client.get(url + "/package").status_code == 409
    sign(client, d, "release", 409)
    signed = sign(client, d)
    assert signed["status"] == "signed"
    sign(client, d, expected=409)
    response = client.get(url + "/package")
    assert response.status_code == 200 and response.headers["cache-control"].endswith("no-store")
    with ZipFile(BytesIO(response.content)) as z:
        assert len([p for p in z.namelist() if p.endswith(".png")]) == 1
        html = z.read("report.html").decode()
        assert "人工抽查" in html and "转赠" in html and "<img src=x>" not in html
        assert b"token_hash" not in z.read("report.json")
    finish(client, subset(client, batch, [0]))
    assert response.content == client.get(url + "/package").content
    assert draft(client, batch)["revision"] == d["revision"] + 1
    with SessionLocal() as db:
        peer = User(username="qa_reviewer2", role="admin", password_hash="unused")
        db.add(peer)
        db.commit()
        headers = {"Authorization": "Bearer " + create_token(peer)}
    for target in [url, url + "/package", ROOT + f"/batches/{batch['id']}/board"]:
        assert client.get(target, headers=headers).status_code == 404
    assert client.get(ROOT + "/reports?library_id=1", headers=headers).json()["items"] == []
    from app.services import auth
    monkeypatch.setattr(auth,"transfer_flags",lambda *_:dict(download=False,export=True))
    assert client.get(url + "/package").status_code == 403


def test_green_report_and_human_signature(client,batch):
    for i in range(3):
        finish(client, batch, i)
    d = draft(client, batch)
    assert d["snapshot"]["decision"] == "release"
    post(client,f"/reports/{d['id']}/sign",422,confirmed=False,revision=d["revision"],
         residual_risk="仍应关注高峰",decision="release")
    assert sign(client,d,"release")["decision"] == "release"


def test_no_plan_demo_not_release_scope(client):
    demo = post(client, "/demo", library_id=1)
    assert client.get(ROOT + f"/batches/{demo['id']}/board").status_code == 409


def test_plan_id_reuse_does_not_move_evidence_into_new_scope(client, batch):
    from app.models import TestPlan
    finish(client, batch)
    old = sign(client, draft(client, batch))
    with SessionLocal() as db:
        previous = db.get(TestPlan, batch["plan_id"])
        plan_id = previous.id
        library_id = previous.library_id
        db.delete(previous)
        db.flush()
        db.add(TestPlan(id=plan_id, library_id=library_id, name="新计划", version="V1", environment="UAT"))
        db.commit()
    case_id = batch["runs"][0]["case_id"]
    res = client.post(f"/api/test-plans/{plan_id}/cases", json={"case_ids":[case_id]})
    assert res.status_code == 200
    fresh = subset(client, batch, [0])
    data = board(client, fresh)
    assert data["metrics"]["coverage"] == 0 and len(data["batches"]) == 1
    assert client.get(ROOT + f"/batches/{batch['id']}/board").status_code == 409
    assert client.get(ROOT + f"/reports/{old['id']}/package").status_code == 200
