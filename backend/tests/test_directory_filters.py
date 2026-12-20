from io import BytesIO

from openpyxl import load_workbook

from test_core import client


def test_directory_scope_for_list_search_and_export(client, monkeypatch):
    from app.services import llm
    monkeypatch.setattr(llm, "active_embed_provider", lambda: "off")
    monkeypatch.setattr(llm, "embedding_enabled", lambda: False)
    monkeypatch.setattr(llm, "embed", lambda *args, **kwargs: None)
    paths = [("甲产品", "发票", "开户", "电子", 1),
             ("甲产品", "发票", "开户", "电子", 2),
             ("甲产品", "发票", "开户", "普通", 1),
             ("甲产品", "发票", "注销", "电子", 1),
             ("甲产品", "订单", "开户", "电子", 1),
             ("乙产品", "发票", "开户", "电子", 1)]
    ids = []
    for i, (product, module, first, second, priority) in enumerate(paths):
        row = dict(library_id=1, product=product, module_name=module, menu_l1=first,
                   menu_l2=second, priority=priority, title=f"联动校验{i}")
        res = client.post("/api/cases", json=row)
        assert res.status_code == 200, res.text
        ids.append(res.json()["id"])
    nodes = client.get("/api/libraries/1/modules").json()
    for name, count in zip(paths[0][:4], [5, 4, 3, 2]):
        node = next(n for n in nodes if n["name"] == name)
        scope = {"library_id": 1, "module_id": node["id"]}
        result = client.get("/api/cases", params=scope).json()
        assert result["total"] == count
        assert {row["id"] for row in result["items"]} == set(ids[:count])
        exact = client.post("/api/search", json=dict(mode="exact",query="联动校验",filters=scope)).json()
        assert {row["id"] for row in exact["items"]} == set(ids[:count])
        fuzzy = client.post("/api/search", json=dict(mode="fuzzy",query=f"#{ids[0]}",filters=scope)).json()
        assert fuzzy["items"][0]["id"] == ids[0]
        assert {row["id"] for row in fuzzy["items"]} <= set(ids[:count])
        nodes = node["children"]
    params = dict(scope, priority=2)
    assert client.get("/api/cases",params=params).json()["total"] == 1
    data = client.get("/api/cases/export",params=params).content
    sheet = load_workbook(BytesIO(data),read_only=True).active
    assert [row[0] for row in sheet.iter_rows(min_row=2,values_only=True)] == [ids[1]]

