"""多格式需求文档与 UI 图解析：Word(.docx 含表格与内嵌截图)、PDF、Excel/CSV、Markdown/TXT、图片(OCR + 视觉描述)。"""
import csv
import logging
import subprocess
import tempfile
import zipfile
from hashlib import file_digest
from pathlib import Path
from collections.abc import Iterator
from xml.etree.ElementTree import iterparse

from openpyxl import load_workbook
from openpyxl.utils.cell import range_boundaries

from ..config import BACKEND_DIR
from .llm import caption_image
from .document_flow import check_office

log = logging.getLogger(__name__)
MAX_TEXT = 240_000
MAX_PDF_PAGES = 80
_MAC_OCR_BIN = BACKEND_DIR / "bin" / "mac_ocr"
_IMG_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}


def ocr_image(path: str) -> str:
    """优先使用本机离线 Apple Vision OCR 提取 UI 图中的菜单、字段、按钮与提示文案。"""
    if not _MAC_OCR_BIN.exists():
        return ""
    try:
        res = subprocess.run([str(_MAC_OCR_BIN), path], capture_output=True, text=True, timeout=20, check=False)
        return res.stdout.strip() if res.returncode == 0 else ""
    except Exception as e:  # noqa: BLE001
        log.warning("ocr failed on %s: %s", path, e)
        return ""


def parse_image(path: str, mime: str) -> tuple[str, str]:
    """返回 (简短检索摘要 caption, 完整提取文本 extracted_text)。"""
    ocr_txt = ocr_image(path)
    vis_txt = caption_image(path, mime)
    parts = []
    if vis_txt:
        parts.append(f"【视觉描述】{vis_txt}")
    if ocr_txt:
        parts.append(f"【UI图文字识别】\n{ocr_txt}")
    full = "\n".join(parts).strip()
    short = (vis_txt or ocr_txt.replace("\n", " "))[:240]
    return short, full


def _cell(value: object) -> str:
    if value is None:
        return ""
    return " ".join(str(value).splitlines()).strip().replace("|", r"\|")


def _word_cell(cell, depth: int = 0) -> str:
    value = [_cell(cell.text)]
    for nested in cell.tables:
        if depth >= 4:
            value.append("【嵌套表格过深，需核对原文】")
            break
        for row in nested.rows:
            value.append(" / ".join(_word_cell(c, depth + 1) for c in row.cells))
    return "；".join(v for v in value if v)


def _word_document(path: str):
    from docx import Document

    with zipfile.ZipFile(path) as archive:
        check_office(archive)
    return Document(path)


def _legacy_cells(row) -> list[str]:
    """Reproduce pre-948cf07 offsets for comparison with a saved preview only."""
    cells = []
    last = None
    for cell in row.cells:
        cells.append("" if cell._tc is last else cell.text.strip().replace("\n", " "))
        last = cell._tc
    return cells


def _word_blocks(doc, *, legacy: bool = False) -> list[str]:
    from docx.oxml.ns import qn

    para_map = {p._element: p for p in doc.paragraphs}
    tbl_map = {t._element: t for t in doc.tables}
    blocks: list[str] = []

    for child in doc.element.body.iterchildren():
        if child.tag == qn("w:p"):
            p = para_map.get(child)
            if not p or not p.text.strip():
                continue
            style = (p.style.name if p.style else "").lower()
            txt = p.text.strip()
            if "heading 1" in style or style.startswith("标题 1"):
                blocks.append(f"\n# {txt}")
            elif "heading 2" in style or style.startswith("标题 2"):
                blocks.append(f"\n## {txt}")
            elif "heading 3" in style or style.startswith("标题 3"):
                blocks.append(f"\n### {txt}")
            else:
                blocks.append(txt)
        elif child.tag == qn("w:tbl"):
            t = tbl_map.get(child)
            if not t:
                continue
            rows_md = []
            for i, row in enumerate(t.rows):
                # python-docx expands row/column spans to the originating cell.
                # Keep each column's parent label when a long table splits.
                cells = _legacy_cells(row) if legacy else [_word_cell(cell) for cell in row.cells]
                if any(cells):
                    first = i == 0 if legacy else not rows_md
                    rows_md.append("| " + " | ".join(cells) + " |")
                    if first:
                        rows_md.append("| " + " | ".join("---" for _ in cells) + " |")
            if rows_md:
                blocks.append("\n" + "\n".join(rows_md) + "\n")
    return blocks


def word_snapshot_texts(path: str) -> tuple[str, str, bool]:
    """Compare text renderers on the same bytes, never rerun OCR on an old approval."""
    from docx.oxml.ns import qn

    doc = _word_document(path)
    current = "\n".join(_word_blocks(doc)).strip()
    legacy = "\n".join(_word_blocks(doc, legacy=True)).strip()
    nested = any(table._tbl.find(".//" + qn("w:tbl")) is not None for table in doc.tables)
    return current, legacy, nested


def parse_docx(path: str, *, embedded_ocr: bool = True) -> str:
    blocks = _word_blocks(_word_document(path))

    # 提取 Word 内嵌的原型/UI截图（最多前 8 张）做 OCR
    image_lines: list[str] = []
    if embedded_ocr and _MAC_OCR_BIN.exists():
        try:
            with zipfile.ZipFile(path) as zf:
                media = [n for n in zf.namelist()
                         if n.startswith("word/media/") and Path(n).suffix.lower() in _IMG_EXTS]
                if len(media) > 8:
                    image_lines.append("【预览只识别前 8 张图片，其余请在文档归档中解析】")
                for idx, mname in enumerate(media[:8], 1):
                    suffix = Path(mname).suffix.lower()
                    with tempfile.NamedTemporaryFile(suffix=suffix, delete=True) as tmp:
                        tmp.write(zf.read(mname))
                        tmp.flush()
                        txt = ocr_image(tmp.name)
                        if txt and len(txt) >= 4:
                            image_lines.append(f"#### Word内嵌截图 {idx} ({Path(mname).name})\n{txt}")
        except Exception as e:  # noqa: BLE001
            log.warning("docx embedded media ocr skipped: %s", e)

    if image_lines:
        blocks.append("\n## 文档内嵌 UI 图文字识别\n" + "\n\n".join(image_lines))
    return "\n".join(blocks).strip()


_parse_docx = parse_docx


def _pages(first: int, last: int) -> str:
    return f"第 {first} 页" if first == last else f"第 {first}–{last} 页"


def pdf_content(path: str, *, page_limit: int, limit: int) -> tuple[str, str]:
    """Return usable pages and unread ranges separately. Never cite an error as a rule."""
    from pypdf import PdfReader
    reader = PdfReader(path)
    total = len(reader.pages)
    pages, missing = [], []
    size = 0
    for i in range(min(page_limit, total)):
        reason = "无可读文字"
        try:
            txt = (reader.pages[i].extract_text() or "").strip()
        except Exception as exc:
            log.warning("PDF page %d unavailable (%s)", i+1, type(exc).__name__)
            txt = ""
            reason = "解析失败"
        if not txt:
            missing.append(f"{_pages(i+1, i+1)}（{reason}）")
            continue
        chunk = f"--- 第 {i+1} 页 ---\n{txt}"
        space = limit - size - (2 if pages else 0)
        if len(chunk) > space:
            if space > 0:
                pages.append(chunk[:space])
            missing.append(_pages(i+1, total)+"（达到字符上限）")
            break
        pages.append(chunk)
        size += len(chunk) + (2 if len(pages)>1 else 0)
    else:
        if total > page_limit:
            missing.append(_pages(page_limit+1, total)+"（达到页数上限）")
    return "\n\n".join(pages), "、".join(missing)


def csv_content(path: str, limit: int) -> tuple[str, int]:
    rows = []
    size = 0
    with open(path, encoding="utf-8-sig", newline="") as stream:
        for cells in csv.reader(stream):
            if not any(cells):
                continue
            line = "| " + " | ".join(_cell(c) for c in cells) + " |"
            rows.append(line)
            size += len(line) + (1 if len(rows)>1 else 0)
            if size > limit:
                break
    return "\n".join(rows), len(rows)


def _spans(archive: zipfile.ZipFile, sheet) -> dict:
    """Read only merge ranges, keeping streaming workbooks out of memory."""
    spans = {}
    with archive.open(sheet._worksheet_path) as stream:
        for _, element in iterparse(stream):
            if element.tag.endswith("}mergeCell"):
                left, top, right, bottom = range_boundaries(element.attrib["ref"])
                if len(spans) + (right - left + 1) * (bottom - top + 1) > 100_000:
                    raise ValueError("合并范围过大，请分拆工作表")
                for y in range(top, bottom + 1):
                    for x in range(left, right + 1):
                        spans[y, x] = (top, left)
            element.clear()
    return spans


def excel_rows(path: str | Path) -> Iterator[tuple[str, int, list[str]]]:
    with zipfile.ZipFile(path) as archive:
        check_office(archive)
        wb = load_workbook(path, read_only=True, data_only=True)
        try:
            for sheet in wb:
                spans = _spans(archive, sheet)
                anchors = {}
                for y, row in enumerate(sheet.iter_rows(values_only=True), 1):
                    cells = []
                    for x, value in enumerate(row, 1):
                        label = _cell(value)
                        if anchor := spans.get((y, x)):
                            if anchor == (y, x):
                                anchors[anchor] = label
                            label = anchors.get(anchor, label)
                        cells.append(label)
                    if any(cells):
                        yield sheet.title, y, cells
        finally:
            wb.close()


def _parse_xlsx(path: str, limit: int = MAX_TEXT) -> str:
    title = ""
    lines = []
    size = 0
    for name, _, cells in excel_rows(path):
        row = "| " + " | ".join(cells) + " |"
        if title != name:
            title = name
            lines.extend([f"## 工作表：{title}", row, "| " + " | ".join("---" for _ in cells) + " |"])
        else:
            lines.append(row)
        size += len(row) + 1
        if size > limit:
            break
    return "\n".join(lines).strip()


def _preview(kind: str, txt: str, path: str) -> tuple[str, str]:
    if len(txt) <= MAX_TEXT:
        return f"{kind}（{len(txt)} 字）", txt
    note = f"正文已截断，仅保留前 {MAX_TEXT} 字，请分拆文档"
    return _pinned(path, f"{kind}（{note}）"), f"{txt[:MAX_TEXT]}\n【{note}】"


def _pinned(path: str, caption: str) -> str:
    with open(path, "rb") as source:
        return caption + " · 原件版本 " + file_digest(source, "sha256").hexdigest()


def parse_file(path: str, filename: str, mime: str, *, embedded_ocr: bool = True) -> tuple[str, str]:
    """解析任意上传文件，返回 (caption 简短摘要, extracted_text 完整文本)。"""
    ext = Path(filename or path).suffix.lower()
    try:
        if mime.startswith("image/") or ext in _IMG_EXTS:
            return parse_image(path, mime or "image/png")
        if ext == ".doc":
            import shutil
            if zipfile.is_zipfile(path):
                txt = _parse_docx(path, embedded_ocr=embedded_ocr)
            elif shutil.which("textutil"):
                result = subprocess.run(["textutil", "-convert", "txt", "-format", "doc",
                                         "-noload", "-stdout", path], timeout=35, check=True,
                                        capture_output=True)
                txt = result.stdout.decode("utf-8", errors="replace").strip()
            elif shutil.which("antiword"):
                result = subprocess.run(["antiword", path], timeout=35, check=True, capture_output=True)
                txt = result.stdout.decode("utf-8", errors="replace").strip()
            else:
                return "请将 DOC 转换为 DOCX 后上传", ""
            return _preview("Word文档", txt, path)
        if ext == ".docx":
            txt = _parse_docx(path, embedded_ocr=embedded_ocr)
            return _preview("Word文档", txt, path)
        if ext == ".pdf":
            txt, missing = pdf_content(path, page_limit=MAX_PDF_PAGES, limit=MAX_TEXT)
            if missing:
                return _pinned(path, f"PDF文档（未读{missing}，请核对原件）"), txt
            return _preview("PDF文档", txt, path)
        if ext == ".xlsx":
            txt = _parse_xlsx(path)
            return _preview("Excel表格", txt, path)
        if ext == ".csv":
            txt, count = csv_content(path, MAX_TEXT)
            if len(txt) > MAX_TEXT:
                return _preview("CSV表格", txt, path)
            return f"CSV表格（{count} 行）", txt
        if ext in {".md", ".txt", ".json", ".yaml", ".yml", ".html", ".htm"} or mime.startswith("text/"):
            raw = Path(path).read_bytes()
            for enc in ("utf-8-sig", "gb18030"):
                try:
                    txt = raw.decode(enc)
                    break
                except UnicodeDecodeError:
                    txt = raw.decode("utf-8", errors="replace")
            return _preview("文本文档", txt, path)
    except Exception as e:  # noqa: BLE001
        log.warning("parse_file failed (%s): %s", filename, e)
        return f"解析异常：{e}", ""
    return "", ""
