"""One checkpoint per batch. Only the owning job can publish a result or pause it."""
import logging
from contextlib import contextmanager
from threading import Lock
from uuid import uuid4

from fastapi import HTTPException

from ..ai_platform.gateway import track
from ..ai_platform import tracing
from ..db import SessionLocal, engine
from ..domain.enums import JobStatus
from ..models import GenerationJob
from . import delegation, job_process, jobs, matrix, matrix_recovery as recovery
from .audit import record
from .turn_guard import lock_writes

log = logging.getLogger(__name__)


_editing = set()
_guard = Lock()


@contextmanager
def edit(job_id):
    """Serialize competing edits on single-process SQLite without locking other jobs."""
    if not job_id or engine.dialect.name != "sqlite":
        yield
        return
    with _guard:
        if job_id in _editing:
            raise HTTPException(409, "正在保存该任务，请稍后重新打开")
        _editing.add(job_id)
    try:
        yield
    finally:
        with _guard:
            _editing.remove(job_id)


def lock_job(db, owner, job_id, *, authorize=True):
    # SQLite ignores FOR UPDATE. Keep the write transaction out of model inference.
    lock_writes(db)
    return jobs.load(db, owner, job_id, lock=True, authorize=authorize)


_locked = lock_job


def _checkpoint(job, card, status, error=""):
    card["analysis"].update(status=status, error=error)
    if job.state.get("delegation"):
        job.state["delegation"]["reason"] = error or {
            "paused": "已暂停，可继续分析剩余资料。",
            "completed": "资料已分析完成，请核对测试范围。",
        }.get(status, "")
    if status in ("running", "pausing"):
        job.status = JobStatus.ANALYSIS
        # A small projection allows polling without loading all messages or citations.
        job.state["matrix_run"] = dict(
            cursor=card["cursor"], total_parts=card["total_parts"], revision=card["revision"],
            point_count=len(card["items"]), analysis=card["analysis"])
    else:
        card["analysis"].pop("retry_index", None)
        job.status = JobStatus.COVERAGE
        job.state.pop("matrix_run", None)
    jobs.save(job)


def recover(job, reason="服务重启，已保留完成的批次。继续时将从未完成的资料开始。"):
    if not job.state.get("matrix_run"):
        return False
    card = jobs.card_of(job, "coverage")
    if not card:
        return False
    card["analysis"]["partial_history"] = True
    _checkpoint(job, card, "paused", reason)
    return True


def start(db, owner, job_id, items, revision):
    job = jobs.load(db, owner, job_id, lock=True)
    card = jobs.card_of(job, "coverage")
    if not card or job.status != JobStatus.COVERAGE or card.get("_submitted"):
        raise HTTPException(409, "任务正在处理或已提交，请重新打开任务")
    delegation.check_access(db, job)
    jobs.verify_files(db, owner, job.state["attachment_ids"])
    if card.get("cursor", 0) >= card.get("total_parts", 0):
        raise HTTPException(409, "资料已全部分析")
    matrix.pin_sources(db, job, card)
    # Save the current choices once. Batches only append to this reviewed snapshot.
    card["items"] = matrix.review(db, job, card, items, revision, refresh=True, changed_only=True)
    return _enqueue(db, job, card, revision)


def resolve(db, owner, job_id, body):
    job = lock_job(db, owner, job_id)
    card = jobs.card_of(job, "coverage")
    if not card or job.status != JobStatus.COVERAGE or card.get("_submitted"):
        raise HTTPException(409, "当前任务正在处理或已提交，请重新打开")
    delegation.check_access(db, job)
    jobs.verify_files(db, owner, job.state["attachment_ids"])
    matrix.check_source(db, job, card)
    if body.revision != card.get("revision", 1):
        raise HTTPException(409, "矩阵已更新，请重新打开任务")
    checked = matrix.review(db, job, card, body.items, body.revision, decisions_only=True)
    if recovery.decisions(checked) != recovery.decisions(card["items"]):
        raise HTTPException(409, "测试点已修改，请先保存并重新匹配")
    matrix.pin_sources(db, job, card)
    if body.action == "retry":
        if body.part_index not in recovery.status(card)["retryable"]:
            raise HTTPException(409, "该段无需重试或已变化，请重新打开任务")
        return _enqueue(db, job, card, body.revision, body.part_index)
    recovery.acknowledge(card, owner, body.basis)
    card["revision"] = body.revision + 1
    if job.state.get("delegation"):
        job.state["delegation"]["reason"] = matrix.blocking_reason(db, job, card) or "已核对已有结果，请确认测试点后继续。"
    jobs.save(job)
    record(db, owner, "核对已有结果", job_id, f"矩阵修订 {body.revision}")
    db.commit()
    return matrix.display(db, job, card)


def _enqueue(db, job, card, revision, retry_index=None):
    owner, job_id = job.owner, job.id
    card["analysis"] = matrix.analysis_of(db, job, card)
    if retry_index is None:
        card["analysis"].pop("retry_index", None)
    else:
        card["analysis"]["retry_index"] = retry_index
    card["analysis"]["run_id"] = uuid4().hex
    card["revision"] = revision + 1
    _checkpoint(job, card, "running")
    from ..ai_platform import dispatch
    dispatch.enqueue(db, job, priority=0, personal_role="kasiqa")
    tracing.snapshot(db, job, "启动分批分析", {"analysis":card["analysis"]}, kind="action")
    record(db, owner, "启动分批分析", job_id, f"已处理 {card['cursor']}/{card['total_parts']} 段")
    db.commit()
    return job.state["matrix_run"]


def progress(db, owner, job_id):
    def live(batch, status):
        return dict(batch, queued=status == JobStatus.QUEUED,
                    batch_current=job_process.running_for(owner, job_id, db))

    row = db.query(GenerationJob.status, GenerationJob.state["matrix_run"]).filter(
        GenerationJob.id == job_id, GenerationJob.owner == owner,
        GenerationJob.state["delivery_review"].as_string().is_(None)).first()
    if row and row[1]:
        return live(row[1], row.status)
    job = jobs.load(db, owner, job_id)
    if batch := job.state.get("matrix_run"):
        return live(batch, job.status)
    card = jobs.card_of(job, "coverage")
    if not card:
        raise HTTPException(409, "当前任务没有测试范围")
    return matrix.display(db, job, card)


def pause(db, owner, job_id, run_id):
    job = lock_job(db, owner, job_id)
    card = jobs.card_of(job, "coverage")
    if not card or not run_id or card.get("analysis", {}).get("run_id") != run_id:
        raise HTTPException(409, "本轮分析已变化，请重新打开任务")
    if not job.state.get("matrix_run"):
        return matrix.display(db, job, card)
    if card["analysis"]["status"] == "running":
        if job.status == JobStatus.QUEUED:
            # A not-yet-started batch can be paused without acquiring the employee.
            from ..ai_platform.dispatch import Ticket
            order = (job.state.get("delegation") or job.state).pop("queue_order")
            db.query(Ticket).filter_by(id=order, actor=owner, job_id=job_id, reserved=None).delete()
            _checkpoint(job, card, "paused")
            tracing.snapshot(db, job, "暂停分批分析", {"analysis":card["analysis"]}, kind="action")
            record(db, owner, "暂停分批分析", job_id)
            db.commit()
            return matrix.display(db, job, card)
        _checkpoint(job, card, "pausing")
        tracing.snapshot(db, job, "申请暂停分批分析", {"analysis":card["analysis"]}, kind="action")
        record(db, owner, "暂停分批分析", job_id)
        db.commit()
    return job.state["matrix_run"]


def _current(job, run_id):
    active = job.state.get("matrix_run")
    return (job.status == JobStatus.ANALYSIS and active and active["analysis"]["run_id"] == run_id)


def record_process(job, card, cursor):
    """Report the actual attempted segment even when a retry did not advance the cursor."""
    retry = card["analysis"].get("retry_index")
    if retry is not None:
        verified = card["parts"][retry].get("outcome") == "model_verified"
        job_process.checkpoint(job, card, "单段重试完成" if verified else "单段重试待核对",
                               f"第 {retry + 1} 段" + ("已提取原文依据。" if verified else "请核对原文和处理结果。"),
                               "ok" if verified else "warning")
    elif card["cursor"] > cursor:
        job_process.checkpoint(job, card, "本批提取完成", f"资料已处理 {card['cursor']} / {card['total_parts']} 段。")


def fail(owner, job_id, run_id, records=(), exc=None):
    with SessionLocal() as db:
        # A revoked project still needs its running marker cleared. Never read or return evidence here.
        job = lock_job(db, owner, job_id, authorize=False)
        if not _current(job, run_id):
            return
        card = jobs.card_of(job, "coverage")
        matrix.count_usage(card["analysis"], records)
        matrix.failed_attempt(card, exc)
        message = "本批分析失败，已保留此前进度。请检查模型和资料权限后重试。"
        job_process.checkpoint(job, card, "本批分析未完成", message, "error")
        _checkpoint(job, card, "failed", message)
        tracing.snapshot(db, job, "分批分析中断", {"analysis":card["analysis"],
                         "error":tracing.error_info(exc) if exc else message}, kind="error", status="error")
        record(db, owner, "分批分析中断", job_id)
        db.commit()


def advance(owner, job_id, run_id):
    """Compute without a write lock, then merge with any concurrent pause request."""
    with job_process.capture(lambda _: None, owner, job_id):
        return _advance(owner, job_id, run_id)


def _advance(owner, job_id, run_id):
    records = []
    try:
        with track(owner, job_id) as records, SessionLocal() as db:
            job = jobs.load(db, owner, job_id)
            if not _current(job, run_id):
                return False
            card = jobs.card_of(job, "coverage")
            revision, cursor = card["revision"], card["cursor"]
            retry = card["analysis"].get("retry_index") is not None
            attempted = card["analysis"]["status"] == "running"
            if attempted:
                delegation.check_access(db, job)
                jobs.verify_files(db, owner, job.state["attachment_ids"])
                from . import task_materials
                with task_materials.bind(db, job), job_process.operation("自动分批提取测试点"):
                    matrix.extend(db, job, card, jobs.build_coverage, automatic=True)
                if card["cursor"] <= cursor and not retry:
                    raise ValueError("Coverage cursor did not advance")
            # This session never writes the job. Its snapshot may predate a pause.
        with SessionLocal() as db:
            job = lock_job(db, owner, job_id)
            if not _current(job, run_id):
                return False
            saved = jobs.card_of(job, "coverage")
            if saved["revision"] != revision or saved["cursor"] != cursor:
                return False
            delegation.check_access(db, job)
            matrix.check_source(db, job, saved)
            paused = saved["analysis"]["status"] == "pausing"
            if attempted:
                record_process(job, card, cursor)
            saved.update(card, revision=revision + 1)
            done = saved["cursor"] >= saved["total_parts"]
            status = "completed" if done else "paused" if paused or retry else "running"
            _checkpoint(job, saved, status)
            if status != "running" and job.state.get("delegation"):
                if reason := matrix.blocking_reason(db, job, saved):
                    job.state["delegation"]["reason"] = reason
            tracing.snapshot(db, job, "分批分析进度", {"analysis":saved["analysis"],
                             "points":saved["items"]}, summary=f"已处理 {saved['cursor']}/{saved['total_parts']} 段")
            if status == "running":
                # Checkpoint the next batch atomically, yielding to other accounts
                # and higher priority interactive work between batches.
                from ..ai_platform import dispatch
                dispatch.enqueue(db, job, priority=2, personal_role="kasiqa", continuing_batch=True)
            if done:
                record(db, owner, "完成分批分析", job_id, f"共 {saved['total_parts']} 段")
            db.commit()
            return status == "running"
    except Exception as exc:
        log.warning("Coverage batch interrupted for job %s (%s)", job_id, type(exc).__name__)
        fail(owner, job_id, run_id, records, exc)
        return False
