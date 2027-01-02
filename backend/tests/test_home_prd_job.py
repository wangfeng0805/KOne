"""首页主动上传 PRD 才能新建资料确认任务，普通对话仍不可凭附件建单。"""
from uuid import uuid4

import pytest

from app.ai_platform.records import Profile
from app.db import SessionLocal
from app.models import Attachment, GenerationJob, User
from app.services.auth import create_token
from test_core import client
from test_jobs import checked_coverage, turn
from test_object_images import bucket


URL = "/api/home/documents/test-job"
PRD = "# 转赠规则\n次卡转赠成功后，原持有人不得核销。\n"


def submit(client, name="转赠规则.md", content=PRD, *, headers=None, library=1):
    return client.post(URL, files={"file": (name, content)}, data={"library_id": library}, headers=headers or {})


def member(jobs):
    with SessionLocal() as db:
        user = User(username="prd_" + uuid4().hex[:12], password_hash="unused")
        db.add(user)
        db.flush()
        db.add(Profile(user_id=user.id, jobs=jobs))
        db.commit()
        return {"Authorization": "Bearer " + create_token(user)}


def test_prd_job_waits_for_confirmation_and_reaches_real_matrix(client, bucket, monkeypatch):
    response = submit(client)
    assert response.status_code == 201, response.text
    assert "no-store" in response.headers["cache-control"]
    jid = response.json()["job_id"]
    detail = client.get("/api/jobs/" + jid).json()
    assert detail["status"] == "tasks" and detail["library_id"] == 1 and not detail["delegated"]
    first = detail["messages"][0]
    source, = first["process"][0]["sources"]
    assert source["kind"] == "prd" and source["usage"] == "read"
    assert "原持有人不得核销" in client.get(source["reader"]).json()["body_text"]
    card, = first["cards"]
    assert card["type"] == "local_prd" and card["_phase"] == "confirm" and card["job_id"] == jid
    assert card["filename"] == "转赠规则.md" and "原持有人不得核销" in card["preview"]
    assert card["library_id"] == 1
    aid, = card["attachment_ids"]
    with SessionLocal() as db:
        att = db.get(Attachment, aid)
        assert att.kind == "prd" and att.source_type == "upload" and not att.source_url
        assert bucket.files[att.object_key] == PRD.encode()
        assert "stage" not in db.get(GenerationJob, jid).state
    assert client.get(f"/api/attachments/{aid}/file").content == PRD.encode()

    payload = dict(job_id=jid, attachment_ids=[aid], message="关注转赠后的核销")
    _, cards = turn(client, **payload)
    assert cards[0]["type"] == "decision_card" and cards[0]["attachment_ids"] == [aid]
    assert cards[0]["meta"]["prd_doc"] == card["filename"] and not cards[0]["meta"]["requirement_ids"]
    job = client.get("/api/jobs/" + jid).json()
    assert job["messages"][0]["cards"][0]["_phase"] == "done"
    assert "关注转赠后的核销" in job["messages"][1]["text"]
    assert client.post("/api/chat/stream", json=payload).status_code == 409
    _, cards = turn(client, job_id=jid, card_action={"type": "confirm_generation", "hierarchy": {"product": "会员卡"}})
    assert cards[0]["type"] == "coverage" and "原持有人不得核销" in str(cards[0]["items"])
    points = cards[0]["items"]

    def propose(*args, **kwargs):
        assert kwargs["attachment_ids"] == [aid]
        yield {"type": "card", "card": {"type": "case_drafts", "items": [
            {"title": "转赠成功后核销", "steps": [{"step": "原持有人扫码核销", "expected": "拒绝核销"}],
             "point_ids": [item["id"] for item in points]}]}}

    monkeypatch.setattr("app.agent.loop.run_chat", propose)
    _, cards = turn(client, job_id=jid, card_action=checked_coverage(client, cards[0]))
    drafts = next(card["items"] for card in cards if card["type"] == "case_drafts")
    # The title cannot supply the missing transfer condition.
    denied = client.post("/api/drafts/accept", json={"job_id": jid, "drafts": drafts})
    assert denied.status_code == 409 and "原持有人不得核销" in denied.text
    drafts[0]["steps"][0]["expected"] = "次卡转赠成功后，原持有人不得核销"
    accepted = client.post("/api/drafts/accept", json={"job_id": jid, "drafts": drafts})
    assert accepted.status_code == 200, accepted.text
    case_id, = accepted.json()["created"]
    with SessionLocal() as db:
        copy = db.query(Attachment).filter_by(case_id=case_id).one()
        assert copy.filename == "转赠规则.md" and bucket.files[copy.object_key] == PRD.encode()


def test_private_prd_job_cannot_be_forged_or_swapped(client):
    qa = member(["QA"])
    denied = submit(client, headers=member(["PM"]))
    assert denied.status_code == 403
    jid = submit(client, headers=qa).json()["job_id"]
    path = "/api/jobs/" + jid
    card = client.get(path, headers=qa).json()["messages"][0]["cards"][0]
    aid, = card["attachment_ids"]
    assert client.get(path).status_code == 404
    assert client.get(f"/api/attachments/{aid}/file").status_code == 404
    original = dict(job_id=jid, attachment_ids=[aid])
    assert client.post("/api/chat/stream", json=original).status_code == 404
    for changes in ({"library_id": 9999}, {"attachment_ids": []}, {"attachment_ids": [aid, aid+1]}):
        assert client.post("/api/chat/stream", json=dict(original, **changes), headers=qa).status_code == 409
    assert client.get(path, headers=qa).json()["status"] == "tasks"
    forged = dict(new_job=True, attachment_ids=[aid], card_action={"type": "analyze", "local_prd": True})
    assert client.post("/api/chat/stream", json=forged, headers=qa).status_code == 422


@pytest.mark.parametrize("name,content,library,code", [
    ("例子.xlsx", b"file", 1, 422), ("空白.md", b" ", 1, 422),
    ("内容.md", "正文", 9999999, 404), ("过长.txt", "字" * 60001, 1, 422),
    ("存储故障.md", "正文", 1, 503),
])
def test_invalid_prd_does_not_leave_jobs_or_files(client, bucket, name, content, library, code):
    def counts():
        with SessionLocal() as db:
            return db.query(Attachment).count(), db.query(GenerationJob).count()

    before = counts()
    if code == 503:
        bucket.fail_at = 1
    assert submit(client, name, content, library=library).status_code == code
    assert counts() == before and not bucket.files
