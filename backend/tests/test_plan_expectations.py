"""Confirm plan-specific expectations without duplicating the source case."""
from test_core import client
from test_plans_and_reviews import isolate_testing_governance


def shared_case(client):
    res = client.post("/api/cases", json={
        "title": "分环境验证会员退款", "product": "会员", "projects": ["*"],
        "environments": ["UAT", "生产"],
        "steps": [
            {"step": "发起退款", "expected": "原路退款", "expected_overrides": [
                {"project": "甲/门店", "environment": "UAT", "expected": "仅模拟退款"},
            ]},
            {"step": "查看订单", "expected": "显示已退款"},
        ],
    })
    assert res.is_success, res.text
    return res.json()["id"]


def test_execution_context_and_history(client):
    cid = shared_case(client)
    res = client.post("/api/test-plans", json={
        "name": "会员测试", "case_ids": [cid], "project": "甲/门店", "environment": "UAT",
    })
    assert res.status_code == 201, res.text
    plan = res.json()
    assert plan["customer"] == "甲"
    url = f"/api/test-plans/{plan['id']}"
    row = plan["items"][0]
    first, second = row["steps"]
    assert first["expected"] == "仅模拟退款" and first["standard_expected"] == "原路退款"
    assert first["matched_override"]["environment"] == "UAT"
    assert second["expected"] == "显示已退款" and not second["matched_override"]
    standard = client.post("/api/test-plans", json={
        "name": "生产回归", "case_ids": [cid], "customer": "甲", "project": "门店", "environment": "生产",
    }).json()
    assert standard["items"][0]["steps"][0]["expected"] == "原路退款"
    assert client.get(f"/api/cases/{cid}").json()["steps"][0]["expected"] == "原路退款"
    execute = f"{url}/cases/{cid}/execute"
    assert client.put(execute, json={"exec_status": "passed", "expectation_key": row["expectation_key"]}).is_success
    assert client.patch(url, json={"environment": "生产"}).status_code == 409
    saved = client.get(url).json()["items"][0]["last_expectation"]
    assert saved["environment"] == "UAT" and saved["steps"][0]["expected"] == "仅模拟退款"
    assert client.put(execute, json={"exec_status": "unexecuted"}).is_success
    assert client.patch(url, json={"environment": "生产"}).is_success
    assert client.put(execute, json={"exec_status": "passed", "expectation_key": row["expectation_key"]}).status_code == 409
    assert client.post(url+"/cases/batch", json={"case_ids": [cid], "exec_status": "failed"}).is_success
    saved = client.get(url).json()["items"][0]["last_expectation"]
    assert saved["environment"] == "生产" and saved["steps"][0]["expected"] == "原路退款"


def test_incompatible_environment_does_not_allow_single_or_batch_execution(client):
    cid = shared_case(client)
    assert client.post("/api/test-plans", json={"name": "计划", "project": "甲/门店", "customer": "乙"}).status_code == 422
    plan = client.post("/api/test-plans", json={"name": "计划", "environment": "开发"}).json()
    url = f"/api/test-plans/{plan['id']}"
    added = client.post(url+"/cases", json={"case_ids": [cid]}).json()
    assert added["inapplicable"] == 1 and not added["added"]
    assert client.patch(url, json={"environment": "UAT"}).is_success
    assert client.post(url+"/cases", json={"case_ids": [cid]}).json()["added"] == 1
    assert client.patch(url, json={"environment": "开发"}).json()["items"][0]["applicable"] is False
    assert client.put(url+f"/cases/{cid}/execute", json={"exec_status": "passed"}).status_code == 409
    assert client.post(url+"/cases/batch", json={"case_ids": [cid], "exec_status": "failed"}).status_code == 409
    assert client.get(url).json()["metrics"]["executed"] == 0


def test_revised_rule_does_not_rewrite_past_execution(client):
    cid = shared_case(client)
    plan = client.post("/api/test-plans", json={
        "name": "沙盒回归", "case_ids": [cid], "project": "乙/门店", "environment": "UAT",
    }).json()
    url = f"/api/test-plans/{plan['id']}"
    updated = client.patch(url, json={"project": "甲/门店"}).json()
    assert updated["customer"] == "甲"
    original_key = updated["items"][0]["expectation_key"]
    assert client.put(f"{url}/cases/{cid}/execute", json={
        "exec_status": "passed", "step_results": [{"index": 0, "status": "passed"}],
    }).is_success
    case_url = f"/api/cases/{cid}"
    case = client.get(case_url).json()
    case["steps"][0]["expected_overrides"][0]["expected"] = "改为沙盒退款"
    assert client.put(case_url, json=case).is_success
    row = client.get(url).json()["items"][0]
    assert row["steps"][0]["expected"] == "改为沙盒退款"
    assert row["last_expectation"]["steps"][0]["expected"] == "仅模拟退款"
    payload = {"case_ids": [cid], "exec_status": "failed", "expectation_keys": {cid: original_key}}
    assert client.post(url + "/cases/batch", json=payload).status_code == 409
    payload["expectation_keys"][cid] = row["expectation_key"]
    assert client.post(url + "/cases/batch", json=payload).is_success
    row = client.get(url).json()["items"][0]
    assert not row["step_results"] and row["execution_count"] == 2
    assert row["last_expectation"]["steps"][0]["expected"] == "改为沙盒退款"
    logs = client.get(case_url + "/governance").json()["logs"]
    assert [log["expectation_snapshot"]["steps"][0]["expected"] for log in logs] == ["改为沙盒退款", "仅模拟退款"]
