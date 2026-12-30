"""One-click test analysis of an approved, versioned delivery requirement."""
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from ..ai_platform import dispatch
from ..db import get_db
from ..models import User, Worker
from ..services import delivery_review, review_dispatch
from ..services.auth import require_qa

router = APIRouter(prefix='/api/delivery/delegate', tags=['研发管理'])


class Handoff(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    project_id: int = Field(gt=0, lt=2**31)
    story_id: int = Field(gt=0, lt=2**31)
    round_id: int = Field(gt=0, lt=2**31)


def _receipt(db, job):
    if job is None:
        return dict(job_id=None, status=None, worker_id=None, worker_name=None)
    worker_id = job.state['delegation'].get('worker_id')
    worker = db.query(Worker.name).filter_by(actor=job.owner, role='kasiqa', id=worker_id).scalar() if worker_id else None
    return dict(job_id=job.id, status=job.status, worker_id=worker_id, worker_name=worker)


class Automation(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    project_id: int = Field(gt=0, lt=2**31)
    enabled: bool
    expected_mode: Literal["hybrid", "local", "cloud", "chatgpt"] | None = None


@router.put('/automation')
def automation(body: Automation, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    result = review_dispatch.configure(db, user, body.project_id, body.enabled, body.expected_mode)
    db.commit()
    return result


@router.get('')
def status(project_id: int = Query(gt=0, lt=2**31), story_id: int = Query(gt=0, lt=2**31),
           round_id: int = Query(gt=0, lt=2**31), db: Session = Depends(get_db), user: User = Depends(require_qa)):
    ref = dict(project_id=project_id, story_id=story_id, round_id=round_id)
    delivery_review.authorize_review(db, user, **ref)
    return _receipt(db, review_dispatch.existing(db, user, ref)[1])


@router.post('', status_code=202)
def assign(body: Handoff, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    review_dispatch.lock_project(db, body.project_id)
    job = review_dispatch.enqueue(db, user, body.model_dump())
    db.commit()
    dispatch.pump()
    db.refresh(job)
    return _receipt(db, job)
