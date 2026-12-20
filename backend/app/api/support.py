"""意见反馈。截图和正文同事务保存，仅作者和管理员可读取。"""
from datetime import datetime, timezone
from io import BytesIO
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from PIL import Image
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session, joinedload, selectinload

from ..db import get_db
from ..models import SupportImage, SupportTicket, User
from ..services.audit import record
from ..services.auth import current_user, require_admin
from ..services.uploads import max_upload_mb

router = APIRouter(prefix="/api/support", tags=["support"])
Status = Literal["processing", "resolved", "rejected"]
MAX_PIXELS = 24_000_000
IMAGE_TYPES = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}


class TicketUpdate(BaseModel):
    status: Status
    reply: str = Field(max_length=2000)


def _timestamp(value: datetime) -> datetime:
    # SQLite's CURRENT_TIMESTAMP is UTC but lacks a timezone.
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _ticket(row: SupportTicket) -> dict:
    return dict(id=row.id, content=row.content, status=row.status, reply=row.reply,
                author=row.author.display_name or row.author.username,
                handler=(row.handler.display_name or row.handler.username) if row.handler else "",
                created_at=_timestamp(row.created_at), updated_at=_timestamp(row.updated_at),
                images=[dict(id=image.id, media_type=image.media_type) for image in row.images])


def _image(file: UploadFile, maximum: int) -> SupportImage:
    limit = maximum * 1024**2
    if file.size is not None and file.size > limit:
        raise HTTPException(413, f"每张图片不能超过 {maximum} MB")
    data = file.file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, f"每张图片不能超过 {maximum} MB")

    # Derive the response type from decoded content, never from a supplied filename or MIME type.
    try:
        with Image.open(BytesIO(data), formats=list(IMAGE_TYPES)) as image:
            if image.width * image.height > MAX_PIXELS:
                raise HTTPException(422, "单张图片不能超过 2400 万像素")
            if getattr(image, "is_animated", False):
                raise HTTPException(422, "请上传静态图片")
            media_type = IMAGE_TYPES[image.format]
            image.verify()
        with Image.open(BytesIO(data), formats=list(IMAGE_TYPES)) as image:
            image.load()
    except (OSError, ValueError, SyntaxError, EOFError, Image.DecompressionBombError):
        raise HTTPException(422, "图片无法读取，请上传有效的 PNG、JPEG 或 WebP 图片") from None
    return SupportImage(data=data, media_type=media_type)


@router.post("")
def submit(content: str = Form(..., max_length=2000), images: list[UploadFile] = File(default_factory=list),
           db: Session = Depends(get_db), user: User = Depends(current_user)) -> dict:
    content = content.strip()
    if not content or "\x00" in content:
        raise HTTPException(422, "请填写有效的意见内容")
    if len(images) > 5:
        raise HTTPException(422, "每条意见最多上传 5 张图片")
    ticket = SupportTicket(author=user, content=content)
    if images:
        maximum = min(5, max_upload_mb())
        ticket.images = [_image(file, maximum) for file in images]
    db.add(ticket)
    db.flush()
    record(db, user.username, "提交意见", f"#{ticket.id}")
    db.commit()
    return _ticket(ticket)


@router.get("")
def tickets(response: Response, scope: Literal["mine", "all"] = "mine", status: Status | None = None,
            page: int = Query(1, ge=1), page_size: int = Query(10, ge=1, le=100),
            db: Session = Depends(get_db), user: User = Depends(current_user)) -> dict:
    response.headers["Cache-Control"] = "private, no-store"
    query = db.query(SupportTicket)
    if scope == "mine":
        query = query.filter_by(author_id=user.id)
    elif user.role != "admin":
        raise HTTPException(403, "只有管理员可查看全部意见")
    if status:
        query = query.filter_by(status=status)
    total = query.count()
    rows = query.options(joinedload(SupportTicket.author), joinedload(SupportTicket.handler),
                         selectinload(SupportTicket.images)).order_by(SupportTicket.id.desc())
    rows = rows.offset((page - 1) * page_size).limit(page_size)
    return {"total": total, "items": [_ticket(row) for row in rows]}


@router.patch("/{ticket_id}")
def handle(ticket_id: int, body: TicketUpdate, db: Session = Depends(get_db),
           user: User = Depends(require_admin)) -> dict:
    reply = body.reply.strip()
    if "\x00" in reply or (body.status != "processing" and not reply):
        raise HTTPException(422, "请填写回复内容或驳回原因")
    ticket = db.get(SupportTicket, ticket_id, with_for_update=True)
    if not ticket:
        raise HTTPException(404, "意见不存在")
    ticket.status, ticket.reply, ticket.handler = body.status, reply, user
    record(db, user.username, "处理意见", f"#{ticket.id}", body.status)
    db.commit()
    return _ticket(ticket)


@router.get("/images/{image_id}")
def screenshot(image_id: int, db: Session = Depends(get_db), user: User = Depends(current_user)) -> Response:
    query = db.query(SupportImage.data, SupportImage.media_type).join(SupportTicket).filter(SupportImage.id == image_id)
    if user.role != "admin":
        query = query.filter(SupportTicket.author_id == user.id)
    image = query.first()
    if not image:
        raise HTTPException(404, "图片不存在")
    return Response(content=image.data, media_type=image.media_type,
                    headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})
