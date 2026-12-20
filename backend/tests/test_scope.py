from io import BytesIO

from openpyxl import load_workbook
import pytest
from sqlalchemy import create_engine, text

from test_core import client, _xlsx


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    from app.services import llm

    monkeypatch.setattr(llm, "embedding_enabled", lambda: False)
    monkeypatch.setattr(llm, "embed", lambda *a, **kw: None)


def _create(client, **kw):
    res = client.post("/api/cases", json=dict(title="专项退款", **kw))
    assert res.status_code == 200, res.text
    return res.json()["id"]


def _ids(data):
    return {r["id"] for r in data.json()["items"]}


def _export(response):
    assert response.status_code == 200, response.text[:160]
    rows = list(load_workbook(BytesIO(response.content), read_only=True).active.values)
    return {r[0]: dict(zip(rows[0], r)) for r in rows[1:]}


def test_projects_tags_search_export(client):
    tag = "回归专项"
    one, two, other = "蓝天/一号", "蓝天/二号", "甲乙/一号"
    a, b, c, d, e = [
        _create(client, projects=p, tags=["冒烟", tag])
        for p in (["*"], [one, two], [other], [], ["蓝天/一号二"])
    ]
    _create(client, projects=[one], tags=["冒烟"])
    params = dict(project=one, tags=["冒烟", tag])
    assert _ids(client.get("/api/cases", params=params)) == {a, b}
    assert _ids(client.get("/api/cases", params=dict(params, project=two))) == {a, b}
    assert _ids(client.get("/api/cases", params=dict(params, project="*"))) == {a}
    assert _ids(client.get("/api/cases", params=dict(params, project="?"))) == {d}
    customer = dict(customer="蓝天", tags=params["tags"])
    assert _ids(client.get("/api/cases", params=customer)) == {a, b, e}
    assert _ids(client.get("/api/cases", params=dict(customer, project=other))) == set()
    exact = dict(filters=params, mode="exact", query="专项退款")
    adv = dict(filters=params, mode="advanced", rules=[dict(field="tags", op="eq", value=tag)])
    for q in (exact, adv):
        assert _ids(client.post("/api/search", json=q)) == {a, b}
        assert set(_export(client.post("/api/search/export", json=q))) == {a, b}
    for row in [a, b, c, d, e]:
        got = _ids(client.post("/api/search", json=dict(filters=params, query=f"#{row}")))
        assert got <= {a, b}
        assert (row in got) == (row in {a, b})
    data = _export(client.get("/api/cases/export", params=dict(params, ids=f"{a},{b},{c},{d},{e}")))
    assert set(data) == {a, b}
    assert data[b]["适用项目"] == one + "，" + two and data[b]["标签"] == "冒烟，" + tag
    assert data[a]["适用项目"] == "标准通用"
    meta = client.get("/api/libraries/1/scope").json()
    assert one in meta["projects"] and tag in meta["tags"] and "蓝天" in meta["customers"]


def test_scope_write_revision_undo(client):
    a = _create(client, projects=[" 测试项目 ", "测试项目"], tags=["复核", "冒烟", "冒烟"])
    b = _create(client, tags=["复核", "冒烟"])
    assert client.post("/api/cases", json=dict(title="测试", projects=["*", "x"])).status_code == 422
    assert client.post("/api/cases", json=dict(title="测试", projects=["?"])).status_code == 422
    before = client.get(f"/api/cases/{a}").json()
    assert before["projects"] == ["测试项目"] and before["tags"] == ["复核", "冒烟"]
    batch = client.post(
        "/api/cases/batch", json=dict(ids=[a, b], projects=["*"], add_tags=["支付"], remove_tags=["复核"])
    ).json()
    assert batch["updated"] == 2
    for cid in [a, b]:
        row = client.get(f"/api/cases/{cid}").json()
        assert row["projects"] == ["*"] and row["tags"] == ["冒烟", "支付"]
    response = client.post(f"/api/operations/{batch['operation_id']}/undo", json={"ids": [b]})
    assert response.status_code == 200, response.text
    assert client.get(f"/api/cases/{b}").json()["projects"] == []
    assert (
        client.post(f"/api/cases/{a}/restore", json=dict(revision=1, expected_revision=2)).status_code
        == 200
    )
    restored = client.get(f"/api/cases/{a}").json()
    assert restored["projects"] == before["projects"] and restored["tags"] == before["tags"]
    assert client.put(f"/api/cases/{a}", json={"title": "旧版更新"}).status_code == 200
    assert client.get(f"/api/cases/{a}").json()["projects"] == before["projects"]


def test_scope_import_coexist(client):
    sheet = [
        ["用例名称", "适用项目", "标签", "关键字", "前置条件", "步骤", "预期"],
        ["跨项目同名", "标准通用", "数据,冒烟", "同名", "已登录", "查看", "可见"],
        ["跨项目同名", "甲,乙", "冒烟", "同名", "已登录", "查看", "可见"],
        ["跨项目同名", "甲,乙", "冒烟", "同名", "已登录", "查看", "不可见"],
        ["跨项目同名", "*,乙", "冒烟", "同名", "已登录", "查看", "可见"],
    ]

    def send(dry_run):
        return client.post(
            "/api/imports/excel", files={"file": ("s.xlsx", _xlsx(sheet))}, data=dict(dry_run=dry_run)
        ).json()

    preview = send(True)
    assert len(preview["errors"]) == 1
    assert preview["preview"][0]["projects"] == ["*"]
    assert send(False)["created"] == 3
    assert send(False)["created"] == 0
    rows = client.get("/api/cases", params=dict(kw="跨项目同名", project="甲")).json()["items"]
    assert len(rows) == 3 and all(r["keywords"] == "同名" for r in rows)


def test_scope_upgrade_legacy_db(monkeypatch):
    from app import db

    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE test_cases (id INTEGER PRIMARY KEY)"))
        conn.execute(text("INSERT INTO test_cases VALUES(1)"))
    monkeypatch.setattr(db, "engine", engine)
    db.ensure_schema()
    db.ensure_schema()
    with engine.connect() as conn:
        assert tuple(conn.execute(text("SELECT projects,tags FROM test_cases")).first()) == ("[]", "[]")


def test_shared_scope_draft_and_routing(client):
    valid = dict(
        title="单店退货",
        projects=["企业/分店"],
        tags=["核心回归"],
        steps=[dict(step="退货", expected="库存恢复")],
    )
    from test_jobs import story_fixture
    jid = story_fixture(drafts=[valid])
    bad = client.post("/api/drafts/accept", json={"job_id": jid, "drafts": [dict(valid, projects=["?", "*"])]})
    assert bad.status_code == 422
    result = client.post("/api/drafts/accept", json={"job_id": jid, "drafts": [valid]})
    assert result.status_code == 200, result.text
    cid = result.json()["created"][0]
    assert client.get(f"/api/cases/{cid}").json()["projects"] == valid["projects"]
    assert cid not in _ids(client.get("/api/cases", params={"project": "企业/分店二"}))


def test_zid_import_scope_cannot_reassign(client):
    def send(customer, dry, tags="追踪"):
        sheet = [
            ["用例编号", "用例名称", "客户", "项目", "标签", "步骤", "预期"],
            ["783511", "多客户同编号", customer, "分店", tags, "打开", "展示"],
        ]
        return client.post(
            "/api/imports/excel",
            files={"file": ("z.xlsx", _xlsx(sheet))},
            data=dict(dry_run=dry, source="zentao"),
        ).json()

    assert send("甲", False)["created"] == 1
    assert send("乙", True)["errors"]
    assert not send("乙", False)["updated"]
    assert send("甲", False, "")["updated"] == 1
    row = client.get("/api/cases", params={"kw": "多客户同编号"}).json()["items"][0]
    assert row["projects"] == ["甲/分店"] and row["tags"] == ["追踪"]


def test_qdrant_project_and_tags_filters():
    import numpy as np
    from qdrant_client import QdrantClient, models
    from app.services.search_index import SearchIndex

    engine = SearchIndex()
    vec = np.array([1.0, 0.0], dtype=np.float32).tolist()
    corpus = [["*"], ["甲/一", "甲/二"], ["乙/一"], ["?"], ["甲/一"]]
    from contextlib import closing

    with closing(QdrantClient(":memory:")) as q:
        q.create_collection(
            "cases", vectors_config=models.VectorParams(size=2, distance=models.Distance.COSINE)
        )
        q.upsert(
            "cases",
            points=[
                models.PointStruct(
                    id=i, vector=vec, payload={"projects": keys, "tags": ["T"] if i < 4 else []}
                )
                for i, keys in enumerate(corpus)
            ],
        )

        def ids(project):
            f = engine._qdrant_filter(dict(project=project, tags=["T"]))
            return {p.id for p in q.query_points("cases", query=vec, query_filter=f).points}

        assert ids("甲/二") == {0, 1}
        assert ids("?") == {3}
        assert ids("*") == {0}


def test_cross_library_scope_export(client):
    library = client.post("/api/libraries", json={"name": "独立用例目录"})
    assert library.status_code == 200, library.text
    target = library.json()["id"]
    cid = _create(client, library_id=target, projects=["独立/客户"], tags=["验收独立"])
    assert "独立/客户" not in client.get("/api/libraries/1/scope").json()["projects"]
    assert cid not in _export(client.get("/api/cases/export", params={"library_id": 1, "ids": str(cid)}))
    assert cid in _export(client.get("/api/cases/export", params={"library_id": target, "ids": str(cid)}))
