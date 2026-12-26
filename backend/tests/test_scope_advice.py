"""Case editor, similar lookup and spreadsheet preview must agree on applicability."""
from copy import deepcopy

from app.services.advice import comparison
from test_core import client, _xlsx
from test_plans_and_reviews import isolate_testing_governance
from test_env_excel import offline, send


def refund(env, rules=()):
    return dict(title="验证退款入账渠道", precondition="订单已支付", projects=["*"], environments=env,
                steps=[dict(step="提交退款", expected="原路退回", expected_overrides=list(rules))])


def test_environment_boundary(client, offline):
    existing = refund(["UAT"])
    cid = client.post("/api/cases", json=existing).json()["id"]
    for env in (["生产"], [], ["UAT", "生产"]):
        payload = refund(env)
        for url in ("/api/cases/check", "/api/cases/similar"):
            result = client.post(url, json=payload).json()
            hits = result["similar"] if url.endswith("check") else result
            candidate = next(h for h in hits if h["id"] == cid)
            assert candidate["action"] != "复用"
            assert "适用环境" in candidate["reason"] and candidate["environments"] == ["UAT"]
    assert comparison(existing, refund(["生产", "UAT"]))[1] == "复用"
    assert comparison(existing, refund([]))[1] == "复用"


def test_conditional_results_are_step_specific(client, offline):
    first = dict(project="乙/门店", expected="只展示模拟结果")
    second = dict(customer="甲", environment="UAT", expected="返回码 OK")
    base = refund(["UAT"], [first, second])
    cid = client.post("/api/cases", json=base).json()["id"]
    for rules, reusable in [
        ([second, dict(customer="乙", project="门店", expected=first["expected"])], True),
        ([dict(second, expected="返回码 ok"), first], False),
        ([dict(second, customer="丙"), first], False),
        ([], False),
    ]:
        res = client.post("/api/cases/check", json=refund(["UAT"], rules))
        hit = next(h for h in res.json()["similar"] if h["id"] == cid)
        assert (hit["action"] == "复用") is reusable
        if not reusable:
            assert "定制预期" in hit["reason"]
    original = deepcopy(base)
    original["steps"].append(dict(step="核对账单", expected="金额已退回"))
    moved = deepcopy(original)
    moved["steps"][1]["expected_overrides"] = moved["steps"][0].pop("expected_overrides")
    assert comparison(original, moved)[1] != "复用"


def test_import_check_compares_library_and_incoming_environments(client, offline):
    base = refund(["UAT"])
    cid = client.post("/api/cases", json=base).json()["id"]
    row = [base["title"], base["precondition"], "提交退款", "原路退回", "标准通用"]
    table = [["用例名称", "前置条件", "步骤", "预期", "适用项目", "适用环境", "定制预期"],
             [*row, "生产", ""], [*row, "开发", ""],
             [*row, "UAT", '{"1":[{"customer":"甲","expected":"模拟"}]}']]
    result = send(client, _xlsx(table), True, "import")
    warnings = {w["row"]: " ".join(w["issues"]) for w in result["warnings"]}
    assert f"库内 #{cid}" in warnings[1] and "适用环境" in warnings[1]
    assert "同批第 1 行" in warnings[2] and "适用环境" in warnings[2]
    assert "定制预期" in warnings[3]
    assert all(" · 复用 · " not in message for message in warnings.values())
