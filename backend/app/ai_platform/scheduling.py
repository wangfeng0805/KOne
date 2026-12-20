"""Shared scheduling policy and daily turn metrics, independent of employee role."""
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import BigInteger, String, func, update
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Mapped, Session, mapped_column

from ..config import settings
from ..db import Base
from ..models import User

_LOCAL = ZoneInfo("Asia/Shanghai")
TURN_FIELDS = ("priority", "effective_priority", "wait_seconds", "run_seconds", "reason")
RESOURCE_FIELDS = ("temporary", "borrowed", "reclaiming")
_TASK_FIELDS = ("id", "actor", "role", "stage", "worker_name", "status", *TURN_FIELDS)


class ConfigUpdate(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", from_attributes=True)
    global_limit: int = Field(ge=1, le=32)
    resident_count: int = Field(default=5, ge=1, le=32)
    user_limit: int = Field(ge=1, le=32)
    burst_limit: int = Field(default=10, ge=1, le=32)
    borrowing_enabled: bool = True
    queue_limit: int = Field(ge=1, le=500)
    aging_minutes: int = Field(ge=1, le=120)
    revision: int = Field(ge=0, le=2_147_483_647)


class Config(ConfigUpdate):
    @model_validator(mode="after")
    def check_limits(self):
        if self.burst_limit < self.user_limit:
            raise ValueError("弹性上限不得低于单账号基础并发")
        return self


class Policy(Base):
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


def record_resource(db: Session, ticket, worker, action: str, now: datetime) -> None:
    """Record in the same transaction as the reservation or release."""
    if action not in ("borrow", "return", "recover"):
        raise ValueError("未知的调度资源操作")
    at = now.astimezone(timezone.utc).replace(tzinfo=None) if now.tzinfo else now
    db.add(ResourceEvent(actor=ticket.actor, role=ticket.role, job_id=ticket.job_id,
                         worker_name=worker.name if worker else "本人操作",
                         temporary=bool(worker and worker.temporary), borrowed=ticket.borrowed,
                         action=action, at=at))


class DailyTurns(Base):
    __tablename__ = "ai_scheduler_daily_turns"
    day: Mapped[date] = mapped_column(primary_key=True)
    actor: Mapped[str] = mapped_column(String(64), primary_key=True)
    finished: Mapped[int]
    waits: Mapped[int]
    wait_ms: Mapped[int] = mapped_column(BigInteger)
    run_ms: Mapped[int] = mapped_column(BigInteger)


def get_config(db: Session) -> Config:
    row = db.get(Policy, 1, populate_existing=True)
    if row:
        return Config.model_validate(row)
    return Config(global_limit=settings.AI_WORKER_CONCURRENCY, user_limit=5,
                  queue_limit=50, aging_minutes=15, revision=0)


def resolve_config(body: ConfigUpdate, current: Config) -> Config:
    """Retain administrator overrides when an older client omits newer settings."""
    changes = body.model_dump(exclude_unset=True)
    if not current.revision and "burst_limit" not in changes:
        changes["burst_limit"] = max(current.burst_limit, body.user_limit)
    return Config.model_validate({**current.model_dump(), **changes})


def _insert(db, model):
    dialect = sqlite if db.get_bind().dialect.name == "sqlite" else postgresql
    return dialect.insert(model)


def save_config(db: Session, config: Config) -> bool:
    # Revision zero is the implicit initial policy. Race-safe even on first save.
    values = {**config.model_dump(), "revision": config.revision + 1}
    if config.revision == 0:
        stmt = _insert(db, Policy).values(id=1, **values).on_conflict_do_nothing(index_elements=["id"])
    else:
        stmt = (update(Policy).where(Policy.id == 1, Policy.revision == config.revision)
                .values(**values).execution_options(synchronize_session=False))
    # psycopg may report -1 for an INSERT even when the row was saved.
    return db.scalar(stmt.returning(Policy.revision)) == values["revision"]


def _today():
    return datetime.now(_LOCAL).date()


def record_finish(db: Session, ticket, now: datetime) -> None:
    """Count only started turns. Update in the transaction releasing the reservation."""
    if ticket.started_at is None:
        return
    day = now.replace(tzinfo=timezone.utc).astimezone(_LOCAL).date()
    run_ms = max(0, round((now - ticket.started_at).total_seconds() * 1000))
    wait_ms = 0
    if ticket.enqueued_at is not None:
        wait_ms = max(0, round((ticket.started_at - ticket.enqueued_at).total_seconds() * 1000))
    increments = dict(finished=1, waits=int(ticket.enqueued_at is not None), run_ms=run_ms, wait_ms=wait_ms)
    stmt = _insert(db, DailyTurns).values(day=day, actor=ticket.actor, **increments)
    db.execute(stmt.on_conflict_do_update(
        index_elements=["day", "actor"],
        set_={field: getattr(DailyTurns, field) + value for field, value in increments.items()}))


def _daily_totals(db):
    turn = DailyTurns
    finished, waits, wait_ms, run_ms = db.query(
        func.sum(turn.finished), func.sum(turn.waits), func.sum(turn.wait_ms), func.sum(turn.run_ms)
    ).filter(turn.day == _today()).one()
    return dict(finished_today=finished or 0,
                avg_wait_seconds=round(int(wait_ms) / waits / 1000, 2) if waits else 0,
                avg_run_seconds=round(int(run_ms) / finished / 1000, 2) if finished else 0)


def dashboard(db: Session) -> dict:
    from . import dispatch

    config = get_config(db)
    rows = dispatch.snapshot(db, config)
    # A concurrent save may change both the limits and reasons. Refresh once
    # without making every dashboard poll contend with worker reservations.
    latest = get_config(db)
    if latest.revision != config.revision:
        config = latest
        rows = dispatch.snapshot(db, config)
    history = db.query(ResourceEvent).order_by(ResourceEvent.id.desc()).limit(50).all()
    actors = {row["actor"] for row in rows} | {event.actor for event in history}
    names = dict(db.query(User.username, User.display_name).filter(User.username.in_(actors)).all()) if actors else {}
    users, tasks = {}, []
    for row in rows:
        actor = row["actor"]
        display_name = names.get(actor) or actor
        user = users.setdefault(actor, dict(actor=actor, display_name=display_name,
                                            running=0, queued=0, max_wait_seconds=0,
                                            base_running=0, borrowed=0, reclaiming=0, temporary_running=0))
        flags = {key: bool(row.get(key)) for key in RESOURCE_FIELDS}
        user[row["status"]] += 1
        if row["status"] == "queued":
            user["max_wait_seconds"] = max(user["max_wait_seconds"], row["wait_seconds"])
        else:
            # Identity and capacity are independent: a resumed temporary worker
            # may use a base slot, and a personal turn may borrow without a worker.
            user["borrowed" if flags["borrowed"] else "base_running"] += 1
            user["reclaiming"] += int(flags["reclaiming"])
            user["temporary_running"] += int(flags["temporary"])
        tasks.append(dict(display_name=display_name, **flags, **{k: row[k] for k in _TASK_FIELDS}))
    running = sum(u["running"] for u in users.values())
    summary = dict(running=running, queued=len(tasks) - running, active_users=len(users),
                   available=max(0, config.global_limit - running),
                   utilization=round(100 * running / config.global_limit, 1),
                   max_wait_seconds=max((u["max_wait_seconds"] for u in users.values()), default=0),
                   **_daily_totals(db))
    for key in ("base_running", "borrowed", "reclaiming", "temporary_running"):
        summary[key] = sum(u[key] for u in users.values())
    events = [dict(actor=e.actor, display_name=names.get(e.actor) or e.actor, role=e.role,
                   worker_name=e.worker_name, job_id=e.job_id, action=e.action, at=e.at.isoformat() + "Z",
                   temporary=e.temporary, borrowed=e.borrowed) for e in history]
    return dict(config=config.model_dump(), summary=summary, users=list(users.values()), tasks=tasks, events=events)
