"""Legacy task Word previews are reference texts, not the start of a new parser's output."""
from hashlib import sha256

from docx import Document
from fastapi import HTTPException
import pytest

from app.models import Attachment
from app.services import credential_guard, doc_parser, object_storage, source_reading, task_materials
from test_coverage_matrix import matrix as stored

TAIL = "核对尾部回调，金额不符必须报错"


def legacy_word(db, tmp_path, *, tail=TAIL, nested=False):
    path = tmp_path / "接口.docx"
    doc = Document()
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).merge(table.cell(0, 1)).text = "规则"
    table.cell(1, 0).text = "场景"
    table.cell(1, 1).text = "出场"
    if nested:
        table.cell(1, 1).add_table(rows=1, cols=1).cell(0, 0).text = "嵌套条件"
    doc.add_paragraph("甲" * 60000 + tail)
    doc.save(path)
    # Expected text frozen independently of the parser. The legacy renderer
    # wrote an empty second cell for a horizontal merge.
    expected = "| 规则 |  |\n| --- | --- |\n| 场景 | 出场 |\n\n" + "甲" * 60000 + tail
    row = Attachment(filename=path.name, stored_path=str(path), uploaded_by="qa", source_type="zentao_file",
                     size=path.stat().st_size, mime="application/octet-stream",
                     caption=doc_parser._pinned(path, f"Word文档（{len(expected)} 字）"),
                     extracted_text=expected[:60000])
    db.add(row)
    db.flush()
    return path, row, expected


def test_verified_word_uses_one_renderer_and_preserves_snapshot(stored, tmp_path, monkeypatch):
    _, db = stored
    path, row, expected = legacy_word(db, tmp_path)
    old = row.caption, row.extracted_text
    current = doc_parser.parse_docx(str(path), embedded_ocr=False)
    assert current.startswith("| 规则 | 规则 |") and not current.startswith(old[1])
    monkeypatch.setattr(doc_parser, "ocr_image", lambda *_: pytest.fail("must not OCR during recovery"))
    parsed, = task_materials.read(db, [row])
    assert parsed.text == expected
    assert parsed.info["status"] == "recovered" and "旧版" in parsed.info["read_range"]
    assert parsed.info["version"] == sha256(expected.encode()).hexdigest()
    assert (row.caption, row.extracted_text) == old
    assert not db.is_modified(row)
    # Production object reads independently verify the key digest.
    row.caption = old[0].split(" · 原件版本 ")[0]
    row.object_key = "kone/v1/attachment/" + "b" * 32 + "-" + sha256(path.read_bytes()).hexdigest()
    monkeypatch.setattr(object_storage, "read_attachment", lambda _: path.read_bytes())
    assert source_reading.read_attachment(db, row) == source_reading.Reading(expected, parsed.info)


def test_word_requires_verifiable_bytes_and_recorded_count(stored, tmp_path):
    _, db = stored
    path, row, expected = legacy_word(db, tmp_path)
    row.caption = row.caption.split(" · 原件版本 ")[0]
    r = source_reading.read_attachment(db, row)
    assert r.info["status"] == "partial" and "原件版本" in r.info["reason"]
    assert TAIL not in r.text
    row.caption = doc_parser._pinned(path, "Word文档")
    r = source_reading.read_attachment(db, row)
    assert r.info["status"] == "partial" and "登记" in r.info["reason"]
    assert r.text == expected[:60000]
    row.caption = f"Word文档（{len(expected)} 字） · 原件版本 " + "1" * 64
    r = source_reading.read_attachment(db, row)
    assert "版本已变化" in r.info["reason"] and r.info["status"] == "partial"
    assert r.text == expected[:60000]


def test_word_same_length_mismatched_preview_never_splices(stored, tmp_path):
    _, db = stored
    _, row, _ = legacy_word(db, tmp_path)
    row.extracted_text = row.extracted_text[:999] + "乙" + row.extracted_text[1000:]
    r = source_reading.read_attachment(db, row)
    assert r.info["status"] == "partial" and "第 1000 字" in r.info["reason"]
    assert "旧版" in r.info["reason"] and "现版" in r.info["reason"]
    assert TAIL not in r.text and r.text == row.extracted_text


def test_word_oversized_and_count_changed_reports_both_without_exposing_tail(stored, tmp_path, monkeypatch):
    _, db = stored
    path, row, expected = legacy_word(db, tmp_path, tail="\n密码字段 Password: example-only-value")
    row.caption = doc_parser._pinned(path, f"Word文档（{len(expected)+55} 字）")
    monkeypatch.setattr(source_reading, "MAX_CHARS", 60020)
    r = source_reading.read_attachment(db, row)
    assert r.info["status"] == "partial" and r.info["missing"] == "第 60001 字起"
    assert r.text == expected[:60000] and "example-only-value" not in str(r)
    assert all(t in r.info["reason"] for t in ("55", "上限", "旧版", "现版", "第 8 字", "配置"))
    assert "脱敏" in r.info["action"] and "拆分" in r.info["action"]
    with pytest.raises(HTTPException) as e:
        credential_guard.check_transfer_files(db, [row])
    assert e.value.status_code == 409


def test_word_verified_tail_is_still_checked_for_configuration(stored, tmp_path):
    _, db = stored
    _, row, _ = legacy_word(db, tmp_path, tail="\nPassword: example-only-value")
    with pytest.raises(HTTPException) as e:
        source_reading.read_attachment(db, row)
    assert e.value.status_code == 409 and "example-only-value" not in str(e.value)


def test_word_legacy_renderer_cannot_skip_nested_rules(stored, tmp_path):
    _, db = stored
    _, row, _ = legacy_word(db, tmp_path, nested=True)
    r = source_reading.read_attachment(db, row)
    assert r.info["status"] == "partial" and "嵌套" in r.info["reason"]
    assert r.text == row.extracted_text


def test_word_full_legacy_text_over_limit_is_not_released(stored, tmp_path, monkeypatch):
    _, db = stored
    _, row, _ = legacy_word(db, tmp_path)
    monkeypatch.setattr(source_reading, "MAX_CHARS", 60020)
    r = source_reading.read_attachment(db, row)
    assert r.info["status"] == "partial" and "上限" in r.info["reason"]
    assert r.text == row.extracted_text and "拆分" in r.info["action"]


def test_word_undersized_registration_cannot_bypass_partial_block(stored, tmp_path):
    _, db = stored
    _, row, _ = legacy_word(db, tmp_path)
    row.caption = "Word文档（59999 字）"
    r = source_reading.read_attachment(db, row)
    assert r.info["status"] == "partial" and "登记" in r.info["reason"]


def test_word_same_length_distinct_tails_are_ambiguous(stored, tmp_path, monkeypatch):
    _, db = stored
    _, row, expected = legacy_word(db, tmp_path)
    alternative = expected[:-1] + "新"
    monkeypatch.setattr(doc_parser, "word_snapshot_texts", lambda _: (alternative, expected, False))
    r = source_reading.read_attachment(db, row)
    assert "尾部不一致" in r.info["reason"] and r.info["status"] == "partial"
    assert r.text == row.extracted_text


def test_legacy_word_recovery_invalidates_previously_incomplete_manifest(stored, tmp_path):
    from types import SimpleNamespace

    _, db = stored
    path, row, _ = legacy_word(db, tmp_path)
    row.caption = row.caption.split(" · 原件版本 ")[0]
    db.flush()
    preview_version = task_materials.revision(task_materials.read(db, [row]))
    task = SimpleNamespace(owner="qa", state={"input_version": preview_version, "attachment_ids": [row.id]})
    row.caption = doc_parser._pinned(path, row.caption)
    db.flush()
    with pytest.raises(HTTPException) as e:
        task_materials.check(db, task, allow_incomplete=True)
    assert e.value.status_code == 409
