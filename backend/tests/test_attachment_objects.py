"""Exercise private S3 attachment reads with isolated users, cases and synthetic files."""
from pathlib import Path

import pytest

from app.api import cases
from app.config import settings
from app.db import SessionLocal
from app.models import Attachment, Profile, TestCase, User
from app.services import external_docs, knowledge
from app.services.auth import create_token
from test_core import client
from test_object_images import bucket
from test_step_files import create, upload
from test_support import member, picture


def test_private_file_access_and_range_after_case_binding(client, bucket):
    aid = upload(client)
    url = f"/api/attachments/{aid}"
    with SessionLocal() as db:
        att = db.get(Attachment, aid)
        assert att.object_key in bucket.files and not Path(att.stored_path).exists()
        pm = User(username="object_attachment_pm", password_hash="unused", role="member")
        db.add(pm)
        db.flush()
        db.add(Profile(user_id=pm.id, jobs=["PM"]))
        product = {"Authorization": "Bearer " + create_token(pm)}
        db.commit()
    qa = member(download=True)
    for path in (url, url + "/file", url + "/file?download=true"):
        assert client.get(path, headers={"Authorization": ""}).status_code == 401
        assert client.get(path, headers=product).status_code == 403
        assert client.get(path, headers=qa).status_code == 404
    assert not bucket.reads
    info = client.get(url).json()
    assert info == dict(id=aid, filename="条件说明.txt", mime="text/plain", size=7, preview="example")
    path = create(client, attachment_ids=[aid], steps=[{"step": "检查", "attachment_ids": [aid]}])
    assert client.get(path).json()["steps"][0]["attachment_ids"] == [aid]
    assert client.get(url + "/file", headers=product).status_code == 403
    file = client.get(url + "/file", headers=qa)
    assert file.content == b"example" and file.headers["content-disposition"].startswith("inline;")
    assert file.headers["x-content-type-options"] == "nosniff" and "no-store" in file.headers["cache-control"]
    partial = client.get(url + "/file", headers={**qa, "Range": "bytes=1-3"})
    assert partial.status_code == 206 and partial.content == b"xam"
    assert partial.headers["content-range"] == "bytes 1-3/7"
    assert client.get(url + "/file", headers={**qa, "Range": "bytes=99-"}).status_code == 416
    forced = client.get(url + "/file?download=true", headers=qa)
    assert forced.content == file.content and forced.headers["content-disposition"].startswith("attachment;")
    with SessionLocal() as db:
        db.get(TestCase, int(path.split("/")[-1])).status = "deleted"
        db.commit()
    bucket.reads.clear()
    assert client.get(url + "/file", headers=qa).status_code == 404
    assert not bucket.reads


def test_cloned_files_retain_independent_keys_and_permissions(client, bucket):
    aid = upload(client)
    cid = int(create(client).split("/")[-1])
    with SessionLocal() as db:
        src = db.get(Attachment, aid)
        cases._bind_attachments(db, db.get(TestCase, cid), [aid], src.uploaded_by, clone=True)
        db.commit()
        copy = db.query(Attachment).filter_by(case_id=cid).one()
        assert copy.stored_path == src.stored_path
        assert set(bucket.files) == {copy.object_key, src.object_key} and copy.object_key != src.object_key
    assert client.delete(f"/api/attachments/{aid}").is_success
    assert set(bucket.files) == {copy.object_key}
    assert client.get(f"/api/attachments/{copy.id}/file", headers=member(download=True)).content == b"example"
    assert client.delete(f"/api/attachments/{copy.id}").is_success
    assert not bucket.files


def test_external_source_markdown_and_image_index_without_local_files(client, bucket, monkeypatch):
    monkeypatch.setattr(knowledge.doc_parser, "ocr_image", lambda *_: "图片")
    with SessionLocal() as db:
        note = external_docs.save_source(db, "admin", source_type="zentao_story", title="示例需求",
                                         url="https://example.invalid/story", kind="prd", text="新规则")
        image = external_docs.save_source(db, "admin", source_type="zentao_file", title="示例插图",
                                          url="", kind="image", text="", data=picture()[1][1],
                                          filename="figure.png", mime="image/png")
        db.commit()
        assert not Path(note.stored_path).exists() and not Path(image.stored_path).exists()
        note.extracted_text = ""
        doc = knowledge._index_document(db, note, False, {})
        assert "新规则" in doc.parts[0].body and not doc.warning
        doc = knowledge._index_document(db, image, True, {})
        assert doc.visual and doc.parts[0].body == "图片" and not doc.warning
        db.commit()
    result = client.get(f"/api/attachments/{note.id}/file")
    assert result.content == "# 示例需求\n\n来源：https://example.invalid/story\n\n新规则".encode()
    assert result.headers["content-disposition"].startswith("attachment;")
    assert client.delete(f"/api/attachments/{note.id}").is_success
    assert client.delete(f"/api/attachments/{image.id}").is_success


def test_read_fails_closed_and_failed_upload_does_not_persist(client, bucket, monkeypatch):
    aid = upload(client, "read.txt")
    with SessionLocal() as db:
        att = db.get(Attachment, aid)
        old = Path(att.stored_path)
        old.parent.mkdir(parents=True, exist_ok=True)
        old.write_bytes(b"legacy")
        with monkeypatch.context() as disabled:
            disabled.setattr(settings, "OBJECT_STORAGE_BACKEND", "database")
            assert client.get(f"/api/attachments/{aid}/file").status_code == 503
            assert not bucket.reads
        assert client.get(f"/api/attachments/{aid}/file").content == b"example"
        bucket.files[att.object_key] = b"corrupt"
    assert client.get(f"/api/attachments/{aid}/file").status_code == 503
    folder = Path(settings.DATA_DIR) / "attachments"
    before = set(folder.rglob("*"))
    bucket.fail_at = bucket.writes + 1
    response = client.post("/api/attachments", files={"file": ("failed.txt", b"example", "text/plain")})
    assert response.status_code == 503
    with SessionLocal() as db:
        assert db.query(Attachment).filter_by(filename="failed.txt").first() is None
    assert set(folder.rglob("*")) == before
    assert client.delete(f"/api/attachments/{aid}").is_success


def test_legacy_files_stay_readable_before_migration_and_new_clones_use_s3(client, bucket, monkeypatch):
    with monkeypatch.context() as local:
        local.setattr(settings, "OBJECT_STORAGE_BACKEND", "database")
        aid = upload(client)
    url = f"/api/attachments/{aid}/file"
    assert client.get(url).content == b"example" and not bucket.reads
    cid = int(create(client).split("/")[-1])
    with SessionLocal() as db:
        src = db.get(Attachment, aid)
        cases._bind_attachments(db, db.get(TestCase, cid), [aid], src.uploaded_by, clone=True)
        db.commit()
        copy = db.query(Attachment).filter_by(case_id=cid).one()
        assert copy.object_key in bucket.files and not src.object_key
    assert client.delete(f"/api/attachments/{copy.id}").is_success
    assert not bucket.files and client.get(url).content == b"example"
    assert client.delete(f"/api/attachments/{aid}").is_success


@pytest.mark.parametrize("header, status", [("", 200), ("bytes=0-1", 206), ("bytes=500-", 416)])
def test_temporary_response_removed_even_for_invalid_ranges(header, status):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.services.object_response import private_file_response

    app = FastAPI()
    seen = []

    @app.get("/file")
    def file():
        response = private_file_response(b"example", media_type="text/plain", headers={})
        seen.append(Path(response.path))
        assert seen[-1].stat().st_mode & 0o077 == 0
        return response

    with TestClient(app) as c:
        assert c.get("/file", headers={"Range": header} if header else {}).status_code == status
        assert not seen[-1].exists()
