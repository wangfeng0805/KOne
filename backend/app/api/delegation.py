"""Intake for user-initiated assignments. A task survives leaving the workspace."""
from queue import Queue
from time import monotonic
import logging
from typing import Literal
from uuid import uuid5, NAMESPACE_URL

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import chat, zentao
from ..ai_platform import dispatch, interrupts, workforce, tracing
from ..db import get_db, SessionLocal
from ..services.ai_safety import check_request
from ..models import GenerationJob, Library, User
from ..schemas import ChatRequest
from ..services.work_skills import SkillIds
from ..services import delegation, job_process, jobs, matrix_batches, process_sources, review_files, turn_guard, yuque_agent
from ..services.audit import record
from ..services.auth import require_qa

router = APIRouter(prefix="/api/zentao/delegate", tags=["zentao"],
                   dependencies=[Depends(yuque_agent.select_reader)])
log = logging.getLogger(__name__)


class Assignment(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    request_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    url: str = Field(min_length=1, max_length=2048)
    note: str = Field(default="", max_length=4000)
    skill_ids: SkillIds = Field(default_factory=list)
    library_id: int = Field(default=1, ge=1)
    include_tasks: StrictBool = False
    # P0 is assigned only by the server for interactive continuations and retries.
    priority: int = Field(default=1, ge=1, le=3, strict=True)
    worker_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    sources: list[Literal["database", "knowledge"]] = Field(default_factory=list, max_length=2, description="本次授权的历史用例库或公司知识库（含规则、设计与代码片段）")


def _receipt(job):
    return dict(job_id=job.id, status=job.status, worker_id=job.state["delegation"].get("worker_id"))


def _submit(job, db, priority):
    dispatch.enqueue(db, job, origin=yuque_agent.reader_id(), priority=priority)
    db.commit()
    dispatch.pump()
    db.refresh(job)
    return _receipt(job)


@router.post("", status_code=202)
def assign(body: Assignment, user: User = Depends(require_qa), db: Session = Depends(get_db)):
    check_request(user.username, "delegate", body.note)
    info = zentao.story_info(body.url)
    if not db.get(Library, body.library_id):
        raise HTTPException(404, "用例库不存在")
    # Per-account idempotency even if an HTTP retry races the first commit.
    key = uuid5(NAMESPACE_URL, f"kasi:delegate:{user.id}:{body.request_id}").hex
    # The original preference is immutable even after automatic assignment.
    params = dict(employee="kasiqa", requested_worker_id=body.worker_id,
                  **body.model_dump(exclude={"request_id", "worker_id"}))
    job = jobs.create(db, user.username, f"#{info['story_id']} 禅道需求", "reading", [])
    job.id = key
    job.state.update(library_id=body.library_id, skill_ids=body.skill_ids,
                     delegation=dict(params, worker_id=body.worker_id))
    jobs.append(job, "已提交委派，接单后将读取需求及关联资料。")
    record(db, job.owner, "委派测试任务", key, f"禅道 #{info['story_id']} · 小卡")
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        existing = jobs.load(db, user.username, key)
        previous = existing.state.get("delegation", {})
        defaults = {"priority": 1, "skill_ids": []}
        if any(previous.get(k, defaults.get(k)) != v for k, v in params.items()):
            raise HTTPException(409, "本次委派已提交，请重新发起新任务")
        return _receipt(existing)
    if db.get(workforce.Assignment, key):
        raise HTTPException(409, "该委派任务已删除，请发起新的委派")
    tracing.snapshot(db, job, "委派小卡", {"note":body.note,"sources":body.sources,
                     "include_tasks":body.include_tasks,"priority":body.priority}, kind="action")
    return _submit(job, db, body.priority)


@router.post("/{job_id}/retry", status_code=202)
def retry(job_id: str, user: User = Depends(require_qa), db: Session = Depends(get_db)):
    with matrix_batches.edit(job_id):
        return _retry(db, user, job_id)


def _retry(db, user, job_id):
    job = jobs.load(db, user.username, job_id, lock=True)
    if (job.status not in jobs.RETRYABLE or not job.state.get("delegation") or job.state.get("delivery_review")
            or jobs.card_of(job, "zentao_story")):
        raise HTTPException(409, "仅可重试尚未读取成功的委派任务")
    job.status = "reading"
    job.state["human_before_drafts"] = True
    job.state["delegation"].pop("reason", None)
    jobs.append(job, "已提交重新读取需求的请求。")
    record(db, user.username, "重试委派读取", job.id)
    tracing.snapshot(db, job, "重试读取需求", {}, kind="action")
    return _submit(job, db, 0)


def _intake(db, job):
    options = job.state["delegation"]
    result = zentao.fetch_story(options["url"], db, job.owner)
    interrupts.checkpoint()
    jobs.story_job(db, job.owner, result, job=job)
    record(db, job.owner, "读取禅道需求", f"任务 {job.id}", "测试数字员工 · 小卡")
    card = jobs.card_of(job, "zentao_story")
    if options["include_tasks"] and card["tasks"]:
        if len(card["tasks"]) > 20:
            return "关联研发任务超过 20 项，请选择本次需要分析的任务。"
        request = zentao.TasksReq(base_url=card["base_url"], story_id=card["story"]["id"],
                                   task_ids=card["_taskChecked"])
        with job_process.operation(f"读取 {len(request.task_ids)} 项关联研发任务") as step:
            zentao.fetch_tasks(request, db, job.owner, job)
            if card["task_read"]["status"] != "done":
                step.update(status="warning", detail="部分任务未读取成功，可单独重试。")
                return "部分关联任务未读取成功，请单独重试或核对资料范围。"
            if any(s.get("missing_images") for s in card["taskSources"]):
                step.update(status="warning", detail="部分正文图片未读全，请核对原文。")
                return "任务正文已保存，部分正文图片未读全，请核对原文后再分析。"
    else:
        card.update(_taskChecked=[], _phase="done")
    if any(s.get("status") != "ok" or s.get("scan_error") for s in card["sources"] + card["taskSources"]):
        return "部分关联资料未读取成功，请补充资料或核对范围。"
    if review_files.pending(card):
        return "发现待确认的附件，请选择需要解析的资料。"
    return ""


def _story_url(raw: str) -> str:
    try:
        info = zentao.parse_story_url(raw)
    except Exception:
        return ""
    return info["url"] or f"{info['base_url']}story-view-{info['story_id']}.html"


def _personal_intake(db: Session, job: GenerationJob, started: float) -> None:
    """首页自己测试只读取需求。关联任务、资料范围和后续分析都留给本人确认。"""
    options = job.state["personal_story"]
    if not db.get(Library, options["library_id"]):
        raise HTTPException(404, "用例库不存在")
    story_url = _story_url(options.get("url", ""))
    detail = f"禅道地址：{story_url}" if story_url else ""
    with job_process.operation("读取禅道需求和关联资料", detail) as step:
        result = zentao.fetch_story(options["url"], db, job.owner)
        jobs.story_job(db, job.owner, result, job=job)
        step["sources"] = process_sources.collect(db, job, "read", [
            process_sources.document(job, aid) for aid in result["attachment_ids"]])
        unresolved = sum(s.get("status") != "ok" or bool(s.get("scan_error")) for s in result["sources"])
        if unresolved:
            warn = f"{unresolved} 项资料未读完整，请查看资料清单。"
            step.update(status="warning", detail=f"{warn}{detail}" if detail else warn)
    card = jobs.card_of(job, "zentao_story")
    card["home_note"] = options["note"]
    if not card["tasks"]:
        card["_phase"] = "done"
    job.status = "tasks"
    # 沿用资料卡所在的消息。进度只给出可见来源，原始链接和详情留在资料清单中。
    unresolved = sum(s.get("status") != "ok" or bool(s.get("scan_error")) for s in card["sources"])
    message = f"需求已读取，请确认资料。关联研发任务 {len(card['tasks'])} 项。"
    if unresolved:
        message += f"{unresolved} 项资料未读完整，请查看资料清单。"
    job.state["messages"][-1]["text"] = message
    job.state["messages"][-1]["process"] = process_sources.store(job, job_process.finish(
        "需求已读取，请确认资料", f"关联研发任务 {len(card['tasks'])} 项。"))
    tracing.read_snapshot(db, job, card, started)
    record(db, job.owner, "读取禅道需求", f"任务 {job.id}")


def _fail_read(job_id, owner, exc, started, *, ticket_id):
    with SessionLocal() as db:
        turn_guard.lock_writes(db)
        job = jobs.load(db, owner, job_id, lock=True)
        if job.status != "reading" or job.state.get("interrupt_id") != ticket_id:
            return
        job.status = "failed"
        delegated = job.state.get("delegation")
        label = "委派需求读取失败" if delegated else "禅道需求读取失败"
        chat.log_job_failure(job, label, started, type(exc).__name__)
        reason = "读取未完成，请检查禅道编号、权限和连接后重试。"
        raw_url = (delegated or job.state.get("personal_story") or {}).get("url", "")
        story_url = _story_url(raw_url)
        detail = f"{reason}禅道地址：{story_url}" if story_url else reason
        if delegated:
            delegated["reason"] = detail
        jobs.append(job, detail, process=job_process.finish(label, detail, "error"))
        tracing.snapshot(db, job, "读取委派需求失败" if delegated else label, {"error":tracing.error_info(exc)},
                         kind="error", status="error", start=started, summary=type(exc).__name__)
        db.commit()


def _read(ticket: dispatch.Ticket) -> None:
    job_id, owner = ticket.job_id, ticket.actor
    started = monotonic()
    try:
        with SessionLocal() as db:
            # 恢复后旧回调不得在同一任务的新一轮重试中再次发起读取。
            if not db.get(dispatch.Ticket, ticket.id):
                return
            job = jobs.load(db, owner, job_id)
            if job.status != "reading":
                return
            turn_guard.WorkerTurn(db, job, ticket.id)
            delegation.check_access(db, job)
            if ticket.personal:
                _personal_intake(db, job, started)
                interrupts.seal()
                db.commit()
                return
            with job_process.capture(lambda _: None, owner, job_id):
                reason = _intake(db, job)
            tracing.read_snapshot(db, job, jobs.card_of(job, "zentao_story"), started)
            job.status = "tasks"
            if reason:
                job.state["delegation"]["reason"] = reason
                jobs.append(job, reason)
                interrupts.seal()
                db.commit()
                return
            # The intake and the transition to analysis are one transaction.
            jobs.prepare(db, owner, ChatRequest(job_id=job_id, library_id=job.state["library_id"],
                         message=job.state["delegation"]["note"]), automatic=True)
    except turn_guard.StaleTurn:
        return
    except Exception as exc:
        interrupts.seal()
        log.warning("禅道需求读取失败 %s (%s)", job_id, type(exc).__name__)
        _fail_read(job_id, owner, exc, started, ticket_id=ticket.id)
        return
    chat.process(job_id, owner, None, ticket_id=ticket.id)


def _run_turn(ticket: dispatch.Ticket, events: Queue | None) -> None:
    with SessionLocal() as db:
        if not db.get(dispatch.Ticket, ticket.id):
            return  # a stale callback after recovery must not run a new batch
        job = jobs.load(db, ticket.actor, ticket.job_id)
        batch = job.state.get("matrix_run")
    with yuque_agent.use_reader(ticket.origin), interrupts.bind(ticket.id):
        try:
            interrupts.checkpoint()
            if ticket.stage == "reading":
                if ticket.personal:
                    with job_process.capture(lambda _: None, ticket.actor, ticket.job_id):
                        _read(ticket)
                else:
                    _read(ticket)
            elif batch:
                matrix_batches.advance(ticket.actor, ticket.job_id, batch["analysis"]["run_id"])
            else:
                chat.process(ticket.job_id, ticket.actor, events, close_stream=False, ticket_id=ticket.id)
        except interrupts.Interrupted as stop:
            # The worker sessions have rolled back any incomplete stage. Use the last durable snapshot.
            with SessionLocal() as db:
                job = jobs.load(db, ticket.actor, ticket.job_id, lock=True, authorize=False)
                if job.status not in jobs.RUNNING or job.state.get("interrupt_id") != ticket.id:
                    return
                reason = jobs.mark_interrupted(db, job, process=stop.process)
                db.commit()
            if events is not None:
                events.put({"type": "interrupted", "message": reason})


def _failed_turn(job) -> None:
    if job.status not in jobs.RUNNING:
        return
    if not matrix_batches.recover(job, "后台处理暂时中断，已保留进度，请继续分析。"):
        job.status = "failed"
        chat.log_job_failure(job, "后台执行中断", monotonic())
        reason = "后台处理暂时中断，请重试。"
        if job.state.get("delegation"):
            job.state["delegation"]["reason"] = reason
        jobs.append(job, reason)


dispatch.register("kasiqa", _run_turn, _failed_turn)
