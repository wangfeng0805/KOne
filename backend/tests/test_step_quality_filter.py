from io import BytesIO
from openpyxl import load_workbook

from test_core import client


def test_quality_filters_across_list_search_export_and_edits(client):
    project = "专属/质量筛选项"
    title = "蓝色展台质量核对"
    scope = dict(project=project, tags=["核验步骤缺口"])
    good = {"step": "核对商品", "expected": "只显示本项目的商品"}
    missing = {"step": "核对商品", "expected": " "}
    ids = []
    for i, steps in enumerate([[], [missing], [good, missing], [good]]):
        res = client.post("/api/cases", json=dict(title=title + str(i), steps=steps, projects=[project],
                                                   tags=scope["tags"]))
        ids.append(res.json()["id"])
    def listed(gap):
        params = dict(scope, step_gap=gap)
        return {c["id"] for c in client.get("/api/cases", params=params).json()["items"]}
    assert listed("no_steps") == {ids[0]}
    assert listed("no_expected") == {ids[1]}
    assert listed("some_expected") == {ids[2]}
    assert listed("incomplete") == set(ids[:3])
    for mode in ["exact", "advanced", "fuzzy"]:
        filters = dict(scope, step_gap="no_expected")
        payload = dict(mode=mode, query=title, filters=filters)
        if mode == "advanced":
            payload.update(query="", rules=[dict(field="title", op="contains", value=title)])
        if mode == "fuzzy":
            payload["query"] = f"#{ids[1]}"
        results = client.post("/api/search", json=payload).json()
        assert [r["id"] for r in results["items"]] == [ids[1]]
        if mode != "fuzzy":
            result = client.post("/api/search/export", json=payload)
            sheet = load_workbook(BytesIO(result.content), read_only=True).active
            assert list(row[0] for row in sheet.iter_rows(min_row=2, values_only=True)) == [ids[1]]
    sheet = client.get("/api/cases/export", params=dict(scope, step_gap="some_expected"))
    assert list(row[0] for row in load_workbook(BytesIO(sheet.content), read_only=True).active.iter_rows(
        min_row=2, values_only=True)) == [ids[2]]
    path = "/api/cases/" + str(ids[1])
    assert client.put(path, json={**client.get(path).json(), "steps": [good]}).is_success
    assert listed("no_expected") == set()
    assert client.get("/api/cases?step_gap=unknown").status_code == 422
