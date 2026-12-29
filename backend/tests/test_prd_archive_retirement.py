"""Old archive copies stay readable but cannot be revived as knowledge after approval."""
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from app.db import Base
from app.models import ArchiveDocument, EnterpriseSource, FeatureSpec, Library, User
from app.models.knowledge import PrdFile
from app.services import archive_knowledge as archive, enterprise

NOW = datetime(2026, 11, 2, tzinfo=timezone.utc)
URL = "https://www.yuque.com/team/product/refund"
ACTOR = "reviewer"


@pytest.fixture()
def db(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    event.listen(engine, "connect", lambda con, _: con.execute("PRAGMA foreign_keys=ON"))
    Base.metadata.create_all(engine)
    monkeypatch.setattr(enterprise, "_model", lambda: "")
    with Session(engine, autoflush=False, expire_on_commit=False) as session:
        session.add_all([Library(id=1, name="甲"), Library(id=2, name="乙"),
                         User(username=ACTOR, password_hash="unused")])
        session.flush()
        from app.models import Profile
        session.add(Profile(user_id=session.query(User).filter_by(username=ACTOR).one().id, jobs=['QA', 'PM']))
        session.commit()
        yield session
    engine.dispose()


def copy(db, *, url=URL, library_id=1, promote=True):
    doc = ArchiveDocument(library_id=library_id, source_key="link:" + url, source_type="yuque",
                          title="退款", body_text="旧版手续费 98 元", imported_at=NOW, url=url)
    feat = FeatureSpec(library_id=1, name="退款", product="订单管理", current_prd="新版免手续费",
                       created_at=NOW, updated_at=NOW)
    db.add_all([doc, feat])
    db.flush()
    db.add(PrdFile(feature_id=feat.id, archive_id=doc.id))
    db.commit()
    if promote:
        publish(db, doc)
    return doc, feat


def publish(db, doc):
    return archive.promote_to_enterprise(db, library_id=doc.library_id, doc_id=doc.id, actor=ACTOR,
                                         team_confirmed=True, folder="规则", allow_product=True)


def test_retirement_keeps_history_invalidates_qa_and_product_and_rolls_back(db):
    doc, feat = copy(db)
    other = ArchiveDocument(library_id=1, source_key="independent", title=doc.title,
                            body_text="其他规则", imported_at=NOW)
    db.add(other)
    db.commit()
    publish(db, other)
    old = db.get(EnterpriseSource, doc.promoted_source_id)
    current = db.get(EnterpriseSource, other.promoted_source_id)
    evidence = enterprise.retrieve(db, ACTOR, 1, "旧版手续费")
    ids = [r["id"] for r in evidence if r["source_id"] == old.id]
    assert ids and enterprise.resolve(db, ACTOR, None, ids, space_id=old.space_id)
    archive.retire_prd_origin(db, feat, ACTOR)
    db.flush()
    assert not enterprise.resolve(db, ACTOR, 1, ids)
    db.rollback()
    assert doc.status == "verified" and enterprise.resolve(db, ACTOR, 1, ids)
    archive.retire_prd_origin(db, feat, ACTOR)
    db.commit()
    db.expire_all()
    assert old.status == "revoked" and not old.parts and old.reason == archive.RETIRED_PRD_REASON
    assert current.status == "active" and other.status == "verified"
    assert not enterprise.resolve(db, ACTOR, 1, ids)
    assert not enterprise.resolve(db, ACTOR, None, ids, space_id=old.space_id)
    assert doc.status == "deprecated" and doc.promoted_source_id is None
    history = archive.get_archive_doc(db, 1, doc.id)
    assert history["body_text"] == "旧版手续费 98 元" and history["retired_by_prd"]
    assert archive.search_archive(db, library_id=1, status="deprecated")["items"][0]["retired_by_prd"]
    assert [r["id"] for r in archive.search_archive(db, library_id=1)["items"]] == [other.id]


@pytest.mark.parametrize("problem", ["cross_library", "shared", "wrong_source_library", "feature"])
def test_ambiguous_ownership_aborts_without_revoking_other_knowledge(db, problem):
    doc, feat = copy(db, library_id=2 if problem == "cross_library" else 1)
    source = db.get(EnterpriseSource, doc.promoted_source_id)
    if problem == "shared":
        db.add(ArchiveDocument(library_id=1, source_key="shared", title="其他文档",
                               promoted_source_id=source.id, imported_at=NOW))
    if problem == "wrong_source_library":
        source.library_id = 2
    if problem == "feature":
        feat.promoted_source_id = source.id
    db.commit()
    with pytest.raises(HTTPException) as err:
        archive.retire_prd_origin(db, feat, ACTOR)
    assert err.value.status_code == 409
    assert doc.status == "verified" and source.status == "active"


@pytest.mark.parametrize("url", ["https://www.yuque.com/feature-spec/lib-1/f-2",
                                "https://www.yuque.com:0443/feature-spec/lib-1/f-2",
                                "https://yuque.com/feature-spec/lib-1/f-2?from=archive"])
def test_reserved_prd_links_cannot_be_imported_fetched_or_promoted(db, monkeypatch, url):
    monkeypatch.setattr(archive.ext, "fetch_yuque", lambda *_: pytest.fail("内部占位地址不应联网读取"))
    with pytest.raises(HTTPException) as err:
        archive.create_archive_doc(db, library_id=1, actor=ACTOR, title="旧文档", body_text="旧规则", url=url)
    assert err.value.status_code == 422
    result = archive.import_archive_from_links(db, library_id=1, actor=ACTOR, can_promote=True, urls=[url])
    assert result["failed_count"] == 1
    legacy, _ = copy(db, url=url, promote=False)
    with pytest.raises(HTTPException):
        publish(db, legacy)
    assert db.query(EnterpriseSource).count() == 0


def test_retired_origin_cannot_be_relabelled_analyzed_reimported_or_repromoted(db, monkeypatch):
    doc, feat = copy(db)
    archive.retire_prd_origin(db, feat, ACTOR)
    db.commit()
    monkeypatch.setattr(archive.llm, "chat_client", lambda: pytest.fail("不允许把已归档的 PRD 送模型"))
    monkeypatch.setattr(archive.ext, "fetch_yuque", lambda *_: {"title": "旧副本", "text": "覆盖旧原文"})
    with pytest.raises(HTTPException) as err:
        archive.update_status(db, library_id=1, actor=ACTOR, doc_id=doc.id, status="verified")
    assert err.value.status_code == 409
    with pytest.raises(HTTPException) as err:
        archive.analyze_archive_docs(db, library_id=1, actor=ACTOR, doc_ids=[doc.id])
    assert err.value.status_code == 409
    result = archive.import_archive_from_links(db, library_id=1, actor=ACTOR, can_promote=True, urls=[URL])
    assert result["failed_count"] == 1 and not result["kb_count"]
    db.expire_all()
    assert doc.body_text == "旧版手续费 98 元" and doc.status == "deprecated"
    with pytest.raises(HTTPException) as err:
        publish(db, doc)
    assert err.value.status_code == 409
    # A separate manually entered document must not re-enable the same restricted source by URL.
    alias = ArchiveDocument(library_id=1, source_key="manual:another", title="另一份",
                            body_text="旧规则", url=URL, imported_at=NOW)
    db.add(alias)
    db.commit()
    with pytest.raises(HTTPException) as err:
        publish(db, alias)
    assert err.value.status_code == 409
    assert not db.query(EnterpriseSource).filter_by(status="active").count()


def test_local_reimport_cannot_overwrite_retired_copy_without_previously_published_text(db, tmp_path):
    path = tmp_path / "repo" / "退款.md"
    path.parent.mkdir()
    path.write_text("旧原文", encoding="utf-8")
    archive.import_local_yuque(db, library_id=1, root_dir=tmp_path, actor=ACTOR)
    doc = db.query(ArchiveDocument).one()
    feat = FeatureSpec(library_id=1, name="退款", product="订单管理", created_at=NOW, updated_at=NOW)
    db.add(feat)
    db.flush()
    db.add(PrdFile(feature_id=feat.id, archive_id=doc.id))
    db.commit()
    archive.retire_prd_origin(db, feat, ACTOR)
    db.commit()
    path.write_text("禁止覆盖", encoding="utf-8")
    result = archive.import_local_yuque(db, library_id=1, root_dir=tmp_path, actor=ACTOR)
    assert result["skipped"] == 1
    db.expire_all()
    assert doc.status == "deprecated" and doc.body_text == "旧原文"


def test_copy_without_approval_does_not_lock_manual_deprecation(db):
    doc, _ = copy(db, promote=False)
    saved = archive.update_status(db, library_id=1, actor=ACTOR, doc_id=doc.id, status="deprecated")
    assert not saved["retired_by_prd"]
    saved = archive.update_status(db, library_id=1, actor=ACTOR, doc_id=doc.id, status="verified")
    assert saved["status"] == "verified"


@pytest.mark.parametrize("action", ["promote", "deprecate", "demote", "retire"])
def test_legacy_archive_pointer_cannot_mutate_a_prd_source(db, action):
    doc, feat = copy(db)
    source = db.get(EnterpriseSource, doc.promoted_source_id)
    source.url = "https://www.yuque.com/feature-spec/lib-1/f-19"
    db.commit()
    with pytest.raises(HTTPException) as err:
        if action == "promote":
            publish(db, doc)
        elif action == "deprecate":
            archive.update_status(db, library_id=1, actor=ACTOR, doc_id=doc.id, status="deprecated")
        elif action == "demote":
            archive.demote_from_enterprise(db, library_id=1, actor=ACTOR, doc_id=doc.id)
        else:
            archive.retire_prd_origin(db, feat, ACTOR)
    assert err.value.status_code == 409
    assert source.status == "active" and doc.status == "verified"


def test_ordinary_note_does_not_create_a_retired_prd(db):
    doc, _ = copy(db, promote=False)
    with pytest.raises(HTTPException) as err:
        archive.update_status(db, library_id=1, actor=ACTOR, doc_id=doc.id, status="deprecated",
                              deprecation_note=archive.RETIRED_PRD_REASON)
    assert err.value.status_code == 422 and not archive.is_retired_prd_origin(db, doc)
    with pytest.raises(HTTPException) as err:
        archive.create_archive_doc(db, library_id=1, actor=ACTOR, title="未评审", body_text="未评审",
                                   status="deprecated", deprecation_note=archive.RETIRED_PRD_REASON)
    assert err.value.status_code == 422


def test_archive_analysis_rechecks_a_previously_loaded_copy(db, monkeypatch):
    doc, feat = copy(db)
    with Session(db.get_bind()) as writer:
        archive.retire_prd_origin(writer, writer.get(FeatureSpec, feat.id), ACTOR)
        writer.commit()
    assert archive.is_retired_prd_origin(db, doc)
    monkeypatch.setattr(archive.llm, "chat_client", lambda: pytest.fail("已归档的原文不应送模型"))
    with pytest.raises(HTTPException) as err:
        archive.analyze_archive_docs(db, library_id=1, actor=ACTOR, doc_ids=[doc.id])
    assert err.value.status_code == 409


def test_archive_analysis_drops_answer_if_approved_while_model_running(db, monkeypatch):
    doc, feat = copy(db)

    def complete(*args, **kwargs):
        with Session(db.get_bind()) as writer:
            archive.retire_prd_origin(writer, writer.get(FeatureSpec, feat.id), ACTOR)
            writer.commit()
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="旧规则"))])

    monkeypatch.setattr(archive.llm, "chat_client", object)
    monkeypatch.setattr(archive.gateway, "complete", complete)
    with pytest.raises(HTTPException) as err:
        archive.analyze_archive_docs(db, library_id=1, actor=ACTOR, doc_ids=[doc.id])
    assert err.value.status_code == 409


def test_bulk_rereads_retirements_between_selection_and_publish(db, monkeypatch):
    from scripts import bulk_promote_archive as bulk
    doc, feat = copy(db)
    source = db.get(EnterpriseSource, doc.promoted_source_id)
    other = ArchiveDocument(library_id=1, source_key="separate", title="退款",
                            body_text="独立规则", imported_at=NOW)
    reserved = ArchiveDocument(library_id=1, source_key="reserved", title="内部占位",
                               url="https://www.yuque.com/feature-spec/lib-1/f-12", body_text="旧原文",
                               imported_at=NOW)
    db.add_all([other, reserved])
    db.commit()
    sessions = 0

    def temporary_session():
        nonlocal sessions
        sessions += 1
        if sessions == 2:
            archive.retire_prd_origin(db, feat, ACTOR)
            db.commit()
        return Session(db.get_bind(), autoflush=False, expire_on_commit=False)

    monkeypatch.setattr(bulk, "SessionLocal", temporary_session)
    monkeypatch.setattr(bulk, "ensure_schema", lambda: None)
    bulk.main()
    db.expire_all()
    assert doc.status == "deprecated" and not doc.promoted_source_id and source.status == "revoked"
    assert not reserved.promoted_source_id and reserved.status == "unverified"
    assert other.status == "verified" and other.promoted_source_id


@pytest.mark.parametrize("when", ["before_enqueue", "queued", "running"])
def test_explicit_visual_analysis_excludes_retired_prd_copies(db, tmp_path, monkeypatch, when):
    from app.api import reading
    from app.services import visual_review as vr

    doc, feat = copy(db, promote=False)
    doc.body_text = "![退款](old.png)"
    doc.local_path = str(tmp_path / "old.md")
    (tmp_path / "old.png").write_bytes(b"test fixture")
    db.commit()
    user = db.query(User).filter_by(username=ACTOR).one()

    def retire():
        with Session(db.get_bind()) as writer:
            archive.retire_prd_origin(writer, writer.get(FeatureSpec, feat.id), ACTOR)
            writer.commit()

    def analyze(*args, **kwargs):
        assert when == "running", "已归档的配图不应进入模型"
        retire()
        return dict(text="过期结论", calls=1)

    monkeypatch.setattr(vr.visual_engine, "analyze", analyze)
    batch = reading.Batch(ids=[doc.id], library_id=1, budget=2)
    if when == "before_enqueue":
        retire()
        with pytest.raises(HTTPException) as err:
            reading.batch(batch, db, user)
        assert err.value.status_code == 409
        with pytest.raises(HTTPException) as err:
            reading.archive_change(reading.Change(action="parse"), (db, user, doc, True))
        assert err.value.status_code == 409
        assert db.query(vr.Reading).count() == 0
        return
    plan = reading.batch(batch, db, user)
    assert plan["queued"] == 1
    if when == "queued":
        retire()
    assert vr.run_one(db, batch_filter=plan["batch"])
    db.expire_all()
    row = db.query(vr.Reading).one()
    assert row.status == "failed" and not row.extraction
    assert db.get(vr.ReadingBatch, plan["batch"]).remaining == (2 if when == "queued" else 1)


def test_retirement_requires_an_actual_copy_and_survives_a_stale_status_write(db):
    doc, feat = copy(db)
    archive.retire_prd_origin(db, feat, ACTOR)
    legacy = ArchiveDocument(library_id=1, source_key="legacy", title=doc.title, body_text=doc.body_text,
                             imported_at=NOW, status="deprecated", deprecation_note=doc.deprecation_note)
    db.add(legacy)
    doc.status = "verified"  # Another old worker may have cached this pre-review value.
    db.commit()
    found = archive.search_archive(db, library_id=1, include_deprecated=True)["items"]
    assert {d["id"]: d["retired_by_prd"] for d in found} == {doc.id: True, legacy.id: False}
    assert archive.is_retired_prd_origin(db, doc) and not archive.is_retired_prd_origin(db, legacy)
    with pytest.raises(HTTPException) as err:
        publish(db, doc)
    assert err.value.status_code == 409
    assert archive.update_status(db, library_id=1, doc_id=legacy.id, actor=ACTOR,
                                 status="verified")["status"] == "verified"
