"""A personal workbook can extend, but must never replace, customer-specific expectations."""
import json

from app.db import SessionLocal
from app.models import Module
from test_core import _xlsx, client
from test_env_excel import offline, send
from test_plans_and_reviews import isolate_testing_governance


HEADER = ["用例名称", "步骤", "预期", "适用项目", "适用环境", "定制预期", "所属模块", "关键字"]


def row(title, rules, path="/审核模块/商户", keyword=""):
    return [title, "1. 退款\n2. 查流水", "1. 已退款\n2. 已记账", "标准通用", "UAT",
            json.dumps(rules, ensure_ascii=False), path, keyword]


def rule(shop, expected="退款待审", **scope):
    return dict(customer=shop, expected=expected, **scope)


def run(client, rows, dry=False):
    return send(client, _xlsx([HEADER, *rows]), preview=dry, source="import")


def lookup(client, title):
    items = client.get("/api/cases", params={"kw": title}).json()["items"]
    return [client.get("/api/cases/" + str(r["id"])).json() for r in items if r["title"] == title]


def names(steps):
    return [[r["customer"] for r in s.get("expected_overrides", [])] for s in steps]


def test_same_batch_merge_preview_conflicts_and_repeat(client):
    title = "无编号跨客户复核"
    rows = [
        row(title, {"1": [rule("甲")], "2": [rule("乙", "红字")]}, "/合并新目录/订单"),
        row(title, {"1": [rule("乙"), rule("甲")], "2": [rule("丙", "负数")]}, "合并新目录>订单"),
        row(title, {"1": [rule("丁")], "2": [rule("乙", "冲突")]}, "合并新目录>订单", "禁止覆盖"),
    ]
    preview = run(client, rows, True)
    assert len(preview["errors"]) == 1 and "第 3 行" in preview["errors"][0]
    assert "步骤 2" in preview["errors"][0] and "冲突" in preview["errors"][0]
    assert not lookup(client, title)
    with SessionLocal() as db:
        assert not db.query(Module).filter_by(name="合并新目录").first()
    assert names(preview["preview"][0]["steps"]) == [["甲"], ["乙"]]
    assert names(preview["preview"][1]["steps"]) == [["甲", "乙"], ["乙", "丙"]]
    assert "合并" in str(preview["warnings"])
    saved = run(client, rows)
    assert saved["created"] == saved["updated"] == 1
    assert saved["errors"] == preview["errors"]
    case, = lookup(client, title)
    assert names(case["steps"]) == [["甲", "乙"], ["乙", "丙"]]
    assert not case["keywords"]
    assert run(client, rows)["created"] == 0
    assert lookup(client, title) == [case]


def test_existing_rule_conflict_normalizes_scope_and_cannot_clear_implicitly(client):
    title = "跨批次导入不清空客户规则"
    assert run(client, [row(title, {"1": [rule("甲", project="门店")]}, "/会员卡/次卡")])["created"] == 1
    rows = [
        row(title, {"1": [dict(project="甲/门店", expected="不退款")]}, "次卡(#37)"),
        row(title, {"1": [], "2": [rule("乙")]}, "次卡(#37)"),
    ]
    preview = run(client, rows, True)
    assert len(preview["errors"]) == 1 and "第 1 行" in preview["errors"][0]
    result = run(client, rows)
    assert preview["errors"] == result["errors"]
    assert result["updated"] == 1 and result["created"] == 0
    case, = lookup(client, title)
    assert names(case["steps"]) == [["甲"], ["乙"]]
    assert case["steps"][0]["expected_overrides"][0]["expected"] == "退款待审"


def test_merge_limit_and_manual_case_protection(client):
    title = "定制预期合并条数保护"
    many = [rule(f"店{i}") for i in range(64)]
    assert run(client, [row(title, {"1": many})])["created"] == 1
    too_many = [row(title, {"1": [rule("超出")]})]
    for dry in (True, False):
        rejected = run(client, too_many, dry)
        assert "64" in str(rejected["errors"]) and not rejected["updated"]
    original, = lookup(client, title)
    assert len(original["steps"][0]["expected_overrides"]) == 64
    manual = "个人用例禁止导入覆盖"
    res = client.post("/api/cases", json={
        "title": manual, "projects":["*"], "environments":["UAT"],
        "steps":[dict(step="退款", expected="已退款", expected_overrides=[rule("甲")]),
                 dict(step="查流水", expected="已记账")],
    })
    assert res.is_success
    incoming = [row(manual, {"1": [rule("乙")]}, "")]
    assert "跳过" in str(run(client, incoming, True)["warnings"])
    assert run(client, incoming)["skipped"] == 1
    unchanged, = lookup(client, manual)
    assert names(unchanged["steps"]) == [["甲"], []]


def test_numbered_update_changes_identity_before_next_unnumbered_row(client):
    header = ["用例编号", *HEADER]
    title = "混合表格同批调整标题"
    original = row("混合表格旧名称", {"1": [rule("甲")]})
    assert send(client, _xlsx([header, ["7192318", *original]]))["created"] == 1
    mixed = _xlsx([
        header,
        ["7192318", *row(title, {"1": [rule("甲", "商户退款成功")]})],
        ["", *row(title, {"1": [rule("乙")]})],
    ])
    for dry in (True, False):
        result = send(client, mixed, dry)
        assert not result["errors"] and not result["created"]
        assert names(result["preview"][1]["steps"]) == [["甲", "乙"], []]
    case, = lookup(client, title)
    assert case["id"] == 7192318
    assert [r["expected"] for r in case["steps"][0]["expected_overrides"]] == ["商户退款成功", "退款待审"]
