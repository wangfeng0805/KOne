"""文件检索专用解析。生成用的预览会截断，检索分段始终从原始文件读取。"""
from pathlib import Path
from zipfile import ZipFile

import numpy as np
from PIL import Image, ImageOps
from pypdf import PdfReader

from . import credential_guard, doc_parser, document_flow

IMAGES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}
DOCUMENTS = {".docx", ".xlsx", ".pdf", ".csv", ".md", ".txt", ".json", ".yaml", ".yml", ".html", ".htm"}
MAX_CHUNKS = 4096
_WIDTH = 420
_STRIDE = 360


def visual_features(path: Path) -> np.ndarray:
    """缩略图保留色块分布和界面布局，灰度梯度捕获控件边缘，对缩放不敏感。"""
    with Image.open(path) as image:
        if image.width * image.height > 40_000_000:
            raise ValueError("图片像素过大")
        thumb = ImageOps.exif_transpose(image).convert("RGB").resize((32, 32), Image.Resampling.LANCZOS)
        rgb = np.asarray(thumb, dtype=np.float32) / 255
        gray = np.asarray(thumb.convert("L"), dtype=np.float32) / 255
    dy, dx = np.gradient(gray)
    return np.concatenate([rgb.flatten(), dx.flatten(), dy.flatten()])


def visual_similarity(left: np.ndarray, right: np.ndarray) -> float:
    rgb, edges = np.split(np.abs(left - right), [32 * 32 * 3])
    # Color and edge comparisons use different dynamic ranges.
    distance = 3.5 * np.sqrt(np.mean(rgb ** 2)) + 5 * np.sqrt(np.mean(edges ** 2))
    return float(np.exp(-distance))


def _word(path):
    heading = ""
    # Reuse the existing parser's embedded screenshot OCR, preserving body/table order.
    header = ""
    for line in doc_parser.parse_docx(str(path)).splitlines():
        if line.startswith("#"):
            heading = line.lstrip("# ").strip()[:180]
        if not line.startswith("| "):
            header = ""
        if not line.strip() or line.startswith("| ---"):
            continue
        if header:
            line = header + "\n" + line
        elif line.startswith("| "):
            header = line
        yield heading or "正文", line


def _excel(path):
    current, header = "", ""
    for sheet, idx, cells in doc_parser.excel_rows(path):
        line = " | ".join(cells)
        if current == sheet:
            line = f"{header}\n{line}"
        else:
            current, header = sheet, line
        yield f"{sheet} · 第 {idx} 行", line


def _blocks(path: Path, suffix: str):
    if suffix in (".docx", ".xlsx"):
        with ZipFile(path) as archive:
            if sum(i.file_size for i in archive.infolist()) > 128 * 1024**2:
                raise ValueError("文档解压后超过 128 MB")
        yield from (_word(path) if suffix == ".docx" else _excel(path))
    elif suffix == ".pdf":
        for page, obj in enumerate(PdfReader(path).pages, 1):
            yield f"第 {page} 页", obj.extract_text() or ""
    elif suffix in DOCUMENTS:
        raw = path.read_bytes()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("gb18030", errors="replace")
        if suffix == ".csv":
            for idx, line in enumerate(text.splitlines(), 1):
                yield f"第 {idx} 行", line
        elif suffix == ".md":
            for number, line, diagram in document_flow.index_lines(text):
                yield f"流程图 · 第 {number} 行" if diagram else "正文", line
        else:
            yield "正文", text


def check_sections(parts):
    """Check both indexed fragments and the cross-row evidence in a single document."""
    credential_guard.check_source(parts)
    # A Value row may be in a separate chunk from its Client Secret heading.
    # Reconstruct v1 windows for inspection only. Keep the stored offsets unchanged.
    overlap = _WIDTH - _STRIDE
    joined = []
    previous_label, previous = None, ""
    for label, text in parts:
        if label == previous_label and len(previous) == _WIDTH and text.startswith(previous[-overlap:]):
            joined.append(text[overlap:])
        else:
            if joined:
                joined.append("\n")
            joined.append(text)
        previous_label, previous = label, text
    body = "".join(joined)
    if len(parts) > 1:
        credential_guard.check_source(body)
    # Word and Excel insert the table header before each following row.
    # Inspect those rows side by side too, without deleting any indexed evidence.
    if "|" in body and "\n" in body:
        lines = body.splitlines()
        plain = [line for i, line in enumerate(lines)
                 if i < 2 or "|" not in line or line != lines[i - 2]]
        if len(plain) != len(lines):
            credential_guard.check_source("\n".join(plain))


def chunks(path: Path, suffix: str, fallback: str = ""):
    """保留页、标题和行号。长文本窗口重叠，避免切掉跨边界的规则。"""
    blocks = _blocks(path, suffix) if path.is_file() and suffix in DOCUMENTS else [("正文", fallback)]
    result = []
    previous = ""
    for label, content in blocks:
        text = content.replace("\x00", "").strip()
        if not text:
            continue
        credential_guard.check_source((label, text))
        if result and previous == label and len(result[-1][1]) + len(text) < _WIDTH:
            result[-1] = (label, result[-1][1] + "\n" + text)
            continue
        previous = label
        for offset in range(0, len(text), _STRIDE):
            if len(result) >= MAX_CHUNKS:
                return result, True
            result.append((label, text[offset:offset + _WIDTH]))
            if offset + _WIDTH >= len(text):
                break
    check_sections(result)
    return result, False
