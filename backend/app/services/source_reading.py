"""Bounded expansion of already-authorized attachment snapshots for QA jobs."""

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import re

from sqlalchemy.orm import Session

from ..models import Attachment
from . import doc_parser, object_storage
from .object_response import temporary_path

# One additional preview-sized read. Neither the bulk index nor the public
# attachment preview is enlarged, and no live source URL is followed.
MAX_CHARS = 2 * doc_parser.MAX_TEXT
MAX_PAGES = 2 * doc_parser.MAX_PDF_PAGES
_PIN = re.compile(r" · 原件版本 ([a-f0-9]{64})$")
_COUNT = re.compile(r"（(\d+) 字）")
_CUT = re.compile(r"\n【正文已截断，仅保留前 (\d+) 字，请分拆文档】\Z")
_OLD_PDF = "\n\n【正文已截断，仅提取前 80 页，请分拆文档】"
_PAGE = re.compile(r"^--- 第 (\d+) 页 ---$", re.M)


def _skipped_pages(preview: str) -> list[str]:
    """Old readers silently dropped pages with no text, leaving gaps in the labels."""
    gaps = []
    expected = 1
    for page in _PAGE.findall(preview):
        if len(page) > 3 or not expected <= int(page) <= doc_parser.MAX_PDF_PAGES:
            continue
        number = int(page)
        if number > expected:
            gaps.append(doc_parser._pages(expected, number - 1))
        expected = number + 1
    return gaps


@dataclass(frozen=True)
class Reading:
    text: str
    info: dict


def _info(text: str, ext: str, *, recovered: bool = False, missing: str = "", reason: str = "") -> Reading:
    if not text.strip():
        text = ""
        missing = missing or "全部正文"
        reason = reason or "没有可读取的正文"
    ranges = f"字符 1–{len(text)}" if text else "未读取"
    if text and ext == ".csv":
        ranges += f" · 第 1–{text.count(chr(10)) + 1} 行"
    if text and ext == ".pdf":
        pages = _PAGE.findall(text)
        if pages:
            ranges += f" · 第 {pages[0]} 页至第 {pages[-1]} 页（已读 {len(pages)} 页）"
    status = "missing" if not text else "partial" if missing else "recovered" if recovered else "complete"
    return Reading(
        text,
        dict(
            status=status,
            version=sha256(text.encode()).hexdigest(),
            chars=len(text),
            read_range=ranges,
            missing=missing,
            reason=reason,
            action="请补充缺失部分或拆分同版原件后重新读取" if missing else "",
        ),
    )


def _expand(att: Attachment, data: bytes, ext: str) -> tuple[str, str]:
    if (
        att.source_type in ("feishu", "yuque", "zentao_story", "zentao_task", "figma")
        and att.mime == "text/markdown"
    ):
        # save_source stores an envelope for downloading. Its title and URL
        # have never been part of extraction offsets.
        _, marker, body = data.decode().partition("\n\n来源：")
        if not marker or "\n\n" not in body:
            raise ValueError("unknown snapshot")
        return body.split("\n\n", 1)[1], ""
    if ext in (".pdf", ".csv", ".xlsx", ".docx"):
        with temporary_path(data, ext) as path:
            if ext == ".pdf":
                return doc_parser.pdf_content(str(path), page_limit=MAX_PAGES, limit=MAX_CHARS)
            if ext == ".csv":
                return doc_parser.csv_content(str(path), MAX_CHARS)[0], ""
            if ext == ".xlsx":
                return doc_parser._parse_xlsx(str(path), MAX_CHARS), ""
            return doc_parser.parse_docx(str(path), embedded_ocr=False), ""
    if ext in (".md", ".txt", ".json", ".yaml", ".yml", ".html", ".htm") or att.mime.startswith("text/"):
        try:
            return data.decode("utf-8-sig"), ""
        except UnicodeDecodeError:
            return data.decode("gb18030"), ""
    raise ValueError("unsupported recovery")


def read_attachment(db: Session, att: Attachment) -> Reading:
    """Caller must first resolve the row using the authorized owner and ID."""
    from .credential_guard import check_files, check_source
    check_files([att])
    caption = att.caption or ""
    preview = att.extracted_text or (caption if (att.mime or "").startswith("image/") else "")
    ext = Path(att.filename).suffix.lower()
    pin = _PIN.search(caption)
    count = _COUNT.search(caption)
    pdf = ext == ".pdf"
    cut = _CUT.search(preview)
    if cut and "正文已截断" in caption and cut.start() == int(cut[1]):
        preview = preview[: cut.start()]
    old_pdf = pdf and preview.endswith(_OLD_PDF)
    if old_pdf:
        preview = preview[: -len(_OLD_PDF)]
    gaps = _skipped_pages(preview) if pdf and not pin else []
    if old_pdf:
        gaps.append("第 81 页起")
    legacy = (ext == ".csv" and len(preview) == 40_000) or (
        att.source_type != "upload" and len(preview) == 60_000 and (not count or int(count[1]) > len(preview))
    )
    if not (pin or gaps or legacy or ("正文已截断" in caption and cut)):
        return _info(preview, ext)
    missing = f"第 {len(preview) + 1} 字起"
    if pdf:
        missing = caption.partition("未读")[2].partition("，请核对原件")[0] or "、".join(gaps) or missing
    try:
        if att.size and att.size > object_storage.MAX_FILE:
            raise ValueError("file too large")
        data = (
            object_storage.read_attachment(att)
            if att.object_key
            else object_storage.file_bytes(Path(att.stored_path))[0]
        )
        if (att.size and len(data) != att.size) or (pin and sha256(data).hexdigest() != pin[1]):
            return _info(preview, ext, missing=missing, reason="原件版本已变化，无法沿用旧预览")
        full, unread = _expand(att, data, ext)
        if not full.startswith(preview) or (count and legacy and len(full) != int(count[1])):
            return _info(preview, ext, missing=missing, reason="原件版本与预览不符")
    except Exception:
        # No storage keys, paths, provider errors or raw source data in a card.
        return _info(preview, ext, missing=missing, reason="同版原件不可用或解析失败")
    if not pin and not att.object_key and full != preview:
        # File length and a matching prefix do not establish the version of an
        # unrecorded tail. Object storage independently verifies its content key.
        result = _info(preview, ext, missing=missing, reason="旧预览未保存原件版本，无法核实缺失部分")
        result.info["action"] = "请重新上传同版原件后发起分析"
        return result
    check_source(full)
    if len(full) > MAX_CHARS:
        return _info(full[:MAX_CHARS], ext, missing=f"第 {MAX_CHARS + 1} 字起", reason="已达补取字符上限")
    if unread:
        return _info(full, ext, missing=unread, reason="PDF 页面无可读正文、解析失败或已达补取上限")
    return _info(full, ext, recovered=True)
