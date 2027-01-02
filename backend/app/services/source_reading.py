"""Bounded expansion of already-authorized attachment snapshots for QA jobs."""

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import re

from sqlalchemy.orm import Session

from ..ai_platform.credentials import has_credentials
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


def _word_diff(label: str, text: str, preview: str, count: int) -> str:
    detail = f"{label}解析 {len(text)} 字"
    if not text.startswith(preview):
        offset = next((i for i, (a, b) in enumerate(zip(text, preview), 1) if a != b), len(text) + 1)
        detail += f"，第 {offset} 字起与预览不同"
    if len(text) != count:
        detail += f"，比登记{'少' if len(text) < count else '多'} {abs(len(text) - count)} 字"
    return detail


def _word_snapshot(data: bytes, preview: str, count: int) -> Reading:
    """Select one complete rendering of a verified object. Never append a foreign tail."""
    from .credential_guard import check_source

    try:
        with temporary_path(data, ".docx") as path:
            current, legacy, nested = doc_parser.word_snapshot_texts(str(path))
    except Exception:
        return _info(preview, ".docx", missing=f"第 {len(preview) + 1} 字起", reason="旧版 Word 原件解析失败")
    matches = {label: text for label, text in (("现版", current), ("旧版", legacy))
               if len(text) == count and text.startswith(preview)}
    ambiguous = len(set(matches.values())) > 1
    if matches and count <= MAX_CHARS and ("现版" in matches or not nested) and not ambiguous:
        # The old renderer skips nested tables and may conceal a field label.
        check_source((current, legacy))
        label, text = next(iter(matches.items()))
        reading = _info(text, ".docx", recovered=True)
        reading.info["read_range"] += f" · Word {label}正文（内嵌图片未核对）"
        return reading

    issues = ["原件摘要一致", _word_diff("现版", current, preview, count),
              _word_diff("旧版", legacy, preview, count)]
    if count > MAX_CHARS:
        issues.append(f"登记 {count} 字超过补取上限 {MAX_CHARS} 字")
    if nested:
        issues.append("旧版未保留嵌套表格")
    if ambiguous:
        issues.append("两版尾部不一致")
    restricted = has_credentials((current, legacy))
    if restricted:
        issues.append("原件含疑似敏感配置，正文尾部已隔离")
    result = _info(preview, ".docx", missing=f"第 {len(preview) + 1} 字起", reason="。".join(issues))
    result.info["action"] = ("请先脱敏，再" if restricted else "请") + "核对正文和内嵌图片，按章节拆分后用新修订重新读取"
    return result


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
    historical = len(preview) == 60_000 and att.source_type != "upload"
    legacy_word = ext == ".docx" and len(preview) == 60_000 and (
        int(count[1]) != len(preview) if count else historical
    )
    legacy = legacy_word or (ext == ".csv" and len(preview) == 40_000) or (
        historical and (not count or int(count[1]) > len(preview))
    )
    if not (pin or gaps or legacy or ("正文已截断" in caption and cut)):
        return _info(preview, ext)
    missing = f"第 {len(preview) + 1} 字起"
    if pdf:
        missing = caption.partition("未读")[2].partition("，请核对原件")[0] or "、".join(gaps) or missing
    if legacy_word and not count:
        return _info(preview, ext, missing=missing, reason="旧版 Word 预览未登记正文全长，无法核对尾部")
    if legacy_word and int(count[1]) < len(preview):
        return _info(preview, ext, missing="正文范围待核对", reason="旧版 Word 登记全长小于预览长度")
    if legacy_word and not (pin or att.object_key):
        return _info(preview, ext, missing=missing, reason="旧预览未保存原件版本，无法核实缺失部分")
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
        if not legacy_word:
            full, unread = _expand(att, data, ext)
            if not full.startswith(preview) or (count and legacy and len(full) != int(count[1])):
                return _info(preview, ext, missing=missing, reason="原件版本与预览不符")
    except Exception:
        # No storage keys, paths, provider errors or raw source data in a card.
        return _info(preview, ext, missing=missing, reason="同版原件不可用或解析失败")
    if legacy_word:
        return _word_snapshot(data, preview, int(count[1]))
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
