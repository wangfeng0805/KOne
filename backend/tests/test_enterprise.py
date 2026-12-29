"""Product knowledge is independent of task attachments and explicitly shared."""

import numpy as np
import pytest

from test_core import add_tester, client, _fake_external
from test_yuque_agent import agent, URL
from app.config import settings
from app.db import SessionLocal
from app.models import User
from app.services import enterprise as ek, external_docs as ext, llm
from app.services.auth import create_token

BASE = "/api/enterprise"
SYNC = BASE + "/read-yuque"
FEISHU = "https://xxx.feishu.cn/docx/DocToken123"


@pytest.fixture(autouse=True)
def offline(client, monkeypatch):
    monkeypatch.setattr(llm, "embed_info", lambda: {"enabled": False, "provider": "off", "model": ""})
    monkeypatch.setattr(ext, "_transport", _fake_external())
    with SessionLocal() as db:
        before = {k for (k,) in db.query(ek.Source.id)}
    yield
    # test_core shares its disposable database across test modules.
    with SessionLocal() as db:
        created = [k for (k,) in db.query(ek.Source.id) if k not in before]
        if created:
            db.query(ek.Passage).filter(ek.Passage.source_id.in_(created)).delete()
            db.query(ek.Change).filter(ek.Change.source_id.in_(created)).delete()
            db.query(ek.Source).filter(ek.Source.id.in_(created)).delete()
        db.query(User).filter_by(username="knowledge_reader", password_hash="unused").delete()
        db.commit()
    ek._cache.clear()


def library_space(client, spaces, library_id=1):
    # sync() writes to library 1 by default. Other modules may add earlier-sorting spaces.
    libraries = client.get("/api/libraries").json()
    name = next(lib["name"] for lib in libraries if lib["id"] == library_id)
    return next(space["id"] for space in spaces if space["name"] == name)


def sync(client, urls, **overrides):
    return client.post(
        SYNC,
        json=dict(
            {"urls": urls, "team_confirmed": True, "allow_ai": True, "folder": "产品规则"}, **overrides
        ),
    )


def search(client, q, **filters):
    r = client.post(BASE + "/search", json={"query": q, **filters})
    assert r.status_code == 200, r.text
    return r.json()["items"]


def test_real_readers_and_scope(client, agent, monkeypatch):
    req = dict(
        urls=[URL + "?share_token=omit#section", URL],
        folder="产品规则",
        team_confirmed=True,
        allow_ai=True,
        project="A",
        product="票务",
        version="v2",
    )
    result = agent(SYNC, req, text="# 手续费\n退票扣除原票款的 15%")
    assert result.status_code == 200 and "omit" not in result.text
    assert [i["result"] for i in result.json()["items"]] == ["imported", "skipped"]
    monkeypatch.setattr(settings, "FEISHU_APP_ID", "app")
    monkeypatch.setattr(settings, "FEISHU_APP_SECRET", "secret")
    assert sync(client, [FEISHU]).json()["items"][0]["result"] == "imported"
    assert search(client, "40013")[0]["source"] == "feishu"
    scope = dict(project="A", product="票务", version="v2")
    hit = search(client, "退票", **scope)[0]
    assert hit["url"] == URL and "手续费" in hit["location"] and "15%" in hit["text"]
    with SessionLocal() as db:
        for delta in [dict(project="B"), dict(product="会员"), dict(version="v1")]:
            assert not ek.resolve(db, "admin", 1, [hit["id"]], **dict(scope, **delta))
            assert not ek.retrieve(db, "admin", 1, "退票", **dict(scope, **delta))
        assert not ek.resolve(db, "admin", 2, [hit["id"]], **scope)
        assert not ek.resolve(db, "admin", 1, [hit["id"]])
        assert not ek.resolve(db, "", 1, [hit["id"]], **scope)
        assert ek.resolve(db, "admin", 1, [hit["id"]], **scope)[0]["id"] == hit["id"]


def test_policy_and_link_safety(client, monkeypatch):
    url = "https://docs.feishu.cn/wiki/ManualOnly"
    monkeypatch.setattr(
        ext, "fetch_feishu", lambda url: dict(title="查阅资料", text="仅供人工查看报表格式")
    )
    assert sync(client, [url], team_confirmed=False).status_code == 422
    for bad in (
        "https://www.yuque.com/team/book",
        "https://user@www.yuque.com/a/b/c",
        "https://fakefeishu.cn/docx/F",
        "https://a.feishu.cn:123/docx/secret",
        "https://other.yuque.com/team/book/key",
        "http://yuque.com/t/b/d",
    ):
        assert sync(client, [bad]).status_code == 422
    assert sync(client, [url], allow_ai=False).json()["items"][0]["result"] == "imported"
    hit = search(client, "报表格式")[0]
    assert hit["url"] == url and not hit["allow_ai"]
    with SessionLocal() as db:
        assert all(h["url"] != url for h in ek.retrieve(db, "admin", 1, "报表格式"))
        assert not ek.resolve(db, "admin", 1, [hit["id"]])
        member = User(username="knowledge_reader", role="member", password_hash="unused")
        add_tester(db, member)
        db.commit()
        auth = {"Authorization": "Bearer " + create_token(member)}
    assert (
        client.post(
            SYNC, json=dict(urls=[url], folder="产品规则", team_confirmed=True), headers=auth
        ).status_code
        == 403
    )
    assert client.get(BASE + "/sources", headers=auth).json()["can_manage"] is False
    assert client.post(BASE + "/search", json=dict(query="报表格式"), headers=auth).json()["items"]


def test_sync_history_invalidation_and_revocation(client, monkeypatch):
    url = "https://xxx.feishu.cn/docx/Updates"
    data = dict(title="租赁", text="租赁押金为 60 元")
    monkeypatch.setattr(ext, "fetch_feishu", lambda url: data)
    first = sync(client, [url]).json()["items"][0]
    previous = search(client, "租赁")[0]
    same = sync(client, [url]).json()["items"][0]
    assert same["result"] == "unchanged" and same["revision"] == first["revision"]
    data["text"] = "租赁押金为 80 元"
    second = sync(client, [url]).json()["items"][0]
    assert second["revision"] == first["revision"] + 1
    with SessionLocal() as db:
        assert not ek.resolve(db, "admin", 1, [previous["id"]])
        assert "80" in ek.retrieve(db, "admin", 1, "租赁")[0]["text"]
    path = f"{BASE}/sources/{first['id']}"
    assert client.post(path + "/revoke", json={"revision": first["revision"]}).status_code == 409
    assert client.post(path + "/revoke", json={"revision": second["revision"]}).status_code == 200
    assert not search(client, "租赁")
    assert sync(client, [url]).json()["items"][0]["result"] == "skipped"
    restored = sync(
        client,
        [],
        reauthorize=True,
        allow_ai=False,
        targets=[dict(id=first["id"], revision=second["revision"] + 1)],
    )
    assert restored.json()["items"][0]["result"] == "updated"
    assert not search(client, "租赁")[0]["allow_ai"]
    with SessionLocal() as db:
        assert not ek.resolve(db, "admin", 1, [previous["id"]])
        assert not ek.retrieve(db, "admin", 1, "租赁")
    history = client.get(path + "/history")
    assert "租赁押金" not in history.text and len(history.json()["items"]) >= 3


def test_partial_failure_stops_retrieval(client, monkeypatch):
    urls = ["https://x.feishu.cn/docx/Test1", "https://x.feishu.cn/docx/Test2"]
    monkeypatch.setattr(ext, "fetch_feishu", lambda url: dict(title="批次", text="停车缴费" + url[-1]))
    first, second = sync(client, urls).json()["items"]

    def changed(url):
        if url == urls[0]:
            raise ext.SourceError("飞书应用无权限")
        return {"title": "批次", "text": "停车缴费新规则"}

    monkeypatch.setattr(ext, "fetch_feishu", changed)
    result = sync(client, [], targets=[dict(id=i["id"], revision=i["revision"]) for i in [first, second]])
    assert [i["result"] for i in result.json()["items"]] == ["failed", "updated"]
    assert [i["url"] for i in search(client, "停车缴费")] == [urls[1]]


def test_late_table_row_and_vectors(client, monkeypatch):
    url = "https://a.feishu.cn/docx/LongDoc"
    body = "# 会员\n" + "第一段说明。" * 1100 + "\n| 名称 | 金额 |\n|---|---|\n"
    body += "".join(f"| 次卡{i} | {i} |\n" for i in range(200)) + "| 末行隐藏术语 | 66 |"
    monkeypatch.setattr(ext, "fetch_feishu", lambda url: dict(title="权益说明", text=body))
    monkeypatch.setattr(llm, "embed_info", lambda: {"enabled": True, "provider": "local", "model": "fake"})

    def embed(texts, is_query=False):
        return np.array([[1, 0] if "末行" in t or is_query else [0, 1] for t in texts], dtype=np.float32)

    monkeypatch.setattr(llm, "embed", embed)
    sync(client, [url])
    hit = search(client, "积分兑换")[0]
    assert "末行" in hit["text"] and "金额" in hit["text"]
    assert hit["source"] == "feishu" and hit["revision"] == 1
