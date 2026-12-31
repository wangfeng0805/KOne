"""Workspace visibility and reuse windows. Business records have their own lifecycle."""
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import SystemParameter, User
from .audit import record
from .auth import require_admin

router = APIRouter(prefix="/api/home", tags=["home"])

_DEFAULTS = dict(active_days=180, history_days=365, knowledge_days=0, experience_days=0)
_LABELS = dict(active_days="活跃上下文", history_days="完整历史",
               knowledge_days="项目知识", experience_days="已审核经验")
_PREFIX = "home.context."
_REVISION = _PREFIX + "revision"
_KEYS = [_PREFIX + key for key in _DEFAULTS] + [_REVISION]


def _snapshot(db: Session) -> dict[str, int]:
    # Read the four settings and their shared revision in the same database snapshot.
    rows = db.execute(select(SystemParameter.key, SystemParameter.value).where(SystemParameter.key.in_(_KEYS)))
    return {**_DEFAULTS, "revision": 0, **{k.removeprefix(_PREFIX): v for k, v in rows}}


def get_policy(db: Session) -> dict[str, int]:
    policy = _snapshot(db)
    del policy["revision"]
    return policy


def _utc(stamp: datetime) -> datetime:
    return stamp.astimezone(timezone.utc) if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def within_days(updated: datetime | None, days: int, *, now: datetime | None = None) -> bool:
    """Inclusive rolling window. SQLite timestamps are naive UTC. Zero means unlimited."""
    if days == 0:
        return True
    return updated is not None and _utc(updated) >= _utc(now or datetime.now(timezone.utc)) - timedelta(days=days)


def stage(updated: datetime | None, policy: dict[str, int], *, now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    if within_days(updated, policy["active_days"], now=now):
        return "active"
    return "history" if within_days(updated, policy["history_days"], now=now) else "archived"


class PolicyIn(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    active_days: int = Field(ge=1, le=3650)
    history_days: int = Field(ge=1, le=3650)
    knowledge_days: int = Field(ge=0, le=3650)
    experience_days: int = Field(ge=0, le=3650)
    revision: int = Field(ge=0)

    @model_validator(mode="after")
    def validate_history(self):
        if self.active_days > self.history_days:
            raise ValueError("完整历史天数不能少于活跃天数")
        return self


@router.get("/context-policy")
def read_policy(response: Response, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    response.headers["Cache-Control"] = "private, no-store"
    return _snapshot(db)


def _duration(days: int) -> str:
    return f"{days} 天" if days else "长期"


@router.put("/context-policy")
def save_policy(body: PolicyIn, response: Response, db: Session = Depends(get_db),
                user: User = Depends(require_admin)):
    response.headers["Cache-Control"] = "private, no-store"
    previous = _snapshot(db)
    conflict = HTTPException(409, "其他管理员已更新策略，请重新加载后再修改")
    if previous["revision"] != body.revision:
        raise conflict
    values = body.model_dump()
    changes = [key for key in _DEFAULTS if previous[key] != values[key]]
    if not changes:
        return previous

    # Claim the next revision before writing any duration. The unique key protects
    # competing first saves, then a conditional update protects subsequent saves.
    values["revision"] += 1
    if body.revision == 0:
        db.add(SystemParameter(key=_REVISION, value=1))
        try:
            db.flush()
        except IntegrityError as error:
            db.rollback()
            raise conflict from error
    else:
        result = db.execute(update(SystemParameter).where(
            SystemParameter.key == _REVISION, SystemParameter.value == body.revision,
        ).values(value=values["revision"]))
        if result.rowcount != 1:
            db.rollback()
            raise conflict
    for key in changes:
        db.merge(SystemParameter(key=_PREFIX + key, value=values[key]))
    detail = "，".join(f"{_LABELS[k]} {_duration(previous[k])} → {_duration(values[k])}" for k in changes)
    record(db, user.username, "修改上下文保留策略", "首页工作区", detail)
    db.commit()
    return values
