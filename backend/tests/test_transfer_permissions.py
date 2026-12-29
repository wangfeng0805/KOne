"""Explicit jobs and server-side controls for raw files and bulk case exports."""
from app.db import SessionLocal
from app.models import User
from app.services.auth import create_token
from test_core import client
from test_home_shelf import account
from test_step_files import create, upload

RIGHTS = "/api/platform/transfer"
JOBS = "/api/platform/jobs"
EXPORT = "/api/cases/export"


def test_no_implicit_testing_role_on_creation_or_legacy_account(client):
    payload = {"username": "missing_job", "password": "an-isolated-test"}
    assert client.post("/api/users", json=payload).status_code == 422
    with SessionLocal() as db:
        user = User(username="legacy_missing_profile", password_hash="-", role="member")
        db.add(user)
        db.commit()
        headers = {"Authorization": "Bearer " + create_token(user)}
        uid = user.id
    me = client.get("/api/auth/me", headers=headers).json()
    assert me["jobs"] == [] and me["agents"] == {}
    assert client.get("/api/cases", headers=headers).status_code == 403
    listing = next(u for u in client.get(JOBS).json()["users"] if u["id"] == uid)
    assert listing["jobs"] == []
    assert client.put(JOBS, json={"user_id": uid, "jobs": ["QA"]}).is_success
    assert client.get("/api/cases", headers=headers).is_success
    assert client.get(EXPORT, headers=headers).status_code == 403
    assert client.get(EXPORT).is_success


def test_independent_grants_take_effect_on_next_request(client):
    qa, uid = account(client, "transfer_tester", "QA")
    pm, pm_id = account(client, "transfer_pm", "PM")
    aid = upload(client)
    create(client, attachment_ids=[aid])
    path = f"/api/attachments/{aid}"
    grants = {"user_id": uid, "download": True, "export": False}
    assert client.put(RIGHTS, json=grants, headers=qa).status_code == 403
    assert client.put(RIGHTS, json=dict(grants, user_id=pm_id)).status_code == 409
    assert client.put(RIGHTS, json=dict(grants, export="true")).status_code == 422
    assert client.put(RIGHTS, json=dict(grants, jobs=["QA"])).status_code == 422
    assert client.get(path, headers=qa).is_success
    assert client.get(path + "/file", headers=qa).status_code == 403
    assert client.get(path + "/file?download=true", headers=qa).status_code == 403
    assert client.put(RIGHTS, json=grants).is_success
    old_url = {"token": qa["Authorization"].removeprefix("Bearer ")}
    assert client.get(path + "/file", headers={"Authorization": ""}, params=old_url).status_code == 401
    assert client.get(path + "/file", headers=pm, params=old_url).status_code == 403
    assert client.get(path + "/file", headers=qa).content == b"example"
    assert client.get(path + "/file?download=true", headers=qa).content == b"example"
    assert client.get(path + "/file", headers=pm).status_code == 403
    layout = {"name": "演示", "columns": [{"key": "title", "label": "标题"}]}
    search = {"mode": "exact", "query": "附件"}
    assert client.get(EXPORT, headers=qa).status_code == 403
    assert client.post(EXPORT, headers=qa, json=layout).status_code == 403
    assert client.post(EXPORT + "?preview=true", headers=qa, json=layout).status_code == 403
    assert client.post("/api/search/export", headers=qa, json=search).status_code == 403
    assert client.put(RIGHTS, json=dict(grants, download=False, export=True)).is_success
    assert client.get("/api/auth/me", headers=qa).json()["transfer"] == {"export": True, "download": False}
    assert client.get(path + "/file", headers=qa).status_code == 403
    assert client.get(EXPORT, headers=qa).content.startswith(b"PK")
    assert client.post(EXPORT, headers=qa, json=layout).content.startswith(b"PK")
    assert client.post("/api/search/export", headers=qa, json=search).content.startswith(b"PK")
    assert client.put(JOBS, json={"user_id": uid, "jobs": ["PM"]}).is_success
    assert client.put(JOBS, json={"user_id": uid, "jobs": ["QA"]}).is_success
    assert client.get(EXPORT, headers=qa).status_code == 403
    assert client.get(path + "/file", headers=qa).status_code == 403

    denied = client.get("/api/platform/security", params={"actor": "transfer_tester", "outcome": "denied"}).json()
    assert {"download", "export"} <= {e["channel"] for e in denied["items"] if e["reason"] == "permission"}
    grants = client.get("/api/platform/security", params={"channel": "transfer", "outcome": "updated"}).json()
    assert any(e["actor"] == "admin" and e["reason"] == "permission" for e in grants["items"])
