"""个人长期记忆：CRUD、账号强隔离、开关控制、去重与语义/关键词召回测试。"""
from fastapi.testclient import TestClient

from app.db import SessionLocal
from app.main import app
from app.models import User
from app.services import auth as auth_svc
from app.services import user_memory


def _make_user(username: str, password: str = "Pass1234!"):
    with SessionLocal() as db:
        existing = db.query(User).filter_by(username=username).first()
        if existing:
            return existing.id
        u = User(username=username, display_name=username, password_hash=auth_svc.hash_password(password), role="member")
        db.add(u)
        db.commit()
        db.refresh(u)
        return u.id


def _login_headers(client, username: str, password: str = "Pass1234!"):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_user_memory_crud_and_isolation():
    with TestClient(app) as client:
        _make_user("mem_alice")
        _make_user("mem_bob")
        h_alice = _login_headers(client, "mem_alice")
        h_bob = _login_headers(client, "mem_bob")

        # Alice creates profile & episode memories
        r1 = client.post("/api/memories", headers=h_alice, json={
            "category": "profile",
            "product": "会员卡",
            "content": "我主要负责会员卡和次卡模块测试，用例优先输出 P0/P1 与退款边界。",
        })
        assert r1.status_code == 201, r1.text
        m1 = r1.json()
        assert m1["category"] == "profile"
        assert m1["pinned"] is True

        r2 = client.post("/api/memories", headers=h_alice, json={
            "category": "episode",
            "product": "西九小程序",
            "content": "两周前排查过西九小程序联票部分退款时的退券规则冲突。",
        })
        assert r2.status_code == 201, r2.text
        m2 = r2.json()

        # Duplicate content deduplicates instead of creating a third row
        r_dup = client.post("/api/memories", headers=h_alice, json={
            "category": "profile",
            "product": "会员卡",
            "content": "我主要负责会员卡和次卡模块测试，用例优先输出 P0/P1 与退款边界。",
        })
        assert r_dup.status_code == 201
        assert r_dup.json()["id"] == m1["id"]

        # Alice sees 2 memories; Bob sees 0 and cannot touch Alice's
        alice_list = client.get("/api/memories", headers=h_alice).json()
        assert alice_list["counts"] == {"all": 2, "profile": 1, "episode": 1}

        bob_list = client.get("/api/memories", headers=h_bob).json()
        assert bob_list["counts"]["all"] == 0
        assert client.put(f"/api/memories/{m1['id']}", headers=h_bob, json={"content": "越权修改"}).status_code == 404
        assert client.delete(f"/api/memories/{m1['id']}", headers=h_bob).status_code == 404

        # Alice updates and clears episode memories
        upd = client.put(f"/api/memories/{m2['id']}", headers=h_alice, json={"content": "已确认西九小程序联票退款不退优惠券"})
        assert upd.status_code == 200
        assert "不退优惠券" in upd.json()["content"]

        clr = client.delete("/api/memories?category=episode", headers=h_alice)
        assert clr.status_code == 200
        assert clr.json()["deleted_count"] == 1
        assert client.get("/api/memories", headers=h_alice).json()["counts"] == {"all": 1, "profile": 1, "episode": 0}


def test_user_memory_recall_and_settings_toggle():
    with TestClient(app) as client:
        uid = _make_user("mem_carol")
        h = _login_headers(client, "mem_carol")

        client.post("/api/memories", headers=h, json={
            "category": "profile",
            "product": "会员卡",
            "content": "测试输出偏好：先列异常边界，再列主流程。",
        })
        client.post("/api/memories", headers=h, json={
            "category": "episode",
            "product": "会员卡",
            "content": "上周跟进过次卡转赠并发锁导致的重复领取缺陷。",
        })
        client.post("/api/memories", headers=h, json={
            "category": "episode",
            "product": "停车管理",
            "content": "车牌识别抬杆超时重试参数调整为 3 秒。",
        })

        with SessionLocal() as db:
            recalled, block = user_memory.recall_for_prompt(db, uid, "这次改次卡转赠的并发校验逻辑，测试要注意什么？", product="会员卡")
            db.commit()
        contents = [r["content"] for r in recalled]
        assert any("先列异常边界" in c for c in contents)
        assert any("次卡转赠并发锁" in c for c in contents)
        assert not any("车牌识别" in c for c in contents)
        assert "一律以 AI 知识库为准" in block

        # Turning off memory immediately disables recall
        s_resp = client.put("/api/memories/settings", headers=h, json={"enabled": False, "auto_extract": False})
        assert s_resp.status_code == 200
        assert s_resp.json() == {"enabled": False, "auto_extract": False}

        with SessionLocal() as db:
            recalled2, block2 = user_memory.recall_for_prompt(db, uid, "次卡转赠并发校验")
        assert recalled2 == []
        assert block2 == ""
