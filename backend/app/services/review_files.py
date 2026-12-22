"""Per-job attachment manifests. Discovery is metadata only."""
from pathlib import Path
import mimetypes
import re
import tempfile
import unicodedata

from ..domain.errors import SourceError
from . import doc_parser
from . import external_docs as ext
from .uploads import (
    ALLOWED_MANIFEST_FORMATS as _FORMATS,
    blocked,
    display_size,
    entry,
    max_upload_mb,
    read_upload,
    size_bytes,
    yuque_files,
)

# Keep the old transport available for isolated compatibility tests only.
YUQUE_AUTO_DOWNLOAD = False
MANUAL_HINT = "暂不支持自动下载语雀附件。如需使用，请前往语雀自行下载，再在对应文件旁上传。"


def zentao_files(files, seen):
    result = []
    for f in files:
        fid = int(f["id"])
        if fid in seen:
            continue
        seen.add(fid)
        title = f.get("title") or f"附件{fid}"
        suffix = (f.get("extension") or "").lower().lstrip(".")
        if suffix and not title.lower().endswith("."+suffix):
            title += "." + suffix
        size = int(f["size"]) if str(f.get("size")).isdigit() else None
        # Zentao stores an opaque numeric file ID. No filesystem path is taken from its title.
        title = re.sub(r"[/\\\x00-\x1f]", "_", title).strip().lstrip(".") or f"附件{fid}"
        if len(title) > 250:
            title = title[:229] + "…" + title[-20:]
        result.append(entry(title, display_size(size), file_id=fid, bytes=size or None))
    return result


def pending(card):
    return {f["key"]: (group, s, f)
            for group in ("sources", "taskSources") for s in card.get(group, [])
            for f in s.get("files", []) if f["status"] in ("pending", "failed")}


def parse_upload(db, owner, group, source, item, file):
    error = blocked(item)
    if error:
        raise ext.SourceError(error)
    # Chrome appends a copy number before the extension on repeat downloads.
    actual = unicodedata.normalize("NFC", file.filename or "")
    expected = unicodedata.normalize("NFC", item["name"])
    stem, suffix = expected.rsplit(".", 1)
    if not re.fullmatch(re.escape(stem) + r"(?: \([0-9]+\))?\." + re.escape(suffix), actual, re.I):
        raise ext.SourceError(f"文件名与清单不符，请选择「{item['name']}」")
    data = read_upload(file)
    return _parse_attachment(db, owner, group, item, "yuque_file", source["url"], data)


def parse_download(db, owner, card, group, source, item):
    from . import yuque_agent
    from .zentao import ZentaoClient
    if source["source_type"] == "yuque":
        if not YUQUE_AUTO_DOWNLOAD:
            raise ext.SourceError(MANUAL_HINT)
        typ, url = "yuque_file", source["url"]
        data = yuque_agent.download(owner, url, item)
    else:
        typ = "zentao_file"
        with ZentaoClient(card["base_url"]) as zc:
            url = f"{zc.base}file-download-{item['file_id']}-click.html"
            data = zc.download_file(item["file_id"], max_bytes=max_upload_mb() * 1024**2)
        if item["bytes"] and data and len(data) != item["bytes"]:
            raise ext.SourceError("附件大小已变化，请重新读取需求确认")
    if not data or len(data) > max_upload_mb() * 1024**2:
        raise ext.SourceError("附件下载失败、文件为空或超过大小限制")
    return _parse_attachment(db, owner, group, item, typ, url, data)


def _parse_attachment(db, owner, group, item, typ, url, data):
    name = item["name"]
    mime = mimetypes.guess_type(name)[0] or ""
    kind = "image" if mime.startswith("image/") else "prd" if group == "sources" else "design"
    with tempfile.NamedTemporaryFile(suffix=Path(name).suffix) as tmp:
        tmp.write(data)
        tmp.flush()
        caption, text = doc_parser.parse_file(tmp.name, name, mime)
    if not text.strip():
        raise ext.SourceError("未能提取正文，请检查文件内容或跳过该附件")
    att = ext.save_source(db, owner, source_type=typ, title=name, url=url, kind=kind,
                          text=text, data=data, filename=name, mime=mime)
    att.caption = caption or att.caption
    return att

