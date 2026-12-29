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
    from app.services import llm
    from app.services.auth import current_user

    engine = create_engine(f"sqlite:///{tmp_path}/test.db", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    app = FastAPI()
    app.include_router(knowledge.router)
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
