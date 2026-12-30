"""Test execution lifecycle. Runner sessions authenticate separately in execution_runner."""
from collections import defaultdict
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy.orm import Session

from ..ai_platform.data_safety import redact
from ..db import get_db
from ..models import User
from ..services import execution_center as ec, object_storage, pilot_defects
from ..services.auth import require_qa

router = APIRouter(prefix="/api/execution", tags=["测试执行与证据"])


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Version(Body):
    version: str = Field(min_length=1, max_length=64)


class Create(Version):
    name: str = Field(min_length=1, max_length=256)
    plan_id: int = Field(ge=1)
    environment: str = Field(min_length=1, max_length=96)
    case_ids: list[int] = Field(min_length=1, max_length=2000)


class Note(Body):
    message: str = Field(min_length=1, max_length=300)
    actual: str = Field("", max_length=2000)


class Manual(Body):
    outcome: Literal["passed", "failed", "blocked", "skipped"]
    actual: str = Field(min_length=1, max_length=2000)
    reference: str = Field("", max_length=500)
    png: str = Field("", max_length=2796204)


class SignOff(Body):
    confirmed: StrictBool
    sync_plan: StrictBool = False


@router.get("/batches")
def batches(library_id: int = Query(1, ge=1), page: int = Query(1, ge=1),
            db: Session = Depends(get_db), user: User = Depends(require_qa)):
    batch, run = ec.ExecutionBatch, ec.ExecutionRun
    query = db.query(batch).filter_by(owner_id=user.id, library_id=library_id)
    rows = query.order_by(batch.id.desc()).limit(30).offset((page - 1) * 30).all()
    grouped = defaultdict(list)
    for r in db.query(run.batch_id, run.state, run.outcome, run.mode).filter(run.batch_id.in_([b.id for b in rows])):
        grouped[r.batch_id].append(r)
    return dict(items=[ec.summary(b, grouped[b.id]) for b in rows], total=query.count())


@router.post("/batches")
def create(body: Create, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    batch = ec.from_plan(db, user, **body.model_dump())
    ec.save(db)
    return ec.batch_detail(db, user, batch.id)


@router.get("/batches/{batch_id}")
def batch_detail(batch_id: int, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    return ec.batch_detail(db, user, batch_id)


@router.get("/runs/{run_id}")
def detail(run_id: int, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    return ec.detail(db, ec.get_run(db, user, run_id))


@router.get("/runs/{run_id}/images/{image_id}")
def image(run_id: int, image_id: int, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    ec.get_run(db, user, run_id)
    row = db.query(ec.ExecutionImage).filter_by(run_id=run_id, id=image_id).one_or_none()
    if not row:
        raise HTTPException(404, "截图不存在")
    data = object_storage.read_file(row.object_key) if row.object_key else row.data
    return Response(data, media_type="image/png", headers={
        "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


@router.post("/runs/{run_id}/manual")
def manual(run_id: int, body: Manual, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    run = ec.get_run(db, user, run_id, lock=True)
    ec.expect(run, "ready")
    evidence = []
    if body.reference or body.png:
        evidence.append(ec.Proof(kind="manual", title="手工核验记录", detail=body.reference or "见附图",
                                 ok=body.outcome == "passed", png=body.png))
    ec.finish(db, run, user.username, body.outcome, body.actual, evidence)
    ec.save(db)
    return ec.detail(db, run)


@router.post("/runs/{run_id}/pause")
def pause(run_id: int, body: Note, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    run = ec.get_run(db, user, run_id, lock=True)
    ec.expect(run, "ready")
    run.state, run.actual = "paused", redact(body.actual)
    ec.log(run, user.username, "手工暂停 · " + body.message)
    ec.save(db)
    return ec.detail(db, run)


@router.post("/runs/{run_id}/resume")
def resume(run_id: int, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    run = ec.get_run(db, user, run_id, lock=True)
    ec.expect(run, "paused")
    if run.mode != "manual":
        raise HTTPException(409, "请在原执行器完成接管并按回车恢复")
    run.state = "ready"
    ec.log(run, user.username, "已恢复手工核验")
    ec.save(db)
    return ec.detail(db, run)


@router.post("/runs/{run_id}/stop")
def stop(run_id: int, body: Note, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    run = ec.get_run(db, user, run_id, lock=True)
    ec.expect(run, "running", "paused", "pairing")
    ec.finish(db, run, user.username, "blocked", body.message, [])
    ec.save(db)
    return ec.detail(db, run)


@router.post("/runs/{run_id}/block")
def block(run_id: int, body: Note, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    """Reject an unsupported verdict while keeping the submitted evidence intact."""
    run = ec.get_run(db, user, run_id, lock=True)
    ec.expect(run, "review")
    if run.outcome not in ("passed", "failed"):
        raise HTTPException(409, "仅通过或失败的待复核记录可改判阻塞")
    reason = redact(body.message)
    run.actual = f"复核阻塞 · {reason}\n原结论（{'通过' if run.outcome == 'passed' else '失败'}） · {run.actual}"
    run.outcome, run.state = "blocked", "done"
    ec.log(run, user.username, "证据不足，已改判阻塞 · " + reason)
    ec.save(db)
    return ec.detail(db, run)


@router.post("/runs/{run_id}/confirm")
def confirm(run_id: int, body: SignOff, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    run = ec.get_run(db, user, run_id, lock=True)
    if not body.confirmed:
        raise HTTPException(422, "请先核对结果和证据")
    ec.confirm(db, user, run, body.sync_plan)
    return ec.detail(db, run)


@router.post("/runs/{run_id}/retest")
def retest(run_id: int, body: Version, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    run = ec.get_run(db, user, run_id, lock=True)
    ec.expect(run, "done")
    batch = db.get(ec.ExecutionBatch, run.batch_id)
    if not batch.plan_id or run.outcome not in ("failed", "blocked", "skipped") or run.mode == "simulation":
        raise HTTPException(409, "请从已确认失败、阻塞或跳过的非模拟用例发起复测")
    defect = pilot_defects.public_for_run(db, run.id)
    if defect and defect["bug_id"] and body.version != defect["fix_version"]:
        raise HTTPException(409, "请刷新关联缺陷并核对修复版本")
    retry = ec.from_plan(db, user, batch.plan_id, f"复测 #{run.id} · {run.case_title}"[:256],
                         body.version, run.environment, [run.case_id], parent=run)
    ec.save(db)
    return ec.batch_detail(db, user, retry.id)
