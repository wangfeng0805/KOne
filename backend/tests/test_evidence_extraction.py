"""Evidence must locate the correct environment, even with identical last rows."""
import json
from types import SimpleNamespace

import pytest

from app.services import coverage


def table(label, value="Report.Read"):
    return f"| 名称 | {label} |\n| --- | --- |\n| 应用 | 已核对 |\n| 权限 | {value} |"


BOTH = table("内测组") + "\n" + table("演示组")


def extract(monkeypatch, entries, body=BOTH, **kw):
    monkeypatch.setattr(coverage.llm, "chat_client", lambda: object())
    monkeypatch.setattr(coverage.gateway, "request_budget", lambda *a, **k: SimpleNamespace(fits=True))
    requests = []

    def complete(client, task, **req):
        requests.append(req["messages"])
        msg = SimpleNamespace(content=json.dumps({"points": entries}))
        return SimpleNamespace(choices=[SimpleNamespace(message=msg)])

    monkeypatch.setattr(coverage.gateway, "complete", complete)
    rows = coverage._model_points({1: ("测试资料", body)}, [], **kw)
    assert len(requests) == 1
    return rows, json.loads(requests[0][-1]["content"])


def entry(label, quote="Report.Read", **kw):
    return dict(source_id=1, table=label, quote=quote, point=f"核对{label}权限为 {quote}", **kw)


def test_same_value_uses_its_own_group_and_conserves_offsets(monkeypatch):
    rows, data = extract(monkeypatch, [entry("演示组"), entry("内测组")])
    assert data["sources"][0]["table_headers"] == ["内测组", "演示组"]
    assert len(rows) == 2
    for row, label in zip(rows, ["演示组", "内测组"]):
        sid, start, end = row[-1]["_citation"]
        a, b = row[-1]["_table_header"]
        assert sid == 1 and BOTH[start:end] == "| 权限 | Report.Read |"
        assert BOTH[a:b] == f"| 名称 | {label} |" and BOTH[a:end] == table(label)
        assert label in row[2] and "Report.Read" in row[2]


@pytest.mark.parametrize("label", [None, "", False, 1, [], "并不存在", "内测"])
def test_ambiguous_quote_is_not_attributed_to_first_environment(monkeypatch, label):
    obj = entry(label)
    if label is None:
        obj.pop("table")
    rows, _ = extract(monkeypatch, [obj])
    assert not rows and rows.reason == "filtered"


def test_reject_cross_table_values_duplicate_headers_and_missing_owner(monkeypatch):
    invalid = entry("内测组", "Report.Write")
    wrong = dict(entry("内测组"), point="演示组权限为 Report.Read")
    assert not extract(monkeypatch, [invalid, wrong], table("内测组") + "\n" + table("演示组", "Report.Write"))[0]
    assert not extract(monkeypatch, [entry("内测组")], BOTH.replace("演示组", "内测组"))[0]
    assert not extract(monkeypatch, [dict(entry("演示组"), source_id=True)])[0]


def test_no_recovery_of_ignored_header_or_hidden_body(monkeypatch):
    rows, data = extract(monkeypatch, [entry("内测组")], exclusions={"ignored_scopes": ["内测组"]})
    assert not rows and "内测组" not in str(data["sources"])
    rows, _ = extract(monkeypatch, [entry("演示组")], exclusions={"ignored_scopes": ["已核对"]})
    assert not rows


def test_table_does_not_lend_its_numbers_or_values_to_another_rule(monkeypatch):
    body = table("甲部门") + "\n" + table("乙部门", "Quota.50")
    bad = dict(entry("甲部门"), point="核对甲部门权限 50 次")
    assert not extract(monkeypatch, [bad], body)[0]
    mismatch = entry("甲部门", expected="Quota.50")
    rows, _ = extract(monkeypatch, [mismatch], body)
    assert not rows or "_citation" not in rows[0][-1]


def test_prose_remains_bound_to_exact_condition_and_result(monkeypatch):
    body = "同一流水号视为同一笔操作。报表只记录成功的分配。"
    items = [dict(source_id=1, point="验证" + val, quote=val) for val in body.split("。") if val]
    rows, data = extract(monkeypatch, items + [dict(items[-1], quote="失败也记录")], body)
    assert "table_headers" not in data["sources"][0]
    assert [body[a:b] for _, a, b in [r[-1]["_citation"] for r in rows]] == body.split("。")[:2]


def test_closed_permission_rows_are_review_hints_not_generated_answers(monkeypatch):
    body = table("内测组") + "\n| 密钥 | 【已脱敏】 |\n" + table("演示组")
    rows, data = extract(monkeypatch, [], body)
    assert not rows and rows.reason == "empty"
    hints = data["sources"][0]["review_rows"]
    assert hints == [{"table": label, "quote": "| 权限 | Report.Read |"} for label in ("内测组", "演示组")]
    assert "密钥" not in str(hints)
    from app.services.ai_safety import inspect_text
    assert inspect_text(data["task"]) == ""


@pytest.mark.parametrize("body,claim", [
    ("对所有入账成功的操作进行记录", "流水仅包含入账成功记录，不包含失败或其他状态的操作"),
    ("收款成功写入收款明细", "收款成功写入明细，失败则不记录"),
    ("设备未接入转入人工验证流程", "设备未接入时允许通过人工验证完成交易"),
    ("订单不存在禁止核销", "订单不存在时允许核销"),
])
def test_new_exceptions_and_weakened_obligations_need_review(monkeypatch, body, claim):
    rows, _ = extract(monkeypatch, [dict(source_id=1, quote=body, point=claim)], body)
    assert len(rows) == 1 and rows[0][3] is True
    assert "核对" in rows[0][1]


def test_explicit_restriction_and_real_outcomes_are_retained(monkeypatch):
    body = "仅记录受理成功操作，不记录失败操作"
    rows, _ = extract(monkeypatch, [dict(source_id=1, quote=body, point="核对报表仅记录受理成功操作，不记录失败操作")], body)
    assert rows[0][3] is False and rows[0][-1]["_citation"] == [1, 0, len(body)]


def test_unique_cell_in_adjacent_tables_does_not_grant_permission_to_another_group(monkeypatch):
    body = table("生产组") + "\n" + table("预生产组", "Report.Write")
    wrong = dict(entry("生产组"), point="核对预生产组权限为 Report.Read")
    absent = dict(wrong)
    del absent["table"]
    assert not extract(monkeypatch, [wrong, absent], body)[0]
    rows, _ = extract(monkeypatch, [entry("预生产组", "Report.Write")], body)
    assert len(rows) == 1


def test_only_target_cell_is_direct_evidence_not_intermediate_approval_rules(monkeypatch):
    body = table("演示组").replace("| 应用 | 已核对 |", "| 付款 | 必须先验证签名 |")
    rows, _ = extract(monkeypatch, [entry("演示组")], body)
    fields = rows[0][-1]
    _, a, b = fields["_citation"]
    assert body[a:b] == "| 权限 | Report.Read |"
    h, k = fields["_table_header"]
    assert body[h:k] == "| 名称 | 演示组 |" and k < a


def test_group_name_number_is_not_a_business_threshold(monkeypatch):
    body = table("Portal9 (演示组)")
    good = entry("Portal9 (演示组)")
    bad = dict(good, point=good["point"] + "，每天9次")
    assert len(extract(monkeypatch, [good], body)[0]) == 1
    assert not extract(monkeypatch, [bad], body)[0]
