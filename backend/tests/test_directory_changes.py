"""A directory's ID survives renames, parent changes and case revisions."""
from io import BytesIO

import pytest
from openpyxl import load_workbook

from test_core import client


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    from app.services import llm
    monkeypatch.setattr(llm, "embedding_enabled", lambda: False)
    monkeypatch.setattr(llm, "active_embed_provider", lambda: "off")


@pytest.fixture
def extra_library(client):
    # Keep temporary secondary libraries out of the enterprise-space registry used by other tests.
    from app.db import SessionLocal
    from app.models import Library
    with SessionLocal() as db:
        lib = Library(name="目录隔离验证临时库")
        db.add(lib)
        db.commit()
        try:
            yield lib.id
        finally:
            db.delete(lib)
            db.commit()


def node(client, name, parent_id=None, library_id=1):
    res = client.post("/api/modules", json=dict(library_id=library_id, name=name, parent_id=parent_id))
    assert res.status_code == 200, res.text
    return res.json()["id"]


def new_case(client, module_id, label):
    res = client.post("/api/cases", json=dict(title="目录迁移" + label, module_id=module_id))
    assert res.status_code == 200, res.text
    return res.json()["id"]


def test_changes_match_search_export_and_history(client):
    root = node(client, "迁移甲")
    parent = node(client, "订单列表", root)
    menu = node(client, "查询", parent)
    leaf = node(client, "旧字段", menu)
    sibling = node(client, "归档")
    other = node(client, "旧字段", sibling)
    ids = [new_case(client, leaf, str(i)) for i in range(2)]
    untouched = new_case(client, other, "同名")
    assert client.put(f"/api/modules/{leaf}", json={"name": "新字段"}).is_success
    assert client.put(f"/api/modules/{root}", json={"name": "迁移乙"}).is_success
    expected = ["迁移乙", "订单列表", "查询", "新字段"]
    params = {"library_id": 1, "module_id": root}
    row = client.get("/api/cases", params=params).json()["items"][0]
    for item in (row, client.get(f"/api/cases/{ids[0]}").json()):
        assert item["module_path"] == "/" + "/".join(expected)
        assert [item[k] for k in ("product", "module_name", "menu_l1", "menu_l2")] == expected
        assert item["revision"] == 3
    assert client.get(f"/api/cases/{untouched}").json()["menu_l2"] == ""
    for value, count in (("新字段", 2), ("旧字段", 0)):
        rule = {"field": "menu_l2", "op": "eq", "value": value}
        result = client.post("/api/search", json=dict(mode="advanced", rules=[rule], filters=params)).json()
        assert result["total"] == count
    sheet = load_workbook(BytesIO(client.get("/api/cases/export", params=params).content), read_only=True).active
    for values in sheet.iter_rows(min_row=2, values_only=True):
        assert list(values[1:6]) == [*expected, "/" + "/".join(expected)]

    # Moving a whole directory changes descendant paths, while moving cases changes their node IDs.
    assert client.put(f"/api/modules/{parent}", json={"parent_id": sibling}).is_success
    assert client.get(f"/api/cases/{ids[0]}").json()["module_path"] == "/归档/订单列表/查询/新字段"
    move = dict(ids=ids, module_id=other, expected_module_path="/归档/旧字段", expected_revisions={i: 4 for i in ids})
    assert client.post("/api/cases/batch", json=move).json()["updated"] == 2
    assert client.get(f"/api/cases/{ids[0]}").json()["module_path"] == "/归档/旧字段"
    result = client.post(f"/api/cases/{ids[0]}/restore", json=dict(revision=1, expected_revision=5))
    assert result.json()["revision"] == 6
    current = client.get(f"/api/cases/{ids[0]}").json()
    assert current["module_id"] == leaf
    assert current["module_path"] == "/归档/订单列表/查询/新字段"
    first = client.get(f"/api/cases/{ids[0]}/history").json()[-1]["snapshot"]
    assert first["menu_l2"] == "旧字段" and first["product"] == "迁移甲"
    assert "迁移甲" not in {m["name"] for m in client.get("/api/libraries/1/modules").json()}


def test_invalid_or_outdated_moves_are_atomic(client, extra_library):
    root = node(client, "订单中心")
    leaf = node(client, "销售", root)
    other = node(client, "查询", root)
    ids = [new_case(client, leaf, str(i)) for i in range(2)]
    foreign = node(client, "其他", library_id=extra_library)
    for invalid in ({"parent_id": root}, {"parent_id": leaf}, {"parent_id": foreign}, {"name": "   "}):
        assert client.put(f"/api/modules/{root}", json=invalid).is_client_error
    assert client.put(f"/api/modules/{leaf}", json={"name": " 查询 "}).is_client_error
    assert client.post("/api/modules", json={"name": "A/B"}).is_client_error
    assert client.post("/api/modules", json={"name": "新建", "parent_id": foreign}).is_client_error
    for invalid in (dict(module_id=foreign), dict(module_id=9999999),
                    dict(module_id=other, expected_module_path="/别处/查询"),
                    dict(module_id=other, expected_revisions={ids[0]: 1, ids[1]: 2})):
        assert client.post("/api/cases/batch", json=dict(ids=ids, **invalid)).is_client_error
    assert client.get("/api/cases", params={"module_id": leaf}).json()["total"] == 2
    result = client.post("/api/cases/batch", json=dict(ids=ids, product="临时路径", module_name="退单")).json()
    assert result["updated"] == 2
    assert client.post("/api/operations/%s/undo" % result["operation_id"], json={"ids": ids}).is_success
    assert client.get("/api/cases", params={"module_id": leaf}).json()["total"] == 2


def test_startup_keeps_renamed_seed_and_repairs_legacy_paths(extra_library):
    from app.db import SessionLocal
    from app.models import Module, TestCase
    from app.services.modules import backfill_case_hierarchy, seed_default_tree
    library_id = extra_library
    with SessionLocal() as db:
        seed_default_tree(db, library_id)
        module = db.query(Module).filter_by(library_id=library_id, name="内容管理系统").one()
        case = TestCase(title="旧记录", library_id=library_id, module_id=module.id, product=module.name)
        db.add(case)
        module.name = "内容管理"
        db.commit()
        seed_default_tree(db, library_id)
        backfill_case_hierarchy(db)
        assert case.product == "内容管理"
        assert not db.query(Module).filter_by(library_id=library_id, name="内容管理系统").count()


def test_typed_root_never_resolves_to_a_leaf_and_long_paths_fit_history(client):
    source = node(client, "明细甲")
    node(client, "同名产品", source)
    case = new_case(client, source, "产品")
    assert client.post("/api/cases/batch", json=dict(ids=[case], product="同名产品")).is_success
    current = client.get(f"/api/cases/{case}").json()
    assert current["module_path"] == "/同名产品"
    other = node(client, "乙" * 128)
    assert client.put(f"/api/modules/{current['module_id']}", json={"parent_id": other}).is_success
    assert client.put(f"/api/modules/{other}", json={"name": "丙" * 128}).is_success
    assert len(client.get(f"/api/cases/{case}/history").json()[0]["note"]) <= 256
