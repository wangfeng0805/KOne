"""Shared bounded reader for all manually uploaded documents."""
from io import BytesIO
from pathlib import Path
import re
from uuid import uuid4

from fastapi import HTTPException, UploadFile
from PIL import Image

from ..config import settings
from ..db import SessionLocal
from ..domain.errors import SourceError
from ..models import SystemParameter


def max_upload_mb():
    with SessionLocal() as db:
        row = db.get(SystemParameter, "max_upload_mb")
        return row.value if row else settings.MAX_UPLOAD_MB


def max_upload_bytes():
    return max_upload_mb() * 1024**2


def read_upload(file):
    maximum = max_upload_mb()
    limit = maximum * 1024**2
    if file.size is not None and file.size > limit:
        raise HTTPException(413, f"单个文件不能超过 {maximum} MB")
    data = file.file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, f"单个文件不能超过 {maximum} MB")
    if not data:
        raise HTTPException(422, "文件不能为空")
    return data


MAX_PIXELS = 24_000_000
IMAGE_TYPES = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}


def read_screenshot(file: UploadFile, maximum: int, max_pixels: int = MAX_PIXELS) -> tuple[bytes, str]:
    limit = maximum * 1024**2
    if file.size is not None and file.size > limit:
        raise HTTPException(413, f"每张图片不能超过 {maximum} MB")
    data = file.file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, f"每张图片不能超过 {maximum} MB")

    # Derive the response type from decoded content, never from a supplied filename or MIME type.
    try:
        with Image.open(BytesIO(data), formats=list(IMAGE_TYPES)) as image:
            if max(image.size) > 65535:
                raise HTTPException(422, "单边不能超过 65535 像素")
            if image.width * image.height > max_pixels:
                raise HTTPException(422, f"单张图片不能超过 {max_pixels//10_000} 万像素")
            if getattr(image, "is_animated", False):
                raise HTTPException(422, "请上传静态图片")
            media_type = IMAGE_TYPES[image.format]
            image.verify()
        with Image.open(BytesIO(data), formats=list(IMAGE_TYPES)) as image:
            image.load()
    except (OSError, ValueError, SyntaxError, EOFError, Image.DecompressionBombError):
        raise HTTPException(422, "图片无法读取，请上传有效的 PNG、JPEG 或 WebP 图片") from None
    return data, media_type


ALLOWED_MANIFEST_FORMATS = {
    ".doc", ".docx", ".xlsx", ".pdf", ".csv", ".txt", ".md", ".json", ".yaml", ".yml",
    ".jpg", ".jpeg", ".png", ".bmp", ".webp", ".gif",
}


def size_bytes(label):
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([kmgt]?)i?b", label, re.I)
    if match and len(label) < 30:
        unit = {"": 0, "k": 1, "m": 2, "g": 3, "t": 4}[match[2].lower()]
        scale = 1024 if "i" in label.lower() else 1000
        return round(float(match[1]) * scale ** unit)


def display_size(size):
    if not size:
        return ""
    for unit in ("B", "kB", "MB", "GB", "TB"):
        if size < 1000:
            return f"{size:.3g} {unit}"
        size /= 1000
    return "超过 1 TB"


def blocked(item):
    if Path(item["name"]).suffix.lower() not in ALLOWED_MANIFEST_FORMATS:
        return "暂不支持此格式，请转换后上传"
    if item.get("bytes") and item["bytes"] > max_upload_mb() * 1024**2:
        return f"超过单文件 {max_upload_mb()} MB 上限，建议跳过"
    return ""


def entry(name, size, **details):
    if (not isinstance(name, str) or not name.strip() or len(name) > 250
            or re.search(r"[/\\\x00-\x1f]", name) or name.startswith(".")
            or not isinstance(size, str) or len(size) > 30):
        raise SourceError("附件名称或大小无效，请核对源文档")
    item = dict(key=uuid4().hex, name=name, size=size, status="pending", **details)
    item["blocked"] = blocked(item)
    return item


def yuque_files(raw, path):
    if not isinstance(raw, list) or len(raw) > 500:
        raise SourceError("语雀附件清单无效或超过 500 个")
    result = []
    for index, f in enumerate(raw):
        if not isinstance(f, dict) or f.get("index", index) != index:
            raise SourceError("语雀附件位置无效")
        label = f.get("size") or ""
        if not isinstance(label, str):
            raise SourceError("语雀附件大小无效")
        result.append(entry(f.get("name"), label, path=path, index=index, bytes=size_bytes(label)))
    return result
