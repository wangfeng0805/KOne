"""首页写 PRD 的选材仅限成员可见的用户需求。"""
from test_core import client
from test_delivery import Project
from test_home_shelf import account

PATH = "/api/home/requests"


def test_prd_picker_scopes_before_counting_and_searching(client):
    team, other = Project(client, "标准售后"), Project(client, "其他项目")
    assert client.put("/api/platform/jobs", json={"user_id":team.qa, "jobs":["QA"]}).is_success
    request = dict(title="转赠后退款", customer="场馆", description="退款申请", expected="原路退回", priority=1)
    rid = team.call("request_create", **request)["id"]
    hidden = other.call("request_create", **request)["id"]
    team.call("ticket_create", **request)
    dev, _ = account(client, "picker_dev", "DEV")
    assert client.get(PATH, headers=dev).status_code == 403
    assert client.get(PATH, headers={"Authorization": ""}).status_code == 401

    def get(**params):
        response = client.get(PATH, params=params, headers=team.qa_headers)
        assert response.is_success and "no-store" in response.headers["cache-control"]
        return response.json()

    assert get(q="退款")["total"] == 1
    row, = get(q=f"#{rid}")["items"]
    assert (row["title"], row["project_id"], row["project"], row["kind"]) == ("转赠后退款", team.id, "标准售后", "requests")
    assert "description" not in row
    assert not get(q="%")["items"]
    assert not get(q=f"#{hidden}")["items"]
    assert not get(offset=30)["items"]
    assert get(request_id=rid)["items"][0]["expected"] == "原路退回"
    assert not get(request_id=hidden)["items"]
    assert client.get(PATH, params={"offset":-1}).status_code == 422
