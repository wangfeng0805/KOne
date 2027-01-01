"""Case / draft / import round-trips must retain the exact file on its step."""
from test_core import client, _xlsx
from test_jobs import checked_coverage, story_turn, turn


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
    _, cards = turn(client, job_id=jid, card_action=checked_coverage(client, cards[0], save=True))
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
    assert "测试执行中心" in capability["reason"] and "次卡转赠" in capability["reason"]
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


def test_review_and_execution_expose_only_the_current_steps_own_files(client, request):
    from sqlalchemy import event
    from app.db import SessionLocal, engine
    from app.models import CaseReview, TestExecutionLog, TestPlan

    linked, other, general = (upload(client, name) for name in ("说明.txt", "第二份.txt", "整例.txt"))
    path = create(client, attachment_ids=[linked, general], steps=[
        {"step": "查看", "attachment_ids": [linked]}, {"step": "提交", "attachment_ids": [linked]},
    ])
    cid = int(path.split("/")[-1])
    second = create(client, attachment_ids=[other], steps=[{"step": "测试", "attachment_ids": [other]}])
    cid2 = int(second.split("/")[-1])
    plan = client.post("/api/test-plans", json={"name": "查附件", "case_ids": [cid, cid2]}).json()
    review = client.post("/api/case-reviews", json={
        "title": "核对附件", "case_ids": [cid, cid2], "reviewers": ["admin"],
    }).json()
    plan_url = f"/api/test-plans/{plan['id']}"
    review_url = f"/api/case-reviews/{review['id']}"

    def cleanup():
        with SessionLocal() as db:
            db.query(TestExecutionLog).filter_by(plan_id=plan["id"]).delete()
            db.delete(db.get(TestPlan, plan["id"]))
            db.delete(db.get(CaseReview, review["id"]))
            db.commit()

    request.addfinalizer(cleanup)
    queries = []

    def count_files(conn, cursor, statement, parameters, context, executemany):
        if "FROM attachments" in statement:
            queries.append(statement)

    for detail in (plan_url, review_url):
        queries.clear()
        event.listen(engine, "before_cursor_execute", count_files)
        try:
            items = {i["case_id"]: i for i in client.get(detail).json()["items"]}
        finally:
            event.remove(engine, "before_cursor_execute", count_files)
        assert items[cid]["attachments"] == [
            {"id": linked, "filename": "说明.txt", "mime": "text/plain", "size": 7}
        ]
        assert [s["attachment_ids"] for s in items[cid]["steps"]] == [[linked], [linked]]
        assert [a["id"] for a in items[cid2]["attachments"]] == [other]
        assert len(queries) == 1 and "extracted_text" not in queries[0]

    assert client.put(f"{plan_url}/cases/{cid}/execute", json={"exec_status": "passed"}).is_success
    assert client.delete(f"/api/attachments/{linked}?expected_revision=1").is_success
    for detail in (plan_url, review_url):
        row = next(i for i in client.get(detail).json()["items"] if i["case_id"] == cid)
        assert row["attachments"] == [] and not any(s["attachment_ids"] for s in row["steps"])
        if detail == plan_url:
            assert row["last_expectation"]["steps"][0]["attachment_ids"] == [linked]
            assert "说明.txt" not in str(row["last_expectation"])


def test_attachment_preview_and_download_access(client, request):
    from pathlib import Path
    from app.db import SessionLocal
    from app.models import Attachment, Profile, User
    from app.services.auth import create_token

    aid = upload(client)
    path = f"/api/attachments/{aid}"
    with SessionLocal() as db:
        users = [User(username=name, password_hash="unused", role="member")
                 for name in ["step_qa", "step_pm"]]
        db.add_all(users)
        db.flush()
        ids = [u.id for u in users]
        db.add(Profile(user_id=users[0].id, jobs=["QA"]))
        db.add(Profile(user_id=users[1].id, jobs=["PM"]))
        qa, pm = [{"Authorization": "Bearer " + create_token(user)} for user in users]
        db.commit()

    def cleanup():
        with SessionLocal() as db:
            db.query(Profile).filter(Profile.user_id.in_(ids)).delete()
            db.query(User).filter(User.id.in_(ids)).delete()
            db.commit()

    request.addfinalizer(cleanup)
    for url in (path, path + "/file", path + "/file?download=true"):
        assert client.get(url, headers={"Authorization": ""}).status_code == 401
        assert client.get(url, headers=pm).status_code == 403
        assert client.get(url, headers=qa).status_code == 404  # Pending attachment is owner-only.
    assert client.get(path).json() == {"id": aid, "filename": "条件说明.txt", "mime": "text/plain",
                                        "size": 7, "preview": "example"}
    create(client, attachment_ids=[aid], steps=[{"step": "查附件", "attachment_ids": [aid]}])
    preview = client.get(path, headers=qa)
    assert preview.json()["preview"] == "example"
    assert "no-store" in preview.headers.get("cache-control", "")
    assert client.get(path, headers=pm).status_code == 403
    assert client.put("/api/platform/transfer", json={"user_id": ids[0], "download": True, "export": False}).is_success
    normal = client.get(path + "/file", headers=qa)
    assert normal.content == b"example" and normal.headers["content-disposition"].startswith("inline;")
    download = client.get(path + "/file?download=true", headers=qa)
    assert download.content == b"example" and download.headers["content-disposition"].startswith("attachment;")
    assert download.headers["x-content-type-options"] == "nosniff"
    with SessionLocal() as db:
        Path(db.get(Attachment, aid).stored_path).unlink()
    for url in (path, path + "/file"):
        assert client.get(url).status_code == 404
    assert client.delete(path).is_success
    assert client.get(path).status_code == 404


def test_preview_excerpt_office_and_untrusted_types(client):
    workbook = _xlsx([["测试", "样例"], ["人数", 80]])
    text = "示例" * 2100
    for name, data, mime, expected in [
        ("明细.xlsx", workbook, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "人数"),
        ("说明.txt", text.encode(), "text/plain", text[:4000]),
        ("文档.html", b"<b>example</b>", "text/html", "<b>example</b>"),
        ("包.zip", b"other", "application/octet-stream", ""),
    ]:
        row = client.post("/api/attachments", files={"file": (name, data, mime)}).json()
        url = f"/api/attachments/{row['id']}"
        result = client.get(url).json()
        assert expected in result["preview"] and len(result["preview"]) <= 4000
        if name.endswith(".zip"):
            assert not result["preview"]
        assert set(result) == {"id", "filename", "mime", "size", "preview"}
        if mime != "text/plain":
            res = client.get(url + "/file")
            assert res.headers["content-disposition"].startswith("attachment;")
            assert res.content == data


def test_inline_media_allowlist_and_deleted_case(client, monkeypatch):
    from app.db import SessionLocal
    from app.models import TestCase
    from app.services import doc_parser

    monkeypatch.setattr(doc_parser, "parse_file", lambda *args: ("", ""))
    for name, mime, disposition in [
        ("步骤.pdf", "application/pdf", "inline"),
        ("截图.png", "image/png", "inline"),
        ("矢量.svg", "image/svg+xml", "attachment"),
    ]:
        result = client.post("/api/attachments", files={"file": (name, b"sample", mime)})
        aid = result.json()["id"]
        detail = f"/api/attachments/{aid}"
        file = client.get(detail + "/file")
        assert file.headers["content-disposition"].startswith(disposition + ";")
        assert file.headers["x-content-type-options"] == "nosniff"
        download = client.get(detail + "/file?download=true")
        assert download.headers["content-disposition"].startswith("attachment;")
        path = create(client, attachment_ids=[aid])
        with SessionLocal() as db:
            db.get(TestCase, int(path.split("/")[-1])).status = "deleted"
            db.commit()
        assert client.get(detail).status_code == 404
        assert client.get(detail + "/file").status_code == 404
