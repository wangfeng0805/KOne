"""Owner-scoped test batches. Plan references are historical, not cascading links."""
from __future__ import annotations

import base64
import io
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Literal

from fastapi import HTTPException
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy import JSON, ForeignKey, LargeBinary, String, Text
from sqlalchemy.orm import Mapped, Session, defer, mapped_column
from sqlalchemy.orm.exc import StaleDataError

from ..ai_platform.data_safety import redact
from ..config import settings
from ..db import Base
from ..models import Library, TestCase, TestPlan, TestPlanCase
from . import object_storage, test_plans as plans


class ExecutionBatch(Base):
    __tablename__ = "execution_batches"
    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    library_id: Mapped[int] = mapped_column(index=True)
    plan_id: Mapped[int | None]
    execution_key: Mapped[str] = mapped_column(String(32), default="", server_default="")
    name: Mapped[str] = mapped_column(String(256))
    version: Mapped[str] = mapped_column(String(64))
    environment: Mapped[str] = mapped_column(String(96))
    customer: Mapped[str] = mapped_column(String(96), default="")
    project: Mapped[str] = mapped_column(String(128), default="")
    created_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))


class ExecutionRun(Base):
    __tablename__ = "execution_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("execution_batches.id"), index=True)
    parent_id: Mapped[int | None] = mapped_column(index=True)
    case_id: Mapped[int]
    case_revision: Mapped[int]
    case_title: Mapped[str] = mapped_column(String(512))
    product: Mapped[str] = mapped_column(String(128))
    module_name: Mapped[str] = mapped_column(String(128))
    requirement_ids: Mapped[str] = mapped_column(String(512), default="")
    precondition: Mapped[str] = mapped_column(Text, default="")
    steps: Mapped[list] = mapped_column(JSON)
    priority: Mapped[int]
    version: Mapped[str] = mapped_column(String(64))
    environment: Mapped[str] = mapped_column(String(96))
    baseline: Mapped[dict] = mapped_column(JSON, default=dict)
    pilot: Mapped[bool]
    state: Mapped[str] = mapped_column(String(16), default="ready")
    mode: Mapped[str] = mapped_column(String(16), default="manual")
    outcome: Mapped[str] = mapped_column(String(16), default="")
    actual: Mapped[str] = mapped_column(Text, default="")
    evidence: Mapped[list] = mapped_column(JSON, default=list)
    timeline: Mapped[list] = mapped_column(JSON, default=list)
    synced: Mapped[bool] = mapped_column(default=False)
    code_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    token_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime | None]
    revision: Mapped[int] = mapped_column(nullable=False)
    __mapper_args__ = {"version_id_col": revision}

    @property
    def verified(self):
        return verified(self)


class ExecutionImage(Base):
    __tablename__ = "execution_images"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("execution_runs.id"), index=True)
    object_key: Mapped[str] = mapped_column(String(256), default="")
    data: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)


class Proof(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    kind: Literal["page", "api", "manual"]
    title: str = Field(min_length=1, max_length=120)
    detail: str = Field(min_length=1, max_length=1500)
    ok: StrictBool
    notice: StrictBool | None = None
    readback: StrictBool | None = None
    png: str = Field("", max_length=2796204)


def _image(payload):
    try:
        data = base64.b64decode(payload, validate=True)
        if len(data) > 2 * 1024**2:
            raise ValueError
        with Image.open(io.BytesIO(data), formats=["PNG"]) as source:
            if source.width * source.height > 12_000_000 or source.is_animated:
                raise ValueError
            # Only store decoded pixels. Do not persist EXIF, text chunks or trailing data.
            image = source.convert("RGBA" if "A" in source.getbands() else "RGB")
            image.info.clear()
            output = io.BytesIO()
            image.save(output, format="PNG")
        if output.tell() > 2 * 1024**2:
            raise ValueError
        return output.getvalue()
    except (ValueError, OSError, SyntaxError, Image.DecompressionBombError):
        raise HTTPException(422, "请使用有效的脱敏 PNG 截图，单张不超过 2 MB") from None


def _evidence(db, run, items):
    result, images, total = [], [], 0
    for item in items:
        row = dict(kind=item.kind, title=redact(item.title), detail=redact(item.detail), ok=item.ok)
        if item.readback is not None:
            row.update(notice=item.notice, readback=item.readback)
        if item.png:
            data = _image(item.png)
            total += len(data)
            if total > 6 * 1024**2:
                raise HTTPException(422, "单次执行截图合计不能超过 6 MB")
            img = ExecutionImage(run_id=run.id)
            if settings.OBJECT_STORAGE_BACKEND == "s3":
                img.object_key = object_storage._put_file(db, "execution", data, "image/png")
            else:
                img.data = data
            db.add(img)
            images.append((row, img))
        result.append(row)
    if images:
        _persist(db, commit=False)
        for row, img in images:
            row["image"] = f"/api/execution/runs/{run.id}/images/{img.id}"
    return result


def expect(run, *states):
    if run.state not in states:
        raise HTTPException(409, "执行状态已变化，请刷新后核对")


def log(run, actor, message):
    entry = dict(at=datetime.now(timezone.utc).isoformat(timespec="seconds"), actor=actor,
                 message=redact(message), state=run.state)
    run.timeline = [*(run.timeline or []), entry]


def _persist(db, *, commit):
    try:
        if commit:
            db.commit()
        else:
            db.flush()
    except StaleDataError:
        db.rollback()
        raise HTTPException(409, "执行已由其他窗口更新，请刷新") from None


def save(db):
    _persist(db, commit=True)


def get_run(db, user, run_id, lock=False):
    query = db.query(ExecutionRun).join(ExecutionBatch).filter(
        ExecutionRun.id == run_id, ExecutionBatch.owner_id == user.id)
    run = (query.with_for_update() if lock else query).one_or_none()
    if not run:
        raise HTTPException(404, "执行记录不存在")
    return run


def failed_run(db, user, run_id):
    run = get_run(db, user, run_id, lock=True)
    if not run.verified or run.outcome != "failed":
        raise HTTPException(409, "仅已确认的实测或手工失败可创建缺陷")
    return run


def _check_transfer_proof(run, outcome, evidence):
    # The save notice is observed before the reload. Attach both observations to
    # the masked readback image, without adding raw messages or another image.
    checks = [e for e in evidence if e.model_fields_set & {"notice", "readback"}]
    if checks:
        item = checks[0]
        if (len(checks) != 1 or run.mode == "manual" or not run.pilot or item.kind != "page"
                or not item.png or item.readback is None or "notice" not in item.model_fields_set
                or item.ok != (item.notice is True and item.readback)
                or (item.readback and item.notice is None and outcome != "blocked")):
            raise HTTPException(422, "保存提示和同卡回读须对应同一张回读截图，取证中断请标记阻塞。")
    elif run.mode != "manual" and run.pilot and outcome == "passed":
        raise HTTPException(422, "缺少本次成功提示和同卡回读证据，请升级执行器并核查记录，勿重复转赠。")


def _transfer_proof_missing(run):
    """Old completed runs remain readable. Missing evidence cannot authorize new decisions."""
    return run.pilot and run.mode != "manual" and run.outcome == "passed" and not any(
        e.get("kind") == "page" and e.get("image") and e.get("ok") is True
        and e.get("notice") is True and e.get("readback") is True for e in run.evidence
    )


def require_transfer_proof(run):
    if _transfer_proof_missing(run):
        raise HTTPException(409, "旧执行结果缺少成功提示或同卡回读证据。请先核查记录，勿重复转赠。")


def finish(db, run, actor, outcome, actual, evidence):
    """Receiving evidence never signs off a case or touches a plan."""
    if not actual.strip() or outcome not in ("passed", "failed", "skipped", "blocked") or len(evidence) > 12:
        raise HTTPException(422, "请如实填写结果，证据最多 12 项")
    if run.mode == "manual":
        if any(e.kind != "manual" for e in evidence):
            raise HTTPException(422, "手工记录只能提交手工证据")
    elif any(e.kind == "manual" for e in evidence):
        raise HTTPException(422, "执行器只能提交页面和接口证据")
    _check_transfer_proof(run, outcome, evidence)
    if outcome in ("passed", "failed"):
        if run.mode == "manual":
            if not evidence:
                raise HTTPException(422, "请提供脱敏记录编号或截图")
        else:
            if not any(e.kind == "page" and e.png for e in evidence) or not any(e.kind == "api" for e in evidence):
                raise HTTPException(422, "缺少页面截图或接口核验，请先标记阻塞")
            if (outcome == "passed") != all(e.ok for e in evidence):
                raise HTTPException(422, "核验结论与断言不一致")
    run.evidence = _evidence(db, run, evidence)
    run.actual, run.outcome = redact(actual), outcome
    run.code_hash = run.token_hash = run.expires_at = None
    run.state = "review"
    log(run, actor, "已提交结果，等待人工复核")


def verified(run):
    return run.state == "done" and run.mode in ("manual", "live") and run.outcome in ("passed", "failed")


def summary(batch, rows):
    total = len(rows)
    done = sum(r.state == "done" for r in rows)
    count = sum(verified(r) for r in rows)
    metrics = dict(total=total, done=done, verified=count,
                   passed=sum(verified(r) and r.outcome == "passed" for r in rows),
                   simulated=sum(r.state == "done" and r.mode == "simulation" for r in rows),
                   progress=round(done * 100 / max(total, 1), 1), coverage=round(count * 100 / max(total, 1), 1))
    return dict(id=batch.id, library_id=batch.library_id, plan_id=batch.plan_id, name=batch.name,
                environment=batch.environment, version=batch.version, customer=batch.customer,
                project=batch.project, created_at=batch.created_at.isoformat() + "Z", metrics=metrics)


def _row(r):
    return dict(id=r.id, batch_id=r.batch_id, parent_id=r.parent_id, case_id=r.case_id,
                case_title=r.case_title, priority=r.priority, case_revision=r.case_revision,
                product=r.product, module_name=r.module_name, state=r.state, mode=r.mode, pilot=r.pilot,
                outcome=r.outcome, verified=r.verified, synced=r.synced, evidence_count=len(r.evidence))


def detail(db, run):
    from .pilot_defects import public_for_run
    retries = []
    if run.state == "done":
        batch = db.get(ExecutionBatch, run.batch_id)
        children = (db.query(ExecutionRun.id, ExecutionRun.state, ExecutionRun.version, ExecutionRun.outcome)
                    .join(ExecutionBatch).filter(ExecutionBatch.owner_id == batch.owner_id,
                                                 ExecutionRun.parent_id == run.id).order_by(ExecutionRun.id.desc()))
        retries = [dict(child._mapping) for child in children]
    missing = _transfer_proof_missing(run)
    return dict(**_row(run), transfer_proof_missing=missing, environment=run.environment, version=run.version, steps=run.steps,
                precondition=run.precondition, requirement_ids=run.requirement_ids, actual=run.actual, retests=retries,
                evidence=run.evidence, timeline=run.timeline, defect=public_for_run(db, run.id),
                can_sync=bool(not missing and run.baseline.get("sync") and run.mode != "simulation"
                              and run.outcome in ("passed", "failed")),
                expires_at=run.expires_at.isoformat() + "Z" if run.expires_at else None)


def batch_detail(db, user, batch_id):
    batch = db.query(ExecutionBatch).filter_by(id=batch_id, owner_id=user.id).one_or_none()
    if not batch:
        raise HTTPException(404, "执行批次不存在")
    # Batch refreshes (including polling) never need the large frozen steps or the audit trail.
    runs = (db.query(ExecutionRun).options(defer(ExecutionRun.steps), defer(ExecutionRun.timeline),
                                           defer(ExecutionRun.precondition), defer(ExecutionRun.actual))
            .filter_by(batch_id=batch.id).order_by(ExecutionRun.priority, ExecutionRun.id).all())
    return dict(**summary(batch, runs), runs=[_row(r) for r in runs])


def _baseline(plan, case, pc, scope, version):
    return dict(pc_id=pc.id, count=pc.execution_count, status=pc.exec_status, added=pc.added_at.isoformat(),
                expectation=plans._expectation_key(scope, case),
                sync=plan.version == version and plan.environment == scope.environment)


def from_plan(db, user, plan_id, name, version, environment, case_ids, parent=None):
    plan = plans._load_plan(db, plan_id, lock=True)
    if parent:
        source = db.get(ExecutionBatch, parent.batch_id)
        if (source.execution_key != plan.execution_key or source.library_id != plan.library_id
                or source.customer != plan.customer or source.project != plan.project):
            raise HTTPException(409, "原计划已移除或适用范围已变化，请从当前计划新建批次")
    if plan.status != "active":
        raise HTTPException(409, "请从进行中的测试计划创建批次")
    if len(set(case_ids)) != len(case_ids):
        raise HTTPException(422, "批次内不能重复选择同一用例")
    rows = (db.query(TestPlanCase, TestCase).join(TestCase, TestCase.id == TestPlanCase.case_id)
            .filter(TestPlanCase.plan_id == plan.id, TestCase.id.in_(case_ids),
                    TestCase.library_id == plan.library_id, TestCase.status.notin_(["deleted", "deprecated"]))
            .order_by(TestCase.priority, TestPlanCase.id).all())
    if len(rows) != len(case_ids):
        raise HTTPException(409, "有用例已移除、废弃或不在本计划中")
    scope = SimpleNamespace()
    plans._set_context(scope, plan.customer, plan.project, environment)
    batch = ExecutionBatch(owner_id=user.id, library_id=plan.library_id, plan_id=plan.id, execution_key=plan.execution_key,
                           name=name, version=version, **plans._context(scope))
    db.add(batch)
    db.flush()
    for pc, case in rows:
        key = parent.baseline["expectation"] if parent else None
        snapshot = plans._snapshot(scope, case, key)
        if parent and (parent.baseline["pc_id"] != pc.id or parent.baseline["added"] != pc.added_at.isoformat()
                       or parent.case_revision != case.revision or snapshot["steps"] != parent.steps):
            raise HTTPException(409, "原计划用例或步骤已变化，请重新创建批次")
        path = case.product + case.module_name + case.menu_l1 + case.menu_l2 + case.title
        pilot = ("会员卡" in path and "次卡" in path and "转赠" in path and "赠" in case.title
                 and not any(x in case.title for x in ("部分转赠", "拆分转赠", "拆赠")))
        run = ExecutionRun(batch_id=batch.id, parent_id=parent.id if parent else None, case_id=case.id,
                           case_revision=case.revision, case_title=case.title, product=case.product,
                           module_name=case.module_name, precondition=case.precondition, steps=snapshot["steps"],
                           requirement_ids=case.requirement_ids, priority=case.priority, version=version,
                           environment=batch.environment, pilot=pilot, state="ready",
                           baseline=_baseline(plan, case, pc, scope, version))
        log(run, user.username, f"从执行 #{parent.id} 创建复测" if parent else "已冻结计划用例与适用预期")
        db.add(run)
    return batch


def new_demo(db, user, library_id):
    if not db.get(Library, library_id):
        raise HTTPException(404, "用例库不存在")
    batch = ExecutionBatch(owner_id=user.id, library_id=library_id, name="次卡转赠 · 离线演练",
                           version="DEMO", environment="本机模拟")
    db.add(batch)
    db.flush()
    run = ExecutionRun(batch_id=batch.id, case_id=0, case_revision=1, case_title="会员卡 · 次卡整卡转赠",
                       product="会员卡", module_name="次卡", priority=1, version=batch.version,
                       environment=batch.environment, mode="simulation", pilot=True, state="running",
                       precondition="模拟持卡人有 3 次可用次数，仅使用离线样例",
                       steps=[dict(step="将次卡转赠给模拟接收人", expected="接口成功，刷新后归属接收人，剩余 3 次")])
    log(run, user.username, "离线演练，不操作业务系统")
    db.add(run)
    db.flush()
    return run


def confirm(db: Session, user, run, sync):
    expect(run, "review")
    require_transfer_proof(run)
    run.state = "done"
    run.synced = sync
    log(run, user.username, "已人工确认并同步原计划" if sync else "已人工确认，仅保存在批次内")
    if not sync:
        save(db)
        return
    batch = db.get(ExecutionBatch, run.batch_id)
    if not run.verified or not run.baseline.get("sync"):
        raise HTTPException(409, "仅版本和环境一致的实测或手工通过、失败结果可同步")
    plan = plans._load_plan(db, batch.plan_id, lock=True)
    pc = db.get(TestPlanCase, run.baseline["pc_id"], with_for_update=True)
    case = db.get(TestCase, run.case_id, with_for_update=True)
    if (plan.execution_key != batch.execution_key or plan.status != "active" or not pc or pc.plan_id != plan.id or pc.case_id != run.case_id or
            not case or case.status in ("deleted", "deprecated") or case.library_id != batch.library_id or
            _baseline(plan, case, pc, plan, run.version) != run.baseline or
            plans._snapshot(plan, case, run.baseline["expectation"])["steps"] != run.steps):
        raise HTTPException(409, "计划、预期或执行记录已变化，可取消同步后单独保存")
    # record_execution commits the plan and this confirmation together. A stale
    # run must fail before writing the independent plan execution log.
    _persist(db, commit=False)
    plans.record_execution(db, plan_id=plan.id, case_id=case.id, actor=user.username, exec_status=run.outcome,
                           actual_result=f"[执行 #{run.id} · {'实测' if run.mode == 'live' else '手工'}] {run.actual}",
                           expectation_key=run.baseline["expectation"], step_results=[])
