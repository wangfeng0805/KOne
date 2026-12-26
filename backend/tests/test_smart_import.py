"""Offline case intake from either workspace entry point. Always isolated SQLite."""
from io import BytesIO
from pathlib import Path
import json

import pytest
from openpyxl import Workbook

from app.db import SessionLocal
from app.models import Library, Module, TestCase
from app.services import llm
from test_core import client, _xlsx
from test_plans_and_reviews import isolate_testing_governance
from test_workforce import account


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(llm, "embedding_enabled", lambda: False)
    monkeypatch.setattr(llm, "embed", lambda *a, **kw: None)


def upload(client, data, name="cases.xlsx", *, auth=None, **options):
    return client.post("/api/imports/excel", data={"smart": True, "source": "auto", **options},
                       files={"file": (name, data)}, headers=auth)


def preview(client, *a, **kw):
    response = upload(client, *a, **kw)
    assert response.status_code == 200, response.text[:300]
    return response.json()


def pending(info):
    return {q["key"] for q in info["analysis"]["questions"]}


def test_refund_csv_example_requires_module_choice_before_preview(client):
    example = Path(__file__).resolve().parents[2] / "docs/qa/examples/refund-cases.csv"
    data = example.read_bytes()
    first = preview(client, data, example.name)
    assert pending(first) == {"module_id"}
    assert not first["analysis"]["ready"]

    plan = preview(client, data, example.name, module_id=0)
    assert plan["analysis"]["ready"] and not plan["errors"]
    assert plan["created"] == plan["total"] == 2
    assert [row["steps"][0]["expected"] for row in plan["preview"]] == [
        "显示退款审核中", "提示金额超出实付金额并阻止提交",
    ]
    assert not client.get("/api/cases", params={"kw": "示例-超额申请"}).json()["total"]


def test_english_gb_csv_header_after_notes_and_fallback_only_for_missing(client):
    text = ("备注：金额为分\n\nProduct;Module;Test Case Name *;Test Steps;Expected Result;Priority\n"
            "会员卡;次卡;智能续卡;付款;续卡成功;P2\n;;智能开卡;输入;开卡完成;P1")
    data = text.encode("gb18030")
    tree = client.get("/api/libraries/1/modules").json()
    fallback = next(n["id"] for n in tree if n["name"] == "小程序")
    q = preview(client, data, "导入.csv")
    assert pending(q) == {"module_id"}
    assert q["analysis"]["header_row"] == 3 and q["analysis"]["missing_module"] == 1
    assert not q["analysis"]["ready"]
    assert upload(client, data, "导入.csv", dry_run=False).status_code == 409
    p = preview(client, data, "导入.csv", module_id=fallback, status="draft")
    assert p["analysis"]["source"] == "import" and p["analysis"]["ready"]
    assert [r["module_path"] for r in p["preview"]] == ["/会员卡/次卡", "/小程序"]
    assert p["preview"][0]["steps"][0]["expected"] == "续卡成功"
    assert p["preview"][0]["priority"] == 2 and p["created"] == p["total"] == 2
    assert not client.get("/api/cases", params={"kw": "智能续卡"}).json()["total"]
    saved = preview(client, data, "导入.csv", module_id=fallback, status="draft", dry_run=False,
                    token=p["analysis"]["token"])
    assert saved["created"] == 2
    obj = client.get("/api/cases", params={"kw": "智能续卡"}).json()["items"][0]
    assert obj["module_path"] == "/会员卡/次卡" and obj["status"] == "draft"


def test_recognize_zentao_and_predict_reimport_without_overwriting_manual(client):
    cols = ["用例编号", "所属模块", "用例标题", "步骤", "预期", "用例状态"]
    row = ["879211", "次卡(#13)", "智能禅道核销", "确认", "已核销", "草稿"]
    data = _xlsx([cols, row, row])
    p = preview(client, data)
    assert p["analysis"]["source"] == "zentao" and p["analysis"]["ready"]
    assert p["analysis"]["columns"]["title"] == 2 and p["preview"][0]["module_path"] == "/会员卡/次卡"
    assert [item["action"] for item in p["preview"]] == ["created", "updated"]
    assert p["created"] == p["updated"] == 1
    result = preview(client, data, dry_run=False, token=p["analysis"]["token"])
    assert (result["created"], result["updated"]) == (1, 1)
    assert client.get("/api/cases/879211").json()["status"] == "draft"
    p = preview(client, data)
    assert p["updated"] == 2 and p["created"] == 0
    with SessionLocal() as db:
        item = db.query(TestCase).filter_by(zentao_id=row[0]).one()
        item.source = "manual"
        db.commit()
    protected = preview(client, data)
    assert protected["skipped"] == 2 and not protected["analysis"]["ready"]
    assert upload(client, data, dry_run=False, token=p["analysis"]["token"]).status_code == 409


def test_choose_sheet_and_resolve_ambiguous_mapping(client):
    wb = Workbook()
    wb.active.title = "说明"
    wb.active.append(["请查看后两页"])
    for name in ("后台", "前台"):
        sheet = wb.create_sheet(name)
        sheet.append(["用例标题", "测试点", "校验过程", "期望结果", "ID", "模块"])
        sheet.append(["概览", f"{name}会员卡", "打开", "会员卡可见", 8, "会员卡"])
    buf = BytesIO()
    wb.save(buf)
    data = buf.getvalue()
    p = preview(client, data)
    assert "sheet" in pending(p) and set(p["analysis"]["sheets"]) == {"后台", "前台", "说明"}
    chosen = preview(client, data, sheet="前台")
    assert {"title", "source", "steps"} <= pending(chosen)
    assert not chosen["analysis"]["ready"] and not chosen["analysis"]["token"]
    mapped = preview(client, data, sheet="前台", source="import", columns=json.dumps({"title": 1, "steps": 2}))
    assert mapped["analysis"]["ready"] and mapped["total"] == 1
    assert mapped["preview"][0]["title"] == "前台会员卡"
    assert mapped["preview"][0]["steps"][0]["step"] == "打开"
    assert upload(client, data, sheet="不存在").status_code == 422
    assert upload(client, data, sheet="前台", columns='{"title":3,"steps":3}').status_code == 422


def test_custom_headers_root_and_sheet_detection(client):
    wb = Workbook()
    wb.active.append(["说明"])
    sheet = wb.create_sheet("用例")
    sheet.append(["场景说明", "执行序列", "结果文字"])
    sheet.append(["智能打印", "打印", "打印完成"])
    buf = BytesIO()
    wb.save(buf)
    data = buf.getvalue()
    p = preview(client, data, sheet="用例")
    assert "title" in pending(p)
    mapped = preview(client, data, sheet="用例", columns='{"title":0,"steps":1,"expected":2}', module_id=0)
    assert mapped["analysis"]["ready"] and not pending(mapped)
    assert mapped["preview"][0]["module_path"] == ""
    assert preview(client, data, sheet="用例", columns='{"title":0,"steps":1,"expected":2}', module_id=0,
                   token=mapped["analysis"]["token"], dry_run=False)["created"] == 1


def test_bad_mapping_or_wrong_destination_never_writes(client):
    data = _xlsx([["标题", "步骤", "预期"], ["不入库的打印", "打印", "完成"]])
    with SessionLocal() as db:
        lib = Library(name="智能导入隔离校验")
        db.add(lib)
        db.flush()
        node = Module(library_id=lib.id, name="其他库模块")
        db.add(node)
        db.commit()
        foreign = node.id
    for args in ({"columns": "[]"}, {"columns": "bad"}, {"columns": '{"title":33}'}, {"columns": '{"intruder":0}'},
                 {"module_id": foreign}, {"library_id": 99999999}, {"status": "deleted"},
                 {"source": "unverified"}):
        assert upload(client, data, **args).status_code == 422, args
    assert upload(client, data, auth=account("smart_import_product", ["PM"])).status_code == 403
    assert not client.get("/api/cases", params={"kw": "不入库的打印"}).json()["total"]


def test_file_and_configuration_bound_confirmation_no_stale_commit(client):
    def table(label):
        return _xlsx([["用例名称", "操作步骤", "预期结果", "模块"], [label, "打印", "正常", "智能打印模块"]])

    data = table("智能打印校验")
    token = preview(client, data)["analysis"]["token"]
    assert token
    for args in ({"token": ""}, {"token": token, "status": "draft"}, {"token": token, "source": "zentao"},
                 {"token": token, "auth": account("smart_import_qa")}, {"token": "无效"}):
        assert upload(client, data, dry_run=False, **args).status_code == 409
    assert upload(client, table("其他文件"), dry_run=False, token=token).status_code == 409
    with SessionLocal() as db:
        assert not db.query(Module).filter_by(name="智能打印模块").first()
    assert preview(client, data, dry_run=False, token=token)["created"] == 1
    assert upload(client, data, dry_run=False, token=token).status_code == 409
    fresh = preview(client, data)
    with SessionLocal() as db:
        item = db.query(TestCase).filter_by(title="智能打印校验").one()
        item.revision += 1
        db.commit()
    assert upload(client, data, dry_run=False, token=fresh["analysis"]["token"]).status_code == 409


def test_invalid_ids_not_converted_and_errors_use_spreadsheet_rows(client):
    data = _xlsx([["这是个人表"], ["用例ID", "用例标题", "操作步骤", "预期结果", "模块"],
                  ["TC-371", "扫码成功对账", "扫码", "成功", "核销"], [], ["TC-372", "", "扫码", "失败", "核销"]])
    info = preview(client, data)
    assert info["analysis"]["source"] == "import" and info["analysis"]["ready"]
    assert info["errors"] and "第 5 行" in info["errors"][0]
    assert info["total"] == 2 and info["created"] == 1
    assert preview(client, data, dry_run=False, token=info["analysis"]["token"])["created"] == 1
    with SessionLocal() as db:
        assert not db.query(TestCase).filter_by(title="扫码成功对账").one().zentao_id


def test_product_module_menu_and_document_pipeline_csv(client):
    data = ("产品,模块,一级菜单,二级菜单,用例名称,前置条件,步骤,预期,优先级\n"
            "智能商城,退款管理,发起,确认,扫码退款受理,已付款,申请退款,受理中,P1\n").encode("utf-8-sig")
    p = preview(client, data, "需求转用例.csv")
    assert p["analysis"]["ready"] and not pending(p)
    assert p["preview"][0]["module_path"] == "/智能商城/退款管理/发起/确认"
    assert preview(client, data, "需求转用例.csv", dry_run=False, token=p["analysis"]["token"])["created"] == 1
    item = client.get("/api/cases", params={"kw": "扫码退款受理"}).json()["items"][0]
    assert item["module_path"] == p["preview"][0]["module_path"]
    exported = client.get("/api/cases/export", params={"ids": item["id"]}).content
    again = preview(client, exported)
    assert again["analysis"]["ready"] and again["analysis"]["source"] == "import" and again["updated"] == 1
    doc = ("用例名称,前置条件,步骤,预期,模块,优先级\n"
           "智能文档转换,已付款,提交,退款成功,,P1").encode()
    assert pending(preview(client, doc, "doc.csv")) == {"module_id"}
    result = preview(client, doc, "doc.csv", module_id=0)
    assert result["analysis"]["ready"] and result["preview"][0]["module_path"] == ""


def test_duplicate_module_leaf_needs_confirmation(client):
    with SessionLocal() as db:
        from app.services.modules import ensure_path
        first = ensure_path(db, 1, "/智能商城/重复模块")
        second = ensure_path(db, 1, "/个人商城/重复模块")
        db.commit()
    data = _xlsx([["测试用例名称", "步骤", "预期", "所属模块"],
                  ["确认归属", "提交", "成功", "重复模块"], ["归属明确", "提交", "成功", "/智能商城/重复模块"]])
    p = preview(client, data)
    assert pending(p) == {"module_id"} and p["analysis"]["missing_module"] == 1
    ready = preview(client, data, module_id=second)
    assert ready["preview"][0]["module_path"] == "/个人商城/重复模块"
    assert ready["preview"][1]["module_path"] == "/智能商城/重复模块"
    assert upload(client, data, module_id=first, dry_run=False, token=ready["analysis"]["token"]).status_code == 409


def test_multi_sheet_empty_selection_is_recoverable(client):
    wb = Workbook()
    wb.active.title = "须知"
    wb.active.append(["请查看明细"])
    for name in ("明细一", "明细二"):
        table = wb.create_sheet(name)
        table.append(["名称", "步骤", "预期"])
        table.append(["自选", "打印", "完成"])
    buf = BytesIO()
    wb.save(buf)
    data = buf.getvalue()
    assert pending(preview(client, data)) == {"sheet"}
    assert pending(preview(client, data, sheet="须知")) == {"sheet"}
    assert "title" in pending(preview(client, data, sheet="明细一"))


@pytest.mark.parametrize("name, content", [
    ("加密版.xlsx", b"protected"), ("旧版.xls", b"retired"), ("异常.csv", b'"invalid'),
    ("空表.xlsx", _xlsx([["用例名称", "步骤", "预期"]])),
])
def test_invalid_upload(client, name, content):
    response = upload(client, content, name)
    assert response.status_code == 422, response.text[:200]


def test_preserve_step_attachments_on_smart_reimport(client):
    data = _xlsx([["用例名称", "步骤", "预期", "模块"], ["智能附件保留", "扫码", "成功", "次卡"]])
    p = preview(client, data)
    assert preview(client, data, dry_run=False, token=p["analysis"]["token"])["created"] == 1
    row = client.get("/api/cases", params={"kw": "智能附件保留"}).json()["items"][0]
    path = "/api/cases/" + str(row["id"])
    case = client.get(path).json()
    aid = client.post("/api/attachments", files={"file": ("附件.txt", b"example", "text/plain")}).json()["id"]
    case["steps"][0]["attachment_ids"] = [aid]
    assert client.put(path, json={**case, "attachment_ids": [aid]}).is_success
    again = preview(client, data)
    assert preview(client, data, dry_run=False, token=again["analysis"]["token"])["updated"] == 1
    assert client.get(path).json()["steps"] == case["steps"]


def test_preview_explains_new_destinations_and_quality_gaps(client):
    data = _xlsx([["测试场景", "步骤", "预期", "所属模块", "优先级"],
                  ["智能审批", "提交", "", "/审批流/预付款", "①"],
                  ["智能审批拒绝", "", "退回待提交", "/审批流/预付款", "③"]])
    p = preview(client, data)
    assert p["preview"][0]["priority"] == 1
    notes = " ".join(p["analysis"]["notes"])
    assert "/审批流/预付款" in notes and "缺少预期" in notes and "缺少步骤" in notes
    assert preview(client, data, dry_run=False, token=p["analysis"]["token"])["created"] == 2
    assert not any("/审批流/预付款" in n for n in preview(client, data)["analysis"]["notes"])


def test_ignore_columns_and_import_utf16_tab_file(client):
    data = "测试场景\t执行步骤\t未标注列\n选择座位\t确认选座\t凭证".encode("utf-16")
    info = preview(client, data, "tab.csv")
    assert pending(info) == {"expected", "module_id"}
    info = preview(client, data, "tab.csv", columns='{"expected":-1}', module_id=0)
    assert info["analysis"]["ready"] and not info["preview"][0]["steps"][0]["expected"]
    assert "第 2 行" not in str(info["errors"])


def test_already_draft_does_not_suggest_selecting_draft_again(client):
    data = _xlsx([["标题", "操作", "预期结果", "模块"], ["影院入场", "查验", "", "核销"]])
    info = preview(client, data, status="draft")
    assert "缺少预期" in str(info["analysis"]["notes"])
    assert "选为草稿" not in str(info["analysis"]["notes"])


def test_zentao_reimport_must_not_detach_step_files_even_after_other_matches(client):
    columns = ["禅道用例编号", "用例名称", "步骤", "预期", "模块"]
    row = ["879231", "智能禅道附件保护", "1. 登录\n2. 扫码", "1. 已登录\n2. 核销成功", "次卡"]
    data = _xlsx([columns, row])
    token = preview(client, data)["analysis"]["token"]
    assert preview(client, data, dry_run=False, token=token)["created"] == 1
    with SessionLocal() as db:
        case_id = db.query(TestCase).filter_by(zentao_id=row[0]).one().id
    path = f"/api/cases/{case_id}"
    case = client.get(path).json()
    aid = client.post("/api/attachments", files={"file": ("提示.txt", b"example", "text/plain")}).json()["id"]
    original = case["steps"][1]
    original["attachment_ids"] = [aid]
    assert client.put(path, json={**case, "attachment_ids": [aid]}).is_success

    moved = [*row[:2], "1. 扫码\n2. 登录", "1. 核销成功\n2. 已登录", "次卡"]
    changed = [*moved[:3], "1. 核销完成\n2. 已登录", "次卡"]
    invalid = _xlsx([columns, changed])
    blocked = preview(client, invalid)
    assert not blocked["analysis"]["ready"] and "附件" in str(blocked["errors"])
    assert upload(client, invalid, dry_run=False, token=token).status_code == 409

    batch = _xlsx([columns, moved, changed])
    q = preview(client, batch)
    assert q["updated"] == 1 and len(q["errors"]) == 1 and "第 3 行" in q["errors"][0]
    saved = preview(client, batch, dry_run=False, token=q["analysis"]["token"])
    assert saved["updated"] == 1 and saved["errors"] == q["errors"]
    assert client.get(path).json()["steps"][0] == original
