"""客户导出模板、权限和实际交付内容。"""
from io import BytesIO

from openpyxl import load_workbook
import pytest

from test_core import client


TEMPLATES = "/api/export-templates"
EXPORT = "/api/cases/export"
LAYOUT = {
    "name": "演示客户逐步交付",
    "per_step": True,
    "priorities": ["高", "中", "低", "建议"],
    "columns": [
        {"key": "fixed", "label": "客户", "value": "=1+1"},
        {"key": "id", "label": "Ref"},
        {"key": "priority", "label": "等级"},
        {"key": "step_no", "label": "序号"},
        {"key": "step", "label": "Action"},
        {"key": "expected", "label": "Expected result"},
        {"key": "title", "label": "=Title"},
        {"key": "menu_l2", "label": "子菜单"},
    ],
}


@pytest.fixture(scope="module")
def cases(client):
    ids = []
    for i, project in enumerate(["交付客户/一号", "*", "其他客户/一号"]):
        response = client.post("/api/cases", json=dict(
            title="=交付测试" + str(i), priority=i + 1, projects=[project], tags=["交付回归"],
            product="交付产品", module_name="交付模块", menu_l1="售票", menu_l2="票价",
            steps=[] if i else [{"step": "输入", "expected": "确认"},
                                {"step": "=2+2", "expected": "#REF!", "level": 1}]))
        assert response.status_code == 200, response.text
        ids.append(response.json()["id"])
    return ids


def sheet(response):
    assert response.status_code == 200, response.text[:120]
    return load_workbook(BytesIO(response.content)).active


def test_template_selection_filter_preview_and_excel(client, cases):
    a, b, c = cases
    before = client.get(f"/api/cases/{a}").json()
    params = dict(ids=f"{b},{c},{a}", project="交付客户/一号", tags=["交付回归"])
    preview = client.post(EXPORT, params={**params, "preview": True}, json=LAYOUT)
    assert preview.status_code == 200, preview.text
    data = preview.json()
    assert data["case_count"] == 2 and data["row_count"] == 3
    assert data["headers"] == [col["label"] for col in LAYOUT["columns"]]
    assert data["rows"][0][1:3] == [b, "中"]
    assert data["rows"][1] == ["=1+1", a, "高", "1", "输入", "确认", "=交付测试0", "票价"]
    assert data["rows"][2][3:6] == ["1.1", "=2+2", "#REF!"]
    exported = sheet(client.post(EXPORT, params=params, json=LAYOUT))
    assert list(exported.values) == [tuple(data["headers"])] + [
        tuple(None if v == "" else v for v in row) for row in data["rows"]]
    assert all(cell.data_type not in ("f", "e") for row in exported for cell in row)
    assert client.get(f"/api/cases/{a}").json() == before


def test_default_export_protects_text_without_changing_columns(client, cases):
    exported = sheet(client.get(EXPORT, params={"ids": cases[0]}))
    assert exported["G1"].value == "用例名称"
    assert exported["G2"].value == "=交付测试0"
    assert exported["G2"].data_type == "s"
    assert exported["L2"].value == 1


def test_template_search_export_and_single_row_layout(client, cases):
    a, b, _ = cases
    layout = {**LAYOUT, "per_step": False}
    for search in [{"mode":"exact", "query":"交付测试"},
                   {"mode":"advanced", "rules":[dict(field="tags", op="eq", value="交付回归")]}]:
        payload = {**search, "layout":layout, "top_k":1, "filters":{"customer":"交付客户"}}
        url = "/api/search/export"
        data = client.post(url, params={"preview":True}, json=payload).json()
        assert data["case_count"] == data["row_count"] == 2
        exported = sheet(client.post(url, json=payload))
        rows = {row[1]:row for row in list(exported.values)[1:]}
        assert set(rows) == {a,b}
        assert rows[a][4] == "1. 输入\n1.1. =2+2"
        assert rows[a][5] == "1. 确认\n1.1. #REF!"
    assert client.post(EXPORT, params={"tags":"不存在交付标签"}, json=layout).status_code == 400


def test_template_management_is_private_and_versioned(client):
    from app.db import SessionLocal
    from app.models import User
    from app.services.auth import create_token

    with SessionLocal() as db:
        other = User(username="excel_qa", role="admin", password_hash="unused")
        db.add(other)
        db.commit()
        headers = {"Authorization": "Bearer " + create_token(other)}
    info = client.get(TEMPLATES)
    assert info.status_code == 200
    assert len(info.json()["presets"]) >= 2
    created = client.post(TEMPLATES, json=LAYOUT).json()
    assert created in client.get(TEMPLATES).json()["templates"]
    assert client.post(TEMPLATES, json=LAYOUT).status_code == 409
    assert client.get(TEMPLATES, headers=headers).json()["templates"] == []
    url = f"{TEMPLATES}/{created['id']}?revision=1"
    assert client.put(url, json=LAYOUT, headers=headers).status_code == 404
    assert client.delete(url, headers=headers).status_code == 404
    assert client.put(url, json={**LAYOUT, "name":"新名称"}).json()["revision"] == 2
    assert client.put(url, json=LAYOUT).status_code == 409
    assert client.delete(url).status_code == 409
    assert client.delete(f"{TEMPLATES}/{created['id']}?revision=2").status_code == 200
    assert client.get(TEMPLATES).json()["templates"] == []


def test_template_restricted_to_qa(client):
    from app.ai_platform.records import Profile
    from app.db import SessionLocal
    from app.models import User
    from app.services.auth import create_token

    with SessionLocal() as db:
        user = User(username="excel_product", role="member", password_hash="unused")
        db.add(user)
        db.flush()
        db.add(Profile(user_id=user.id, jobs=["PM"]))
        db.commit()
        headers = {"Authorization": "Bearer " + create_token(user)}
    assert client.get(TEMPLATES, headers=headers).status_code == 403
    assert client.post(TEMPLATES, headers=headers, json=LAYOUT).status_code == 403
    assert client.post(EXPORT, headers=headers, json=LAYOUT).status_code == 403
    assert client.post("/api/search/export", headers=headers,
                       json={"mode": "exact", "query": "交付", "layout": LAYOUT}).status_code == 403


@pytest.mark.parametrize("changes", [
    {"columns":[]}, {"columns":[dict(key="password_hash", label="内容")]},
    {"columns":[dict(key="title", label=" ")]},
    {"columns":[dict(key="title",label="内容"), dict(key="step",label="内容 ")]},
    {"priorities":["一级"]},
])
def test_template_rejects_malformed_layout(client, changes):
    for url in [TEMPLATES, EXPORT]:
        assert client.post(url, json={**LAYOUT, **changes}).status_code == 422
