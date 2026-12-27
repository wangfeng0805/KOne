"""Contracts for PRD structures, attachments and branch-design coverage, entirely offline."""
from io import BytesIO
import json
from zipfile import ZipFile

from docx import Document
from openpyxl import Workbook
from PIL import Image

from app.services import doc_parser, document_flow as flow, enterprise, knowledge_files


def mermaid(content):
    return f"```mermaid\nflowchart LR\n{content}\n```"


def test_native_meta_preserves_true_labels_and_bidirectional_links():
    meta = {"nodes": [{"id": "A", "type": "diamond", "text": "余额<10", "x": 27},
                      {"id": "B", "text": "支付"}, {"id": "C", "text": "返回"}],
            "edges": [{"from": "A", "to": "B", "label": "否"},
                      {"from": "A", "to": "C", "label": "是"},
                      {"from": "B", "to": "C", "arrow": "both"}]}
    text = mermaid('A{"余额 10"}\n%% @kone-diagram ' + json.dumps(meta))
    graph = flow.extract(text)
    assert graph["nodes"][0]["label"] == "余额<10"
    assert len(graph["edges"]) == 4 and "余额<10" in graph["text"]
    indexed = "\n".join(t for _, t in enterprise._split("前文\n" + text + "\n后文"))
    assert "前文" in indexed and "后文" in indexed and "余额<10" in indexed
    assert "@kone-diagram" not in indexed and '"x"' not in indexed


def test_condition_arrows_no_duplicate_table_headers_or_namespace_collision():
    lines = [f"A{i} -->|第{i}种| A{i+1}" for i in range(1, 81)]
    text = mermaid("\n".join(lines)) + "\n" + mermaid('A1["下单"] --> B{超时?} -- 是 --> C[取消]')
    graph = flow.extract(text)
    assert len(graph["nodes"]) == 84 and len(graph["edges"]) == 82
    assert graph["edges"][-1]["condition"] == "是"
    body = "\n".join(t for _, t in enterprise._split(text))
    assert body.count('第1种') == 1 and body.count('第80种') == 1
    assert "超时?" in body and "取消" in body


def test_unsupported_diagram_keeps_source_and_warns_dangling_edge():
    raw = mermaid('A[充值] --> B[到账]\nA -->\n%% @kone-diagram {broken')
    graph = flow.extract(raw)
    assert len(graph["edges"]) == 1 and graph["warnings"]
    assert "A -->" in "\n".join(t for _, t in enterprise._split(raw))
    txt = "```mermaid\nsequenceDiagram\n甲->>乙:处理退款\n```"
    assert "处理退款" in "\n".join(t for _, t in enterprise._split(txt))
    assert not flow.extract("没有流程图")["nodes"]


def test_coverage_maps_only_exact_refs_or_explicit_rules():
    graph = flow.extract(mermaid('A{办理结果} -->|成功| B[发送通知]\nA -->|异常| C[排队重试]'))
    missing = flow.coverage(graph, ["办理结果，发送通知", "异常"])
    assert missing["total"] == 2 and missing["covered"] == 0
    citation = missing["uncovered"][1]["point"]
    partial = flow.coverage(graph, [citation, citation])
    assert partial["covered"] == 1 and partial["rate"] == 50
    assert flow.coverage(graph, ["办理结果 成功 发送通知", citation])["rate"] == 100
    assert flow.coverage(flow.extract(mermaid("A{风控} -->|是| B[通过]")), [])["warnings"]
    assert flow.coverage({}, [])["rate"] == 0


def test_excel_merged_headers_missing_columns_and_rows_after_200(tmp_path):
    wb = Workbook()
    ws = wb.active
    ws.append(["业务", "金额", "状态"])
    ws.append(["预授权", "", "通过"])
    ws.append([None, 80, "拒绝"])
    ws.merge_cells("A2:A3")
    ws["C228"] = "尾行"
    path = tmp_path / "rules.xlsx"
    wb.save(path)
    text = doc_parser.parse_file(str(path), path.name, "")[1]
    assert "尾行" in text and "预授权 | 80 | 拒绝" in text and "预授权 |  | 通过" in text
    chunks, cut = knowledge_files.chunks(path, ".xlsx")
    assert not cut
    assert any("228" in loc and "状态" in body and "尾行" in body for loc, body in chunks)
    assert any("预授权" in body and "拒绝" in body for _, body in chunks)


def test_word_merged_headers_and_nested_content(tmp_path):
    doc = Document()
    table = doc.add_table(rows=3, cols=3)
    table.cell(0, 0).merge(table.cell(0, 1)).text = "订单"
    table.cell(0, 2).text = "结论"
    table.cell(1, 0).merge(table.cell(2, 0)).text = "未支付"
    table.cell(2, 1).text = "超时"
    table.cell(2, 2).add_table(rows=1, cols=1).cell(0, 0).text = "关闭订单"
    path = tmp_path / "rules.docx"
    doc.save(path)
    text = doc_parser.parse_docx(str(path))
    assert "订单 | 订单 | 结论" in text and "未支付 | 超时 | 关闭订单" in text


def test_document_limits_visible_to_readers(tmp_path):
    path = tmp_path / "large.md"
    path.write_text("说明" * 200_000)
    caption, text = doc_parser.parse_file(str(path), path.name, "")
    assert "截断" in caption and "截断" in text
    raw = BytesIO()
    with ZipFile(raw, "w") as z:
        z.writestr("word/media/empty.png", b"invalid")
    assert any(label and not data for label, data in flow.images(raw.getvalue(), "file.docx"))


def test_word_image_extraction_is_bounded(monkeypatch):
    src = BytesIO()
    Image.new("RGB", (20, 20), "red").save(src, "PNG")
    raw = BytesIO()
    with ZipFile(raw, "w") as z:
        for i in range(12):
            z.writestr(f"word/media/pic{i}.png", src.getvalue())
    results = list(flow.images(raw.getvalue(), "page.docx"))
    assert len(results) == 12 and all(data.startswith(b"\x89PNG") for _, data in results)
    monkeypatch.setattr(flow, "MAX_IMAGES", 3)
    results = list(flow.images(raw.getvalue(), "page.docx"))
    assert len(results) == 4 and not results[-1][1] and "上限" in results[-1][0]


def test_scanned_pdf_two_pages_and_corrupt_input(monkeypatch):
    raw = BytesIO()
    page = Image.new("RGB", (160, 70), "blue")
    page.save(raw, "PDF", save_all=True, append_images=[page])
    pages = list(flow.images(raw.getvalue(), "rules.pdf"))
    assert len([1 for _, data in pages if data]) == 2
    assert any("2" in label and data for label, data in pages)
    monkeypatch.setattr(flow.shutil, "which", lambda _: None)
    fallback = list(flow.images(raw.getvalue(), "rules.pdf"))
    assert len([1 for _, data in fallback if data]) == 2 and any(not data for _, data in fallback)
    assert not list(flow.images(b"corrupt", "rules.pdf"))[0][1]


def test_legacy_word_preview_ocr_can_be_skipped_for_batch(tmp_path, monkeypatch):
    img = BytesIO()
    Image.new("RGB", (54, 32), "blue").save(img, "PNG")
    doc = Document()
    doc.add_picture(img)
    path = tmp_path / "preview.docx"
    doc.save(path)
    monkeypatch.setattr(doc_parser, "_MAC_OCR_BIN", path)
    monkeypatch.setattr(doc_parser, "ocr_image", lambda _: "领券后扣减库存")
    assert "扣减库存" in doc_parser.parse_docx(str(path))
    assert "扣减库存" not in doc_parser.parse_docx(str(path), embedded_ocr=False)


def test_condition_inside_node_name_does_not_count():
    graph = flow.extract(mermaid("A{是否可领取} -->|是| B[到账通知]\nA -->|否| C[未到账]"))
    assert flow.coverage(graph, ["是否可领取，到账通知", "是否可领取，未到账"])["covered"] == 0
    assert flow.coverage(graph, ["是否可领取（是）到账通知"])["covered"] == 1


def test_symbols_and_spacing_preserved_in_rule():
    graph = flow.extract(mermaid('A["余额 (HKD)"] -->|<100| B["提示（请充值）"]'))
    assert graph["nodes"][0]["label"] == "余额 (HKD)"
    assert "<100" in graph["text"]


def test_undirected_relation_is_for_review_not_coverage():
    graph = flow.extract(mermaid('A[退款] ---|人工核验| B[退券]'))
    assert not graph["edges"]
    assert "人工核验" in graph["text"]
    assert graph["warnings"]


def test_excel_merged_label_in_context_chunk(tmp_path):
    wb = Workbook()
    sheet = wb.active
    sheet.append(["业务", "金额", "状态"])
    sheet.append(["预授权", "", "通过"])
    sheet.append([None, 80, "拒绝"])
    sheet.merge_cells("A2:A3")
    raw = tmp_path / "rules.xlsx"
    wb.save(raw)
    text = doc_parser.parse_file(str(raw), raw.name, "")[1]
    assert "| 预授权 | 80 | 拒绝 |" in text
