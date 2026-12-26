"""Standard workbooks round-trip environment rules. Customer layouts stay standard."""
import json
from io import BytesIO

from openpyxl import load_workbook
import pytest

from app.services import llm
from test_core import client, _xlsx


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(llm, "embedding_enabled", lambda: False)
    monkeypatch.setattr(llm, "embed", lambda *a, **kw: None)


def send(client, data, preview=False, source="zentao"):
    response = client.post("/api/imports/excel", files={"file": ("cases.xlsx", data)},
                           data=dict(source=source, dry_run=preview))
    assert response.is_success, response.text
    return response.json()


def test_env_roundtrip_and_reimport(client):
    header = ["用例编号", "用例名称", "步骤", "预期", "适用项目", "适用环境", "定制预期"]
    rule = {"1.1": [{"project": "青山/商城", "environment": "UAT", "expected": "蓝色提示\n允许重试"}]}
    row = ["817332", "提交并确认订单", "1. 打开\n1.1. 提交", "1. 已打开\n1.1. 已提交",
           "标准通用", "UAT，SIT", json.dumps(rule)]
    assert send(client, _xlsx([header, row]))["created"] == 1
    case = client.get("/api/cases/817332").json()
    assert case["environments"] == ["UAT", "SIT"]
    assert case["steps"][1]["expected"] == "已提交"
    assert case["steps"][1]["expected_overrides"][0]["expected"] == "蓝色提示\n允许重试"
    params = {"ids": "817332"}
    raw = client.get("/api/cases/export", params=params).content
    headers, values = list(load_workbook(BytesIO(raw)).active.values)
    exported = dict(zip(headers, values))
    assert exported["适用环境"] == "UAT，SIT"
    assert json.loads(exported["定制预期"])["1.1"] == case["steps"][1]["expected_overrides"]
    assert send(client, raw)["updated"] == 1
    assert send(client, _xlsx([header[:4], row[:4]]))["updated"] == 1
    updated = client.get("/api/cases/817332").json()
    assert updated["steps"] == case["steps"]
    assert updated["environments"] == case["environments"]
    # Older exports cannot safely remap customer rules to a changed step.
    for preview in (True, False):
        result = send(client, _xlsx([header[:4], [*row[:2], "打开", "已打开"]]), preview)
        assert result["errors"] and not result["updated"]
    assert client.get("/api/cases/817332").json()["steps"] == case["steps"]
    layout = {"name":"客户交付", "columns":[{"key":"expected","label":"预期结果"}]}
    response = client.post("/api/cases/export", params=params, json=layout)
    assert list(load_workbook(BytesIO(response.content)).active.values) == [("预期结果",), (row[3],)]


def test_invalid_overrides_reported_before_write(client):
    data = _xlsx([
        ["用例名称", "步骤", "预期", "适用环境", "定制预期"],
        ["缺失步骤", "打开", "已打开", "UAT", '{"2":[{"environment":"UAT","expected":"隐藏"}]}'],
        ["环境冲突", "提交", "已提交", "SIT", '{"1":[{"environment":"UAT","expected":"隐藏"}]}'],
        ["格式错误", "提交", "已提交", "SIT", "invalid"],
        ["未指定范围", "提交", "已提交", "SIT", '{"1":[{"expected":"隐藏"}]}'],
    ])
    for preview in (True, False):
        result = send(client, data, preview, "import")
        assert len(result["errors"]) == 4
        assert result["created"] == result["updated"] == 0


def test_legacy_import_does_not_merge_distinct_environments(client):
    data = _xlsx([
        ["用例名称", "步骤", "预期", "适用环境"],
        ["门票退改环境隔离", "发起退票", "退票成功", "SIT"],
        ["门票退改环境隔离", "发起退票", "退票成功", "UAT"],
    ])
    assert send(client, data, source="import")["created"] == 2
    result = send(client, data, source="import")
    assert result["updated"] == 2 and not result["created"]


def test_reorder_and_explicit_clear(client):
    header = ["用例编号", "用例名称", "步骤", "预期", "定制预期"]
    base = ["817433", "预期随步骤调整"]
    original = [*base, "1. 页面A\n2. 页面B", "1. 蓝色\n2. 红色", '{"1":[{"environment":"开发","expected":"灰色"}]}']
    reordered = [*base, "1. 页面B\n2. 页面A", "1. 红色\n2. 蓝色"]
    assert send(client, _xlsx([header, original]))["created"] == 1
    original_id = client.get("/api/cases/817433").json()["steps"][0]["step_id"]
    assert send(client, _xlsx([header, reordered]))["updated"] == 1
    first, second = client.get("/api/cases/817433").json()["steps"]
    assert not first.get("expected_overrides")
    assert second["step_id"] == original_id and second["expected_overrides"][0]["expected"] == "灰色"
    assert send(client, _xlsx([header, [*reordered, '{"2":[]}']]))["updated"] == 1
    assert not client.get("/api/cases/817433").json()["steps"][1].get("expected_overrides")
