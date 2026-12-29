"""Offline HTTP contract for attachment extraction, review, queue and publication."""
from io import BytesIO

import pytest
from docx import Document
from PIL import Image

from test_core import add_tester
from app.ai_platform.records import Profile
from app.db import SessionLocal
from app.models import EnterprisePassage, User
from app.services import visual_review as vr
from app.services.auth import create_token
from test_feature_specs import ARCHIVE, client, isolate_features

BATCH = ARCHIVE + "/batch-reading"
PUBLISH = {"folder": "退款流程", "team_confirmed": True}


def _png(color="red"):
    data = BytesIO()
    Image.new("RGB", (120, 80), color).save(data, "PNG")
    return data.getvalue()


def _docx(*pictures):
    doc = Document()
    doc.add_paragraph("退款规则见配图")
    for picture in pictures:
        doc.add_picture(BytesIO(picture))
    data = BytesIO()
    doc.save(data)
    return data.getvalue()


def _scan():
    data = BytesIO()
    first = Image.new("RGB", (120, 80), "white")
    second = Image.new("RGB", (120, 80), "blue")
    first.save(data, "PDF", save_all=True, append_images=[second])
    return data.getvalue()


def _upload(client, data, name="退款.png"):
    # Even an administrator's default auto_promote must wait for image review.
    resp = client.post(ARCHIVE + "/upload-file", files={"file": (name, data)})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert not body["kb_synced"] and not body["promoted_source_id"]
    assert body["reading"]["budget"] == 0
    return body


def _step():
    with SessionLocal() as db:
        assert vr.run_one(db)


def _reading(client, doc_id):
    response = client.get(f"{ARCHIVE}/{doc_id}/reading")
    assert response.status_code == 200, response.text
    return response.json()["images"][0]


@pytest.fixture(autouse=True)
def calls(monkeypatch):
    """Capture request limits, keeping real queue reservation and persistence."""
    calls = []

    def read(data, *, budget, actor):
        calls.append(budget)
        assert actor == "admin"
        with Image.open(BytesIO(data)) as image:
            image.verify()
        return dict(text="模型原文" if budget else "待校正原文", calls=int(bool(budget)),
                    nodes=[], edges=[], warnings=[])

    monkeypatch.setattr(vr.visual_engine, "analyze", read)
    return calls


@pytest.mark.parametrize("name,make,count", [
    ("退款.png", _png, 1),
    ("配图.docx", lambda: _docx(_png(), _png("blue")), 2),
    ("扫描.pdf", _scan, 2),
])
def test_archive_upload_queues_all_pictures_local_only(client, calls, name, make, count):
    upload = _upload(client, make(), name)
    batch = upload["reading"]
    assert batch["queued"] == count and calls == []
    base = f"{ARCHIVE}/{upload['doc_id']}"
    detail = client.get(base).json()
    assert len(detail["local_images"]) == count
    if name.endswith(".docx"):
        assert "退款规则见配图" in detail["body_text"]
    progress = BATCH + "/" + batch["batch"]
    assert client.get(progress).json()["pending"] == count
    images = client.get(base + "/reading").json()["images"]
    for i, image in enumerate(images, 1):
        assert image["status"] == "queued"
        if count > 1:
            assert str(i) in image["label"]
        assert client.get(image["url"]).headers["content-type"].startswith("image/")
        _step()
    assert calls == [0] * count
    assert client.get(progress).json() == dict(total=count, pending=0, failed=[], budget=0, used=0)
    for image in images:
        view = client.get(base + "/reading", params={"key": image["key"]}).json()
        chosen = next(row for row in view["images"] if row["key"] == image["key"])
        assert chosen["status"] == "ready" and chosen["graph"]["text"] == "待校正原文"
        assert not chosen["approved"]
    assert not client.get(base).json()["image_notes"]


def test_archive_approval_publishes_only_confirmed_graph(client):
    png = _png()
    doc_id = _upload(client, png)["doc_id"]
    base = f"{ARCHIVE}/{doc_id}"
    target = base + "/reading"
    image = _reading(client, doc_id)
    approved = dict(action="approve", key=image["key"], revision=image["revision"], text="超过 30 分钟禁止退款",
                    nodes=[dict(id="A", label="退款申请"), dict(id="B", label="拒绝")],
                    edges=[dict(source="A", target="B", condition="超过时限")])
    assert client.post(target, json=approved).status_code == 409
    _step()
    image = _reading(client, doc_id)
    approved["revision"] = image["revision"]
    invalid_edges = [dict(source="A", target="unknown")]
    assert client.post(target, json=dict(approved, edges=invalid_edges)).status_code == 422
    result = client.post(target, json=approved)
    assert result.status_code == 200, result.text
    assert client.post(target, json=approved).status_code == 409
    assert not client.get(base).json()["promoted_source"]
    assert _upload(client, png)["reading"]["queued"] == 0
    current = _reading(client, doc_id)
    assert current["approved"]["actor"] == "admin"
    promoted = client.post(base + "/promote", json=PUBLISH)
    assert promoted.status_code == 200, promoted.text
    source = promoted.json()["source"]["id"]
    with SessionLocal() as db:
        indexed = "\n".join(p.text for p in db.query(EnterprisePassage).filter_by(source_id=source))
    assert "超过 30 分钟禁止退款" in indexed and "退款申请 → 拒绝（超过时限）" in indexed
    assert "待校正原文" not in indexed
    undo = dict(action="withdraw", key=current["key"], revision=current["revision"])
    assert client.post(target, json=undo).status_code == 200
    assert not client.get(base).json()["image_notes"]


def test_archive_reading_access_follows_original_document(client, calls):
    a = _upload(client, _png())
    b = _upload(client, _png("blue"))
    target = f"{ARCHIVE}/{a['doc_id']}/reading"
    other = _reading(client, b["doc_id"])
    assert client.get(target, params={"key": other["key"]}).status_code == 409
    assert client.post(target, json=dict(action="parse", key=other["key"])).status_code == 409
    assert client.get(target + "?library_id=2").status_code == 404
    assert client.post(BATCH, json=dict(ids=[a["doc_id"]], library_id=2)).status_code == 404
    assert client.post(BATCH, json=dict(ids=[a["doc_id"], 99999999])).status_code == 404
    with SessionLocal() as db:
        member = User(username="feat_member", role="member", password_hash="unused")
        add_tester(db, member)
        db.commit()
        headers = {"Authorization": "Bearer " + create_token(member)}
        assert client.get(target, headers=headers).status_code == 200
        assert client.get(BATCH + "/" + a["reading"]["batch"], headers=headers).status_code == 404
        assert client.post(f"{ARCHIVE}/{a['doc_id']}/promote", json=PUBLISH, headers=headers).status_code == 403
        db.merge(Profile(user_id=member.id, jobs=["PM"]))
        db.commit()
    assert client.get(target, headers=headers).status_code == 403
    assert client.get(other["url"], headers=headers).status_code == 403
    assert client.post(target, json=dict(action="parse"), headers=headers).status_code == 403
    assert client.post(BATCH, json=dict(ids=[a["doc_id"]]), headers=headers).status_code == 403
    assert not calls


def test_archive_batch_budget_and_resume_only_unfinished(client, calls):
    ids = [_upload(client, _png(color))["doc_id"] for color in ("red", "blue", "green")]
    for _ in ids:
        _step()
    assert calls == [0, 0, 0]
    assert client.post(BATCH, json=dict(ids=ids)).json()["queued"] == 0
    for payload in (dict(ids=ids, budget=201), dict(ids=ids, budget=-1), dict(ids=list(range(1, 52)))):
        assert client.post(BATCH, json=payload).status_code == 422
    req = dict(ids=ids, budget=2)
    plan = client.post(BATCH, json=req).json()
    assert plan["queued"] == 3
    assert client.post(BATCH, json=req).json()["queued"] == 0
    for _ in ids:
        _step()
    progress = client.get(BATCH + "/" + plan["batch"]).json()
    assert progress["used"] == progress["budget"] == 2 and progress["pending"] == 0
    assert len(progress["failed"]) == 1 and calls[3:] == [2, 1]
    failed = _reading(client, progress["failed"][0])
    assert failed["status"] == "failed" and "额度" in failed["message"]
    retry = client.post(BATCH, json=req).json()
    assert retry["queued"] == 1 and retry["skipped"] == 2
    _step()
    assert client.get(BATCH + "/" + retry["batch"]).json()["used"] == 1
    assert client.post(BATCH, json=req).json()["queued"] == 0
    assert all(_reading(client, d)["graph"]["text"] == "模型原文" for d in ids)


def test_archive_duplicate_picture_shared_in_one_batch(client, calls):
    png = _png()
    ids = [_upload(client, png)["doc_id"], _upload(client, _docx(png), "含图.docx")["doc_id"]]
    _step()
    _step()
    body = dict(ids=ids, budget=1)
    batch = client.post(BATCH, json=body).json()
    _step()
    _step()
    assert calls == [0, 0, 1]
    assert not client.get(BATCH + "/" + batch["batch"]).json()["failed"]
    assert all(_reading(client, d)["graph"]["text"] == "模型原文" for d in ids)
    assert client.post(BATCH, json=body).json()["queued"] == 0


def test_archive_transient_failure_retry_then_manual_recovery(client, calls, monkeypatch):
    doc_id = _upload(client, _png())["doc_id"]
    real = vr.visual_engine.analyze
    attempts = []

    def unavailable(*args, **kwargs):
        attempts.append(1)
        raise RuntimeError("private upstream details")

    monkeypatch.setattr(vr.visual_engine, "analyze", unavailable)
    _step()
    assert _reading(client, doc_id)["status"] == "queued"
    _step()
    failed = _reading(client, doc_id)
    assert failed["status"] == "failed" and "private" not in failed["message"]
    assert len(attempts) == 2
    monkeypatch.setattr(vr.visual_engine, "analyze", real)
    retry = client.post(f"{ARCHIVE}/{doc_id}/reading", json={"action": "parse", "key": failed["key"]})
    assert retry.status_code == 200 and retry.json()["outcome"]["queued"] == 1
    _step()
    assert calls == [0] and _reading(client, doc_id)["status"] == "ready"
