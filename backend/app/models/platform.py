"""AI 平台底座数据模型：知识空间、角色、模型/调度策略、数字员工、队列、调用指标与执行追踪。"""
from datetime import date, datetime, timezone
from uuid import uuid4

from sqlalchemy import (BigInteger, DateTime, ForeignKey, Index, JSON, String,
                        UniqueConstraint, false, func)
from sqlalchemy.orm import Mapped, mapped_column

from ..db import Base


def _utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Space(Base):
    __tablename__ = "ai_spaces"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=lambda: uuid4().hex)
    name: Mapped[str] = mapped_column(String(160))
    legacy_library: Mapped[int | None] = mapped_column(unique=True)


class Profile(Base):
    __tablename__ = "ai_profiles"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    jobs: Mapped[list] = mapped_column(JSON)


class TransferGrant(Base):
    """A role alone never grants raw file or bulk case access to a member."""
    __tablename__ = "ai_transfer_grants"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    download: Mapped[bool] = mapped_column(default=False)
    export: Mapped[bool] = mapped_column(default=False)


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


class InteractiveUsage(Base):
    """One balance per authenticated account and local calendar day across all model modes."""
    __tablename__ = "ai_interactive_usage"
    actor: Mapped[str] = mapped_column(String(64), primary_key=True)
    day: Mapped[date] = mapped_column(primary_key=True)
    tokens: Mapped[int] = mapped_column(BigInteger)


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
    """Library-scoped requirement snapshot (UR/SR), independent of analysis jobs and case history."""
    __tablename__ = "ai_user_requirements"
    library_id: Mapped[int] = mapped_column(ForeignKey("libraries.id", ondelete="CASCADE"), primary_key=True)
    external: Mapped[str] = mapped_column(String(64), primary_key=True)
    kind: Mapped[str] = mapped_column(String(8), default="UR", server_default="UR")
    title: Mapped[str] = mapped_column(String(512))
    product: Mapped[str] = mapped_column(String(256), default="")
    product_line: Mapped[str] = mapped_column(String(256), default="", server_default="")
    project: Mapped[str] = mapped_column(String(256), default="")
    executions: Mapped[str] = mapped_column(String(512), default="", server_default="")
    status: Mapped[str] = mapped_column(String(32), default="")
    stage: Mapped[str] = mapped_column(String(32), default="")
    closed_reason: Mapped[str] = mapped_column(String(64), default="", server_default="")
    priority: Mapped[int | None]
    url: Mapped[str] = mapped_column(String(1024))
    description: Mapped[str]
    acceptance: Mapped[str] = mapped_column(default="")
    requested_date: Mapped[str] = mapped_column(String(10), default="")
    opened_by: Mapped[str] = mapped_column(String(64), default="", server_default="")
    opened_date: Mapped[str] = mapped_column(String(32), default="", server_default="")
    assigned_to: Mapped[str] = mapped_column(String(64), default="", server_default="")
    last_edited_date: Mapped[str] = mapped_column(String(32), default="", server_default="")
    external_links: Mapped[dict] = mapped_column(JSON, default=dict)
    imported_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class RequirementLink(Base):
    __tablename__ = "ai_requirement_links"
    case_id: Mapped[int] = mapped_column(primary_key=True)
    revision: Mapped[int] = mapped_column(primary_key=True)
    requirement: Mapped[str] = mapped_column(String(600), primary_key=True)
    external: Mapped[str] = mapped_column(String(512), index=True)
    library_id: Mapped[int]
    refs: Mapped[dict] = mapped_column(JSON)


class ModelPolicy(Base):
    __tablename__ = "ai_model_policy"
    id: Mapped[int] = mapped_column(primary_key=True)
    revision: Mapped[int]
    mode: Mapped[str] = mapped_column(String(12))
    choices: Mapped[dict] = mapped_column(JSON)
    sealed: Mapped[dict] = mapped_column(JSON)


class SchedulerPolicy(Base):
    __tablename__ = "ai_scheduler_policy"
    id: Mapped[int] = mapped_column(primary_key=True)
    global_limit: Mapped[int]
    resident_count: Mapped[int] = mapped_column(default=5)
    user_limit: Mapped[int]
    burst_limit: Mapped[int] = mapped_column(default=10)
    borrowing_enabled: Mapped[bool] = mapped_column(default=True)
    queue_limit: Mapped[int]
    aging_minutes: Mapped[int]
    revision: Mapped[int]


class ResourceEvent(Base):
    """Immutable, minimal snapshot. A task or temporary worker can outlive its ticket."""
    __tablename__ = "ai_scheduler_resource_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    actor: Mapped[str] = mapped_column(String(64))
    role: Mapped[str] = mapped_column(String(32))
    worker_name: Mapped[str] = mapped_column(String(32))
    job_id: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(12))
    at: Mapped[datetime]  # UTC, matching queue timestamps
    temporary: Mapped[bool]
    borrowed: Mapped[bool]


class DailyTurns(Base):
    __tablename__ = "ai_scheduler_daily_turns"
    day: Mapped[date] = mapped_column(primary_key=True)
    actor: Mapped[str] = mapped_column(String(64), primary_key=True)
    finished: Mapped[int]
    waits: Mapped[int]
    wait_ms: Mapped[int] = mapped_column(BigInteger)
    run_ms: Mapped[int] = mapped_column(BigInteger)


class Worker(Base):
    __tablename__ = "ai_workers"
    __table_args__ = (
        UniqueConstraint("actor", "role", "number"),
        UniqueConstraint("actor", "role", "name"),
    )
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=lambda: uuid4().hex)
    actor: Mapped[str] = mapped_column(String(64))
    role: Mapped[str] = mapped_column(String(32))
    number: Mapped[int]
    name: Mapped[str] = mapped_column(String(32))
    last_idle_at: Mapped[datetime | None] = mapped_column(DateTime)
    temporary: Mapped[bool] = mapped_column(default=False, server_default=false())
    auto_slot: Mapped[int | None]


class Assignment(Base):
    """The original assignee remains attributable even if the task is later removed."""
    __tablename__ = "ai_work_assignments"
    __table_args__ = (Index("ix_ai_assignments_daily", "actor", "role", "assigned_at"),)
    job_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    actor: Mapped[str] = mapped_column(String(64))
    role: Mapped[str] = mapped_column(String(32))
    worker_id: Mapped[str] = mapped_column(ForeignKey("ai_workers.id"))
    assigned_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class AccountTurn(Base):
    """Across all roles, remember who received the last slot even after release."""
    __tablename__ = "ai_account_turns"
    actor: Mapped[str] = mapped_column(String(64), primary_key=True)
    last_served: Mapped[datetime]


class Ticket(Base):
    __tablename__ = "ai_work_queue"
    __table_args__ = {"sqlite_autoincrement": True}
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[str] = mapped_column(String(64), index=True)
    actor: Mapped[str] = mapped_column(String(64))
    role: Mapped[str] = mapped_column(String(32))
    stage: Mapped[str] = mapped_column(String(24))
    preferred: Mapped[str | None] = mapped_column(String(32))
    # A unique reservation, held only while the turn is running.
    reserved: Mapped[str | None] = mapped_column(String(32), unique=True)
    origin: Mapped[str] = mapped_column(String(128), default="")
    priority: Mapped[int] = mapped_column(default=1, server_default="1")
    enqueued_at: Mapped[datetime | None] = mapped_column(default=_utc_now)
    started_at: Mapped[datetime | None]
    personal: Mapped[bool] = mapped_column(default=False, server_default=false())
    admitted_priority: Mapped[int | None]
    borrowed: Mapped[bool] = mapped_column(default=False, server_default=false())
    # Transient snapshot from job.state at claim time. Older jobs used the cloud.
    ai_mode = "cloud"


class TicketJob(Base):
    __tablename__ = "ai_ticket_jobs"
    ticket_id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[str] = mapped_column(String(64), index=True)
    story_id: Mapped[str] = mapped_column(String(64))


class TraceEvent(Base):
    __tablename__ = "ai_trace_events"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=lambda: uuid4().hex)
    created_at: Mapped[datetime] = mapped_column(default=_utc_now, index=True)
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


class HomeItem(Base):
    """Personal shortcuts and read-only summaries, separate from the shared knowledge base."""
    __tablename__ = "ai_home_items"
    __table_args__ = (UniqueConstraint("owner", "shortcut"), Index("ix_home_user_kind", "owner", "kind", "id"))
    id: Mapped[int] = mapped_column(primary_key=True)
    owner: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    library_id: Mapped[int] = mapped_column(default=1, server_default="1")
    kind: Mapped[str] = mapped_column(String(16))
    target: Mapped[str] = mapped_column(String(16))
    shortcut: Mapped[str | None] = mapped_column(String(256))
    pinned: Mapped[bool] = mapped_column(default=False)
    title: Mapped[str] = mapped_column(String(100))
    text: Mapped[str] = mapped_column(String(12000))
    # Only editing the content counts as activity. Pinning must not renew expired history.
    updated: Mapped[datetime] = mapped_column(DateTime, default=_utc_now)


class EvaluationSummary(Base):
    """Anonymized aggregate only. No uploaded samples, prompts or original issues."""
    __tablename__ = 'ai_evaluation_summaries'
    id: Mapped[int] = mapped_column(primary_key=True)
    actor: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    name: Mapped[str] = mapped_column(String(80))
    summary: Mapped[dict] = mapped_column(JSON)
