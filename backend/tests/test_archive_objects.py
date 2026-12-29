"""Archive reads via the existing authenticated endpoints, with synthetic objects."""
from datetime import datetime, timezone
from pathlib import Path

from app.ai_platform.records import Profile
from app.db import SessionLocal
from app.models import ArchiveDocument, User
from app.services import archive_knowledge as ak, object_storage, visual_review
from app.services.auth import create_token
from test_archive_reading import _docx, _png, _upload
from test_feature_specs import ARCHIVE, FEAT, client, isolate_features
from test_object_images import bucket


def test_archive_proxy_ocr_and_prd_copy_keep_original_identity_and_permissions(client, bucket, tmp_path, monkeypatch):
    raw = _png()
    md = tmp_path / "doc.md"
    md.write_text("![流程](./flow%20chart.png?size=1#fragment)")
    picture = tmp_path / "flow chart.png"
    picture.write_bytes(raw)
    with SessionLocal() as db:
        doc = ArchiveDocument(library_id=1, source_key="fixture:original", title="复核",
                              local_path=str(md), body_text=md.read_text(), imported_at=datetime.now(timezone.utc))
        user = User(username="feat_member", role="member", password_hash="unused")
        db.add_all([doc, user])
        db.flush()
        db.add(Profile(user_id=user.id, jobs=["PM"]))
        auth = {"Authorization": "Bearer " + create_token(user)}
        original = list(visual_review.resources(db, doc))
        assert len(original) == 1
        object_storage.sync_archive(db, doc)
        db.commit()
        path = f"{ARCHIVE}/{doc.id}"
        image = doc.object_manifest["flow chart.png"]
        assert bucket.files[doc.object_manifest[""]["key"]] == md.read_bytes()
        assert bucket.files[image["key"]] == raw
        assert list(visual_review.resources(db, doc)) == original
    picture.unlink()
    md.unlink()
    bucket.reads.clear()
    asset = original[0]["url"]
    assert client.get(asset, headers=auth).status_code == 403
    assert client.get(asset, headers={"Authorization": ""}).status_code in (401, 403)
    assert client.get(asset.replace("library_id=1", "library_id=999")).status_code == 404
    for ref in ("../flow chart.png", "%2e%2e/flow.png", "x\\file.png", "/etc/a.png",
                "doc.md", ":upload", "http://example.invalid/flow.png", "%00bad.png", "not-here.png"):
        assert client.get(path + "/asset", params={"ref": ref}).status_code in (400, 403, 404)
    assert not bucket.reads
    detail = client.get(path)
    assert detail.json()["local_images"][0]["exists"]
    assert image["key"] not in detail.text and "object_manifest" not in detail.text
    response = client.get(asset)
    assert response.content == raw
    assert response.headers["content-type"] == "image/png"
    assert response.headers["cache-control"] == "private, no-store"
    assert client.get(asset, headers={"Range": "bytes=1-4"}).content == raw[1:5]
    assert client.get(path + "/asset", params={"ref": "flow chart.png"}).content == raw
    seen = []
    monkeypatch.setattr(visual_review.visual_engine, "analyze", lambda data, **kw: seen.append(data) or {"text": "图"})
    with SessionLocal() as db:
        archived = db.get(ArchiveDocument, doc.id)
        assert list(visual_review.resources(db, archived)) == original
        reading = visual_review.enqueue(db, [archived], "admin")
        db.commit()
        assert visual_review.run_one(db, batch_filter=reading["batch"])
    assert seen == [raw]
    post = {"archive_id": doc.id, "product": "会员卡", "name": "复核"}
    picture.write_bytes(_png("blue"))
    bucket.files[image["key"]] = b"corrupt"
    assert client.get(asset).status_code == 503
    assert client.post(FEAT + "/files", json=post).status_code == 503
    bucket.files[image["key"]] = raw
    copied = client.post(FEAT + "/files", json=post).json()
    assert client.get(copied["current_prd"].split("](")[1][:-1]).content == raw


def test_uploaded_original_markdown_and_images_stored_together(client, bucket):
    data = _docx(_png())
    info = _upload(client, data, name="测试样例.docx")
    with SessionLocal() as db:
        doc = db.get(ArchiveDocument, info["doc_id"])
        manifest = doc.object_manifest
        assert bucket.files[manifest[":upload"]["key"]] == data
        assert bucket.files[manifest[""]["key"]] == Path(doc.local_path).read_bytes()
        name = ak.asset_name(ak.extract_local_images(doc)[0]["ref"])
        assert bucket.files[manifest[name]["key"]] == _png()
    assert client.get(f"{ARCHIVE}/{doc.id}/asset", params={"ref": ":upload"}).status_code == 403


def test_link_and_local_import_refresh_private_copy_and_rollback_failed_upload(client, bucket, tmp_path, monkeypatch):
    repo = tmp_path / "example"
    repo.mkdir()
    md = repo / "sample.md"
    md.write_text("![流程](flow.png)")
    picture = repo / "flow.png"
    picture.write_bytes(_png())
    with SessionLocal() as db:
        stats = ak.import_local_yuque(db, library_id=1, root_dir=tmp_path)
        assert stats["imported"] == 1
        doc = db.query(ArchiveDocument).filter_by(source_key="yuque:example:sample.md").one()
        asset = f"{ARCHIVE}/{doc.id}/asset?ref=flow.png"
        assert doc.object_manifest["flow.png"]
    writes = bucket.writes
    with SessionLocal() as db:
        assert ak.import_local_yuque(db, library_id=1, root_dir=tmp_path)["unchanged"] == 1
    assert bucket.writes == writes
    # The exporter may replace a picture without changing the Markdown or its timestamp.
    picture.write_bytes(_png("blue"))
    with SessionLocal() as db:
        assert ak.import_local_yuque(db, library_id=1, root_dir=tmp_path)["updated"] == 1
    picture.unlink()
    assert client.get(asset).content == _png("blue")
    md.write_text("新版\n![流程](flow.png)")
    with SessionLocal() as db:
        assert ak.import_local_yuque(db, library_id=1, root_dir=tmp_path)["updated"] == 1
        changed = db.get(ArchiveDocument, doc.id)
        assert bucket.files[changed.object_manifest[""]["key"]] == md.read_bytes()
    assert client.get(asset).content == _png("blue")
    links = ["https://www.yuque.com/test/sample/link1", "https://www.yuque.com/test/sample/link2"]
    monkeypatch.setattr(ak.ext, "fetch_yuque", lambda url, actor: {"title": "样例", "text": "规则"})
    bucket.fail_at = bucket.writes + 1
    result = client.post(ARCHIVE + "/import-links", json={"urls": links, "auto_promote": False}).json()
    assert (result["failed_count"], result["ok_count"]) == (1, 1)
    with SessionLocal() as db:
        assert not db.query(ArchiveDocument).filter_by(url=links[0]).first()
        assert db.query(ArchiveDocument).filter_by(url=links[1]).one().object_manifest[""]


def test_repaired_export_url_is_private_and_never_serves_arbitrary_binary(client, bucket, tmp_path):
    ref = "./img/abcdefghijklmnop/1234567890abcdef12345678-123456.bin"
    image = tmp_path / ref
    image.parent.mkdir(parents=True)
    raw = _png()
    image.write_bytes(raw)
    md = tmp_path / "doc.md"
    md.write_text(f"![归档]({ref})")
    with SessionLocal() as db:
        doc = ArchiveDocument(library_id=1, source_key="yuque:fixture", source_type="yuque", title="核对",
                              local_path=str(md), body_text=md.read_text(), imported_at=datetime.now(timezone.utc))
        db.add(doc)
        db.flush()
        object_storage.sync_archive(db, doc)
        db.commit()
        url = f"{ARCHIVE}/{doc.id}/asset"
        assert client.get(url, params={"ref": ref}).status_code == 403
        object_storage.recover_exported_png(db, doc, ref)
        db.commit()
        assert len(list(visual_review.resources(db, doc))) == 1
    image.write_bytes(b"untrusted replacement")
    response = client.get(url, params={"ref": ref})
    assert response.content == raw and response.headers["content-type"] == "image/png"
    assert response.headers["cache-control"].startswith("private")
    assert client.get(url, params={"ref": ref}, headers={"Authorization": ""}).status_code in (401, 403)
    assert client.get(url, params={"ref": ref.replace("123456.bin", "111111.bin")}).status_code == 403
    assert client.get(url, params={"ref": "../" + ref}).status_code == 403


def test_archive_image_requires_both_project_access_and_download_grant(client, bucket, tmp_path):
    from test_home_shelf import account

    headers, uid = account(client, "private_archive_qa", "QA")
    image = tmp_path / "flow.png"
    image.write_bytes(_png())
    md = tmp_path / "sample.md"
    md.write_text("![流程](flow.png)")
    with SessionLocal() as db:
        doc = ArchiveDocument(library_id=1, source_key="test:acl", title="流程", project="样例项目",
                              local_path=str(md), body_text=md.read_text(), imported_at=datetime.now(timezone.utc))
        db.add(doc)
        db.flush()
        object_storage.sync_archive(db, doc)
        db.commit()
        url = f"{ARCHIVE}/{doc.id}/asset?ref=flow.png"
    image.unlink()
    bucket.reads.clear()
    transfer = {"user_id": uid, "download": True, "export": False}
    project = {"library_id": 1, "project": "样例项目", "user_id": uid, "access": "read", "revision": 0}
    assert client.put("/api/platform/transfer", json=transfer).is_success
    assert client.get(url, headers=headers).status_code == 404
    assert client.put("/api/platform/transfer", json=dict(transfer, download=False)).is_success
    assert client.put("/api/enterprise/access/grant", json=project).is_success
    assert client.get(url, headers=headers).status_code == 403
    assert not bucket.reads
    copy = {"archive_id": doc.id, "product": "会员卡", "name": "流程"}
    assert client.post(FEAT + "/files", json=copy, headers=headers).status_code == 403
    linked = client.post(FEAT + "/files", json=copy).json()["current_prd"].split("](")[1][:-1]
    assert client.get(linked, headers=headers).status_code == 403
    assert client.put("/api/platform/transfer", json=transfer).is_success
    assert client.get(url, headers=headers).content == _png()
    old_link = url + "&token=" + headers["Authorization"].removeprefix("Bearer ")
    assert client.get(old_link, headers={"Authorization": ""}).status_code == 401
    assert client.get(linked, headers=headers).content == _png()
    assert client.put("/api/enterprise/access/grant", json=dict(project, access="none", revision=1)).is_success
    assert client.get(url, headers=headers).status_code == 404
