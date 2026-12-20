"""Persistent digital employee identities scoped to a signed-in account and role."""
from datetime import datetime
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import DateTime, ForeignKey, Index, String, UniqueConstraint, false, func, insert, select
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Mapped, Session, mapped_column

from ..db import Base
from ..models import User
from . import registry, scheduling

# Only roles with a dispatch adapter are enabled. A role controls its own seed size and label.
DEFAULTS = {"kasiqa": ("小卡", 5)}
# Roles can bind a different policy field or use their own fixed seed count.
RESIDENT_SETTINGS = {"kasiqa": "resident_count"}


def _resident_count(role, config):
    field = RESIDENT_SETTINGS.get(role)
    return getattr(config, field) if field else DEFAULTS[role][1]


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
    # Temporary identities persist for attribution. Only a queue reservation
    # consumes a slot; keeping the identity never keeps a model running.
    temporary: Mapped[bool] = mapped_column(default=False, server_default=false())
    # Logical order among system-provisioned employees only. User-added
    # employees have no auto_slot, regardless of their number or name.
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


def require_role(db: Session, user: User, role: str) -> None:
    if role not in DEFAULTS or registry.visible(db, user).get(role, {}).get("planned", True):
        raise HTTPException(403, "当前账号未开放该角色的数字员工")


def public(worker: Worker) -> dict:
    return dict(id=worker.id, number=worker.number, name=worker.name, temporary=worker.temporary)


def list_workers(db: Session, actor: str, role: str = "kasiqa") -> list[dict]:
    """Seed once, without committing unrelated work or releasing the caller's locks."""
    label, _ = DEFAULTS[role]
    query = select(Worker).filter_by(actor=actor, role=role).order_by(Worker.number)
    rows = db.scalars(query).all()
    if not rows:
        count = _resident_count(role, scheduling.get_config(db))
        defaults = [dict(actor=actor, role=role, number=i, auto_slot=i, name=f"{label} {i:02d}")
                    for i in range(1, count + 1)]
        dialect = sqlite if db.get_bind().dialect.name == "sqlite" else postgresql
        db.execute(dialect.insert(Worker).values(defaults).on_conflict_do_nothing())
        rows = db.scalars(query).all()
    return [public(row) for row in rows]


def _locked_roster(db: Session, actor: str, role: str):
    # Serialize numbering and naming with manual creation and renaming.
    if db.get_bind().dialect.name == "postgresql":
        db.execute(select(User.id).filter_by(username=actor).with_for_update())
    return list(db.scalars(select(Worker).filter_by(actor=actor, role=role)
                           .execution_options(populate_existing=True)))


def _provision(db, actor, role, roster, *, temporary):
    number = max((w.number for w in roster), default=0) + 1
    slot = max((w.auto_slot or 0 for w in roster), default=0) + 1
    names = {w.name for w in roster}
    label, _ = DEFAULTS[role]
    while (name := f"{label} {number:02d}") in names:
        number += 1
    worker = Worker(actor=actor, role=role, number=number, name=name,
                    auto_slot=slot, temporary=temporary)
    db.add(worker)
    roster.append(worker)
    return worker


def temporary_worker(db: Session, actor: str, role: str) -> Worker:
    """Create the next temporary identity only after winning a slot."""
    worker = _provision(db, actor, role, _locked_roster(db, actor, role), temporary=True)
    db.flush()
    return worker


def apply_residency(worker: Worker, config: scheduling.Config):
    if worker.auto_slot is not None and worker.role in DEFAULTS:
        worker.temporary = worker.auto_slot > _resident_count(worker.role, config)


def resize_residents(db: Session, config: scheduling.Config) -> None:
    """Reconcile initialized rosters in the policy transaction; never delete an identity."""
    from .dispatch import Ticket

    busy = set(db.scalars(select(Ticket.reserved).where(Ticket.reserved.is_not(None))))
    rosters = db.query(Worker.actor, Worker.role).filter(
        Worker.role.in_(RESIDENT_SETTINGS)).distinct().order_by(Worker.actor, Worker.role).all()
    for actor, role in rosters:
        roster = _locked_roster(db, actor, role)
        for worker in roster:
            if worker.id not in busy:
                apply_residency(worker, config)
        existing = max((w.auto_slot or 0 for w in roster), default=0)
        for _ in range(existing, _resident_count(role, config)):
            _provision(db, actor, role, roster, temporary=False)


def add_worker(db: Session, actor: str, role: str, name: str) -> Worker:
    # Serialize additions for this owner in PostgreSQL. SQLite serializes the
    # INSERT itself, so compute the next number inside that same statement.
    if db.get_bind().dialect.name == "postgresql":
        db.execute(select(User.id).filter_by(username=actor).with_for_update())
    list_workers(db, actor, role)
    number = select(func.max(Worker.number) + 1).filter_by(actor=actor, role=role).scalar_subquery()
    return db.scalars(insert(Worker).values(actor=actor, role=role, number=number, name=name)
                      .returning(Worker)).one()
