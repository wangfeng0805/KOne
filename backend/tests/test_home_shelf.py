from test_core import client
from app.db import SessionLocal
from app.models import User
from app.services.auth import create_token

BASE = "/api/home/items"


def account(client, name, role):
    with SessionLocal() as db:
        user = User(username=name, role="member", password_hash="unused")
        db.add(user)
        db.commit()
        auth = {"Authorization": "Bearer " + create_token(user)}
        uid = user.id
    assert client.put("/api/platform/jobs", json={"user_id": uid, "jobs": [role]}).is_success
    return auth, uid


def test_personal_home(client):
    me, uid = account(client, "home_editor", "QA")
    assert client.get(BASE, headers={"Authorization": ""}).status_code == 401
    row = dict(kind="skill", title=" 订单设计审查 ", target="design", text=" 重点检查退款与权限 ")
    def save(**values):
        return client.post(BASE, json={**row, **values}, headers=me)
    created = save().json()
    assert created["title"] == "订单设计审查"
    url = BASE + "/" + str(created["id"])
    assert save().status_code == 409
    for extra in [dict(text="  "), dict(target="exec"), dict(kind="admin"), dict(owner=2), dict(title="x"*101)]:
        assert save(**extra).status_code == 422
    assert client.put(url, json={**row, "text":"核对可退金额"}, headers=me).is_success
    assert client.get(BASE, headers=me).json()[0]["text"] == "核对可退金额"
    assert not any(r["id"] == created["id"] for r in client.get(BASE).json())
    for op in ("get", "delete", "put"):
        assert client.request(op, url, json=row).status_code == 404
    assert client.delete(url, headers=me).is_success
    assert client.get(BASE, headers=me).json() == []
    assert save(kind="prompt", target="auto").is_success
    assert save(kind="product", target="auto").status_code == 403
    receipt = save(kind="import", target="auto").json()
    assert client.put("/api/platform/jobs", json={"user_id": uid, "jobs": ["PM"]}).is_success
    assert save(kind="import", target="auto").status_code == 403
    assert client.get(BASE+"/"+str(receipt["id"]),headers=me).status_code == 404
    assert [r["kind"] for r in client.get(BASE, headers=me).json()] == ["prompt"]
    assert save(kind="product", target="auto").is_success
    assert save(kind="document", target="design").is_success
    assert client.put("/api/platform/jobs",json={"user_id":uid,"jobs":["DEV"]}).is_success
    assert client.get(BASE, headers=me).status_code == 403
    assert save().status_code == 403


def test_pin_and_private_qa_task(client):
    from app.models import GenerationJob
    first, _ = account(client, "pin_qa", "QA")
    second, _ = account(client, "pin_other", "QA")
    with SessionLocal() as db:
        db.add(GenerationJob(id="saved-home-job", owner="pin_qa", title="本人任务", status="done", state={}))
        db.commit()
    created = client.post(BASE,json=dict(kind="document",title="方案",text="摘要"),headers=first).json()
    path = BASE+"/"+str(created["id"])+"/pin"
    assert client.put(path, json={"pin":True},headers=second).status_code == 404
    assert client.put(path, json={"pin":True},headers=first).json()["pinned"]
    assert client.get(BASE,headers=first).json()[0]["pinned"]
    assert not client.put(path,json={"pin":False},headers=first).json()["pinned"]
    path = BASE+"/jobs/saved-home-job/pin"
    assert client.put(path, json={"pin":True}, headers=second).status_code == 404
    for _ in range(2):
        assert client.put(path, json={"pin":True},headers=first).is_success
    assert [t['title'] for t in client.get(BASE,headers=first).json() if t["kind"]=="job"] == ["saved-home-job"]
    assert client.put(path,json={"pin":False},headers=first).is_success
    assert len(client.get(BASE,headers=first).json()) == 1
