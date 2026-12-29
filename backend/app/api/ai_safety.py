"""Administrator-only read model. No original user input, prompts or model output."""
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..models import User
from ..services.ai_safety import SecurityEvent as Event
from ..services.auth import require_admin

router = APIRouter(prefix="/api/platform/security", tags=["AI 安全治理"])


@router.get("")
def events(response: Response, actor: str = Query("", max_length=64),
           channel: str = Query("", max_length=32), outcome: str = Query("", max_length=24),
           before: int | None = Query(None, gt=0, le=2147483647),
           days: int = Query(7, ge=1, le=90), db: Session = Depends(get_db),
           _: User = Depends(require_admin)):
    response.headers["Cache-Control"] = "private, no-store"
    query = db.query(Event).filter(Event.created_at >= datetime.now(timezone.utc) - timedelta(days=days))
    for column, value in ((Event.actor, actor), (Event.channel, channel), (Event.outcome, outcome)):
        if value.strip():
            query = query.filter(column == value.strip())
    counts = dict(query.with_entities(Event.outcome, func.count()).group_by(Event.outcome).all())
    if before:
        query = query.filter(Event.id < before)
    rows = query.order_by(Event.id.desc()).limit(51).all()
    return dict(total=sum(counts.values()), counts=counts, more=len(rows) > 50,
                cloud=settings.AI_ALLOW_CLOUD_DATA, images=settings.AI_ALLOW_CLOUD_DATA and settings.AI_ALLOW_CLOUD_IMAGES,
                items=[dict(id=r.id, actor=r.actor, channel=r.channel, outcome=r.outcome, reason=r.reason,
                            time=r.created_at if r.created_at.tzinfo else r.created_at.replace(tzinfo=timezone.utc))
                       for r in rows[:50]])
