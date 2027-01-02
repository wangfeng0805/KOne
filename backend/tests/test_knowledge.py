"""检索使用独立的 SQLite 与临时文件，不接触运行中的资料库。"""
from io import BytesIO
from types import SimpleNamespace

import numpy as np
import pytest
from docx import Document
from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import Workbook
from PIL import Image, ImageDraw
from sqlalchemy import create_engine
from sqlalchemy.orm import Session


@pytest.fixture()
def corpus(tmp_path, monkeypatch):
    from app.api import knowledge
    from app.db import Base, get_db
    from app.models import Attachment, Profile, User
    from app.services import llm, uploads
    from app.services.auth import current_user

    engine = create_engine(f"sqlite:///{tmp_path}/test.db", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    app = FastAPI()
    app.include_router(knowledge.router)
    # Upload limits must use this fixture's schema even when run in isolation.
    monkeypatch.setattr(uploads, "SessionLocal", lambda: Session(engine))
    with Session(engine, expire_on_commit=False) as session:
        app.dependency_overrides[get_db] = lambda: session
        with TestClient(app) as client:
            assert client.post("/api/knowledge/search", data={"q": "x"}).status_code == 401
            session.add(User(id=1, username="alice", role="member", password_hash="unused"))
            session.flush()
            session.add(Profile(user_id=1, jobs=["QA"]))
            session.commit()
            app.dependency_overrides[current_user] = lambda: SimpleNamespace(username="alice",id=1,role="member")
            monkeypatch.setattr(llm, "embed_info", lambda: {"enabled": False})
            monkeypatch.setattr(llm, "embed", lambda *a, **kw: None)

            def add(name, content, user="alice"):
                path = tmp_path / name
                path.write_bytes(content)
                row = Attachment(stored_path=str(path), uploaded_by=user, filename=name)
                session.add(row)
                session.commit()
                return row

            yield client, add, session
    engine.dispose()


def test_full_document_cache_and_permissions(corpus, tmp_path):
    client, add, session = corpus
    url = "/api/knowledge/search"
    doc = Document()
    doc.add_heading("会员操作", 1)
    doc.add_table(rows=1, cols=1).cell(0, 0).text = "核销失败码X555"
    buf = BytesIO()
    doc.save(buf)
    row = add("会员规则.docx", buf.getvalue())
    add("别人的.txt", b"X555", "bob")
    query = {"q": "X555", "kind": "document"}
    items = client.post(url, data=query).json()["items"]
    assert len(items) == 1 and items[0]["attachment_id"] == row.id
    assert "X555" in items[0]["snippet"] and "会员操作" in items[0]["location"]
    doc.tables[0].cell(0, 0).text = "Y777"
    doc.save(row.stored_path)
    assert not client.post(url, data=query).json()["items"]
    session.delete(row)
    session.commit()
    assert not client.post(url, data={"q": "Y777", "kind": "document"}).json()["items"]


def test_full_spreadsheet_and_file_query(corpus):
    client, add, _ = corpus
    wb = Workbook()
    wb.active.title = "退款流水"
    wb.active["A301"] = "ERR4999"
    stream = BytesIO()
    wb.save(stream)
    add("规则.xlsx", stream.getvalue())
    response = client.post("/api/knowledge/search", data={"kind": "document"},
                           files={"file": ("查询.txt", b"ERR4999")})
    hit = response.json()["items"][0]
    assert "退款流水" in hit["location"] and "301" in hit["location"]


def _png(color):
    image = Image.new("RGB", (200, 120), "white")
    ImageDraw.Draw(image).rectangle((0, 0, 130, 100), fill=color)
    data = BytesIO()
    image.save(data, format="PNG")
    return data.getvalue()


def test_visual_ranking_ocr_and_invalid_inputs(corpus, monkeypatch):
    from app.services import doc_parser
    from app.services import cases

    client, add, _ = corpus
    monkeypatch.setattr(doc_parser, "ocr_image", lambda path: "次卡核销")
    case = {"id": 99, "title": "核销", "module_path": "/次卡", "snippet": "核销单",
            "similarity": .9, "keyword_rel": 1., "hits": ["keyword"]}
    monkeypatch.setattr(cases, "search", lambda db, q, *a, **kw: [case] if "核销" in q else [])
    add("蓝色.png", _png("blue"))
    same = add("红色.png", _png("red"))
    url = "/api/knowledge/search"
    items = client.post(url, files={"file": ("查询.png", _png("red"))}).json()["items"]
    assert next(x for x in items if x["kind"] == "image")["attachment_id"] == same.id
    assert any(x["case_id"] == 99 for x in items)
    assert client.post(url, files={"file": ("bad.png", b"bad")}).status_code == 400
    assert client.post(url).status_code == 400


def test_semantic_cache(corpus, monkeypatch):
    from app.services import llm
    client, add, _ = corpus
    add("管理手册.txt", "余额返还".encode())
    monkeypatch.setattr(llm, "embed_info", lambda: {"enabled": True, "model": "demo"})
    calls = []

    def fake_embed(texts, is_query=False):
        calls.append(is_query)
        return np.tile([1., 0.], (len(texts), 1)).astype(np.float32)

    monkeypatch.setattr(llm, "embed", fake_embed)
    for _ in range(2):
        hit = client.post("/api/knowledge/search", data={"kind": "document", "q": "退款"}).json()["items"][0]
        assert hit["title"] == "管理手册.txt"
    assert calls.count(False) == 1


def test_visual_lookup_finds_related_case_without_ocr(corpus, monkeypatch):
    from app.models import Library, TestCase
    from app.services import doc_parser

    client, add, session = corpus
    monkeypatch.setattr(doc_parser, "ocr_image", lambda _: "")
    library = Library(name="测试")
    session.add(library)
    session.flush()
    case = TestCase(library_id=library.id, title="核销详情页")
    session.add(case)
    session.flush()
    row = add("详情.png", _png("red"), user="bob")
    row.case_id = case.id
    session.commit()
    response = client.post("/api/knowledge/search", data={"kind": "case"},
                           files={"file": ("详情.png", _png("red"))})
    assert response.json()["items"][0]["case_id"] == case.id


def test_pdf_page_reference(corpus):
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    client, add, _ = corpus
    writer = PdfWriter()
    writer.add_blank_page(width=300, height=200)
    page = writer.add_blank_page(width=300, height=200)
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                             NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Helvetica")})
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
    content = DecodedStreamObject()
    content.set_data(b"BT /F1 12 Tf 10 50 Td (ERR123) Tj ET")
    page[NameObject("/Contents")] = content
    stream = BytesIO()
    writer.write(stream)
    add("spec.pdf", stream.getvalue())
    response = client.post("/api/knowledge/search", data={"q": "ERR123", "kind": "document"})
    assert response.json()["items"][0]["location"] == "第 2 页"


def test_restricted_document_skips_cache_and_embedding(corpus, monkeypatch):
    from app.models import KnowledgeDocument
    from app.services import llm

    client, add, db = corpus
    calls = []

    def embed(texts, is_query=False):
        if not is_query:
            calls.extend(texts)
        return None

    secret = 'ClientSecret=fixture_abcd_qa'
    monkeypatch.setattr(llm, "embed", embed)
    monkeypatch.setattr(llm, "embed_info", lambda: {"enabled": True})
    bad = add("legacy.txt", ("文档查验\n" + secret).encode())
    bad.extracted_text = "文档查验"
    blocked = add("internal.txt", b"fixture")
    blocked.extracted_text = secret
    hidden_url = add("link.txt", "文档查验".encode())
    hidden_url.source_url = "https://demo.invalid/?api_key%3Dfixture_007_demo"
    good = add("normal.txt", "文档查验".encode())
    db.commit()
    url = "/api/knowledge/search"
    for _ in range(2):
        result = client.post(url, data={"kind":"document","q":"文档查验"}).json()
        assert [x["attachment_id"] for x in result["items"]] == [good.id]
        assert any("隔离" in msg for msg in result["warnings"])
        assert not any(x in str(result) for x in ("fixture", "legacy.txt", "link.txt", "internal.txt"))
        assert not any("fixture" in x for x in calls)
        assert db.get(KnowledgeDocument, bad.id) is None
        assert db.get(KnowledgeDocument, blocked.id) is None
        assert db.get(KnowledgeDocument, hidden_url.id) is None


def test_preexisting_chunks_guarded_on_cache_hit(corpus, monkeypatch):
    from app.models import KnowledgeDocument
    from app.services import llm
    import numpy as np
    client, add, db = corpus
    row = add("note.md", "资格核验".encode())
    monkeypatch.setattr(llm, "embed_info", lambda: {"enabled": True})
    monkeypatch.setattr(llm, "embed", lambda texts, **k: np.tile([1., 0.], (len(texts), 1)))
    search = lambda: client.post("/api/knowledge/search", data={"kind":"document","q":"资格核验"}).json()
    assert search()["items"]
    doc = db.get(KnowledgeDocument, row.id)
    doc.parts[0].body += "\nSecretKey: fake_cached_secret"
    db.commit()
    result = search()
    assert not result["items"] and "fake_cached_secret" not in str(result)
    assert "fake_cached_secret" in db.get(KnowledgeDocument, row.id).parts[0].body


def test_knowledge_query_blocked_before_truncation_and_embedding(corpus, monkeypatch):
    from app.services import llm
    client, _, _ = corpus
    monkeypatch.setattr(llm, "embed_info", lambda: {"enabled": True})
    calls = []
    monkeypatch.setattr(llm, "embed", lambda texts, **k: calls.append(texts))
    secret = "SecretKey: fake_query_secret"
    for arg in [dict(data={"q":secret}),dict(files={"file":("query.txt",("x"*3000+"\n"+secret).encode())})]:
        r = client.post("/api/knowledge/search", **arg)
        assert r.status_code == 409 and "fake_query_secret" not in r.text
    assert not calls


def test_partial_legacy_input_not_searchable_even_with_filename_or_body(corpus):
    client, add, db = corpus
    att = add("示例检索.txt", ("示例检索" + "甲" * 59996 + "尾部").encode())
    att.source_type = "zentao_file"
    att.extracted_text = "示例检索" + "甲" * 59996
    att.caption = "正文（60002 字）"
    db.commit()
    result = client.post("/api/knowledge/search", data={"kind":"document", "q":"示例检索"}).json()
    assert not result["items"] and any("未读全" in x for x in result["warnings"])


def test_storage_outage_is_per_document_and_does_not_hide_healthy_matches(corpus, monkeypatch):
    from app.models import KnowledgeDocument
    from app.services import object_storage
    from fastapi import HTTPException

    client, add, db = corpus
    stale = add("private.txt", b"obsolete")
    stale.object_key = "unavailable-object"
    good = add("normal.txt", b"DocAvailable")
    db.commit()

    def unavailable(row):
        assert row.id == stale.id
        raise HTTPException(503, "fixture-storage-path")

    monkeypatch.setattr(object_storage, "read_attachment", unavailable)
    result = client.post("/api/knowledge/search", data={"kind": "document", "q": "DocAvailable"})
    assert result.status_code == 200
    assert [item["attachment_id"] for item in result.json()["items"]] == [good.id]
    assert any("暂不可用" in w for w in result.json()["warnings"])
    assert "fixture-storage-path" not in result.text and "private.txt" not in result.text
    assert db.get(KnowledgeDocument, stale.id) is None


@pytest.mark.parametrize("old_data", ["truncated", "split", "overlap"])
def test_v1_cache_checks_truncation_and_adjacent_rows_without_rebuilding(corpus, monkeypatch, old_data):
    from app.models import KnowledgeDocument, DocumentChunk
    from app.services import knowledge, llm

    client, add, db = corpus
    old = add("old-note.txt", b"rule-lookup")
    good = add("healthy.txt", b"rule-lookup")
    monkeypatch.setattr(llm, "embed_info", lambda: {"enabled": True})
    monkeypatch.setattr(llm, "embed", lambda texts, **kw: np.tile([1., 0.], (len(texts), 1)))
    url = "/api/knowledge/search"
    params = {"kind": "document", "q": "rule-lookup"}
    assert client.post(url, data=params).json()["total"] == 2
    doc = db.get(KnowledgeDocument, old.id)
    if old_data == "truncated":
        doc.warning = "文件较长，仅索引了前 4096 个片段"
    elif old_data == "split":
        doc.parts[0].body += "\nClient Secret"
        doc.parts.append(DocumentChunk(location="第 2 行", body="Value | synthetic-row-value"))
    else:
        # Existing chunk windows are 420 chars long with 60 chars of overlap.
        text = ("rule-lookup\n".ljust(335, "X") + "\nClient Secret " + "z" * 100
                + "\nValue | synthetic-row-value")
        doc.parts[0].body = text[:420]
        doc.parts.append(DocumentChunk(location=doc.parts[0].location, body=text[360:]))
    db.commit()

    def cached(texts, is_query=False):
        assert is_query, "a previously verified match must not trigger a new embedding"
        return None

    monkeypatch.setattr(llm, "embed", cached)
    monkeypatch.setattr(knowledge, "chunks", lambda *args: pytest.fail("do not rebuild the v1 cache"))
    result = client.post(url, data=params)
    assert result.status_code == 200
    assert [x["attachment_id"] for x in result.json()["items"]] == [good.id]
    assert any("隔离" in item for item in result.json()["warnings"])
    assert "old-note.txt" not in result.text and "synthetic-row-value" not in result.text
    assert db.get(KnowledgeDocument, old.id) is not None


@pytest.mark.parametrize("suffix", [".csv", ".xlsx", ".docx"])
def test_cross_row_configuration_skipped_before_vector_search_and_file_query(corpus, monkeypatch, suffix):
    from app.models import KnowledgeDocument
    from app.services import llm

    client, add, db = corpus
    stream = BytesIO()
    lines = (("item", "description"), ("Client Secret", ""), ("Value", "synthetic-row-value"))
    if suffix == ".csv":
        stream.write("\n".join(" | ".join(cells) for cells in lines).encode())
    elif suffix == ".xlsx":
        sheet = Workbook()
        for row in lines:
            sheet.active.append(row)
        sheet.save(stream)
    else:
        doc = Document()
        table = doc.add_table(rows=len(lines), cols=2)
        for i, cells in enumerate(lines):
            for j, text in enumerate(cells):
                table.cell(i, j).text = text
        doc.save(stream)
    body = stream.getvalue()
    old = add("restricted" + suffix, body)
    monkeypatch.setattr(llm, "embed_info", lambda: {"enabled": True})
    calls = []

    def embed(texts, is_query=False):
        calls.append((is_query, texts))
        return None

    monkeypatch.setattr(llm, "embed", embed)
    url = "/api/knowledge/search"
    r = client.post(url, data={"kind": "document", "q": "restricted"})
    assert r.status_code == 200 and r.json()["items"] == []
    assert "隔离" in str(r.json()["warnings"]) and "synthetic-row-value" not in r.text
    assert calls == [(True, ["restricted"])] and db.get(KnowledgeDocument, old.id) is None
    r = client.post(url, files={"file": ("query" + suffix, body)})
    assert r.status_code == 409 and "synthetic-row-value" not in r.text
    assert calls == [(True, ["restricted"])]
