"""Persistent digital employee identities scoped to a signed-in account and role."""
from datetime import datetime
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import DateTime, ForeignKey, Index, String, UniqueConstraint, func, insert, select
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Mapped, Session, mapped_column

from ..db import Base
from ..models import User
from . import registry

# Only roles with a dispatch adapter are enabled. A role controls its own seed size and label.
DEFAULTS = {"kasiqa": ("小卡", 5)}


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
    return dict(id=worker.id, number=worker.number, name=worker.name)


def list_workers(db: Session, actor: str, role: str = "kasiqa") -> list[dict]:
    """Seed once, without committing unrelated work or releasing the caller's locks."""
    label, count = DEFAULTS[role]
    query = select(Worker).filter_by(actor=actor, role=role).order_by(Worker.number)
    rows = db.scalars(query).all()
    if not rows:
        defaults = [dict(actor=actor, role=role, number=i, name=f"{label} {i:02d}")
                    for i in range(1, count + 1)]
        dialect = sqlite if db.get_bind().dialect.name == "sqlite" else postgresql
        db.execute(dialect.insert(Worker).values(defaults).on_conflict_do_nothing())
        rows = db.scalars(query).all()
    return [public(row) for row in rows]


def add_worker(db: Session, actor: str, role: str, name: str) -> Worker:
    # Serialize additions for this owner in PostgreSQL. SQLite serializes the
    # INSERT itself, so compute the next number inside that same statement.
    if db.get_bind().dialect.name == "postgresql":
        db.execute(select(User.id).filter_by(username=actor).with_for_update())
    list_workers(db, actor, role)
    number = select(func.max(Worker.number) + 1).filter_by(actor=actor, role=role).scalar_subquery()
    return db.scalars(insert(Worker).values(actor=actor, role=role, number=number, name=name)
                      .returning(Worker)).one()
