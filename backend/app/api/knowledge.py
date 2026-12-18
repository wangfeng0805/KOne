"""临时查询文件在请求结束时删除，不进入资料库或生成任务。"""
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..models import User
from ..services import doc_parser, knowledge
from ..services.auth import current_user
from ..services.knowledge_files import DOCUMENTS, IMAGES, chunks, visual_features

router = APIRouter(prefix="/api/knowledge", tags=["knowledge"])


def _read_query(file: UploadFile):
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in DOCUMENTS | IMAGES:
        raise HTTPException(400, "请选择截图、Word、Excel、PDF 或文本文件")
    capacity = settings.MAX_UPLOAD_MB * 1024**2
    with NamedTemporaryFile(suffix=suffix) as tmp:
        while block := file.file.read(1024 * 1024):
            if tmp.tell() + len(block) > capacity:
                raise HTTPException(413, f"文件不能超过 {settings.MAX_UPLOAD_MB}MB")
            tmp.write(block)
        tmp.flush()
        path = Path(tmp.name)
        try:
            if suffix in IMAGES:
                return doc_parser.ocr_image(tmp.name), visual_features(path)
            parts, _ = chunks(path, suffix)
            return "\n".join(text for _, text in parts), None
        except Exception as exc:
            raise HTTPException(400, "无法读取查询文件，请检查文件格式或内容") from exc


@router.post("/search")
def search(q: str = Form("", max_length=4096), file: UploadFile | None = File(None),
           kind: Literal["all", "document", "image", "case"] = Form("all"),
           library_id: int | None = Form(None), limit: int = Form(20, ge=1, le=100),
           db: Session = Depends(get_db), user: User = Depends(current_user)):
    text, visual = _read_query(file) if file else ("", None)
    query = "\n".join(s.strip() for s in (q, text[:2000]) if s.strip())
    if not query and visual is None:
        raise HTTPException(400, "请输入搜索词或选择包含可读取内容的文件")
    result = knowledge.search(db, user.username, query, visual, kind, library_id, limit)
    if len(text) > 2000:
        result["warnings"].append("查询文件较长，已选用前 2000 字作为搜索词")
    if visual is not None and not text.strip():
        result["warnings"].append("截图未识别到文字，可补充关键词查找用例及文档")
    return result
