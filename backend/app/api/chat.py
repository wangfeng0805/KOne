import json
import logging
import re
from queue import Empty, Queue

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
import anyio
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from ..ai_platform import dispatch, work_report
from ..ai_platform.workforce import Assignment, Worker
from ..ai_platform.gateway import track
from ..ai_platform.records import feedback
from ..agent.loop import run_chat
from ..services.audit import record
from ..db import SessionLocal, get_db
from ..models import GenerationJob, DraftReceipt, User, TestCase
from ..services import matrix, matrix_batches, refinement
from ..schemas import ChatRequest
from ..services import jobs, yuque_agent
from ..services.auth import require_qa

router = APIRouter(prefix="/api", tags=["chat"])
workers = dispatch.executor
log = logging.getLogger(__name__)


def recover_interrupted(db):
    # The local Qdrant deployment runs a single server process.
    for job in db.query(GenerationJob).filter(GenerationJob.status.in_(jobs.RUNNING)):
        if matrix_batches.recover(job):
            continue
        if job.status == "reading" and job.state.get("delegation"):
            job.state["delegation"]["reason"] = "读取中断，请重试"
        elif job.status == "reviewing" and job.state.get("delegation"):
            job.state["delegation"]["reason"] = "自检中断，草稿已保留，请重试"
        job.status = "failed"
        jobs.append(job, "服务重启中断了本次处理，可从上次保存的位置重试。")
    dispatch.recover(db)


def summary(job, names=None):
    employee = (job.state.get("delegation") or {}).get("employee") if isinstance(job, GenerationJob) else job.employee
    worker_id = ((job.state.get("delegation") or {}).get("worker_id") if isinstance(job, GenerationJob)
                 else job.worker_id) if employee == "kasiqa" else None
    return dict(id=job.id, title=job.title, status=job.status, updated_at=job.updated_at,
                worker_id=worker_id, worker_name=(names or {}).get(worker_id, ""),
                retryable=job.status == "failed", delegated=employee == "kasiqa")


@router.get("/jobs")
def list_jobs(user: User = Depends(require_qa)):
    with SessionLocal() as db:
        names = dict(db.query(Worker.id, Worker.name).filter_by(actor=user.username, role="kasiqa").all())
        rows = db.query(GenerationJob.id, GenerationJob.title, GenerationJob.updated_at,
                        GenerationJob.state["delegation"]["worker_id"].as_string().label("worker_id"),
                        GenerationJob.status, GenerationJob.state["delegation"]["employee"].as_string().label("employee")
                        ).filter_by(owner=user.username)
        return [summary(j, names) for j in rows.order_by(GenerationJob.updated_at.desc())]


@router.get("/jobs/{job_id}")
def get_job(job_id: str, user: User = Depends(require_qa)):
    with SessionLocal() as db:
        job = jobs.load(db, user.username, job_id)
        messages = [dict(m, cards=[matrix.display(db,job,c) if c["type"]=="coverage" else c
                                    for c in m["cards"]]) for m in job.state["messages"]]
        accepted = [d["accepted_case_id"] for m in messages for card in m["cards"]
                    if card["type"]=="case_drafts" for d in card["items"] if d.get("accepted_case_id")]
        if accepted:
            deleted = {cid for cid, in db.query(TestCase.id).filter(TestCase.id.in_(accepted),TestCase.status=="deleted")}
            for m in messages:
                for card in m["cards"]:
                    if card["type"]=="case_drafts":
                        for d in card["items"]:
                            if d.get("accepted_case_id") in deleted:
                                d["case_deleted"] = True
        assignment = job.state.get("delegation")
        names = {}
        if assignment and assignment.get("worker_id"):
            names = dict(db.query(Worker.id, Worker.name).filter_by(actor=user.username, role="kasiqa",
                                                                  id=assignment["worker_id"]).all())
        public = {k: assignment[k] for k in ("sources", "employee", "worker_id", "include_tasks", "reason")
                  if k in assignment} if assignment else None
        return dict(summary(job, names), delegation=public, library_id=job.state.get("library_id"), project=job.state.get("project",""), messages=messages,
                    design_sources=job.state.get("design_sources", []))


class WorkerChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    worker_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    expected_worker_id: str | None = Field(pattern=r"^[0-9a-f]{32}$")


@router.put("/jobs/{job_id}/worker")
def change_worker(job_id: str, body: WorkerChange, user: User = Depends(require_qa)):
    """Change the next turn's worker without starting the turn or rewriting past work."""
    with matrix_batches.edit(job_id), SessionLocal() as db:
        if db.get_bind().dialect.name == "sqlite":
            db.execute(text("BEGIN IMMEDIATE"))
        # Read the original snapshot without normalizing historical cards on save.
        job = (db.query(GenerationJob).filter_by(owner=user.username, id=job_id)
               .with_for_update().one_or_none())
        if job is None:
            raise HTTPException(404, "任务不存在")
        delegation = job.state.get("delegation") or {}
        if job.status not in work_report.PENDING or delegation.get("employee") != "kasiqa":
            raise HTTPException(409, "仅可分配待办中的测试委派任务")
        # Match the report's "历史未分配" when a legacy ID is no longer in this roster.
        previous = delegation.get("worker_id")
        names = dict(db.query(Worker.id, Worker.name).filter_by(actor=user.username, role="kasiqa")
                     .filter(Worker.id.in_([previous, body.worker_id])).all())
        current = previous if previous in names else None
        if current != body.expected_worker_id:
            raise HTTPException(409, "负责人已变更，请核对最新待办")
        worker_id = body.worker_id
        if worker_id not in names:
            raise HTTPException(404, "找不到指定的测试数字员工")
        if current != worker_id:
            if not current and not db.get(Assignment, job.id):
                db.add(Assignment(job_id=job.id, actor=job.owner, role="kasiqa", worker_id=worker_id))
            delegation["worker_id"] = worker_id
            jobs.save(job)
            origin = f"{names[current]}（{current}）" if current else "未分配"
            record(db, job.owner, "转派测试任务" if current else "分配测试任务", job.id,
                   f"{origin} → {names[worker_id]}（{worker_id}）")
            db.commit()
        return dict(worker_id=worker_id, worker_name=names[worker_id])


class Review(BaseModel):
    items: list[dict]
    revision: int = 1
    more: bool = False


@router.post("/jobs/{job_id}/matrix")
def review_matrix(job_id: str, body: Review, user: User = Depends(require_qa)):
    with matrix_batches.edit(job_id), track(user.username, job_id), SessionLocal() as db:
        job = jobs.load(db,user.username,job_id,lock=True)
        card = jobs.card_of(job,"coverage")
        if not card or job.status!="coverage" or card.get("_submitted"):
            raise HTTPException(409,"当前任务已提交，请重新加载")
        card["items"] = matrix.review(db,job,card,body.items,body.revision,refresh=True)
        if body.more and card.get("cursor",0)<card.get("total_parts",0):
            if job.state.get("delegation"):
                raise HTTPException(409, "请使用分批分析继续委派任务")
            matrix.extend(db,job,card,jobs.build_coverage)
        card["revision"] = body.revision + 1
        jobs.save(job)
        record(db,user.username,"核对覆盖矩阵",job_id,f"修订 {card['revision']}")
        db.commit()
        return matrix.display(db,job,card)


class RefineMatrix(BaseModel):
    revision: int = Field(ge=1, strict=True)
    items: list[dict] | None = None
    undo: bool = False


@router.post("/jobs/{job_id}/matrix/refine")
def refine_matrix(job_id: str, body: RefineMatrix, user: User = Depends(require_qa)) -> dict:
    return refinement.refine(user.username, job_id, body.revision, body.items, body.undo)


class ScenarioRequest(BaseModel, extra="forbid"):
    revision: int = Field(ge=1, strict=True)
    undo: bool = Field(default=False, strict=True)


@router.post("/jobs/{job_id}/matrix/scenarios")
def group_scenarios(job_id: str, body: ScenarioRequest, user: User = Depends(require_qa)) -> dict:
    return refinement.scenarios(user.username, job_id, body.revision, body.undo)


@router.post("/jobs/{job_id}/matrix/analysis", status_code=202)
def start_matrix_analysis(job_id: str, body: Review, user: User = Depends(require_qa), auth_db=Depends(get_db)):
    owner = user.username
    auth_db.close()
    with matrix_batches.edit(job_id), SessionLocal() as db:
        matrix_batches.start(db, owner, job_id, body.items, body.revision)
    dispatch.pump()
    with SessionLocal() as db:
        return matrix_batches.progress(db, owner, job_id)


@router.get("/jobs/{job_id}/matrix/analysis")
def matrix_progress(job_id: str, user: User = Depends(require_qa)):
    with SessionLocal() as db:
        return matrix_batches.progress(db, user.username, job_id)


class PauseAnalysis(BaseModel):
    run_id: str


@router.post("/jobs/{job_id}/matrix/analysis/pause")
def pause_matrix_analysis(job_id: str, body: PauseAnalysis, user: User = Depends(require_qa)):
    with SessionLocal() as db:
        return matrix_batches.pause(db, user.username, job_id, body.run_id)


@router.get("/cases/{case_id}/trace")
def trace(case_id: int, user: User = Depends(require_qa)):
    # Expose accepted point provenance, never another user's conversation or raw attachments.
    with SessionLocal() as db:
        receipt = db.query(DraftReceipt).filter_by(case_id=case_id).first()
        if not receipt:
            return []
        job = db.get(GenerationJob, receipt.job_id)
        card = jobs.card_of(job,"coverage")
        draft = jobs.draft_map(job).get(receipt.draft_id,{})
        if not card:
            return []
        rows = [p for p in card["items"] if p["id"] in draft.get("point_ids",[])]
        from ..services.enterprise import resolve
        ids = [key for p in rows for key in p.get("evidence_ids",[])]
        allowed = {h["id"]: h for h in resolve(db,user.username,job.state["library_id"],ids,**matrix.context(job.state))}
        return [dict(id=p["id"],rule_id=p.get("rule_id",""),point=p["point"],action=p["action"],source=p["source"],
                     references=p.get("references",[]), gap=p.get("gap",""),project=job.state.get("project",""),
                     clarification=p.get("clarification",""),
                     evidence=[allowed.get(k,{"id":k,"title":"原文已变更或无权查看，请复核"})
                               for k in p.get("evidence_ids",[])]) for p in rows]


class Discard(BaseModel):
    draft_id: str


@router.post("/jobs/{job_id}/discard")
def discard(job_id: str, body: Discard, user: User = Depends(require_qa)):
    with SessionLocal() as db:
        job = jobs.load(db, user.username, job_id, lock=True)
        draft = jobs.draft_map(job).get(body.draft_id)
        if not draft or draft.get("accepted_case_id"):
            raise HTTPException(409, "此草稿无法放弃")
        if not draft.get("discarded"):
            feedback(db, job, draft)
        draft["discarded"] = True
        jobs.reviewed(job)
        record(db, user.username, "丢弃草稿", f"任务 {job_id} · {body.draft_id}")
        db.commit()
        return summary(job)


@router.post("/jobs/{job_id}/review-ack")
def acknowledge_review(job_id: str, user: User = Depends(require_qa)):
    """Record human inspection only. This endpoint never accepts or changes a draft."""
    with SessionLocal() as db:
        job = jobs.load(db, user.username, job_id, lock=True)
        review = jobs.draft_review(job)
        if review.get("status") != "attention":
            raise HTTPException(409, "当前任务没有待核对的自检问题")
        if not review.get("acknowledged"):
            review["acknowledged"] = True
            job.state["delegation"].pop("reason", None)
            jobs.save(job)
            record(db, user.username, "核对自检问题", job_id, f"已核对 {len(review['issues'])} 项")
            db.commit()
        return {"acknowledged": True}


def process(job_id, owner, queue, *, close_stream=True):
    emit = queue.put if queue is not None else lambda event: None
    with track(owner, job_id), SessionLocal() as db:
        try:
            jobs.execute(db, jobs.load(db, owner, job_id), emit)
        except Exception as exc:
            db.rollback()
            log.exception("生成任务 %s 中断", job_id)
            message = str(exc) if isinstance(exc, jobs.MissingPoints) else "任务执行失败，请检查模型配置和资料后重试。"
            if isinstance(exc, HTTPException):
                message = str(exc.detail)
            job = jobs.load(db, owner, job_id)
            job.status = "failed"
            if job.state.get("delegation"):
                job.state["delegation"]["reason"] = message
            jobs.append(job, message)
            db.commit()
            emit({"type": "error", "message": message})
        finally:
            if close_stream:
                emit(None)


def stream_job(job_id, queue):
    yield {"type": "job", "job_id": job_id}
    while True:
        try:
            item = queue.get(timeout=10)
        except Empty:
            yield {"type": "heartbeat"}
            continue
        if item is None:
            return
        yield item


class _QuestionResponse(StreamingResponse):
    """A failed ASGI send can bypass ordinary response background tasks."""
    def __init__(self, *args, release, **kwargs):
        super().__init__(*args, **kwargs)
        self.release = release

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            with anyio.CancelScope(shield=True):
                await anyio.to_thread.run_sync(self.release)


def conversation(owner, body, live):
    # StreamingResponse may resume each chunk on a different worker/context.
    from contextvars import copy_context

    if not live.ready.is_set():
        yield {"type": "step", "label": "提问已排队，资源可用后将优先处理。"}
        while not live.ready.wait(timeout=1):
            yield {"type": "heartbeat"}

    def chunks():
        with track(owner), SessionLocal() as db:
            actor = db.query(User).filter_by(username=owner).one()
            require_qa(actor, db)
            yield from run_chat(db, owner, body.message, body.session_id, body.library_id, body.module_id,
                                attachment_ids=body.attachment_ids, card_action=body.card_action)

    context, stream = copy_context(), chunks()
    try:
        while (chunk := context.run(next, stream, None)) is not None:
            yield chunk
    finally:
        context.run(stream.close)


@router.post("/chat/stream", dependencies=[Depends(yuque_agent.select_reader)])
def chat_stream(body: ChatRequest, user: User = Depends(require_qa), auth_db=Depends(get_db)):
    owner = user.username
    # Free the authentication connection before queuing or serving an SSE stream.
    auth_db.close()
    action = (body.card_action or {}).get("type")
    question = None
    database = True
    if not body.new_job and (not body.job_id or action == "question"):
        if (body.attachment_ids or action not in (None, "question") or not body.message.strip()
                or not body.job_id and re.search(r"(生成|编写|新增|设计|写).{0,20}(用例|测试点)|^需求[：:]", body.message.strip())):
            raise HTTPException(422, jobs.STORY_REQUIRED)
        question = {}
    if body.job_id and not body.new_job and (action == "question" or (
            not body.card_action and body.message.strip() and not body.attachment_ids)):
        with SessionLocal() as db:
            job = jobs.load(db, owner, body.job_id)
            if action == "question" or job.status != "tasks":
                database = matrix.source_allowed(job, "database")
                question = dict(session_id=f"question-{job.id}", attachment_ids=job.state["attachment_ids"],
                                library_id=job.state.get("library_id", body.library_id), project=job.state.get("project", ""))
    live = None
    if question is None:
        with matrix_batches.edit(body.job_id), SessionLocal() as db:
            job_id, ticket_id = jobs.prepare(db, owner, body)
        queue = Queue()
        dispatch.pump(ticket_id, queue)
        source = stream_job(job_id, queue)
    else:
        # A question can retrieve cases, but never open a decision or create drafts.
        body = body.model_copy(update={**question, "job_id": None, "card_action": {
            "type": "question", "_database": database, "project": question.get("project", body.project)}})
        live = dispatch.reserve_question(owner, "kasiqa")
        source = conversation(owner, body, live)

    def events():
        try:
            for ev in source:
                yield f"data: {json.dumps(ev, ensure_ascii=False, default=str)}\n\n"
            yield 'data: {"type": "done"}\n\n'
        except Exception:
            log.exception("对话中断")
            yield 'data: {"type":"error","message":"请求中断，请重新打开任务查看进度。"}\n\n'

    options = dict(media_type="text/event-stream",
                   headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
    if live is None:
        return StreamingResponse(events(), **options)

    def release():
        try:
            source.close()
        finally:
            live.close()

    return _QuestionResponse(events(), release=release, **options)
