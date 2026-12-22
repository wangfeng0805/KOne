"""Finite, admin-only diagnostic snapshots for ZenTao Story jobs.

Business records and aggregate model usage keep their own lifetimes. Only
sanitized, visible content is recorded here, never a client or an exception dump.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from hashlib import sha256
import logging
from pathlib import Path
import re
from time import monotonic
from uuid import uuid4

from sqlalchemy import JSON, String
from sqlalchemy.orm import Mapped, mapped_column

from ..db import Base, SessionLocal
from ..models import GenerationJob, SystemParameter
from .trace_privacy import completion_data, sanitize

logger = logging.getLogger(__name__)
RETENTION_KEY = "ai_trace_retention_days"
_buffer = ContextVar("story_trace", default=None)


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class TicketJob(Base):
    __tablename__ = "ai_ticket_jobs"
    ticket_id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[str] = mapped_column(String(64), index=True)
    story_id: Mapped[str] = mapped_column(String(64))


class TraceEvent(Base):
    __tablename__ = "ai_trace_events"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=lambda: uuid4().hex)
    created_at: Mapped[datetime] = mapped_column(default=now, index=True)
    job_id: Mapped[str] = mapped_column(String(64), index=True)
    actor: Mapped[str] = mapped_column(String(64))
    story_id: Mapped[str] = mapped_column(String(64), index=True)
    kind: Mapped[str] = mapped_column(String(16))
    label: Mapped[str] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(16))
    elapsed_ms: Mapped[int | None]
    code_version: Mapped[str] = mapped_column(String(48))
    summary: Mapped[str] = mapped_column(String(512))
    detail: Mapped[dict] = mapped_column(JSON, deferred=True)


@lru_cache(maxsize=1)
def version():
    # A Git ref alone misses uncommitted changes on the local deployment.
    app = Path(__file__).resolve().parents[1]
    digest = sha256()
    for path in sorted([*app.rglob("*.py"), *(app / "ai_platform/prompts").glob("*.txt")]):
        digest.update(path.relative_to(app).as_posix().encode() + b"\0" + path.read_bytes() + b"\0")
    return "backend-" + digest.hexdigest()[:16]


def retention(db):
    config = db.get(SystemParameter, RETENTION_KEY)
    return config.value if config and 1 <= config.value <= 90 else 30


def cutoff(db):
    return now() - timedelta(days=retention(db))


def purge(db):
    return db.query(TraceEvent).filter(TraceEvent.created_at < cutoff(db)).delete(synchronize_session=False)


def maintain():
    try:
        with SessionLocal() as db:
            purge(db)
            db.commit()
    except Exception:
        logger.warning("Trace cleanup unavailable")


def story_number(job):
    for msg in reversed(job.state.get("messages", [])):
        for card in msg.get("cards", []):
            if card.get("type") == "zentao_story":
                code = str((card.get("story") or {}).get("id", ""))
                return code if re.fullmatch(r"[0-9]{1,32}", code) else ""
    if job.state.get("delegation") and (m := re.match(r"^#([0-9]{1,32}) ", job.title)):
        return m[1]
    return ""


def elapsed(start):
    return int((monotonic() - start) * 1000) if start is not None else None


def _event(label, detail, *, kind="stage", status="ok", summary="", start=None):
    return TraceEvent(created_at=now(), kind=kind, label=label[:100], status=status,
                      code_version=version(), elapsed_ms=elapsed(start),
                      summary=str(sanitize(summary))[:512], detail=sanitize(detail))


def snapshot(db, job, label, detail, **options):
    """Snapshots of committed human choices/results follow their business transaction."""
    try:
        number = story_number(job)
        if not number:
            return
        event = _event(label, detail, **options)
        event.actor, event.job_id, event.story_id = job.owner, job.id, number
        db.add(event)
    except Exception:
        logger.warning("Story snapshot unavailable")


def error_info(exc):
    # Provider exception strings can include headers or an entire request.
    info = {"type": type(exc).__name__}
    from .gateway import CloudFailure
    if isinstance(exc, CloudFailure):
        info.update(reason=str(exc), cause=exc.chain, retries=exc.retries, status=exc.status)
    root = Path(__file__).resolve().parents[1]
    tb, locations = exc.__traceback__, []
    while tb:
        filename = Path(tb.tb_frame.f_code.co_filename)
        if filename.is_relative_to(root):
            locations.append(f"{filename.relative_to(root)}:{tb.tb_lineno}")
        tb = tb.tb_next
    if locations:
        info["locations"] = locations[-8:]
    status = getattr(exc, "status_code", None)
    if isinstance(status, int):
        info["status_code"] = status
    if isinstance(getattr(exc, "detail", None), str):
        info["message"] = exc.detail[:1024]
    if isinstance(exc, TimeoutError):
        info["category"] = "超时"
    return info


def failed_read(db, actor, number, exc, start):
    """A failed upstream read has no conversation. Keep it out of the user's job list."""
    try:
        db.rollback()
        event = _event("读取禅道研发需求", {"error":error_info(exc)}, kind="error",
                       summary=type(exc).__name__, status="error", start=start)
        event.actor, event.story_id, event.job_id = actor, str(number), "read-" + uuid4().hex
        db.add(event)
        db.commit()
    except Exception:
        db.rollback()
        logger.warning("Failed read trace unavailable")


@contextmanager
def capture(actor, job_id):
    # Keep failed attempts across a business rollback. Flush after the caller
    # releases the job lock, and never mix these rows into the public metrics API.
    events = []
    token = _buffer.set(events if job_id else None)
    try:
        yield
    finally:
        _buffer.reset(token)
        if events:
            try:
                with SessionLocal() as db:
                    job = db.query(GenerationJob).filter_by(id=job_id, owner=actor).with_for_update().first()
                    number = story_number(job) if job else ""
                    if number:
                        for event in events:
                            event.actor, event.job_id, event.story_id = actor, job_id, number
                        db.add_all(events)
                        db.commit()
            except Exception:
                logger.warning("Model trace unavailable; business result retained")


def model_call(run, params, response, error, *, local):
    events = _buffer.get()
    if events is None or run.agent != "kasiqa":
        return
    try:
        detail = {"route":"本地模型" if local else "云端模型", "request":{k:params[k] for k in (
            "model","temperature","max_tokens","top_p","seed","response_format","tool_choice",
            "messages","tools","stop","max_completion_tokens","frequency_penalty","presence_penalty"
        ) if k in params}, "citations":run.citations}
        if error is None:
            detail["response"] = completion_data(response)
        else:
            detail["error"] = error_info(error)
        label = {"chat":"小卡对话", "analyze":"需求分析", "generate":"用例生成", "coverage":"提取测试点", "review":"草稿自检",
                 "resolve":"核对业务规则", "repair":"修订草稿", "vision":"识别图片"}.get(run.task, run.task)
        event = _event(label, detail, kind="model", status=run.status,
                       summary=detail["route"] + (" · " + type(error).__name__ if error else ""))
        run.id = event.id = uuid4().hex
        event.elapsed_ms = run.elapsed_ms
        events.append(event)
    except Exception:
        logger.warning("Model snapshot unavailable")


def activity(label, detail, started=None):
    events = _buffer.get()
    if events is not None:
        try:
            events.append(_event(label, detail, kind="action", start=started))
        except Exception:
            logger.warning("Trace activity unavailable")


def warning(label, exc=None, **detail):
    events = _buffer.get()
    if events is None:
        return
    try:
        if exc is not None:
            detail["error"] = error_info(exc)
        events.append(_event(label, detail, kind="error" if exc else "action",
                             status="error" if exc else "warning",
                             summary=type(exc).__name__ if exc else ""))
    except Exception:
        logger.warning("Trace warning unavailable")


def inputs(files):
    # Show the actual extracted inputs, excluding storage paths and binary data.
    return [dict(id=f.id, name=f.filename, kind=f.kind, source=f.source_type,
                 text=(f.extracted_text or "")[:65536] + (" [已截断]" if len(f.extracted_text or "")>65536 else ""))
            for f in files]


def read_snapshot(db, job, card, start=None):
    sources = card.get("sources", []) + card.get("taskSources", [])
    failures = sum(s.get("status") != "ok" or bool(s.get("scan_error")) for s in sources)
    snapshot(db, job, "读取需求与关联资料",
             dict(story=card.get("story"), tasks=card.get("tasks"), sources=sources),
             start=start, status="warning" if failures else "ok",
             summary=f"{len(sources)} 项资料，{failures} 项需核对")
