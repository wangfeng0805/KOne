"""Deletion previews use server-owned draft receipts, never requirement numbers."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, StrictBool
from sqlalchemy.orm import Session, lazyload

from ..db import get_db
from ..ai_platform.tracing import TraceEvent
from ..domain.enums import JobStatus
from ..models import DraftReceipt, GenerationJob, RatingImage, TestCase
from ..models.platform import HomeItem
from ..services import cases, credential_guard, jobs, matrix_batches, object_storage, undo
from ..services.audit import batch_item, record
from ..services.auth import require_qa
from .home_context import HomeTask

router = APIRouter(prefix="/api", tags=["deletions"])


class CaseRemoval(BaseModel):
    revisions: dict[int, int] = Field(min_length=1)
    reason: str = Field(max_length=200)


class JobRemoval(BaseModel):
    delete_cases: StrictBool = False
    revisions: dict[int, int] = Field(default_factory=dict)
    reason: str = Field(default="", max_length=200)
    version: str


def remove_cases(db, user, rows, body, origin=""):
    reason = body.reason.strip()
    if not reason:
        raise HTTPException(422, "请填写删除理由")
    if not rows or {c.id:c.revision for c in rows} != body.revisions:
        raise HTTPException(409, "用例范围或版本已变化，请刷新后重新确认")
    changes = []
    for case in rows:
        before = cases.snapshot_case(case)
        cases.update_case(db, case, {"status":"deleted"}, user.display_name or user.username,
                          "删除用例 · " + reason, lifecycle=True)
        changes.append(batch_item(case, before))
    target = f"#{rows[0].id} {rows[0].title}" if len(rows)==1 else f"{len(rows)} 条用例"
    op = record(db, user.username, "删除用例", target, f"{origin}删除理由：{reason} · 可恢复")
    db.flush()
    undo.attach(db, op, changes)
    return op.id


def available(db):
    return db.query(TestCase).options(lazyload(TestCase.attachments)).filter(
        TestCase.status != "deleted").order_by(TestCase.id)


@router.post("/cases/remove")
def delete_cases(body: CaseRemoval, db: Session=Depends(get_db), user=Depends(require_qa)):
    rows = available(db).filter(TestCase.id.in_(body.revisions.keys())).with_for_update().all()
    op = remove_cases(db,user,rows,body)
    db.commit()
    cases.sync_index(db,list(body.revisions))
    return dict(operation_id=op,deleted=len(rows))


def generated(db, job):
    ids = db.query(DraftReceipt.case_id).filter_by(job_id=job.id)
    return available(db).filter(TestCase.id.in_(ids))


def owned_job(db, owner, job_id, *, lock=False):
    query = db.query(GenerationJob).filter_by(id=job_id, owner=owner)
    if lock:
        query = query.with_for_update()
    job = query.first()
    if not job:
        raise HTTPException(404, "任务不存在")
    return job


def check_idle(job):
    if job.status in (*jobs.RUNNING, JobStatus.QUEUED) or job.state.get("task_read_run"):
        raise HTTPException(409,"任务处理中，请等待完成后再删除")


@router.get("/jobs/{job_id}/deletion")
def preview(job_id: str, db: Session=Depends(get_db), user=Depends(require_qa)):
    job = owned_job(db,user.username,job_id)
    check_idle(job)
    return dict(version=job.updated_at.isoformat(),title=credential_guard.redact_credentials(job.title),
                cases=[dict(id=c.id,title=credential_guard.display(c,c.title,include_files=False),revision=c.revision)
                       for c in generated(db,job)])


@router.delete("/jobs/{job_id}")
def delete_job(job_id: str, body: JobRemoval, db: Session=Depends(get_db), user=Depends(require_qa)):
    with matrix_batches.edit(job_id):
        return _delete_job(job_id, body, db, user)


def _delete_job(job_id, body, db, user):
    job = owned_job(db,user.username,job_id,lock=True)
    check_idle(job)
    if job.updated_at.isoformat()!=body.version:
        raise HTTPException(409,"任务已更新，请重新确认")
    safe_title = credential_guard.redact_credentials(job.title)
    op = None
    if body.delete_cases:
        rows = generated(db,job).with_for_update().all()
        op = remove_cases(db,user,rows,body,f"来自任务「{safe_title}」 · ")
    receipts = db.query(DraftReceipt).filter_by(job_id=job.id)
    count = receipts.delete(synchronize_session=False)
    detail = f"同时删除 {len(body.revisions)} 条用例，见操作 #{op}" if op else "保留已入库用例"
    record(db,user.username,"删除分析任务",f"{safe_title} · {job.id}",
           f"任务不可恢复 · {detail} · 原入库记录 {count} 条")
    db.query(TraceEvent).filter_by(job_id=job.id).delete(synchronize_session=False)
    object_storage.delete_rows(db, RatingImage, RatingImage.job_id == job.id)
    # Remove only the live reference and its pin. A fork with source_key is independent.
    key = "job:" + job.id
    db.query(HomeTask).filter_by(owner_id=user.id, external_key=key).delete(synchronize_session=False)
    db.query(HomeItem).filter_by(owner=user.id, kind="job", shortcut=key).delete(synchronize_session=False)
    db.delete(job)
    db.commit()
    if op:
        cases.sync_index(db,list(body.revisions))
    return dict(deleted=len(body.revisions) if op else 0,operation_id=op)
