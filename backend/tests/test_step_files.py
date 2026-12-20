"""Case / draft / import round-trips must retain the exact file on its step."""
from test_core import client, _xlsx
from test_jobs import story_turn, turn


def upload(client, filename="条件说明.txt"):
    response = client.post("/api/attachments", files={"file": (filename, b"example", "text/plain")})
    assert response.is_success
    return response.json()["id"]


def create(client, **kw):
    result = client.post("/api/cases", json={"title": "附件步骤测试", **kw})
    assert result.is_success, result.text
    return "/api/cases/" + str(result.json()["id"])


def test_step_reorder_revert_and_file_deletion(client):
    aid = upload(client)
    path = create(client, attachment_ids=[aid], steps=[{"step": "登录"}, {"step": "查看规则", "attachment_ids": [aid]}])
    first = client.get(path).json()
    one, two = first["steps"]
    assert one["step_id"] != two["step_id"]
    assert two["attachment_ids"] == [aid]
    response = client.put(path, json={**first, "steps": [two, one], "expected_revision": 1})
    assert response.json()["revision"] == 2
    assert client.get(path).json()["steps"] == [two, one]
    assert client.post(path + "/restore", json={"revision": 1, "expected_revision": 2}).is_success
    assert client.get(path).json()["steps"] == [one, two]
    assert client.delete(f"/api/attachments/{aid}?expected_revision=1").status_code == 409
    assert client.delete(f"/api/attachments/{aid}?expected_revision=3").json()["revision"] == 4
    assert not client.get(path).json()["steps"][1]["attachment_ids"]
    assert client.post(path + "/restore", json={"revision": 2, "expected_revision": 4}).is_success
    latest = client.get(path).json()
    assert latest["steps"][0]["step_id"] == two["step_id"]
    assert not latest["steps"][0]["attachment_ids"]
    assert client.get(path + "/history").json()[-1]["snapshot"]["steps"] == [one, two]


def test_reject_unrelated_missing_or_duplicate_references(client):
    aid = upload(client)
    create(client, attachment_ids=[aid])
    for steps in [
        [{"step": "打开", "attachment_ids": [aid]}],
        [{"step": "打开", "attachment_ids": [987654321]}],
        [{"step": "打开", "step_id": "repeat"}, {"step": "关闭", "step_id": "repeat"}],
        [{"step": "", "attachment_ids": [aid]}],
    ]:
        assert client.post("/api/cases", json={"title": "错误引用", "steps": steps}).status_code == 422
    assert client.post("/api/cases", json={"title": "不能引用其他用例", "attachment_ids": [aid],
                                           "steps": [{"step": "打开", "attachment_ids": [aid]}]}).status_code == 422
    path = create(client, steps=[{"step": "核对"}])
    info = client.get(path).json()
    info["steps"][0]["attachment_ids"] = [aid]
    assert client.put(path, json=info).status_code == 422
    assert client.get(path).json()["revision"] == 1


def test_existing_case_and_legacy_client_and_old_rows(client):
    from app.db import SessionLocal
    from app.models import TestCase
    path = create(client)
    with SessionLocal() as db:
        row = db.get(TestCase, int(path.split("/")[-1]))
        row.steps = [{"step": "打开页面", "expected": "可见商品", "level": 0}]
        db.commit()
    old = client.get(path).json()
    first = old["steps"][0]
    assert first["step_id"] == client.get(path).json()["steps"][0]["step_id"]
    aid = upload(client)
    first["attachment_ids"] = [aid]
    assert client.put(path, json={**old, "attachment_ids": [aid]}).is_success
    assert client.put(path, json={**old, "steps": [{"step": "打开页面", "expected": "可见商品"}]}).is_success
    current = client.get(path).json()
    assert current["steps"] == [first] and current["revision"] == 2
    current["steps"][0]["attachment_ids"] = []
    assert client.put(path, json=current).is_success
    assert client.get(path).json()["steps"][0]["attachment_ids"] == []
    assert client.get(f"/api/attachments/{aid}/file").is_success


def test_step_metadata_does_not_break_import_identity(client):
    book = _xlsx([["用例名称", "步骤", "预期"], ["反复导入保留步骤附件", "查看", "列表有商品"]])
    def load():
        return client.post("/api/imports/excel", data={"dry_run": "false"},
                           files={"file": ("case.xlsx", book)}).json()
    assert load()["created"] == 1
    row = client.get("/api/cases", params={"kw": "反复导入保留步骤附件"}).json()["items"][0]
    path = "/api/cases/" + str(row["id"])
    case = client.get(path).json()
    aid = upload(client)
    case["steps"][0]["attachment_ids"] = [aid]
    assert client.put(path, json={**case, "attachment_ids": [aid]}).is_success
    assert load()["created"] == 0
    assert client.get(path).json()["steps"] == case["steps"]


def test_draft_step_refers_to_its_clone(client, monkeypatch):
    from app.agent import loop

    def fake_chat(*args, **kwargs):
        yield {"type": "card", "card": {"type": "case_drafts", "items": [
            {"title": "核对步骤", "steps": [{"step": "提交", "expected": "已提交"}], "point_ids": ["T01"]}]}}
    jid, cards = story_turn(client, "检查草稿的步骤附件")
    _, cards = turn(client, job_id=jid, card_action={"type": "confirm_generation", "meta": cards[0]["meta"]})
    points = cards[0]["items"]
    for point in points:
        point["selected"] = point["id"] == "T01"
    monkeypatch.setattr(loop, "run_chat", fake_chat)
    _, cards = turn(client, job_id=jid, card_action={"type": "confirm_coverage", "items": points})
    drafts = next(c for c in cards if c["type"] == "case_drafts")["items"]
    aid = upload(client, "step-ref.txt")
    drafts[0]["steps"][0]["attachment_ids"] = [aid]
    response = client.post("/api/drafts/accept", json={"job_id": jid, "drafts": drafts, "attachment_ids": [aid]})
    assert response.is_success, response.text
    path = "/api/cases/" + str(response.json()["created"][0])
    saved = client.get(path).json()
    copy = next(att["id"] for att in saved["attachments"] if att["filename"] == "step-ref.txt")
    assert aid != copy and saved["steps"][0]["attachment_ids"] == [copy]
    assert client.get(path + "/history").json()[0]["snapshot"]["steps"] == saved["steps"]


def test_automation_contract_is_read_only(client):
    capability = client.get("/api/meta").json()["automation"]
    assert capability["enabled"] is False and "规划中" in capability["reason"]
    path = create(client, steps=[{"step": "查看"}])
    case = client.get(path).json()
    assert case["execution_reference"] == {"case_id": case["id"], "revision": 1,
                                           "step_ids": [case["steps"][0]["step_id"]]}
    assert client.post(path + "/execute").status_code in (404, 405)


def test_undo_cannot_relink_deleted_file(client):
    aid = upload(client)
    title = "解除步骤附件再删除文件"
    path = create(client, title=title, attachment_ids=[aid], steps=[{"step": "核对", "attachment_ids": [aid]}])
    row = client.get(path).json()
    row["steps"][0]["attachment_ids"] = []
    assert client.put(path, json=row).is_success
    log = client.get("/api/operations", params={"q": title}).json()["items"][0]
    assert client.delete(f"/api/attachments/{aid}").is_success
    assert client.post(f"/api/operations/{log['id']}/undo").status_code == 409
    assert not client.get(path).json()["steps"][0]["attachment_ids"]
