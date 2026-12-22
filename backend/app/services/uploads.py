"""Shared bounded reader for all manually uploaded documents."""
from io import BytesIO

from fastapi import HTTPException, UploadFile
from PIL import Image

from ..config import settings
from ..db import SessionLocal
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
            if image.width * image.height > max_pixels:
                raise HTTPException(422, "单张图片不能超过 2400 万像素")
            if getattr(image, "is_animated", False):
                raise HTTPException(422, "请上传静态图片")
            media_type = IMAGE_TYPES[image.format]
            image.verify()
        with Image.open(BytesIO(data), formats=list(IMAGE_TYPES)) as image:
            image.load()
    except (OSError, ValueError, SyntaxError, EOFError, Image.DecompressionBombError):
        raise HTTPException(422, "图片无法读取，请上传有效的 PNG、JPEG 或 WebP 图片") from None
    return data, media_type
