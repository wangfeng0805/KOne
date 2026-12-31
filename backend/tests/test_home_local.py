"""Personal project grants and one-turn evidence, using an isolated library."""
import json

from app.config import settings
from app.db import SessionLocal
from app.services import ollama
from app.services.delivery import Project
from test_core import client  # noqa: F401
from test_home_shelf import account

FOLDERS = "/api/home/contexts/folders"
ISSUE = "/api/workspace-device/home-ticket"
VERIFY = "/api/workspace-device/verify"
NONCE = "e" * 48


def folder(c, auth, name="会员卡相关", project=0):
    res = c.post(FOLDERS + "?library_id=1", headers=auth, json=dict(name=name, project_id=project))
    assert res.is_success, res.text
    return res.json()["id"]


def ticket(c, auth, fid, **fields):
    body = dict(folder_id=fid, library_id=1, nonce=NONCE)
    return c.post(ISSUE, headers=auth, json={**body, **fields})


def verify(c, response, nonce=NONCE):
    assert response.is_success, response.text
    assert "no-store" in response.headers["Cache-Control"]
    return c.post(VERIFY, json=dict(ticket=response.json()["ticket"], nonce=nonce))


def test_personal_ticket_rechecks_owner_library_and_deletion(client):
    me, _ = account(client, "personal_files", "DEV")
    other, _ = account(client, "private_other", "QA")
    fid = folder(client, me)
    grant = ticket(client, me, fid)
    identity = verify(client, grant).json()
    assert identity["name"] == "会员卡相关" and identity["username"] == "personal_files"
    assert verify(client, grant, "a"*48).status_code == 403
    assert ticket(client, other, fid).status_code == 404
    assert ticket(client, None, fid).status_code == 404  # admin has no override
    assert ticket(client, me, fid, project_id=fid).status_code == 422
    lid = client.post("/api/libraries", json={"name": "本地资料隔离库"}).json()["id"]
    assert ticket(client, me, fid, library_id=lid).status_code == 404
    assert verify(client, ticket(client, other, folder(client, other))).json()["scope"] != identity["scope"]
    url = f"{FOLDERS}/{fid}?library_id=1"
    assert client.put(url, headers=me, json=dict(name="会员卡新版", revision=1, knowledge="")).is_success
    assert verify(client, ticket(client, me, fid)).json()["scope"] == identity["scope"]
    assert client.delete(url + "&revision=2", headers=me).is_success
    assert verify(client, grant).status_code == 404
    replacement = folder(client, me)
    assert verify(client, ticket(client, me, replacement)).json()["scope"] != identity["scope"]


def test_personal_ticket_is_distinct_from_product_and_lost_team_access(client):
    me, uid = account(client, "local_member", "PM")
    with SessionLocal() as db:
        team = Project(product="会员卡管理", title="研发", settings=dict(
            kind="product", roles={str(uid):["产品"]}, library_id=1))
        db.add(team)
        db.commit()
        pid = team.id
    fid = folder(client, me, project=pid)
    grant = ticket(client, me, fid)
    product = client.post("/api/workspace-device/ticket", headers=me,
                          json=dict(library_id=1, project_id=pid, nonce=NONCE))
    assert verify(client, grant).json()["scope"] != verify(client, product).json()["scope"]
    with SessionLocal() as db:
        team = db.get(Project, pid)
        team.settings = dict(team.settings, roles={str(uid):["公共账号"]}, shared=uid)
        db.commit()
    assert verify(client, grant).status_code == 403
    with SessionLocal() as db:
        team = db.get(Project, pid)
        team.settings = dict(team.settings, roles={}, shared=0)
        db.commit()
    assert verify(client, grant).status_code == 404


def test_project_questions_stay_resumable_without_storing_evidence(client, monkeypatch):
    me, _ = account(client, "local_chat", "QA")
    fid = folder(client, me)
    data = dict(question="次卡转赠后还能核销吗？", local_match=True, history=dict(folder_id=fid))
    def question(**kw):
        return client.post("/api/home/assistant", headers=me, json={**data, **kw})
    assert question(history={}).status_code == 422
    assert question(history=dict(folder_id=fid), excerpts=["untrusted"]).status_code == 422
    res = question(skill_ids=["brainstorm"])
    assert res.is_success, res.text
    record = res.json()
    assert record["mode"] == "local" and record["thread"]["folder_id"] == fid
    key = record["thread"]["key"]
    history = dict(folder_id=fid, key=key, revision=record["thread"]["revision"])
    follow = question(question="还有什么限制？", history=history)
    assert follow.json()["thread"]["key"] == key
    assert question(history=history).status_code == 409
    assert question(question="查研发进度").json()["intent"] == "progress"
    assert question(question="编写用例，重点验证退款").json()["mode"] == "handoff"
    assert question(question="新建会员卡 PRD").json()["intent"] == "prd"
    url = f"/api/workspace-device/home/{fid}/ask"
    calls = []
    def model(payload):
        calls.append(json.dumps(payload, ensure_ascii=False))
        return {"message":{"content":"请核验卡包状态 [1]。"}}
    monkeypatch.setattr(settings, "LOCAL_CHAT_MODEL", "test-personal")
    monkeypatch.setattr(ollama, "_send", model)
    body = dict(library_id=1, confirmed=True, question=data["question"],
                excerpts=[dict(source="片段 1", text="本机节选_223 转赠后原持有人不可核销")])
    assert client.post(url, json=body).status_code == 404
    assert client.post(url, headers=me, json={**body, "confirmed":False}).status_code == 422
    assert client.post(url, headers=me, json=dict(body, skill_ids=["fake"])).status_code == 422
    assert not calls
    result = client.post(url, headers=me, json=dict(body, skill_ids=["brainstorm"]))
    assert result.is_success, result.text
    assert "核验卡包" in result.json()["answer"] and "no-store" in result.headers["Cache-Control"]
    assert result.json()["methods"]["mode"] == "model" and "头脑风暴" in calls[0]
    assert len(calls) == 1 and "本机节选_223" in calls[0] and "会员卡相关" not in calls[0]
    detail = client.get("/api/home/contexts/" + key + "?library_id=1", headers=me).json()
    assert len(detail["turns"]) == 4
    assert all(secret not in str(detail) for secret in ("本机节选_223", "核验卡包"))
