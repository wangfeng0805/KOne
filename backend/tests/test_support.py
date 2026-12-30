"""Feedback and its screenshots must remain private to the sender and administrators."""
from datetime import datetime
from io import BytesIO
from uuid import uuid4

from PIL import Image
from test_core import add_tester, client

from app.db import SessionLocal
from app.models import User
from app.services.auth import create_token

BASE = "/api/support"


def member(name="小李", *, download=False):
    with SessionLocal() as db:
        user = User(username="support_" + uuid4().hex, display_name=name, password_hash="unused")
        add_tester(db, user, download=download)
        db.commit()
        return {"Authorization": "Bearer " + create_token(user)}


def picture(fmt="PNG"):
    buf = BytesIO()
    Image.new("RGB", (12, 9), "blue").save(buf, format=fmt)
    return ("images", ("screenshot." + fmt.lower(), buf.getvalue(), Image.MIME[fmt]))


def test_private_submission_and_admin_reply(client):
    owner, other = member(), member()  # Display names can be identical.
    files = [picture("JPEG"), picture(), picture("WEBP")]
    response = client.post(BASE, headers=owner, files=files, data={
        "content": "  筛选后\n列表为空。 ", "status": "resolved", "reply": "ignored",
    })
    assert response.status_code == 200
    ticket = response.json()
    assert ticket["content"] == "筛选后\n列表为空。"
    assert ticket["status"] == "processing" and ticket["author"] == "小李"
    assert ticket["reply"] == ticket["handler"] == ""
    assert datetime.fromisoformat(ticket["created_at"]).tzinfo is not None
    assert len(ticket["images"]) == 3
    mine = client.get(BASE, headers=owner)
    assert "no-store" in mine.headers["cache-control"]
    assert mine.json() == {"total": 1, "items": [ticket]}
    assert client.get(BASE, headers=other).json() == {"total": 0, "items": []}
    assert ticket not in client.get(BASE).json()["items"]
    assert ticket in client.get(BASE + "?scope=all").json()["items"]
    assert client.get(BASE + "?scope=all", headers=other).status_code == 403

    anonymous = {"Authorization": ""}
    assert client.get(BASE, headers=anonymous).status_code == 401
    assert client.post(BASE, headers=anonymous, data={"content": "a"}).status_code == 401
    for image, (_, (_, raw, mime)) in zip(ticket["images"], files):
        url = f"{BASE}/images/{image['id']}"
        assert client.get(url, headers=anonymous).status_code == 401
        assert client.get(url, headers=other).status_code == 404
        assert client.get(url).content == raw
        result = client.get(url, headers=owner)
        assert result.content == raw
        assert result.headers["content-type"] == mime == image["media_type"]
        assert "no-store" in result.headers["cache-control"]
        assert result.headers["x-content-type-options"] == "nosniff"

    url = f"{BASE}/{ticket['id']}"
    update = {"status": "resolved", "reply": " 已修复，请刷新。 "}
    for headers in (owner, other):
        assert client.patch(url, json=update, headers=headers).status_code == 403
    updated = client.patch(url, json=update).json()
    assert updated["images"] == ticket["images"]
    assert updated["reply"] == "已修复，请刷新。" and updated["handler"] == "管理员"
    assert updated["created_at"] == ticket["created_at"]
    assert updated["updated_at"] >= ticket["created_at"]
    assert client.get(BASE + "?status=resolved", headers=owner).json()["items"] == [updated]
    assert client.get(BASE + "?status=processing", headers=owner).json()["total"] == 0


def test_text_only_pagination_and_status(client):
    owner = member()
    for text in ["意见一", "意见二", "意见三"]:
        assert client.post(BASE, headers=owner, data={"content": text}).status_code == 200
    page = client.get(BASE + "?page_size=1&page=2", headers=owner).json()
    assert page["total"] == 3 and len(page["items"]) == 1
    row = page["items"][0]
    assert row["content"] == "意见二" and row["images"] == []
    url = f"{BASE}/{row['id']}"
    for status, reply in [("rejected", "  "), ("resolved", ""), ("other", "no"), ("processing", "x"*2001)]:
        assert client.patch(url, json={"status": status, "reply": reply}).status_code == 422
    assert client.patch(url, json={"status": "processing", "reply": "排查中"}).json()["reply"] == "排查中"
    rejected = client.patch(url, json={"status": "rejected", "reply": "重复反馈"}).json()
    assert rejected in client.get(BASE + "?scope=all&status=rejected").json()["items"]
    assert client.get(BASE + "?status=rejected", headers=owner).json() == {"total": 1, "items": [rejected]}
    for params in ["page_size=0", "page=0", "scope=invalid", "status=unknown"]:
        assert client.get(BASE + "?" + params).status_code == 422
    assert client.patch(BASE + "/0", json={"status": "processing", "reply": ""}).status_code == 404


def test_invalid_upload_cannot_leave_partial_records(client, monkeypatch):
    owner = member()
    png = picture()
    for text in ["  ", "x"*2001, "a\0b"]:
        assert client.post(BASE, headers=owner, data={"content": text}).status_code == 422

    def submit(files):
        return client.post(BASE, headers=owner, data={"content": "建议"}, files=files)

    assert submit([png] * 6).status_code == 422
    assert submit([png, ("images", ("fake.png", b"not a picture", "image/png"))]).status_code == 422
    assert submit([picture("GIF")]).status_code == 422
    assert submit([("images", ("broken.png", png[1][1][:-12], "image/png"))]).status_code == 422
    assert submit([("images", ("big.png", b"x" * (5*1024*1024+1), "image/png"))]).status_code == 413
    monkeypatch.setattr("app.api.support.max_upload_mb", lambda: 1)
    assert submit([("images", ("limited.png", b"x" * (1024*1024+1), "image/png"))]).status_code == 413
    monkeypatch.setattr("app.api.support.MAX_PIXELS", 50)
    assert submit([png]).status_code == 422
    assert client.get(BASE, headers=owner).json()["total"] == 0
    with SessionLocal() as db:
        from app.models import SupportImage, SupportTicket
        assert not db.query(SupportImage).outerjoin(SupportTicket).filter(SupportTicket.id.is_(None)).count()


def test_personal_support_inbox_only_after_admin_takes_over(client):
    from app.models import SupportTicket
    from app.services import support_inbox
    with SessionLocal() as db:
        operator = User(username="support_" + uuid4().hex, display_name="管理员",
                        role="admin", password_hash="unused")
        # Keep unfinished fixtures out of the shared default admin's home queue.
        other = User(username="support_peer_" + uuid4().hex, display_name="管理员",
                     role="admin", password_hash="unused")
        db.add_all([operator, other])
        db.flush()
        db.add_all([
            SupportTicket(author_id=operator.id, content="未接手"),
            SupportTicket(author_id=operator.id, content="其他人接手", handler_id=other.id),
            SupportTicket(author_id=other.id, content="已驳回", handler_id=operator.id, status="rejected")
        ])
        db.commit()
        operator_id = operator.id
        headers = {"Authorization": "Bearer " + create_token(operator)}
        assert support_inbox.inbox(db, operator) == []
    target = client.post(BASE, data={"content": "不在待办中传输的意见正文"}).json()["id"]
    result = client.patch(f"{BASE}/{target}", headers=headers,
                          json={"status": "processing", "reply": "处理记录"})
    assert result.status_code == 200
    with SessionLocal() as db:
        operator = db.get(User, operator_id)
        [item] = support_inbox.inbox(db, operator)
        assert item["key"] == f"support:{target}" and item["kind"] == "support"
        assert item["target_id"] == target and item["action"] and item["title"] and item["summary"]
        assert "意见正文" not in str(item) and "处理记录" not in str(item)
        assert not db.new and not db.dirty and not db.deleted
        operator.role = "member"
        assert support_inbox.inbox(db, operator) == []
    assert item in client.get("/api/platform/work-report", headers=headers).json()["inbox"]
    client.patch(f"{BASE}/{target}", headers=headers, json={"status": "resolved", "reply": "已完成"}).raise_for_status()
    with SessionLocal() as db:
        assert support_inbox.inbox(db, db.get(User, operator_id)) == []


def test_support_target_filter_does_not_fall_back_or_expand_access(client):
    other = member()
    ticket = client.post(BASE, data={"content": "定位指定的反馈"}).json()
    client.post(BASE, headers=other, data={"content": "另一条反馈"})
    url = f"{BASE}?ticket_id={ticket['id']}"
    assert client.get(url + "&scope=all&page_size=1").json() == {"total": 1, "items": [ticket]}
    assert client.get(url, headers=other).json() == {"total": 0, "items": []}
    assert client.get(url + "&scope=all", headers=other).status_code == 403
    assert client.get(BASE + "?scope=all&ticket_id=2147483647").json() == {"total": 0, "items": []}
