"""多格式需求文档与 UI 图解析：Word(.docx 含表格与内嵌截图)、PDF、Excel/CSV、Markdown/TXT、图片(OCR + 视觉描述)。"""
import csv
import io
import logging
import subprocess
import tempfile
import zipfile
from pathlib import Path

from openpyxl import load_workbook

from ..config import BACKEND_DIR
from .llm import caption_image

log = logging.getLogger(__name__)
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


def parse_docx(path: str) -> str:
    from docx import Document
    from docx.oxml.ns import qn

    doc = Document(path)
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
            for r_idx, row in enumerate(t.rows):
                cells = []
                last_tc = None
                for cell in row.cells:
                    if cell._tc is last_tc:  # 合并单元格去重
                        cells.append("")
                    else:
                        last_tc = cell._tc
                        cells.append(cell.text.strip().replace("\n", " "))
                if any(cells):
                    rows_md.append("| " + " | ".join(cells) + " |")
                    if r_idx == 0:
                        rows_md.append("| " + " | ".join("---" for _ in cells) + " |")
            if rows_md:
                blocks.append("\n" + "\n".join(rows_md) + "\n")

    # 提取 Word 内嵌的原型/UI截图（最多前 8 张）做 OCR
    embedded_ocr: list[str] = []
    if _MAC_OCR_BIN.exists():
        try:
            with zipfile.ZipFile(path) as zf:
                media = [n for n in zf.namelist()
                         if n.startswith("word/media/") and Path(n).suffix.lower() in _IMG_EXTS][:8]
                for idx, mname in enumerate(media, 1):
                    suffix = Path(mname).suffix.lower()
                    with tempfile.NamedTemporaryFile(suffix=suffix, delete=True) as tmp:
                        tmp.write(zf.read(mname))
                        tmp.flush()
                        txt = ocr_image(tmp.name)
                        if txt and len(txt) >= 4:
                            embedded_ocr.append(f"#### Word内嵌截图 {idx} ({Path(mname).name})\n{txt}")
        except Exception as e:  # noqa: BLE001
            log.warning("docx embedded media ocr skipped: %s", e)

    if embedded_ocr:
        blocks.append("\n## 文档内嵌 UI 图文字识别\n" + "\n\n".join(embedded_ocr))
    return "\n".join(blocks).strip()


_parse_docx = parse_docx


def _parse_pdf(path: str) -> str:
    from pypdf import PdfReader
    reader = PdfReader(path)
    pages = []
    for idx, page in enumerate(reader.pages[:80], 1):
        txt = (page.extract_text() or "").strip()
        if txt:
            pages.append(f"--- 第 {idx} 页 ---\n{txt}")
    return "\n\n".join(pages).strip()


def _parse_xlsx(path: str) -> str:
    wb = load_workbook(path, read_only=True, data_only=True)
    out = []
    for name in wb.sheetnames[:10]:
        ws = wb[name]
        lines = [f"## 工作表：{name}"]
        for idx, r in enumerate(ws.iter_rows(values_only=True)):
            if idx >= 200:
                lines.append("…（后续行省略）")
                break
            vals = ["" if c is None else str(c).strip().replace("\n", " ") for c in r]
            if any(vals):
                lines.append(" | ".join(vals))
        if len(lines) > 1:
            out.append("\n".join(lines))
    return "\n\n".join(out).strip()


def parse_file(path: str, filename: str, mime: str) -> tuple[str, str]:
    """解析任意上传文件，返回 (caption 简短摘要, extracted_text 完整文本)。"""
    ext = Path(filename or path).suffix.lower()
    try:
        if mime.startswith("image/") or ext in _IMG_EXTS:
            return parse_image(path, mime or "image/png")
        if ext == ".doc":
            import shutil
            if zipfile.is_zipfile(path):
                txt = _parse_docx(path)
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
            return f"Word文档（{len(txt)} 字）", txt[:60000]
        if ext == ".docx":
            txt = _parse_docx(path)
            return f"Word文档（{len(txt)} 字）", txt[:60000]
        if ext == ".pdf":
            txt = _parse_pdf(path)
            return f"PDF文档（{len(txt)} 字）", txt[:60000]
        if ext == ".xlsx":
            txt = _parse_xlsx(path)
            return f"Excel表格（{len(txt)} 字）", txt[:40000]
        if ext == ".csv":
            raw = Path(path).read_bytes().decode("utf-8-sig", errors="replace")
            rows = [" | ".join(r) for r in list(csv.reader(io.StringIO(raw)))[:200] if any(r)]
            txt = "\n".join(rows)
            return f"CSV表格（{len(rows)} 行）", txt[:40000]
        if ext in {".md", ".txt", ".json", ".yaml", ".yml", ".html", ".htm"} or mime.startswith("text/"):
            raw = Path(path).read_bytes()
            for enc in ("utf-8-sig", "gb18030"):
                try:
                    txt = raw.decode(enc)
                    break
                except UnicodeDecodeError:
                    txt = raw.decode("utf-8", errors="replace")
            return f"文本文档（{len(txt)} 字）", txt[:60000]
    except Exception as e:  # noqa: BLE001
        log.warning("parse_file failed (%s): %s", filename, e)
        return f"解析异常：{e}", ""
    return "", ""
