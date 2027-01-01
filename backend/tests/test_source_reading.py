"""AC02. Isolated originals, no remote provider or business attachments."""

from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

from app.models import Attachment
from app.services import coverage, doc_parser, external_docs, matrix
from test_coverage_matrix import matrix as stored

TAIL = "仅管理员可执行整卡转赠"


def save(db, path, *, owner="qa", mime="text/plain"):
    caption, body = doc_parser.parse_file(str(path), path.name, mime)
    row = Attachment(
        filename=path.name,
        stored_path=str(path),
        uploaded_by=owner,
        size=path.stat().st_size,
        mime=mime,
        caption=caption,
        extracted_text=body,
    )
    db.add(row)
    db.flush()
    return row


def read(db, att):
    from app.services import source_reading

    return source_reading.read_attachment(db, att)


def test_csv_2501_rows_no_silent_tail_loss(stored, tmp_path):
    _, db = stored
    path = tmp_path / "说明.csv"
    path.write_text(
        "角色,结果\n"
        + "".join(f"会员{i},查看订单状态并核对记录\n" for i in range(2499))
        + "管理员,"
        + TAIL
        + "\n"
    )
    att = save(db, path, mime="text/csv")
    assert TAIL in att.extracted_text
    original = att.extracted_text
    att.caption = doc_parser._pinned(path, att.caption)
    att.extracted_text = original[:40000]  # historical unmarked preview
    result = read(db, att)
    assert result.text == original
    assert result.info["status"] == "recovered" and "2501" in result.info["read_range"]
    job = SimpleNamespace(state=dict(attachment_ids=[att.id]), owner="qa")
    parts = matrix._windows(job, db)
    assert TAIL in parts[-1][-1]
    where = matrix.part_locations(db, job)[-1]
    assert "2501" in where["location"] and "角色" in where["context"]["header"]
    path.unlink()
    blocked = read(db, att)
    assert blocked.info["status"] == "partial" and "40001" in blocked.info["missing"]
    assert blocked.info["reason"] and blocked.info["action"]
    assert att.extracted_text == original[:40000]


def test_feishu_and_legacy_authorized_original_only(stored, monkeypatch, tmp_path):
    _, db = stored
    monkeypatch.setattr(external_docs.settings, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(external_docs.settings, "OBJECT_STORAGE_BACKEND", "database")
    full = "原" * (60014 - len(TAIL)) + TAIL
    att = external_docs.save_source(
        db,
        "qa",
        source_type="feishu",
        title="权限说明",
        url="https://example.invalid/docx/fixture",
        kind="prd",
        text=full,
    )
    assert att.extracted_text == full
    att.caption = doc_parser._pinned(att.stored_path, att.caption)
    att.extracted_text = full[:60000]
    db.flush()
    result = read(db, att)
    assert result.text == full and result.info["status"] == "recovered"
    assert coverage.collect_sources(db, "qa", [att.id], {}, "")[att.id][1] == full
    assert not coverage.collect_sources(db, "other", [att.id], {}, "")
    assert "来源" not in result.text and "60014" in result.info["read_range"]
    Path(att.stored_path).unlink()
    blocked = read(db, att)
    assert blocked.info["status"] == "partial" and "60001" in blocked.info["missing"]
    assert blocked.info["reason"] and blocked.info["action"] and TAIL not in blocked.text


def test_text_recover_bounded_prefix_version_and_storage(stored, tmp_path, monkeypatch):
    _, db = stored
    path = tmp_path / "条件.txt"
    text = "前" * 240000 + TAIL
    path.write_text(text)
    att = save(db, path)
    assert TAIL not in att.extracted_text and "截断" in att.caption
    result = read(db, att)
    assert result.text == text and result.info["status"] == "recovered"
    assert result.info["version"] == sha256(text.encode()).hexdigest()
    path.write_text("新" + text[1:])
    blocked = read(db, att)
    assert blocked.info["status"] == "partial" and "版本" in blocked.info["reason"]
    assert blocked.text == "前" * 240000
    path.write_text(text[: -len(TAIL)] + "换" * len(TAIL))
    assert read(db, att).info["status"] == "partial"  # same prefix and byte length
    att.object_key = "private"
    from app.services import object_storage

    monkeypatch.setattr(object_storage, "read_attachment", lambda row: text.encode())
    assert read(db, att).text == text
    path.write_text("甲" * 500000 + TAIL)
    limited = read(db, save(db, path))
    assert limited.info["status"] == "partial" and limited.info["missing"] and TAIL not in limited.text
    assert len(limited.text) == 480000 and "480001" in limited.info["missing"]
    att.object_key = ""
    att.caption = att.caption.split(" · 原件版本 ")[0]  # old preview
    path.unlink()
    unavailable = read(db, att)
    assert unavailable.info["status"] == "partial" and "240001" in unavailable.info["missing"]
    assert unavailable.info["action"] and unavailable.info["reason"] and "正文已截断" not in unavailable.text


def test_pdf_81_and_missing_pages_are_distinct(stored, monkeypatch, tmp_path):
    import pypdf

    _, db = stored
    path = tmp_path / "页码.pdf"
    path.write_bytes(b"fixture")
    pages = [SimpleNamespace(extract_text=lambda: "每页说明") for _ in range(80)]
    pages.append(SimpleNamespace(extract_text=lambda: TAIL))
    monkeypatch.setattr(pypdf, "PdfReader", lambda *_: SimpleNamespace(pages=pages))
    att = save(db, path, mime="application/pdf")
    result = read(db, att)
    assert TAIL in result.text and "81" in result.info["read_range"]
    assert "截断" not in result.text
    assert (
        "第 81 页"
        in matrix.part_locations(db, SimpleNamespace(state=dict(attachment_ids=[att.id]), owner="qa"))[-1][
            "location"
        ]
    )
    pages[1] = SimpleNamespace(extract_text=lambda: "")
    pages[3] = SimpleNamespace(extract_text=lambda: 1 / 0)
    blocked = read(db, save(db, path, mime="application/pdf"))
    assert TAIL in blocked.text and blocked.info["status"] == "partial"
    assert "第 2 页" in blocked.info["missing"] and "第 4 页" in blocked.info["missing"]
    assert "无可读文字" in blocked.info["missing"] and "解析失败" in blocked.info["missing"]
    assert blocked.info["action"] and "division" not in str(blocked.info)
    pages.extend([pages[0]] * 81)
    result = read(db, save(db, path, mime="application/pdf"))
    assert result.info["status"] == "partial" and "161" in result.info["missing"]


def test_real_pdf_81_survives_both_current_and_legacy_preview(stored, tmp_path):
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    _, db = stored
    path = tmp_path / "transfer.pdf"
    writer = PdfWriter()
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    for n in range(1, 82):
        page = writer.add_blank_page(width=360, height=200)
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
        )
        stream = DecodedStreamObject()
        rule = "Only an administrator may transfer a card" if n == 81 else f"Information {n}"
        stream.set_data(f"BT /F1 14 Tf 16 80 Td ({rule}) Tj ET".encode())
        page[NameObject("/Contents")] = stream
    writer.write(path)
    att = save(db, path, mime="application/pdf")
    assert "administrator" not in att.extracted_text
    expanded = read(db, att)
    assert expanded.info["status"] == "recovered"
    assert expanded.text.endswith("--- 第 81 页 ---\nOnly an administrator may transfer a card")
    att.extracted_text += "\n\n【正文已截断，仅提取前 80 页，请分拆文档】"
    att.caption = f"PDF文档（{len(att.extracted_text)} 字）"
    unverified = read(db, att)
    assert unverified.info["status"] == "partial" and "administrator" not in unverified.text
    att.caption = doc_parser._pinned(path, att.caption)
    assert read(db, att) == expanded
    path.unlink()
    unavailable = read(db, att)
    assert unavailable.info["status"] == "partial" and "第 81 页" in unavailable.info["missing"]
    assert unavailable.info["reason"] and unavailable.info["action"]
    assert "administrator" not in unavailable.text and "正文已截断" not in unavailable.text

    # Older PDF previews skipped blank pages and carried no explicit truncation marker.
    from pypdf.generic import ArrayObject

    blank = writer.pages[1]
    blank[NameObject("/Contents")] = ArrayObject()
    del writer.pages[3:]
    writer.write(path)
    att = save(db, path, mime="application/pdf")
    incomplete = read(db, att)
    assert incomplete.info["status"] == "partial" and "第 2 页" in incomplete.info["missing"]
    assert "Information 3" in incomplete.text and "Information 2" not in incomplete.text
    att.caption = f"PDF文档（{len(att.extracted_text)} 字）"
    path.unlink()
    unavailable = read(db, att)
    assert unavailable.info["status"] == "partial" and "第 2 页" in unavailable.info["missing"]
    assert unavailable.info["reason"] and unavailable.info["action"]
    assert "第 81 页" not in unavailable.info["missing"]


def test_empty_and_literal_truncation_note(stored, tmp_path):
    _, db = stored
    path = tmp_path / "literal.txt"
    path.write_text("正文\n【正文已截断，仅保留前 240000 字，请分拆文档】")
    result = read(db, save(db, path))
    assert result.info["status"] == "complete" and result.text == path.read_text()
    path.write_text("")
    empty = read(db, save(db, path))
    assert empty.info["status"] == "missing" and empty.info["reason"] and empty.info["action"]


def test_legacy_unpinned_local_file_cannot_substitute_equal_length_tail(stored, tmp_path):
    _, db = stored
    path = tmp_path / "条件.txt"
    head = "甲" * 240000
    path.write_text(head + "禁止转赠")
    att = save(db, path)
    att.caption = att.caption.partition(" · 原件版本 ")[0]
    path.write_text(head + "允许转赠")
    current = read(db, att)
    assert current.info["status"] == "partial" and current.text == head
    assert "版本" in current.info["reason"] and "重新上传" in current.info["action"]
