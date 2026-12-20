"""Stable digital employee identities are private to an account and role."""
from concurrent.futures import ThreadPoolExecutor

from test_core import client
from app.ai_platform.records import Profile
from app.db import SessionLocal
from app.models import User
from app.services.auth import create_token

URL = "/api/platform/workers"


def account(username, jobs=("QA",)):
    with SessionLocal() as db:
        user = User(username=username, password_hash="unused")
        db.add(user)
        db.flush()
        db.add(Profile(user_id=user.id, jobs=list(jobs)))
        db.commit()
        return {"Authorization": "Bearer " + create_token(user)}


def test_stable_default_workers_and_rename(client):
    auth = account("roster_owner")
    first = client.get(URL, headers=auth)
    assert first.status_code == 200
    rows = first.json()["workers"]
    assert [r["number"] for r in rows] == list(range(1, 6))
    assert [r["name"] for r in rows] == [f"小卡 {n:02}" for n in range(1, 6)]
    assert len(set(r["id"] for r in rows)) == 5
    path = URL + "/" + rows[0]["id"]
    changed = client.patch(path, headers=auth, json={"role": "kasiqa", "name": " 票务组 "})
    rows[0]["name"] = "票务组"
    assert changed.json() == rows[0]
    assert client.get(URL + "?role=kasiqa", headers=auth).json()["workers"] == rows
    assert client.patch(path, headers=auth, json={"name": "小卡 02"}).status_code == 409
    assert client.post(URL, headers=auth, json={"name": "票务组"}).status_code == 409
    for data in ({"name": " "}, {"name": "A\nB"}, {"name": "x" * 33}, {"name": "A", "actor": "other"}):
        assert client.post(URL, headers=auth, json=data).status_code == 422


def test_private_rosters_and_role_access(client):
    qa = account("roster_qa")
    pm = account("roster_pm", ["PM"])
    new = client.post(URL, headers=qa, json={"name": "票务组"})
    assert new.status_code == 201
    row = new.json()
    assert row["number"] == 6 and row["name"] == "票务组"
    path = URL + "/" + row["id"]
    assert client.patch(path, json={"name": "其他"}).status_code == 404
    assert row not in client.get(URL + "?actor=roster_qa").json()["workers"]
    for role in ("product", "development", "unknown"):
        assert client.get(URL + "?role=" + role).status_code == 403
        assert client.post(URL, json={"role": role, "name": "A"}).status_code == 403
        assert client.patch(path, headers=qa, json={"role": role, "name": "A"}).status_code == 403
    assert client.get(URL, headers=pm).status_code == 403
    assert client.post(URL, headers=pm, json={"name": "A"}).status_code == 403
    assert client.patch(path, headers=pm, json={"name": "A"}).status_code == 403
    assert client.get(URL, headers=qa).json()["workers"][-1] == row


def test_parallel_first_use_and_add(client):
    headers = account("roster_concurrent")
    with ThreadPoolExecutor(max_workers=5) as pool:
        lists = list(pool.map(lambda _: client.get(URL, headers=headers).json()["workers"], range(5)))
        assert len(lists[0]) == 5 and all(rows == lists[0] for rows in lists)
        additions = list(pool.map(lambda name: client.post(URL, headers=headers, json={"name": name}),
                                  ("员工甲", "员工乙", "员工丙", "员工丙")))
    assert sorted(r.status_code for r in additions) == [201, 201, 201, 409]
    assert [r["number"] for r in client.get(URL, headers=headers).json()["workers"]] == list(range(1, 9))


def test_initialization_does_not_commit_caller_work(client):
    from app.ai_platform.workforce import list_workers
    with SessionLocal() as db:
        user = User(username="roster_temp", password_hash="unused")
        db.add(user)
        db.flush()
        assert len(list_workers(db, user.username)) == 5
        db.rollback()
        assert not db.query(User).filter_by(username="roster_temp").count()


def test_second_role_has_an_independent_roster(client, monkeypatch):
    from app.ai_platform import workforce
    auth = account("roster_dual_role", ["QA", "PM"])
    monkeypatch.setitem(workforce.DEFAULTS, "product", ("产品助理", 2))
    qa = client.get(URL, headers=auth).json()["workers"]
    product = client.get(URL + "?role=product", headers=auth).json()["workers"]
    assert [w["name"] for w in product] == ["产品助理 01", "产品助理 02"]
    assert {w["id"] for w in product}.isdisjoint(w["id"] for w in qa)
    path = URL + "/" + qa[0]["id"]
    assert client.patch(path, headers=auth, json={"role": "product", "name": "A"}).status_code == 404
    assert client.get(URL, headers=auth).json()["workers"] == qa
