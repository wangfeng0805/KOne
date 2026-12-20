"""Request-scoped embedding privacy, including background indexing and shared caches."""
import sys
from queue import Queue
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.ai_platform.model_mode import current_mode, use_mode
from app.config import settings
from app.services import cases, knowledge, llm
from app.services.search_index import SearchIndex


@pytest.mark.parametrize("provider", ["openai", "auto"])
def test_local_never_uses_remote_or_alternate_vector_space(monkeypatch, provider):
    monkeypatch.setattr(settings, "EMBED_PROVIDER", provider)
    monkeypatch.setattr(settings, "EMBED_API_KEY", "dummy")
    remote = Mock()
    local = Mock()
    monkeypatch.setattr(llm, "_embed_client", remote)
    monkeypatch.setattr(llm, "_get_local_embedder", local)
    with use_mode("local"):
        assert llm.embed(["private"]) is None
        assert llm.embed_info()["provider"] == "off"
    remote.assert_not_called()
    local.assert_not_called()
    with use_mode("hybrid"):
        assert llm.active_embed_provider() == "openai"


def test_local_only_uses_cached_model(monkeypatch):
    loader = Mock(side_effect=OSError("not cached"))
    monkeypatch.setitem(sys.modules, "sentence_transformers", SimpleNamespace(SentenceTransformer=loader))
    monkeypatch.setattr(llm, "_local_st", None)
    monkeypatch.setattr(llm, "_local_failed", False)
    monkeypatch.setattr(settings, "EMBED_PROVIDER", "local")
    with use_mode("local"):
        assert not llm.embedding_enabled()
        loader.assert_called_once_with(settings.LOCAL_EMBED_MODEL, local_files_only=True)
        assert not llm._local_failed
        monkeypatch.setattr(llm, "_local_st", object())
        assert llm.active_embed_provider() == "local"


def test_local_avoids_cached_external_qdrant(monkeypatch):
    index = SearchIndex()
    monkeypatch.setattr(settings, "QDRANT_URL", "http://example.invalid")
    index._qdrant_key = settings.QDRANT_URL
    index._qdrant = object()
    with use_mode("local"):
        assert index._client() is None
    with use_mode("cloud"):
        assert index._client() is index._qdrant


def test_local_keyword_fallback_preserves_document_vectors(tmp_path):
    old = knowledge.KnowledgeDocument(attachment_id=1, fingerprint="cloud")
    db = Mock()
    db.get.return_value = old
    att = SimpleNamespace(id=1, stored_path=str(tmp_path / "a.txt"), filename="a.txt",
                          caption="", extracted_text="本地资料")
    with use_mode("local"):
        doc = knowledge._index_document(db, att, False, {"enabled": False})
        assert doc.parts[0].body == att.extracted_text
        assert old.fingerprint == "cloud"
        db.add.assert_not_called()


def test_background_jobs_keep_request_mode(monkeypatch):
    modes = Queue()
    monkeypatch.setattr(cases, "embed_cases", lambda ids: modes.put((ids, current_mode())))
    for mode in ["local", "cloud", "hybrid"]:
        with use_mode(mode):
            cases._background_embeddings([123])
        assert modes.get(timeout=2) == ([123], mode)


def test_restart_does_not_submit_local_cases_to_cloud(monkeypatch):
    case = SimpleNamespace(id=123, module_id=1, status="normal", embed_hash="")
    db = Mock()
    db.query.return_value.filter.return_value = [case]
    monkeypatch.setattr(cases, "module_paths", lambda db: {})
    monkeypatch.setattr(cases.field_search, "document", Mock(return_value={}))
    monkeypatch.setattr(cases.field_search, "refresh", Mock())
    monkeypatch.setattr(cases.index, "upsert", Mock(return_value=None))
    monkeypatch.setattr(llm, "embedding_enabled", lambda: current_mode() != "local")
    submit = Mock()
    monkeypatch.setattr(cases, "embed_cases", submit)
    with use_mode("local"):
        cases.sync_index(db, [123])
    db.query.return_value.filter.return_value = Mock()
    db.query.return_value.filter.return_value.yield_per.return_value = [case, SimpleNamespace(
        id=124, module_id=1, status="normal", embed_hash="")]
    with use_mode("hybrid"):
        cases.rebuild_index(db)
    submit.assert_called_once_with([124])


def test_delayed_cloud_job_skips_new_local_content(monkeypatch):
    db = Mock()
    case = SimpleNamespace(id=1, module_id=1, status="normal", embed_hash=cases._LOCAL_PENDING)
    db.query.return_value.filter.return_value = [case]
    monkeypatch.setattr(cases, "SessionLocal", lambda: db)
    monkeypatch.setattr(cases, "module_paths", lambda db: {})
    monkeypatch.setattr(cases, "case_text", Mock(return_value="private"))
    embed = Mock(return_value=None)
    monkeypatch.setattr(llm, "embed", embed)
    with use_mode("hybrid"):
        assert cases.embed_cases([case.id]) == 0
    embed.assert_not_called()


def test_inflight_response_cannot_overwrite_new_local_edit(monkeypatch):
    import numpy as np
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.db import Base

    engine = create_engine("sqlite:///:memory:")
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    Base.metadata.create_all(engine)
    monkeypatch.setattr(cases, "SessionLocal", factory)
    monkeypatch.setattr(cases, "module_paths", lambda db: {})
    monkeypatch.setattr(cases.index, "set_vectors_batch", Mock())
    with factory() as db:
        db.add_all([cases.TestCase(id=i, library_id=1, title="old") for i in (1, 2)])
        db.commit()

    def slow_embed(texts, **kw):
        with factory() as other:
            edited = other.get(cases.TestCase, 1)
            edited.title = "new"
            edited.revision += 1
            edited.embed_hash = cases._LOCAL_PENDING
            other.commit()
        return np.ones((len(texts), 2), dtype=np.float32)

    monkeypatch.setattr(llm, "embed", slow_embed)
    with use_mode("cloud"):
        assert cases.embed_cases([1, 2]) == 1
    with factory() as db:
        assert db.get(cases.TestCase, 1).embed_hash == cases._LOCAL_PENDING
        assert db.get(cases.TestCase, 2).embedding is not None
    engine.dispose()
