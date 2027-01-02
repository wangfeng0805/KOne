from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine, text

from test_core import client
from app import db as database
from app.api.home_context import HomeFolder, HomeTask
from app.db import SessionLocal
from app.models import GenerationJob, User
from app.models.platform import HomeItem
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


def test_library_scope_and_global_shortcuts(client):
    me, _ = account(client, "shelf_scope", "QA")
    library = client.post("/api/libraries", json={"name": "首页记录隔离测试库"}).json()["id"]
    query = {"library_id": library}
    data = dict(kind="document", title="样例", text="个人摘要")
    for invalid in (0, -1, True, 2.5):
        assert client.post(BASE, json=dict(data, library_id=invalid), headers=me).status_code == 422
    assert client.post(BASE, json=dict(data, library_id=999999), headers=me).status_code == 404
    assert client.get(BASE, params={"library_id": 0}, headers=me).status_code == 422

    assert client.post(BASE, json=dict(data, kind="prompt"), headers=me).is_success
    doc = client.post(BASE, json=dict(data, **query), headers=me).json()
    assert doc["library_id"] == library
    path = f"{BASE}/{doc['id']}"
    assert client.get(path, headers=me).status_code == 404
    assert client.delete(path, headers=me).status_code == 404
    assert client.put(path + "/pin", json={"pin": True}, headers=me).status_code == 404
    assert client.get(path, params=query, headers=me).json()["text"] == data["text"]
    assert client.put(path + "/pin", params=query, json={"pin": True}, headers=me).is_success
    assert [r["kind"] for r in client.get(BASE, headers=me).json()] == ["prompt"]
    assert {r["kind"] for r in client.get(BASE, params=query, headers=me).json()} == {"prompt", "document"}


def test_shortcut_panel_omits_history_and_other_shortcuts(client):
    owner, _ = account(client, "shortcut_owner", "QA")
    other, _ = account(client, "shortcut_other", "QA")
    for kind in ("prompt", "skill", "document", "import"):
        assert client.post(BASE, headers=owner, json=dict(kind=kind, title=kind, text=kind)).is_success
    for kind in ("prompt", "skill"):
        path = BASE + "?shortcut=" + kind
        assert [r["kind"] for r in client.get(path, headers=owner).json()] == [kind]
        assert client.get(path, headers=other).json() == []
        assert client.get(path + "&library_id=999999", headers=owner).status_code == 404
    assert client.get(BASE + "?shortcut=document", headers=owner).status_code == 422


def test_expiry_includes_pins_and_leaves_shortcuts_and_job_pins(client, monkeypatch):
    me, uid = account(client, "shelf_expiry", "QA")
    assert client.put("/api/platform/jobs", json={"user_id": uid, "jobs": ["QA", "PM"]}).is_success
    old = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=200)
    with SessionLocal() as db:
        rows = [HomeItem(owner=uid, title=kind, text="摘要", kind=kind, target="auto",
                         pinned=kind != "document", updated=old)
                for kind in ("product", "import", "document", "prompt", "skill", "job")]
        db.add(GenerationJob(id="shelf-old", owner="shelf_expiry", title="测试任务", status="done", state={}))
        rows[-1].title, rows[-1].shortcut, rows[-1].text = "shelf-old", "job:shelf-old", ""
        db.add_all(rows)
        db.commit()
    path = f"{BASE}/{rows[2].id}"
    assert client.put(path + "/pin", headers=me, json={"pin": True}).is_success
    with SessionLocal() as db:
        assert db.get(HomeItem, rows[2].id).updated == old
    assert len(client.get(BASE, headers=me).json()) == len(rows)
    monkeypatch.setattr("app.services.context_policy.get_policy", lambda db: {"history_days": 180})
    assert {r["kind"] for r in client.get(BASE, headers=me).json()} == {"prompt", "skill", "job"}
    for row in rows[:3]:
        assert client.get(f"{BASE}/{row.id}", headers=me).status_code == 404
    assert client.put(path + "/pin", headers=me, json={"pin": False}).status_code == 404


def test_additive_shelf_migration(tmp_path, monkeypatch):
    engine = create_engine("sqlite:///" + str(tmp_path / "shelf.db"))
    monkeypatch.setattr(database, "engine", engine)
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE ai_home_items (id INTEGER PRIMARY KEY, title TEXT)"))
        conn.execute(text("INSERT INTO ai_home_items VALUES (1, '历史任务')"))
    database.ensure_schema()
    database.ensure_schema()
    with engine.connect() as conn:
        assert conn.execute(text("SELECT title, library_id FROM ai_home_items")).one() == ("历史任务", 1)
    engine.dispose()


def test_shelf_delete_clears_only_matching_task_context(client):
    me, uid = account(client, "shelf_delete", "QA")
    other, uid2 = account(client, "shelf_unrelated", "QA")
    row = client.post(BASE, json=dict(kind="document", title="摘要", text="仅本人"), headers=me).json()
    path = f"{BASE}/{row['id']}"
    key = f"item:{row['id']}"
    with SessionLocal() as db:
        db.add_all([
            HomeTask(owner_id=uid, library_id=1, external_key=key, draft="待移除"),
            HomeTask(owner_id=uid2, library_id=1, external_key=key, draft="他人任务"),
            HomeTask(owner_id=uid, library_id=1, source_key=key, draft="已独立新建的任务"),
        ])
        db.commit()
    assert client.delete(path, headers=other).status_code == 404
    assert client.delete(path, headers=me).is_success
    with SessionLocal() as db:
        assert db.query(HomeTask).filter_by(owner_id=uid, external_key=key).count() == 0
        assert db.query(HomeTask).filter_by(owner_id=uid2, external_key=key).one().draft == "他人任务"
        assert db.query(HomeTask).filter_by(owner_id=uid, source_key=key).one().draft == "已独立新建的任务"


def test_revoked_project_and_pruned_body_are_not_accessible_via_legacy_routes(client, monkeypatch):
    me, uid = account(client, "shelf_project", "QA")
    projects = [dict(id=710, kind="delivery", title="转赠项目", library_id=1)]
    monkeypatch.setattr("app.services.desk_delivery.projects", lambda db, user: projects)
    row = client.post(BASE, json=dict(kind="document", title="关联文档", text="授权内容"), headers=me).json()
    path = f"{BASE}/{row['id']}"
    with SessionLocal() as db:
        folder = HomeFolder(owner_id=uid, library_id=1, name="归属项目", project_id=710)
        db.add(folder)
        db.flush()
        db.add(HomeTask(owner_id=uid, library_id=1, external_key=f"item:{row['id']}", folder_id=folder.id))
        pruned = HomeItem(owner=uid, title="已清理", text="", kind="import", target="auto", pinned=True)
        db.add(pruned)
        db.commit()
    assert client.get(path, headers=me).json()["text"] == "授权内容"
    assert client.get(f"{BASE}/{pruned.id}", headers=me).status_code == 404
    projects.clear()
    assert client.get(BASE, headers=me).json() == []
    assert client.get(path, headers=me).status_code == 404
    assert client.put(path + "/pin", headers=me, json={"pin": True}).status_code == 404
    assert client.delete(path, headers=me).status_code == 404
    assert client.get(BASE, params={"library_id": 999999}, headers=me).status_code in (200, 404)


def test_hidden_review_job_cannot_be_pinned_or_retrieved(client):
    me, uid = account(client, "shelf_review", "QA")
    with SessionLocal() as db:
        db.add(GenerationJob(id="shelf-review", owner="shelf_review", title="评审任务",
                             status="done", state={"delivery_review": {"id": 999999}}))
        marker = HomeItem(owner=uid, title="shelf-review", text="", kind="job", target="auto",
                          shortcut="job:shelf-review", pinned=True)
        db.add(marker)
        db.commit()
    assert client.get(BASE, headers=me).json() == []
    assert client.get(f"{BASE}/{marker.id}", headers=me).status_code == 404
    for pin in (True, False):
        assert client.put(BASE + "/jobs/shelf-review/pin", json={"pin": pin}, headers=me).status_code == 404
