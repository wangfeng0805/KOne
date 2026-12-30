"""意见反馈。截图和正文同事务保存，仅作者和管理员可读取。"""
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session, joinedload, selectinload, undefer

from ..ai_platform.tracing import TicketJob, story_number
from ..db import get_db
from ..models import GenerationJob, SupportImage, SupportTicket, User
from ..services import object_storage
from ..services.audit import record
from ..services.auth import current_user, require_admin
from ..services.uploads import MAX_PIXELS, max_upload_mb, read_screenshot

router = APIRouter(prefix="/api/support", tags=["support"])
Status = Literal["processing", "resolved", "rejected"]


class TicketUpdate(BaseModel):
    status: Status
    reply: str = Field(max_length=2000)


def _timestamp(value: datetime) -> datetime:
    # SQLite's CURRENT_TIMESTAMP is UTC but lacks a timezone.
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _ticket(row: SupportTicket, link: TicketJob | None = None) -> dict:
    return dict(id=row.id, content=row.content, status=row.status, reply=row.reply,
                story_id=link.story_id if link else None, job_id=link.job_id if link else None,
                author=row.author.display_name or row.author.username,
                handler=(row.handler.display_name or row.handler.username) if row.handler else "",
                created_at=_timestamp(row.created_at), updated_at=_timestamp(row.updated_at),
                images=[dict(id=image.id, media_type=image.media_type) for image in row.images])


def _image(file: UploadFile, maximum: int) -> SupportImage:
    data, mime = read_screenshot(file, maximum, MAX_PIXELS)
    return SupportImage(data=data, media_type=mime)


@router.post("")
def submit(content: str = Form(..., max_length=2000), images: list[UploadFile] = File(default_factory=list),
           job_id: str | None = Form(None, max_length=32, pattern=r"^[a-zA-Z0-9_-]*$"),
           db: Session = Depends(get_db), user: User = Depends(current_user)) -> dict:
    content = content.strip()
    if not content or "\x00" in content:
        raise HTTPException(422, "请填写有效的意见内容")
    if len(images) > 5:
        raise HTTPException(422, "每条意见最多上传 5 张图片")
    link = None
    if job_id:
        job = db.query(GenerationJob).filter_by(id=job_id, owner=user.username).first()
        if not job:
            raise HTTPException(404, "任务不存在，请重新选择或取消关联")
        story_id = story_number(job)
        if not story_id:
            raise HTTPException(422, "仅支持关联禅道研发需求分析任务")
        link = TicketJob(job_id=job.id, story_id=story_id)
    ticket = SupportTicket(author=user, content=content)
    if images:
        maximum = min(5, max_upload_mb())
        ticket.images = [_image(file, maximum) for file in images]
        for image in ticket.images:
            object_storage.store(db, image)
    db.add(ticket)
    db.flush()
    if link:
        link.ticket_id = ticket.id
        db.add(link)
    record(db, user.username, "提交意见", f"#{ticket.id}")
    db.commit()
    return _ticket(ticket, link)


@router.get("")
def tickets(response: Response, scope: Literal["mine", "all"] = "mine", status: Status | None = None,
            page: int = Query(1, ge=1), page_size: int = Query(10, ge=1, le=100),
            ticket_id: int | None = Query(None, ge=1, lt=2**31),
            db: Session = Depends(get_db), user: User = Depends(current_user)) -> dict:
    response.headers["Cache-Control"] = "private, no-store"
    query = db.query(SupportTicket)
    if scope == "mine":
        query = query.filter_by(author_id=user.id)
    elif user.role != "admin":
        raise HTTPException(403, "只有管理员可查看全部意见")
    if ticket_id is not None:
        query = query.filter_by(id=ticket_id)
    if status:
        query = query.filter_by(status=status)
    total = query.count()
    rows = (query.add_entity(TicketJob).outerjoin(TicketJob, TicketJob.ticket_id == SupportTicket.id)
            .options(joinedload(SupportTicket.author), joinedload(SupportTicket.handler),
                     selectinload(SupportTicket.images)).order_by(SupportTicket.id.desc()))
    rows = rows.offset((page - 1) * page_size).limit(page_size)
    return {"total": total, "items": [_ticket(row, link) for row, link in rows]}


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
    return _ticket(ticket, db.get(TicketJob, ticket.id))


@router.get("/images/{image_id}")
def screenshot(image_id: int, db: Session = Depends(get_db), user: User = Depends(current_user)) -> Response:
    query = (db.query(SupportImage).options(undefer(SupportImage.data))
             .join(SupportTicket).filter(SupportImage.id == image_id))
    if user.role != "admin":
        query = query.filter(SupportTicket.author_id == user.id)
    image = query.first()
    if not image:
        raise HTTPException(404, "图片不存在")
    return Response(content=object_storage.read(image), media_type=image.media_type,
                    headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})
