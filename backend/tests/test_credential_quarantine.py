"""Isolation of historical snapshots. Only synthetic configurations are used here."""
from types import SimpleNamespace as NS

import pytest
from fastapi import HTTPException

from app.ai_platform import pool
from app.db import SessionLocal
from app.models import Attachment, CaseHistory, TestCase, UserRequirement
from app.services import advice, jobs, matrix, source_reading
from test_core import client

VALUE = "demo~" + "Abc1234" * 5
IDENT = "12345678-abcd-4def-b0ab-123456789012"
SOURCE = f"| Client Secret (expires) | 2030-01-01 |\n| Value | {VALUE} |\n| Application (client) ID | {IDENT} |"


@pytest.fixture(scope="module")
def legacy(client, tmp_path_factory):
    path = tmp_path_factory.mktemp("legacy") / "source.md"
    path.write_text(SOURCE)
    with SessionLocal() as db:
        lib = client.get("/api/libraries").json()[0]["id"]
        case = TestCase(library_id=lib, title="旧配置隔离测试", precondition=f"Client ID: {IDENT}",
                        source="ai", steps=[{"step": "核对标识", "expected": IDENT}])
        db.add(case)
        db.flush()
        db.add(CaseHistory(case_id=case.id, revision=1,
                           snapshot=dict(precondition=case.precondition, steps=case.steps)))
        doc = Attachment(uploaded_by="admin", source_type="zentao_story", filename=path.name,
                         stored_path=str(path), extracted_text=SOURCE, case_id=case.id)
        db.add(doc)
        db.add(UserRequirement(library_id=lib, external="9920201", title="旧配置", url="",
                               description=SOURCE, acceptance=f"原文回显 {VALUE}"))
        db.flush()
        job = jobs.create(db, "admin", "旧矩阵", "completed", [])
        jobs.append(job, "旧稿", [{"type": "text", "nested": [{"source": f"第 14 行 | Value | {VALUE} |"}]}])
        db.commit()
        yield NS(lib=lib, aid=doc.id, cid=case.id, jid=job.id, title=case.title)
        db.delete(job)
        db.delete(case)
        db.delete(db.get(UserRequirement, (lib, "9920201")))
        db.commit()


@pytest.mark.parametrize("suffix", ["", "/file"])
def test_restricted_attachment_cannot_be_previewed_or_downloaded(client, legacy, suffix):
    response = client.get(f"/api/attachments/{legacy.aid}{suffix}")
    assert response.status_code == 409
    assert "重新" in response.text and VALUE not in response.text


def test_restricted_legacy_matrix_and_draft_cannot_be_reopened(client, legacy):
    response = client.get(f"/api/jobs/{legacy.jid}")
    assert response.status_code == 409
    assert VALUE not in response.text
    with SessionLocal() as db, pytest.raises(HTTPException) as e:
        jobs.load(db, "another", legacy.jid)
    assert e.value.status_code == 404


def test_snapshot_cannot_be_sent_for_analysis_or_reused(client, legacy):
    with SessionLocal() as db:
        for call in (lambda: jobs.verify_files(db, "admin", [legacy.aid]),
                     lambda: source_reading.read_attachment(db, db.get(Attachment, legacy.aid)),
                     lambda: matrix.check_reference(db, NS(state={"library_id": legacy.lib}),
                                                    {"id": legacy.cid, "revision": 1})):
            with pytest.raises(HTTPException) as e:
                call()
            assert e.value.status_code == 409
        with pytest.raises(HTTPException) as e:
            jobs.verify_files(db, "someone", [legacy.aid])
        assert e.value.status_code == 403


def test_old_case_does_not_enter_suggestions(legacy, monkeypatch):
    with SessionLocal() as db:
        monkeypatch.setattr(advice.cases, "search", lambda *a, **k: [])
        assert advice.compare(db, legacy.lib, {"title": legacy.title}) == []


def test_export_rejected_and_history_safe(client, legacy):
    for suffix in ("", "/history"):
        result = client.get(f"/api/cases/{legacy.cid}{suffix}")
        assert result.status_code == 200
        assert IDENT not in result.text and "脱敏" in result.text
    response = client.get(f"/api/cases/export?library_id={legacy.lib}&ids={legacy.cid}")
    assert response.status_code == 409 and VALUE not in response.text and str(legacy.cid) in response.text
    with SessionLocal() as db:
        assert db.get(TestCase, legacy.cid).steps[0]["expected"] == IDENT
        assert db.get(Attachment, legacy.aid).extracted_text == SOURCE


def test_imported_body_hidden_without_overwriting_original(legacy):
    with SessionLocal() as db:
        key = "req:9920201"
        view = pool.collect(db, "admin", legacy.lib, key)[key]
        assert VALUE not in str(view) and IDENT not in str(view)
        assert db.get(UserRequirement, (legacy.lib, "9920201")).description == SOURCE


def test_ordinary_business_uuid_and_redacted_snapshots_are_not_quarantined(client):
    with SessionLocal() as db:
        doc = Attachment(uploaded_by="admin", source_type="zentao_story", filename="demo.md",
                         stored_path="demo", extracted_text=f"订单号 {IDENT}\nClient Secret: 【已脱敏密钥1】")
        db.add(doc)
        db.flush()
        assert jobs.verify_files(db, "admin", [doc.id]) == [doc]
        assert source_reading.read_attachment(db, doc).text == doc.extracted_text


def test_legacy_case_cannot_seed_execution_or_search_index(client, legacy):
    from app.services import cases, test_plans
    from app.models import case_search_values
    with SessionLocal() as db:
        case = db.get(TestCase, legacy.cid)
        with pytest.raises(HTTPException) as e:
            test_plans._snapshot(NS(project="", customer="", environment=""), case, None)
        assert e.value.status_code == 409
        cases.sync_index(db, [case.id])
        values = [row[0] for row in db.query(case_search_values.c.value).filter_by(case_id=case.id)]
        assert values and IDENT not in str(values)
        assert IDENT not in str(cases.search(db, legacy.title, {}, mode="exact"))
        assert IDENT not in str(cases.search(db, legacy.title, {}, mode="keyword"))
        assert case.steps[0]["expected"] == IDENT
        cases.index.remove(case.id)


def test_credentials_in_recovered_tail_are_not_returned(client, tmp_path):
    from test_source_reading import save
    with SessionLocal() as db:
        path = tmp_path / "tail.txt"
        path.write_text("描述" * 120000 + "\n" + SOURCE)
        doc = save(db, path)
        assert VALUE not in doc.extracted_text
        with pytest.raises(HTTPException) as exc:
            source_reading.read_attachment(db, doc)
        assert exc.value.status_code == 409


def test_legacy_case_provenance_does_not_bypass_job_check(client, legacy):
    from app.models import DraftReceipt
    with SessionLocal() as db:
        job = jobs.create(db, "admin", "历史引文任务", "completed", [])
        job.state.update(library_id=legacy.lib)
        jobs.append(job, "历史记录", [
            dict(type="coverage", items=[dict(id="T01", point="配置", action="新增", source=SOURCE)]),
            dict(type="case_drafts", items=[dict(draft_id="d01", point_ids=["T01"])]),
        ])
        db.flush()
        receipt = DraftReceipt(draft_id="d01", job_id=job.id, case_id=legacy.cid)
        db.add(receipt)
        db.commit()
        try:
            result = client.get(f"/api/cases/{legacy.cid}/trace")
            assert result.status_code == 200 and result.json() == []
        finally:
            db.delete(receipt)
            db.flush()
            db.delete(job)
            db.commit()


def test_undo_preview_sanitized_and_cannot_restore_legacy_material(legacy):
    from app.services import undo
    with SessionLocal() as db:
        batch = NS(undo_id=None, operation_id=123, changes=[dict(
            id=legacy.cid, title=legacy.title, revision=1, before=dict(precondition=SOURCE),
            after=dict(precondition=db.get(TestCase, legacy.cid).precondition))])
        view, = undo.preview(db, batch)
        assert view["state"] == "conflict"
        assert VALUE not in str(view) and IDENT not in str(view)
        with pytest.raises(HTTPException) as exc:
            undo.apply(db, NS(username="admin"), batch, None)
        assert exc.value.status_code == 409


def test_history_uses_same_case_aliases_when_label_was_omitted(client, legacy):
    with SessionLocal() as db:
        entry = CaseHistory(case_id=legacy.cid, revision=0, snapshot={"precondition": f"核对 {IDENT}"})
        db.add(entry)
        db.commit()
        try:
            history = client.get(f"/api/cases/{legacy.cid}/history")
            assert history.is_success and IDENT not in history.text
        finally:
            db.delete(entry)
            db.commit()


@pytest.mark.parametrize("sensitive", [True, False])
def test_authorized_download_and_cloning_also_check_the_tail(client, tmp_path, sensitive):
    from app.api.cases import _bind_attachments
    from test_source_reading import save
    with SessionLocal() as db:
        path = tmp_path / "full.txt"
        path.write_text("描述" * 120000 + "\n" + (SOURCE if sensitive else "本次测试不含配置"))
        doc = save(db, path, owner="admin")
        db.commit()
        try:
            result = client.get(f"/api/attachments/{doc.id}/file")
            assert result.status_code == (409 if sensitive else 200)
            assert VALUE not in result.text
            if sensitive:
                case = TestCase(library_id=client.get("/api/libraries").json()[0]["id"], title="复用", steps=[])
                db.add(case)
                db.flush()
                with pytest.raises(HTTPException) as exc:
                    _bind_attachments(db, case, [doc.id], "admin", clone=True)
                assert exc.value.status_code == 409
                db.rollback()
        finally:
            db.delete(doc)
            db.commit()


def test_pool_filters_configuration_urls_and_echoes(legacy):
    with SessionLocal() as db:
        row = db.get(UserRequirement, (legacy.lib, "9920201"))
        row.external_links = {"other": [f"https://example.invalid/doc?key={IDENT}",
                                       "https://example.invalid/doc?client%5Fsecret=demo-only",
                                       "https://example.invalid/guide"]}
        row.url = "https://example.invalid/story?client_secret=demo-only"
        db.flush()
        key = "req:9920201"
        view = pool.collect(db, "admin", legacy.lib, key)[key]
        assert view["story_url"] == ""
        assert view["external_links"]["other"] == ["https://example.invalid/guide"]


def test_download_permission_checked_before_scanning_full_body(legacy, monkeypatch):
    from app.api import cases as api
    from app.models import User
    def denied(*_):
        raise HTTPException(403, "下载未授权")
    with SessionLocal() as db, pytest.raises(HTTPException) as error:
        monkeypatch.setattr(api, "check_transfer", denied)
        api.download(legacy.aid, db=db, user=db.query(User).filter_by(username="admin").one())
    assert error.value.status_code == 403


def test_import_skips_link_instead_of_storing_a_rewritten_target(legacy):
    with SessionLocal() as db:
        pool.import_zentao_records(db, legacy.lib, [dict(id="9920202", title="链接测试",
            description=SOURCE, url=f"https://example.invalid/story?ref={IDENT}",
            other_links=["https://example.invalid/a?client_secret=demo-only", "https://example.invalid/b"])])
        row = db.get(UserRequirement, (legacy.lib, "9920202"))
        try:
            assert row.url == "" and row.external_links["other"] == ["https://example.invalid/b"]
        finally:
            db.delete(row)
            db.commit()


def test_quarantined_legacy_job_can_be_deleted_without_leaking_credentials(client, legacy):
    from app.models import DraftReceipt, User
    from app.services.auth import create_token
    from test_core import add_tester

    with SessionLocal() as db:
        job = jobs.create(db, "admin", f"旧任务 Client Secret: {VALUE}", "completed", [legacy.aid])
        job.state["input_version"] = 1
        jobs.append(job, "旧稿", [{"type": "text", "nested": [{"source": f"第 14 行 | Value | {VALUE} |"}]}])
        db.flush()
        db.add(DraftReceipt(job_id=job.id, draft_id="legacy-d1", case_id=legacy.cid))
        other = db.query(User).filter_by(username="quarantine_other").first()
        if not other:
            other = User(username="quarantine_other", password_hash="unused")
            add_tester(db, other)
            db.flush()
        other_auth = {"Authorization": "Bearer " + create_token(other)}
        db.commit()
        url = f"/api/jobs/{job.id}"

    # Opening the quarantined job is still blocked.
    assert client.get(url).status_code == 409
    # Other users cannot preview or delete it.
    assert client.get(url + "/deletion", headers=other_auth).status_code == 404
    # Owner can preview deletion without leaking credentials and permanently delete it.
    preview = client.get(url + "/deletion")
    assert preview.status_code == 200
    assert VALUE not in preview.text and IDENT not in preview.text
    version = preview.json()["version"]
    assert client.request("DELETE", url, json={"version": version}, headers=other_auth).status_code == 404
    deleted = client.request("DELETE", url, json={"version": version})
    assert deleted.status_code == 200
    assert client.get(url).status_code == 404
    ops = client.get("/api/operations?q=删除分析任务").text
    assert VALUE not in ops
