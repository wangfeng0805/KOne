"""Real image handlers and transactions backed by an in-memory S3 test double."""
from datetime import datetime, timedelta, timezone
from io import BytesIO

import pytest

from app.config import settings
from app.db import SessionLocal
from app.models import ArchiveDocument, FeaturePrdImage, GenerationJob, RatingImage, SupportImage, SupportTicket, User
from app.services import delivery_analysis, delivery_review, external_docs, feature_prd, jobs, visual_review
from test_feature_specs import FEAT, _new_prd, client, isolate_features
from test_support import BASE, member, picture


class Bucket:
    def __init__(self):
        self.files = {}
        self.reads = []
        self.writes = 0
        self.fail_at = None

    def put_object(self, *, Key, Body, **kwargs):
        self.writes += 1
        if self.writes == self.fail_at:
            raise OSError("simulated failure")
        self.files[Key] = Body

    def get_object(self, *, Key, **kwargs):
        self.reads.append(Key)
        data = self.files[Key]
        return {"Body": BytesIO(data), "ContentLength": len(data)}

    def delete_object(self, *, Key, **kwargs):
        self.files.pop(Key, None)


@pytest.fixture
def bucket(monkeypatch):
    from app.services import object_storage

    bucket = Bucket()
    monkeypatch.setattr(settings, "OBJECT_STORAGE_BACKEND", "s3")
    monkeypatch.setattr(settings, "OBJECT_STORAGE_BUCKET", "test-bucket")
    monkeypatch.setattr(object_storage, "_client", lambda: bucket)
    return bucket


def test_prd_private_drafts_expiry_history_and_deletion(client, bucket):
    url, feat = _new_prd(client)
    other = member()
    png = picture()[1]

    def upload():
        return client.post(url + "/images", files={"file": png}).json()["url"]

    saved, expired, comment = upload(), upload(), upload()
    assert len(bucket.files) == 3
    assert client.get(saved, headers=other).status_code == 404
    assert client.get(saved.replace("library_id=1", "library_id=2")).status_code == 404
    unrelated, _ = _new_prd(client, "其他")
    assert client.get(saved.replace(url, unrelated)).status_code == 404
    assert not bucket.reads
    assert client.post(url + "/comments", json={"image_urls": [comment]}).is_success
    assert client.put(url, json={"current_prd": f"![流程]({saved})"}).is_success
    assert client.put(url, json={"current_prd": "新版"}).is_success
    with SessionLocal() as db:
        rows = db.query(FeaturePrdImage).filter_by(feature_id=feat["id"]).all()
        for row in rows:
            assert row.data == b"" and row.object_key in bucket.files
            row.created_at = datetime.now(timezone.utc) - timedelta(days=2)
        db.commit()
    fresh = upload()
    assert client.get(expired).status_code == 404
    assert len(bucket.files) == 3
    assert client.get(comment, headers=other).content == png[1]
    assert client.get(saved, headers=other).content == client.get(fresh).content == png[1]
    assert client.delete(url).is_success
    assert not bucket.files


def test_archive_copy_stores_one_image_for_repeated_references(client, bucket, tmp_path):
    image = tmp_path / "flow.png"
    image.write_bytes(picture()[1][1])
    with SessionLocal() as db:
        doc = ArchiveDocument(library_id=1, source_key="test:copy", title="流程",
                              local_path=str(tmp_path / "draft.md"), imported_at=datetime.now(timezone.utc),
                              body_text="![图一](flow.png)\n![图二](flow.png)")
        db.add(doc)
        db.commit()
    params = dict(product="会员卡", name="流程", archive_id=doc.id)
    bucket.fail_at = 1
    assert client.post(FEAT + "/files", json=params).status_code == 503
    copied = client.post(FEAT + "/files", json=params).json()
    assert len(bucket.files) == 1
    ref = copied["current_prd"].split("](")[1].split(")")[0]
    assert copied["current_prd"].count(ref) == 2
    assert client.get(ref).content == image.read_bytes()


def test_figma_snapshot_is_read_by_visual_review_and_delivery_ocr(client, bucket, monkeypatch):
    url, feat = _new_prd(client)
    png = picture()[1][1]
    snapshot = dict(title="流程", version="v1", file_key="sample", node_id="2:1", source_url="fixture",
                    fetched_at=datetime.now(timezone.utc).isoformat(), image=png)
    monkeypatch.setattr(external_docs, "fetch_figma", lambda url: snapshot)
    imported = client.post(url + "/figma", json={"url": "fixture"})
    assert all(key not in imported.text for key in bucket.files)
    ref = imported.json()["url"]
    body = f"![图]({ref})"
    assert client.put(url, json={"current_prd": body}).is_success
    key, = feature_prd.referenced_images(1, feat["id"], body)
    doc = dict(feature_id=feat["id"], revision_id=1, name="流程", current_prd=body,
               designs=[dict(imported.json(), image_id=key)])
    review = dict(round_id=1, story_id=2, title="需求", description="", criteria="", documents=[doc], design="设计")
    monkeypatch.setattr(delivery_review, "approved_review", lambda *a, **kw: review)
    seen = []
    monkeypatch.setattr(external_docs, "ocr_image_bytes", lambda data: seen.append(data) or "文字")
    monkeypatch.setattr(visual_review.visual_engine, "analyze", lambda data, **kw: seen.append(data) or {"text": "图"})
    with SessionLocal() as db:
        row = db.query(visual_review.Reading).filter_by(feature_id=feat["id"]).one()
        assert visual_review.run_one(db, batch_filter=row.batch_id)
        job = GenerationJob(owner="admin", state={"delivery_review": {}})
        delivery_analysis.sources(db, job)
        assert job.state["delivery_ocr"][key] == "文字"
    assert seen == [png, png] and len(bucket.reads) == 2


def test_feedback_authorization_rollback_and_ticket_cascade(client, bucket):
    owner, other = member(), member()
    result = client.post(BASE, headers=owner, files=[picture()], data={"content": "建议"}).json()
    image_id = result["images"][0]["id"]
    assert result["images"] == [{"id": image_id, "media_type": "image/png"}]
    path = f"{BASE}/images/{image_id}"
    assert len(bucket.files) == 1
    assert client.get(path, headers=other).status_code == 404
    assert not bucket.reads
    assert client.get(path, headers=owner).content == client.get(path).content == picture()[1][1]
    with SessionLocal() as db:
        assert db.get(SupportImage, image_id).data == b""
        db.delete(db.get(SupportTicket, result["id"]))
        db.flush()
        db.rollback()
        assert len(bucket.files) == 1
        db.delete(db.get(SupportTicket, result["id"]))
        db.commit()
    assert not bucket.files


def test_rating_image_replacement_and_job_deletion(client, bucket):
    with SessionLocal() as db:
        job = jobs.create(db, "admin", "截图", "completed", [])
        db.commit()
    url = "/api/jobs/" + job.id
    photos = url + "/rating/images"
    first, second = client.put(photos, files=[picture(), picture("JPEG")]).json()["rating_images"]
    assert len(bucket.files) == 2
    assert client.get(f"{photos}/{first}", headers=member()).status_code == 404
    assert not bucket.reads
    assert client.get(f"{photos}/{second}").content == picture("JPEG")[1][1]
    with SessionLocal() as db:
        row = db.get(RatingImage, first)
        assert row.data == b"" and row.object_key in bucket.files
    before = bucket.files.copy()
    bucket.fail_at = bucket.writes + 2
    failed = client.put(photos, files=[picture(), picture()], data={"removed": first})
    assert failed.status_code == 503
    assert bucket.files == before
    assert client.get(f"{photos}/{first}").content == picture()[1][1]
    assert client.put(photos, data={"removed": first}).is_success
    assert row.object_key not in bucket.files and len(bucket.files) == 1
    version = client.get(url + "/deletion").json()["version"]
    assert client.request("DELETE", url, json={"version": version}).is_success
    assert not bucket.files


def test_legacy_images_stay_readable_with_remote_backend(client, bucket):
    url, feat = _new_prd(client)
    with SessionLocal() as db:
        owner = db.query(User).filter_by(username="admin").one()
        job = jobs.create(db, owner.username, "原任务", "completed", [])
        ticket = SupportTicket(author=owner, content="原工单")
        support = SupportImage(data=b"support", media_type="image/png")
        ticket.images = [support]
        db.add(ticket)
        db.flush()
        rating = RatingImage(job_id=job.id, data=b"rating", media_type="image/png")
        prd = FeaturePrdImage(id="a" * 32, feature_id=feat["id"], actor=owner.username, data=b"prd",
                              media_type="image/png", created_at=datetime.now(timezone.utc))
        db.add_all([rating, prd])
        db.commit()
    legacy = f"{url}/images/{prd.id}?library_id=1"
    assert client.get(legacy).content == b"prd"
    assert client.get(f"{BASE}/images/{support.id}").content == b"support"
    assert client.get(f"/api/jobs/{job.id}/rating/images/{rating.id}").content == b"rating"
    assert not bucket.reads and not bucket.writes
    ref = client.post(url + "/images?diagram=true", files={"file": picture()[1]}).json()["url"]
    assert client.put(url, json={"current_prd": f"![旧]({legacy})\n![新]({ref})"}).is_success
    assert client.get(legacy).content == b"prd"
    assert client.get(ref).content == picture()[1][1]
    assert len(bucket.reads) == 1
    assert client.delete(url).is_success and not bucket.files
    with SessionLocal() as db:
        db.delete(db.get(SupportTicket, ticket.id))
        db.delete(db.get(GenerationJob, job.id))
        db.commit()


def test_rating_access_rechecked_before_read_and_missing_object_unavailable(client, bucket):
    with SessionLocal() as db:
        job = jobs.create(db, "admin", "评审", "completed", [])
        db.commit()
    photos = f"/api/jobs/{job.id}/rating/images"
    image, = client.put(photos, files=[picture()]).json()["rating_images"]
    with SessionLocal() as db:
        job = db.get(GenerationJob, job.id)
        job.state = dict(job.state, delivery_review=dict(project_id=999999, story_id=1, round_id=1))
        db.commit()
        assert client.get(f"{photos}/{image}").status_code in (403, 404, 409)
        assert not bucket.reads
        job.state = dict(job.state, delivery_review=None)
        db.commit()
        bucket.files.clear()
        assert client.get(f"{photos}/{image}").status_code == 503
        db.delete(job)
        db.commit()


def test_visual_review_reports_unavailable_storage_before_analysis(client, bucket, monkeypatch):
    url, feat = _new_prd(client)
    ref = client.post(url + "/images", files={"file": picture()[1]}).json()["url"]
    assert client.put(url, json={"current_prd": f"![图]({ref})"}).is_success
    bucket.files.clear()
    calls = []
    monkeypatch.setattr(visual_review.visual_engine, "analyze", lambda *a, **kw: calls.append(a) or {})
    with SessionLocal() as db:
        row = db.query(visual_review.Reading).filter_by(feature_id=feat["id"]).one()
        assert visual_review.run_one(db, batch_filter=row.batch_id)
        assert not calls and row.status == "failed" and "存储" in row.message
