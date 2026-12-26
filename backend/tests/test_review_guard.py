"""Closed reviews are read-only. Reimports must notify active review items."""
import pytest

from test_core import client, _xlsx
from test_env_excel import send, offline
from test_plans_and_reviews import isolate_testing_governance


def create_review(client, case_id):
    res = client.post("/api/case-reviews", json={
        "title": "退款评审", "case_ids": [case_id], "reviewers": ["admin"],
    })
    assert res.status_code == 201, res.text
    return f"/api/case-reviews/{res.json()['id']}"


@pytest.fixture
def closed_review(client):
    cid = client.post("/api/cases", json={"title": "退款", "status": "draft"}).json()["id"]
    review = create_review(client, cid)
    item = f"{review}/cases/{cid}"
    comment = client.post(item + "/comments", json={"content": "金额需要两位小数"}).json()["id"]
    assert client.patch(review, json={"status": "closed"}).json()["status"] == "closed"
    return review, item, comment


@pytest.mark.parametrize("operation", [
    "decision", "comment", "reply", "resolution", "complete", "rename", "reopen_and_edit",
])
def test_closed_review_rejects_writes_without_changes(client, closed_review, operation):
    review, item, comment = closed_review
    before = client.get(review).json()
    method, path, body = {
        "decision": ("PUT", item + "/decision", {"review_status": "approved"}),
        "comment": ("POST", item + "/comments", {"content": "金额错误"}),
        "reply": ("POST", item + "/comments", {"parent_id": comment, "content": "已修改"}),
        "resolution": ("PATCH", f"/api/case-reviews/comments/{comment}", {"resolution": "verified"}),
        "complete": ("PATCH", review, {"status": "completed"}),
        "rename": ("PATCH", review, {"title": "更名"}),
        "reopen_and_edit": ("PATCH", review, {"status": "in_progress", "description": "修改"}),
    }[operation]
    res = client.request(method, path, json=body)
    assert res.status_code == 409 and "重新开启" in res.json()["detail"]
    assert client.get(review).json() == before


def test_reopen_explicitly_allows_review_actions(client, closed_review):
    review, item, comment = closed_review
    assert client.patch(review, json={"status": "in_progress"}).json()["status"] == "in_progress"
    assert client.post(item + "/comments", json={"content": "已修改", "parent_id": comment}).status_code == 201
    assert client.patch(f"/api/case-reviews/comments/{comment}", json={"resolution": "verified"}).is_success
    done = client.put(item + "/decision", json={"review_status": "approved"}).json()
    assert done["status"] == "completed" and done["items"][0]["case_status"] == "active"


def test_reimport_changes_only_active_items_on_new_revision(client):
    def workbook(expected):
        return _xlsx([["用例编号", "用例名称", "步骤", "预期"],
                      ["738210", "退款金额精度", "查看退款通知", expected]])

    old, new = workbook("展示金额"), workbook("展示两位小数")
    assert send(client, old)["created"] == 1
    active, closed = create_review(client, 738210), create_review(client, 738210)
    for review in (active, closed):
        res = client.put(review + "/cases/738210/decision", json={
            "review_status": "changes_requested", "conclusion": "明确小数位",
        })
        assert res.is_success
    assert client.patch(closed, json={"status": "closed"}).is_success
    assert not send(client, new, preview=True)["errors"]
    assert not send(client, old)["errors"]
    original = client.get(active).json()["items"][0]
    assert original["review_status"] == "changes_requested" and original["current_revision"] == 1

    assert send(client, new)["updated"] == 1
    changed = client.get(active).json()["items"][0]
    assert changed["review_status"] == "modified"
    assert changed["current_revision"] == 2 and changed["reviewed_revision"] == 1
    assert changed["conclusion"] == "明确小数位"
    assert client.get(closed).json()["items"][0]["review_status"] == "changes_requested"
