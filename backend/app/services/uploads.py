"""Shared bounded reader for all manually uploaded documents."""
from fastapi import HTTPException
from ..db import SessionLocal
from ..models import SystemParameter


def max_upload_mb():
    with SessionLocal() as db:
        row = db.get(SystemParameter, "max_upload_mb")
        return row.value if row else 10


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
