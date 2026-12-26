"""One-click test analysis of an approved, versioned delivery requirement."""
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import update
from sqlalchemy.orm import Session

from ..ai_platform import dispatch, tracing
from ..ai_platform.work_report import DELEGATED_ANALYSIS
from ..db import get_db
from ..models import GenerationJob, User, Worker
from ..services import delivery_analysis, delivery_review, jobs
from ..services.audit import record
from ..services.auth import require_qa
from ..services.delivery import Project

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


def _existing(db, user, ref):
    link = delivery_analysis.ReviewJob
    rid = db.query(delivery_review.ReviewRound.id).filter_by(**ref).scalar()
    job = (db.query(GenerationJob).join(link, link.job_id == GenerationJob.id)
           .filter(link.review_id == rid, link.actor_id == user.id, GenerationJob.owner == user.username).first())
    return rid, job


@router.get('')
def status(project_id: int = Query(gt=0, lt=2**31), story_id: int = Query(gt=0, lt=2**31),
           round_id: int = Query(gt=0, lt=2**31), db: Session = Depends(get_db), user: User = Depends(require_qa)):
    ref = dict(project_id=project_id, story_id=story_id, round_id=round_id)
    delivery_review.authorize_review(db, user, **ref)
    return _receipt(db, _existing(db, user, ref)[1])


@router.post('', status_code=202)
def assign(body: Handoff, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    # Serialize with concurrent reassessments and HTTP retries, without advancing the project revision.
    if db.get_bind().dialect.name == 'sqlite':
        db.execute(update(Project).where(Project.id == body.project_id).values(revision=Project.revision))
    else:
        db.query(Project.id).filter_by(id=body.project_id).with_for_update().first()
    ref = body.model_dump()
    review = delivery_review.approved_review(db, user, **ref)
    rid, existing = _existing(db, user, ref)
    if existing:
        return _receipt(db, existing)
    title = f"研发需求 SR #{body.story_id} · 第 {body.round_id} 轮 · {review['title']}"
    job = jobs.create(db, user.username, title, 'analysis', [])
    jobs.append(job, delivery_analysis.initialize(job, review))
    db.flush()
    db.add(delivery_analysis.ReviewJob(review_id=rid, actor_id=user.id, job_id=job.id))
    record(db, user.username, '委派测试任务', job.id, title[:120])
    record(db, user.username, '提交需求分析', job.id, DELEGATED_ANALYSIS)
    tracing.snapshot(db, job, '研发评审委派小卡', ref, kind='action')
    dispatch.enqueue(db, job)
    db.commit()
    dispatch.pump()
    db.refresh(job)
    return _receipt(db, job)
