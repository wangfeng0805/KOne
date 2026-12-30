"""Isolated report metadata and synthetic ZIPs. No requests leave MockTransport."""
import hashlib
import io
import json
import zipfile
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import settings
from app.db import get_db
from app.models import Operation, Profile, TransferGrant, User
from app.services import external_docs
from app.services.auth import current_user
from test_execution_center import batch, client, isolate_testing_governance
from test_execution_reports import draft, finish, sign

ROOT = "/api/execution/reports/8/archive"
FOLDER = {"name": "演练库 / 回归", "token": "fldTestFolder"}
SETTINGS = json.dumps({"2": FOLDER})
AUTH = "/oauth/v3/token"
UPLOAD = "/open-apis/drive/v1/files/upload_all"
DOWNLOAD = "/open-apis/drive/v1/files/boxTestFile/download"


def test_archive_is_disabled_by_default():
    assert getattr(settings, "FEISHU_REPORT_ARCHIVE_ENABLED", None) is False


@pytest.fixture
def archive(monkeypatch):
    from app.services import report_archive as ra

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Session = sessionmaker(engine, expire_on_commit=False)
    for model in (Profile, TransferGrant, Operation, ra.ReportArchive):
        model.__table__.create(engine)
    with Session() as db:
        db.add_all([Profile(user_id=3, jobs=["QA"]), TransferGrant(user_id=3, export=True, download=True)])
        db.commit()

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as package:
        package.writestr("report.txt", "Synthetic v2")
    user = User(id=3, username="tester", role="member")
    report = SimpleNamespace(id=8, library_id=2, revision=4, version="v2", status="signed", owner_id=3,
                             name="Synthetic private title")
    a = SimpleNamespace(report=report, user=user, session=Session, ra=ra, calls=[], data=buf.getvalue(),
                        packaged=0, fault=None, downloaded=buf.getvalue(), scopes=[])

    def get_report(db, user, report_id, *, lock=False):
        if report_id != report.id or report.owner_id != user.id:
            raise HTTPException(404, "报告不存在")
        return report

    def package(db, user, current):
        assert current == report and current.owner_id == user.id
        a.packaged += 1
        return a.data

    def handler(req):
        assert req.url.scheme == "https" and not req.url.query
        a.calls.append(req.url.path)
        if "authorization" not in req.headers:
            assert req.url.path == AUTH
            assert req.url.host == "accounts.feishu.cn" and req.method == "POST"
            params = json.loads(req.content)
            scope = params.pop("scope")
            assert params == dict(grant_type="client_credentials", client_id="dummy", client_secret="secret")
            a.scopes.append(set(scope.split()))
            if a.fault == "auth":
                return httpx.Response(200, json={"code": 1, "msg": "secret"})
            return httpx.Response(200, json={"code": 0, "access_token": "test-access", "token_type": "Bearer",
                                             "scope": scope if a.fault != "scope" else "drive:file:download"})
        assert req.url.host == "open.feishu.cn"
        assert req.headers["authorization"] == "Bearer test-access"
        if req.url.path == UPLOAD:
            assert req.method == "POST"
            assert b'parent_type"\r\n\r\nexplorer' in req.content
            assert b'parent_node"\r\n\r\nfldTestFolder' in req.content
            assert str(len(a.data)).encode() in req.content and a.data in req.content
            assert b"private title" not in req.content
            with Session() as db:
                row = db.get(ra.ReportArchive, (8, 4))
                assert row.status == "uploading" and row.filename.encode() in req.content
            if a.fault == "timeout":
                raise httpx.ReadTimeout("secret")
            if a.fault == "redirect":
                return httpx.Response(307, headers={"location": "https://invalid.example/"})
            if a.fault == "bad":
                return httpx.Response(200, json={"code": 0, "data": {"file_token": "../other"}})
            if a.fault == "forbidden":
                return httpx.Response(403, json={"code": 1061004, "msg": "secret"})
            return httpx.Response(200, json={"code": 0, "data": {"file_token": "boxTestFile"}})
        assert req.url.path == DOWNLOAD and req.method == "GET"
        with Session() as db:
            assert db.get(ra.ReportArchive, (8, 4)).file_token == "boxTestFile"
        return httpx.Response(403 if a.fault == "download" else 200, content=a.downloaded)

    monkeypatch.setattr(external_docs, "_transport", httpx.MockTransport(handler))
    monkeypatch.setattr(ra.er, "get_report", get_report)
    monkeypatch.setattr(ra.er, "package", package)
    monkeypatch.setattr(settings, "FEISHU_APP_ID", "dummy")
    monkeypatch.setattr(settings, "FEISHU_APP_SECRET", "secret")
    monkeypatch.setattr(settings, "FEISHU_REPORT_ARCHIVE_ENABLED", True)
    monkeypatch.setattr(settings, "FEISHU_REPORT_FOLDERS", SETTINGS)
    app = FastAPI()
    app.include_router(ra.router)

    def get_session():
        with Session() as db:
            yield db

    app.dependency_overrides[get_db] = get_session
    app.dependency_overrides[current_user] = lambda: user
    with TestClient(app) as client:
        a.client = client
        a.start = client.get(ROOT).json()
        a.confirm = dict(confirmed=True, version="v2", revision=4, destination=a.start["destination"])
        yield a
    engine.dispose()


def test_signed_owner_uploads_once_and_can_verify_again(archive):
    a = archive
    assert a.start["status"] == "ready" and a.start["folder"] == FOLDER["name"]
    assert not a.calls and a.packaged == 0
    response = a.client.post(ROOT, json=a.confirm)
    assert response.status_code == 200
    receipt = response.json()
    assert receipt["status"] == "verified" and receipt["verified_at"]
    assert receipt["sha256"] == hashlib.sha256(a.data).hexdigest()
    assert receipt["size"] == len(a.data)
    assert receipt["version"] == "v2" and receipt["revision"] == 4
    assert all(word not in response.text for word in ("secret", "test-access", "boxTestFile", "fldTestFolder"))
    assert a.client.get(ROOT).json() == a.client.post(ROOT, json=a.confirm).json() == receipt
    assert a.calls == [AUTH, UPLOAD, DOWNLOAD] and a.packaged == 1
    assert a.client.post(ROOT + "/verify", json=a.confirm).json()["status"] == "verified"
    assert a.calls == [AUTH, UPLOAD, DOWNLOAD, AUTH, DOWNLOAD]
    assert a.scopes == [{"drive:file:upload", "drive:file:download"}, {"drive:file:download"}]
    with a.session() as db:
        logs = db.query(Operation).all()
        assert logs and all(row.actor == "tester" and "private" not in row.target + row.detail for row in logs)


@pytest.mark.parametrize("key,value", [
    ("FEISHU_REPORT_ARCHIVE_ENABLED", False), ("FEISHU_APP_SECRET", ""),
    ("FEISHU_REPORT_FOLDERS", "{"), ("FEISHU_REPORT_FOLDERS", json.dumps({"1": FOLDER})),
    ("FEISHU_REPORT_FOLDERS", json.dumps({"2": dict(FOLDER, token="../other")})),
])
def test_no_authorized_destination_stays_local(archive, monkeypatch, key, value):
    a = archive
    monkeypatch.setattr(settings, key, value)
    assert a.client.get(ROOT).json()["status"] == "disabled"
    assert a.client.post(ROOT, json=a.confirm).status_code == 503
    assert not a.calls and not a.packaged


def test_confirmation_pins_report_and_folder(archive, monkeypatch):
    a = archive
    for change in ({"confirmed": 1}, {"confirmed": False}, {"confirmed": "true"}, {"file_token": "other"}):
        assert a.client.post(ROOT, json={**a.confirm, **change}).status_code == 422
    for change in ({"revision": 3}, {"version": "v1"}):
        assert a.client.post(ROOT, json={**a.confirm, **change}).status_code == 409
    monkeypatch.setattr(settings, "FEISHU_REPORT_FOLDERS", json.dumps({"2": dict(FOLDER, token="fldOther")}))
    assert a.client.post(ROOT, json=a.confirm).status_code == 409
    assert not a.calls and not a.packaged


def test_scope_is_rechecked_before_every_action(archive):
    a = archive

    def denied(status):
        assert a.client.get(ROOT).status_code == status
        for path in (ROOT, ROOT + "/verify"):
            assert a.client.post(path, json=a.confirm).status_code == status

    a.report.status = "draft"
    denied(409)
    a.report.status = "signed"
    a.report.owner_id = 2
    denied(404)
    a.report.owner_id = 3
    with a.session() as db:
        db.get(TransferGrant, 3).export = False
        db.commit()
    denied(403)
    with a.session() as db:
        db.get(TransferGrant, 3).export = True
        db.get(Profile, 3).jobs = ["DEV"]
        db.commit()
    denied(403)
    assert not a.calls and not a.packaged


def test_large_package_stays_local(archive):
    a = archive
    a.data = b"X" * (20 * 1024 * 1024 + 1)
    assert a.client.post(ROOT, json=a.confirm).status_code == 413
    assert not a.calls


@pytest.mark.parametrize("fault", ["timeout", "redirect", "bad"])
def test_unknown_receipt_never_reposts(archive, fault):
    a = archive
    a.fault = fault
    response = a.client.post(ROOT, json=a.confirm)
    assert response.status_code == 502 and "secret" not in response.text
    assert a.client.get(ROOT).json()["status"] == "unknown"
    for path in (ROOT, ROOT + "/verify"):
        assert a.client.post(path, json=a.confirm).status_code == 409
    assert a.calls == [AUTH, UPLOAD]


@pytest.mark.parametrize("fault", ["auth", "scope", "forbidden"])
def test_explicit_denial_allows_manual_retry(archive, fault):
    a = archive
    a.fault = fault
    response = a.client.post(ROOT, json=a.confirm)
    assert response.status_code == 502 and "secret" not in response.text
    assert a.calls.count(UPLOAD) == int(fault == "forbidden")
    a.fault = None
    assert a.client.post(ROOT, json=a.confirm).json()["status"] == "verified"


def test_readback_errors_preserve_receipt_and_never_reupload(archive):
    a = archive
    a.fault = "download"
    assert a.client.post(ROOT, json=a.confirm).status_code == 502
    assert a.client.get(ROOT).json()["status"] == "unverified"
    a.fault = None
    a.downloaded = b"x" * len(a.data)
    assert a.client.post(ROOT + "/verify", json=a.confirm).status_code == 409
    assert a.client.get(ROOT).json()["status"] == "mismatch"
    assert a.client.post(ROOT, json=a.confirm).status_code == 409
    a.downloaded = a.data
    assert a.client.post(ROOT + "/verify", json=a.confirm).json()["status"] == "verified"
    assert a.calls.count(UPLOAD) == 1


def test_revoke_screenshot_permission_blocks_receipts_and_rechecks(archive):
    a = archive
    assert a.client.post(ROOT, json=a.confirm).json()["status"] == "verified"
    with a.session() as db:
        db.get(TransferGrant, 3).download = False
        db.commit()
    assert a.client.get(ROOT).status_code == 403
    for path in (ROOT, ROOT + "/verify"):
        assert a.client.post(path, json=a.confirm).status_code == 403
    assert a.calls == [AUTH, UPLOAD, DOWNLOAD]


def test_disabled_or_changed_destination_never_reuses_old_token(archive, monkeypatch):
    a = archive
    receipt = a.client.post(ROOT, json=a.confirm).json()
    monkeypatch.setattr(settings, "FEISHU_REPORT_FOLDERS", json.dumps({"2": dict(FOLDER, token="fldOther")}))
    saved = a.client.get(ROOT).json()
    assert saved["status"] == "verified" and saved["sha256"] == receipt["sha256"]
    assert not saved["can_verify"]
    for path in (ROOT, ROOT + "/verify"):
        assert a.client.post(path, json=a.confirm).status_code == 409
    monkeypatch.setattr(settings, "FEISHU_REPORT_ARCHIVE_ENABLED", False)
    assert not a.client.get(ROOT).json()["can_verify"]
    assert a.client.post(ROOT + "/verify", json=a.confirm).status_code == 503
    assert a.calls == [AUTH, UPLOAD, DOWNLOAD]


def test_stalled_submission_cannot_be_replayed(archive):
    a = archive
    a.fault = "timeout"
    assert a.client.post(ROOT, json=a.confirm).status_code == 502
    with a.session() as db:
        row = db.get(a.ra.ReportArchive, (8, 4))
        row.status, row.requested_at = "uploading", 0
        db.commit()
    assert a.client.get(ROOT).json()["status"] == "unknown"
    assert a.client.post(ROOT, json=a.confirm).status_code == 409
    assert a.calls == [AUTH, UPLOAD]


def test_readback_rejects_trailing_bytes(archive):
    a = archive
    a.downloaded += b"appended"
    assert a.client.post(ROOT, json=a.confirm).status_code == 409
    assert a.client.get(ROOT).json()["status"] == "mismatch"


def test_concurrent_drive_requests_do_not_send(archive):
    a = archive
    with a.ra._drive_lock:
        assert a.client.post(ROOT, json=a.confirm).status_code == 429
    assert not a.calls


def test_signed_zip_is_the_only_upload_in_the_real_execution_flow(client, batch, monkeypatch):
    calls = []

    def handler(request):
        calls.append(request.url.path)
        if request.url.path == AUTH:
            return httpx.Response(200, json=dict(code=0, access_token="example", token_type="Bearer",
                                                scope="drive:file:download drive:file:upload"))
        if request.url.path == UPLOAD:
            assert package in request.content
            return httpx.Response(200, json=dict(code=0, data=dict(file_token="boxTestFile")))
        assert request.url.path == DOWNLOAD
        return httpx.Response(200, content=package)

    monkeypatch.setattr(external_docs, "_transport", httpx.MockTransport(handler))
    finish(client, batch)
    report = draft(client, batch)
    path = f"/api/execution/reports/{report['id']}"
    assert client.get(path + "/archive").status_code == 409
    signed = sign(client, report)
    assert client.get(path + "/archive").json()["status"] == "disabled"
    package = client.get(path + "/package").content
    with zipfile.ZipFile(io.BytesIO(package)) as zipped:
        assert "report.json" in zipped.namelist() and any(p.endswith(".png") for p in zipped.namelist())
        assert json.loads(zipped.read("report.json"))["snapshot"]["metrics"] == signed["snapshot"]["metrics"]
    monkeypatch.setattr(settings, "FEISHU_APP_ID", "dummy")
    monkeypatch.setattr(settings, "FEISHU_APP_SECRET", "secret")
    monkeypatch.setattr(settings, "FEISHU_REPORT_ARCHIVE_ENABLED", True)
    monkeypatch.setattr(settings, "FEISHU_REPORT_FOLDERS", json.dumps({"1": FOLDER}))
    target = client.get(path + "/archive").json()
    assert target["status"] == "ready" and not calls
    confirmation = dict(revision=signed["revision"], version=signed["version"], confirmed=True,
                        destination=target["destination"])
    receipt = client.post(path + "/archive", json=confirmation).json()
    assert receipt["status"] == "verified" and receipt["sha256"] == hashlib.sha256(package).hexdigest()
    assert client.get(path + "/archive").json() == receipt
    assert calls == [AUTH, UPLOAD, DOWNLOAD]


@pytest.fixture
def snapshot(client, batch):
    from datetime import datetime
    from app.db import SessionLocal
    from app.services import execution_center as ec

    finish(client, batch)
    finish(client, batch, 1)
    with SessionLocal() as db:
        owner = db.get(User, db.get(ec.ExecutionBatch, batch["id"]).owner_id)
        run = db.get(ec.ExecutionRun, batch["runs"][0]["id"])
        attempt = ec.detail(db, run)
        attempt.update(token_hash="private-do-not-copy", steps=[dict(step="密码=hidden-value", expected="可继续",
                                                                    files=["private-do-not-copy"])])
        row = dict(case_id=run.case_id, case_title="转赠", case_revision=run.case_revision,
                   product=run.product, module_name=run.module_name, result="passed", run_id=run.id, attempts=[attempt])
        scope = dict(plan_id=batch["plan_id"], plan_name="测试计划", version="V1", environment="UAT",
                     customer=batch["customer"], project=batch["project"], batches=[dict(id=batch["id"], name=batch["name"])],
                     metrics=batch["metrics"], risks=["遗漏步骤"], decision="hold", rows=[row])
        report = SimpleNamespace(id=6, revision=2, name="转赠 <script>alert(1)</script>", owner_id=owner.id,
                                 library_id=1, version="V1", signed_by="tester", decision="hold", status="signed",
                                 signed_at=datetime(2026, 1, 1, 12, 30), residual_risk="继续观察", snapshot=scope)
        image = db.query(ec.ExecutionImage).filter_by(run_id=run.id).one()
        other = db.query(ec.ExecutionImage).filter_by(run_id=batch["runs"][1]["id"]).one()
        yield SimpleNamespace(db=db, user=owner, report=report, image=image, other=other, attempt=attempt,
                              args=(db, owner, report))


def test_package_is_reproducible_offline_escaped_and_minimal(snapshot):
    from app.services import execution_report_export as export
    a = snapshot
    package = export.build_package(*a.args)
    assert package == export.build_package(*a.args)
    with zipfile.ZipFile(io.BytesIO(package)) as z:
        paths = [p for p in z.namelist() if p.endswith(".png")]
        assert len(paths) == 1 and paths[0].startswith("images/")
        assert z.read(paths[0]) == a.image.data
        text, html = z.read("report.json").decode(), z.read("report.html").decode()
        assert json.loads(text)["snapshot"]["rows"][0]["case_id"] == a.attempt["case_id"]
        assert "Content-Security-Policy" in html and "@media print" in html
        assert "<script>" not in html and "&lt;script&gt;" in html and "继续观察" in html
        assert paths[0] in html and paths[0] in text
        assert not any(s in text + html for s in ("token_hash", "private-do-not-copy", "hidden-value", "/api/"))
    assert a.attempt["evidence"][0]["image"].startswith("/api/")
    assert f'结论依据　执行 #{a.attempt["id"]}' in html and "2026-01-01 12:30:00 UTC" in html


@pytest.mark.parametrize("fault", ["account", "library", "environment", "run", "image", "url", "missing", "damaged", "appended", "retest"])
def test_package_refuses_foreign_or_corrupt_evidence(snapshot, fault):
    from app.services import execution_report_export as export
    a = snapshot
    if fault == "account":
        a.report.owner_id += 1
    elif fault == "library":
        a.report.library_id += 1
    elif fault == "environment":
        a.report.snapshot["environment"] = "different"
    elif fault == "run":
        a.attempt["id"] = a.other.run_id
        a.attempt["evidence"] = []
    elif fault == "image":
        a.attempt["evidence"][0]["image"] = f"/api/execution/runs/{a.attempt['id']}/images/{a.other.id}"
    elif fault == "retest":
        a.attempt["retests"] = [dict(id=a.other.run_id, version="V1")]
    elif fault == "appended":
        a.image.data += b"unexpected"
        a.db.flush()
    elif fault == "url":
        a.attempt["evidence"][0]["image"] = "https://invalid.example/photo"
    elif fault == "missing":
        a.db.delete(a.image)
        a.db.flush()
    else:
        a.image.data = b"damaged"
        a.db.flush()
    with pytest.raises(HTTPException) as error:
        export.build_package(*a.args)
    assert error.value.status_code in (404, 409, 503)


def test_package_validates_object_storage_and_limits_total_size(snapshot, monkeypatch):
    from app.services import execution_report_export as export, object_storage
    from test_object_images import Bucket
    a, bucket = snapshot, Bucket()
    monkeypatch.setattr(settings, "OBJECT_STORAGE_BACKEND", "s3")
    monkeypatch.setattr(settings, "OBJECT_STORAGE_BUCKET", "mock")
    monkeypatch.setattr(object_storage, "_client", lambda: bucket)
    expected = export.build_package(*a.args)
    key = "kone/v1/execution/0123456789abcdef0123456789abcdef-" + hashlib.sha256(a.image.data).hexdigest()
    bucket.files[key] = a.image.data
    a.image.object_key, a.image.data = key, None
    a.db.flush()
    assert export.build_package(*a.args) == expected and bucket.reads == [key]
    bucket.files[key] = b"broken"
    with pytest.raises(HTTPException) as unavailable:
        export.build_package(*a.args)
    assert unavailable.value.status_code == 503
    monkeypatch.setattr(export, "MAX_PACKAGE_BYTES", 10)
    with pytest.raises(HTTPException) as too_large:
        export.build_package(*a.args)
    assert too_large.value.status_code == 413
