"""Shared scheduling policy and daily turn metrics, independent of employee role."""
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import BigInteger, String, func, update
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Mapped, Session, mapped_column

from ..config import settings
from ..db import Base
from ..models import User

_LOCAL = ZoneInfo("Asia/Shanghai")
TURN_FIELDS = ("priority", "effective_priority", "wait_seconds", "run_seconds", "reason")
_TASK_FIELDS = ("id", "actor", "role", "stage", "worker_name", "status", *TURN_FIELDS)


class Config(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", from_attributes=True)
    global_limit: int = Field(ge=1, le=32)
    user_limit: int = Field(ge=1, le=32)
    queue_limit: int = Field(ge=1, le=500)
    aging_minutes: int = Field(ge=1, le=120)
    revision: int = Field(ge=0, le=2_147_483_647)


class Policy(Base):
    __tablename__ = "ai_scheduler_policy"
    id: Mapped[int] = mapped_column(primary_key=True)
    global_limit: Mapped[int]
    user_limit: Mapped[int]
    queue_limit: Mapped[int]
    aging_minutes: Mapped[int]
    revision: Mapped[int]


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
    actors = {row["actor"] for row in rows}
    names = dict(db.query(User.username, User.display_name).filter(User.username.in_(actors)).all()) if actors else {}
    users, tasks = {}, []
    for row in rows:
        actor = row["actor"]
        display_name = names.get(actor) or actor
        user = users.setdefault(actor, dict(actor=actor, display_name=display_name,
                                            running=0, queued=0, max_wait_seconds=0))
        user[row["status"]] += 1
        if row["status"] == "queued":
            user["max_wait_seconds"] = max(user["max_wait_seconds"], row["wait_seconds"])
        tasks.append(dict(display_name=display_name, **{k: row[k] for k in _TASK_FIELDS}))
    running = sum(u["running"] for u in users.values())
    summary = dict(running=running, queued=len(tasks) - running, active_users=len(users),
                   available=max(0, config.global_limit - running),
                   max_wait_seconds=max((u["max_wait_seconds"] for u in users.values()), default=0),
                   **_daily_totals(db))
    return dict(config=config.model_dump(), summary=summary, users=list(users.values()), tasks=tasks)
