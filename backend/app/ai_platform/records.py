"""Cross-agent records. Only the legacy binding knows about test libraries."""
import re
from datetime import date, datetime
from uuid import uuid4

from sqlalchemy import JSON, DateTime, ForeignKey, Index, String, func
from sqlalchemy.orm import Mapped, mapped_column

from ..db import Base


class Space(Base):
    __tablename__ = "ai_spaces"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=lambda: uuid4().hex)
    name: Mapped[str] = mapped_column(String(160))
    legacy_library: Mapped[int | None] = mapped_column(unique=True)


class Profile(Base):
    __tablename__ = "ai_profiles"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    jobs: Mapped[list] = mapped_column(JSON)


class WorkEvent(Base):
    """Completed work, without question text, evidence or case contents."""
    __tablename__ = "ai_work_events"
    # Legacy totals and individual product questions are intentionally not keyed by job.
    __table_args__ = (Index("uq_work_event_job_kind", "actor", "job_id", "kind", unique=True),)
    job_id: Mapped[str | None] = mapped_column(String(64))
    worker_id: Mapped[str | None] = mapped_column(String(64))
    id: Mapped[int] = mapped_column(primary_key=True)
    actor: Mapped[str] = mapped_column(String(64), index=True)
    day: Mapped[date] = mapped_column(index=True)
    kind: Mapped[str] = mapped_column(String(32))
    amount: Mapped[int]


class Run(Base):
    __tablename__ = "ai_runs"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=lambda: uuid4().hex)
    created_at = mapped_column(DateTime(timezone=True), server_default=func.now())
    actor: Mapped[str] = mapped_column(String(64), index=True)
    agent: Mapped[str] = mapped_column(String(32))
    task: Mapped[str] = mapped_column(String(64))
    trace: Mapped[str] = mapped_column(String(64), index=True)
    prompt: Mapped[str] = mapped_column(String(96))
    model: Mapped[str] = mapped_column(String(256))
    status: Mapped[str] = mapped_column(String(32))
    elapsed_ms: Mapped[int]
    input_tokens: Mapped[int | None]
    output_tokens: Mapped[int | None]
    provider: Mapped[str | None] = mapped_column(String(32))
    mode: Mapped[str | None] = mapped_column(String(32))
    cached_tokens: Mapped[int | None]
    pricing: Mapped[str | None] = mapped_column(String(32))
    cost: Mapped[float | None]
    citations: Mapped[list] = mapped_column(JSON)


class Feedback(Base):
    __tablename__ = "ai_draft_feedback"
    job_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    draft_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    actor: Mapped[str] = mapped_column(String(64))
    decision: Mapped[str] = mapped_column(String(16))
    fields: Mapped[list] = mapped_column(JSON)
    case_id: Mapped[int | None]
    created_at = mapped_column(DateTime(timezone=True), server_default=func.now())


class UserRequirement(Base):
    """Library-scoped snapshot, independent of analysis jobs and case history."""
    __tablename__ = "ai_user_requirements"
    library_id: Mapped[int] = mapped_column(ForeignKey("libraries.id", ondelete="CASCADE"), primary_key=True)
    external: Mapped[str] = mapped_column(String(64), primary_key=True)
    title: Mapped[str] = mapped_column(String(512))
    product: Mapped[str] = mapped_column(String(256), default="")
    project: Mapped[str] = mapped_column(String(256), default="")
    status: Mapped[str] = mapped_column(String(32), default="")
    stage: Mapped[str] = mapped_column(String(32), default="")
    priority: Mapped[int | None]
    url: Mapped[str] = mapped_column(String(1024))
    description: Mapped[str]
    acceptance: Mapped[str] = mapped_column(default="")
    requested_date: Mapped[str] = mapped_column(String(10), default="")
    imported_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class RequirementLink(Base):
    __tablename__ = "ai_requirement_links"
    case_id: Mapped[int] = mapped_column(primary_key=True)
    revision: Mapped[int] = mapped_column(primary_key=True)
    requirement: Mapped[str] = mapped_column(String(600), primary_key=True)
    external: Mapped[str] = mapped_column(String(512), index=True)
    library_id: Mapped[int]
    refs: Mapped[dict] = mapped_column(JSON)


def link_case(db, case):
    for key in set(re.split(r"[,，、;；\s]+", case.requirement_ids or "")):
        key = key.lstrip("#")
        if key:
            db.add(RequirementLink(case_id=case.id, revision=case.revision, external=key,
                                   requirement=f"library:{case.library_id}:{key}",
                                   library_id=case.library_id,
                                   refs={"prd": bool(case.prd_doc), "design": bool(case.design_doc)}))


def feedback(db, job, draft, submitted=None, case_id=None):
    fields = []
    if submitted is not None:
        for key in ("title","steps","precondition","priority","keywords","case_type","stage",
                    "version","requirement_ids","product","module_name","menu_l1","menu_l2",
                    "projects","tags","prd_doc","design_doc","attachment_ids","module_path"):
            if key not in submitted:
                continue
            old, new = draft.get(key), submitted[key]
            if key == "steps":
                def normalize(rows):
                    return [(r.get("step"),r.get("expected"),int(r.get("level") or 0)) for r in rows or []]
                old, new = normalize(old), normalize(new)
            if (old or None) != (new or None):
                fields.append(key)
    from . import tracing
    tracing.snapshot(db, job, "丢弃草稿" if submitted is None else "修改采纳" if fields else "采纳草稿",
                     {"draft_id":draft["draft_id"], "case_id":case_id, "fields":fields},
                     kind="action", summary=f"用例 #{case_id}" if case_id else "未采纳")
    db.add(Feedback(job_id=job.id, actor=job.owner, draft_id=draft["draft_id"],
                    decision="rejected" if submitted is None else "edited" if fields else "accepted",
                    fields=fields, case_id=case_id))
