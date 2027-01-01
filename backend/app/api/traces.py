"""Administrator-only Story trace index, chronological metadata and on-demand details."""
from datetime import date, datetime, time, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import DateTime, String, case, cast, func, literal, or_, select, union_all
from sqlalchemy.orm import Session

from ..ai_platform import tracing
from ..ai_platform.records import Run
from ..ai_platform.trace_privacy import sanitize
from ..ai_platform.tracing import TicketJob, TraceEvent
from ..db import get_db
from ..models import GenerationJob, SupportTicket, SystemParameter, User
from ..services.audit import record
from ..services.auth import require_admin
from ..services.jobs import rating_images
from ..services.delivery_analysis import ReviewJob
from ..services.delivery_review import ReviewRound


def _private(response: Response):
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(prefix="/api/platform/traces", tags=["AI 执行追踪"],
                   dependencies=[Depends(require_admin), Depends(_private)])
BEIJING = timezone(timedelta(hours=8))
PAGE = 20


def _utc(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _midnight(day):
    return _utc(datetime.combine(day, time.min, BEIJING)).replace(tzinfo=None)


def _index(db, since):
    # Project small columns only. Existing jobs predate the trace table.
    j, e = GenerationJob, TraceEvent
    updated = j.updated_at
    if db.get_bind().dialect.name == "postgresql":
        # Job.updated_at is a timestamp in the database session's time zone.
        updated = func.timezone("UTC", cast(updated, DateTime(timezone=True)))
    # A linked follow-up may be more recent than the last committed matrix.
    last = select(func.max(e.created_at)).where(e.job_id == j.id, e.created_at >= since).correlate(j).scalar_subquery()
    updated = case((last > updated, last), else_=updated)
    delegated = j.state["delegation"]["employee"].as_string().is_not(None)
    story = j.state["messages"][0]["cards"][0]["story"]["id"].as_string()
    jobs = select(j.id.label("job_id"), j.owner.label("actor"), j.title.label("title"),
                  updated.label("updated_at"), j.status.label("status"), j.rating.label("rating"),
                  j.rating_comment, case((delegated, "delegated"), else_="manual").label("mode")).where(
                      j.title.like("#% %"), j.state["delivery_review"]["story_id"].as_integer().is_(None),
                      or_(story.is_not(None), delegated))
    # Only indexed, approved SRs qualify. Project an ID and round in place of a private title.
    rr = ReviewRound
    title = literal("#SR-") + cast(rr.story_id, String) + " 第 " + cast(rr.round_id, String) + " 轮"
    automatic = j.state["delegation"]["auto_dispatch"].as_boolean()
    native = (select(j.id, j.owner, title, updated, j.status, j.rating, literal(""),
                     case((automatic, "automatic"), else_="delegated"))
              .join(ReviewJob, ReviewJob.job_id == j.id)
              .join(rr, rr.id == ReviewJob.review_id)
              .join(User, User.id == ReviewJob.actor_id)
              .where(rr.status == "已通过", User.username == j.owner,
                     j.state["delivery_review"]["story_id"].as_integer() == rr.story_id,
                     j.state["delivery_review"]["project_id"].as_integer() == rr.project_id,
                     j.state["delivery_review"]["round_id"].as_integer() == rr.round_id))
    # Failures before manual intake completes must not create phantom conversations.
    failures = select(e.job_id, e.actor, literal("#") + e.story_id + " 读取失败",
                      e.created_at, literal("failed"), literal(0), literal(""), literal("manual")).where(
                          e.job_id.like("read-%"), e.created_at >= since)
    return union_all(jobs, failures, native).subquery()


def _rows(db, results, since):
    ids = [r.job_id for r in results]
    if not ids:
        return []
    counts = {r.trace: r for r in db.query(Run.trace, func.count().label("calls"),
              func.sum(case((Run.status=="error",1),else_=0)).label("errors"))
              .filter(Run.trace.in_(ids), Run.status != "blocked").group_by(Run.trace)}
    failures = dict(db.query(TraceEvent.job_id, func.count()).filter(
        TraceEvent.job_id.in_(ids), TraceEvent.created_at >= since,
        TraceEvent.kind != "model", TraceEvent.status == "error").group_by(TraceEvent.job_id))
    tickets = dict(db.query(TicketJob.job_id, func.count()).filter(
        TicketJob.job_id.in_(ids)).group_by(TicketJob.job_id))
    images = rating_images(db, [r.job_id for r in results if not r.title.startswith('#SR-')])
    rows = []
    for row in results:
        job = row.job_id
        count = counts.get(job)
        rows.append(dict(job_id=job, story_id=row.title.split(" ", 1)[0][1:], actor=row.actor,
                         title=sanitize(row.title), status=row.status, mode=row.mode, rating=row.rating,
                         rating_comment=sanitize(row.rating_comment), rating_images=images.get(job, []),
                         updated_at=_utc(row.updated_at), calls=count.calls if count else 0,
                         errors=(count.errors if count else 0) + failures.get(job, 0),
                         tickets=tickets.get(job, 0)))
    return rows


@router.get("")
def search(story_id: str = Query("", pattern=r"^(?:#?[0-9]{0,32}|SR-[1-9][0-9]{0,9})$"),
           actor: str = Query("", max_length=64), start: date | None = None,
           rating: str = Query("", pattern=r"^(?:0|[1-5](?:-[1-5])?)?$"),
           end: date | None = None, page: int = Query(1, ge=1, le=1000000), db: Session = Depends(get_db)):
    if (start and end and end < start) or (start and start.year < 2) or (end and end.year >= 9999):
        raise HTTPException(422, "请核对查询日期范围")
    since = tracing.cutoff(db)
    idx = _index(db, since)
    query = db.query(idx)
    if code := story_id.lstrip("#"):
        query = query.filter(idx.c.title.like(f"#{code} %"))
    if rating:
        low, _, high = rating.partition("-")
        if high and int(high) < int(low):
            raise HTTPException(422, "评分上限不能低于下限")
        query = query.filter(idx.c.rating.between(int(low), int(high or low)))
    if actor.strip():
        query = query.filter(idx.c.actor.icontains(actor.strip(), autoescape=True))
    if start:
        query = query.filter(idx.c.updated_at >= _midnight(start))
    if end:
        query = query.filter(idx.c.updated_at < _midnight(end + timedelta(days=1)))
    rows = query.order_by(idx.c.updated_at.desc(), idx.c.job_id.desc()).offset((page-1)*PAGE).limit(PAGE).all()
    return dict(items=_rows(db, rows, since), total=query.count(), page=page, page_size=PAGE,
                retention_days=tracing.retention(db))


class Retention(BaseModel, extra="forbid"):
    days: int = Field(ge=1, le=90, strict=True)


@router.put("/retention")
def change_retention(body: Retention, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    db.merge(SystemParameter(key=tracing.RETENTION_KEY, value=body.days))
    db.flush()
    deleted = tracing.purge(db)
    record(db, admin.username, "调整追踪保留期限", "AI 执行追踪", f"{body.days} 天，清理 {deleted} 条记录")
    db.commit()
    return {"days":body.days}


def _job(db, key, since):
    idx = _index(db, since)
    row = db.query(idx).filter(idx.c.job_id == key).first()
    if row is None:
        raise HTTPException(404, "未找到该执行记录")
    return row


def _event_info(event, run=None):
    return dict(id=event.id, kind=event.kind, label=event.label, status=event.status,
                created_at=_utc(event.created_at), elapsed_ms=event.elapsed_ms,
                code_version=event.code_version, summary=event.summary, has_detail=True,
                **(_model_info(run) if run else {}))


def _model_info(run):
    return dict(model=sanitize(run.model), prompt=run.prompt, input_tokens=run.input_tokens,
                output_tokens=run.output_tokens)


@router.get("/{job_id}")
def timeline(job_id: str, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    since = tracing.cutoff(db)
    row = _job(db, job_id, since)
    runs = {r.id:r for r in db.query(Run).filter_by(trace=job_id, actor=row.actor)}
    events = [_event_info(e, runs.pop(e.id, None)) for e in db.query(TraceEvent).filter_by(
        job_id=job_id, actor=row.actor).filter(TraceEvent.created_at >= since)]
    for run in runs.values():
        events.append(dict(id=run.id, kind="model", label=run.task, status=run.status,
                           created_at=_utc(run.created_at), elapsed_ms=run.elapsed_ms,
                           code_version="", summary="仅有调用统计，未采集详情或已过期",
                           has_detail=False, **_model_info(run)))
    events.sort(key=lambda e: e["created_at"])
    tickets = [] if row.title.startswith("#SR-") else [dict(id=t.id, content=sanitize(t.content), reply=sanitize(t.reply),
                    status=t.status, created_at=_utc(t.created_at))
               for t in db.query(SupportTicket).join(TicketJob, TicketJob.ticket_id==SupportTicket.id)
               .filter(TicketJob.job_id==job_id).order_by(SupportTicket.id.desc())]
    result = dict(job=_rows(db, [row], since)[0], events=events, feedback=tickets,
                  retention_days=tracing.retention(db))
    record(db, admin.username, "查看执行追踪", job_id)
    db.commit()
    return result


@router.get("/{job_id}/events/{event_id}")
def detail(job_id: str, event_id: str, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    since = tracing.cutoff(db)
    row = _job(db, job_id, since)
    data = db.query(TraceEvent.detail).filter_by(id=event_id, job_id=job_id, actor=row.actor).filter(
        TraceEvent.created_at >= since).scalar()
    if data is None:
        raise HTTPException(404, "详情未采集或已过期")
    record(db, admin.username, "查看执行追踪详情", job_id, event_id)
    db.commit()
    return {"detail":data}
