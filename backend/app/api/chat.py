import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from threading import Event
from queue import Empty, Queue
from time import monotonic
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from fastapi.responses import StreamingResponse
import anyio
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..ai_platform import dispatch, gateway, interrupts, work_report, tracing
from ..ai_platform.workforce import Assignment, Worker
from ..ai_platform.gateway import track, CloudFailure, job_retries
from ..ai_platform.model_mode import current_mode
from . import runtime_logs
from ..ai_platform.model_mode import use_mode
from ..ai_platform.records import feedback
from ..agent.loop import run_chat, has_conversation
from ..services.audit import record
from ..services.review_groups import groups
from ..db import SessionLocal, get_db
from ..services.ai_safety import check_request
from ..models import GenerationJob, DraftReceipt, RatingImage, User, TestCase
from ..services import delivery_review, design_assist, matrix, matrix_batches, refinement, task_materials
from ..schemas import ChatRequest
from ..services import jobs, job_process, object_storage, process_sources, regression_suggestions, yuque_agent
from ..services.auth import current_user, require_qa
from ..services.zentao import story_command_id
from ..services.uploads import max_upload_mb, read_screenshot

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
        log_job_failure(job, "服务重启中断", monotonic())
        jobs.append(job, "服务重启中断了本次处理，可从上次保存的位置重试。")
        tracing.snapshot(db, job, "服务重启中断", {"result":job.status}, kind="error", status="error")
    dispatch.recover(db)


def summary(job, names=None):
    employee = (job.state.get("delegation") or {}).get("employee") if isinstance(job, GenerationJob) else job.employee
    worker_id = ((job.state.get("delegation") or {}).get("worker_id") if isinstance(job, GenerationJob)
                 else job.worker_id) if employee == "kasiqa" else None
    ticket = job.state.get("interrupt_id") if isinstance(job, GenerationJob) else job.interrupt_id
    if job.status not in (*jobs.RUNNING, "queued"):
        ticket = None
    return dict(id=job.id, title=job.title, status=job.status, rating=job.rating,
                interrupt_id=str(ticket) if ticket else None, interrupting=bool(ticket and interrupts.pending(ticket)),
                rating_comment=job.rating_comment, updated_at=job.updated_at,
                worker_id=worker_id, worker_name=(names or {}).get(worker_id, ""),
                retryable=job.status in jobs.RETRYABLE, delegated=employee == "kasiqa")


@router.get("/jobs")
def list_jobs(user: User = Depends(require_qa)):
    with SessionLocal() as db:
        names = dict(db.query(Worker.id, Worker.name).filter_by(actor=user.username, role="kasiqa").all())
        rows = db.query(GenerationJob.id, GenerationJob.title, GenerationJob.updated_at,
                        GenerationJob.rating, GenerationJob.rating_comment,
                        GenerationJob.state["interrupt_id"].as_integer().label("interrupt_id"),
                        GenerationJob.state["delegation"]["worker_id"].as_string().label("worker_id"),
                        GenerationJob.status, GenerationJob.state["delegation"]["employee"].as_string().label("employee")
                        ).filter_by(owner=user.username)
        rows = delivery_review.visible_jobs(db, user, rows).order_by(GenerationJob.updated_at.desc()).all()
        images = jobs.rating_images(db, [j.id for j in rows])
        return [dict(summary(j, names), rating_images=images.get(j.id, [])) for j in rows]


@router.get("/jobs/{job_id}/process")
def running_process(job_id: str, response: Response, user: User = Depends(require_qa)):
    response.headers["Cache-Control"] = "private, no-store"
    with SessionLocal() as db:
        # Polling must not deserialize a growing matrix or any conversation body.
        job = db.query(GenerationJob.id, GenerationJob.owner, GenerationJob.status,
                       GenerationJob.state["delivery_review"].label("review")).filter_by(
                           id=job_id, owner=user.username).first()
        if not job:
            raise HTTPException(404, "任务不存在")
        if job.review:
            delivery_review.authorize_review(db, user, **job.review)
        return dict(status=job.status, running_process=job_process.running(job, db))


@router.get("/jobs/{job_id}/process/{event_id}/sources/{index}")
def read_job_source(job_id: str, event_id: str, index: int, response: Response, user: User = Depends(require_qa)):
    response.headers["Cache-Control"] = "private, no-store"
    with SessionLocal() as db:
        job = jobs.load(db, user.username, job_id)
        return process_sources.read(db, job, event_id, index)


@router.get("/jobs/{job_id}")
def get_job(job_id: str, response: Response, user: User = Depends(require_qa)):
    response.headers["Cache-Control"] = "private, no-store"
    with SessionLocal() as db:
        job = jobs.load(db, user.username, job_id)
        messages = [dict(m, cards=[jobs.display_card(db, job, c) for c in m["cards"]])
                    for m in job.state["messages"]]
        process_sources.replay_messages(db, job, messages)
        checkpoint = jobs.recovery_card(job)
        if checkpoint:
            if not messages or messages[-1]["role"] != "bot":
                messages.append(dict(role="bot", text="生成中断", cards=[], files=[], steps=[]))
            messages[-1]["cards"].append(jobs.display_card(db, job, checkpoint))
        for message in messages:
            for card in message["cards"]:
                review = card.get("self_review")
                if review and "groups" not in review:
                    review["groups"] = groups(review["issues"])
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
        public = {k: assignment[k] for k in ("sources", "employee", "worker_id", "include_tasks", "reason", "delivery")
                  if k in assignment} if assignment else None
        return dict(summary(job, names), rating_images=jobs.rating_images(db, [job.id]).get(job.id, []),
                    personal_read=bool(job.state.get("personal_story") and not jobs.card_of(job, "zentao_story")),
                    running_process=job_process.running(job, db), skill_ids=job.state.get("skill_ids", []),
                    delegation=public, library_id=job.state.get("library_id"), project=job.state.get("project",""), messages=messages,
                    design_sources=design_assist.selections(job.state))


@router.get("/task-usage/observation")
def observation(response: Response, user: User = Depends(require_qa)):
    from ..ai_platform.request_budget import observation as report
    response.headers["Cache-Control"] = "private, no-store"
    with SessionLocal() as db:
        return report(db, user)


@router.get("/jobs/{job_id}/usage")
def task_usage(job_id: str, response: Response, user: User = Depends(require_qa)):
    response.headers["Cache-Control"] = "private, no-store"
    with SessionLocal() as db:
        jobs.load(db, user.username, job_id)
        return gateway.task_usage(db, user.username, job_id)


@router.get("/jobs/{job_id}/materials")
def material_page(job_id: str, response: Response, page: int = 1, user: User = Depends(require_qa)):
    response.headers["Cache-Control"] = "private, no-store"
    with SessionLocal() as db:
        job = jobs.load(db, user.username, job_id)
        task_materials.check(db, job, allow_incomplete=True)
        card = jobs.card_of(job, "decision_card") or {}
        summary = card.get("materials")
        start = (page-1)*task_materials.PAGE
        if not summary or start < 0 or start >= len(summary["items"]):
            raise HTTPException(404, "没有这页资料")
        return dict(summary, items=summary["items"][start:start+task_materials.PAGE])


class InterruptRequest(BaseModel, extra="forbid"):
    interrupt_id: str = Field(min_length=1, max_length=64)


@router.post("/jobs/{job_id}/interrupt")
def interrupt_job(job_id: str, body: InterruptRequest, user: User = Depends(require_qa)):
    # Serialize queue removal with claim. A running worker may hold a SQLite write lock
    # during a remote call, so signalling it must never require a database write.
    with dispatch.policy_lock, SessionLocal() as db:
        job = jobs.load(db, user.username, job_id)
        ticket_id = job.state.get("interrupt_id")
        changed = HTTPException(409, "这轮处理已结束或已变化，请查看最新进度。")
        if not ticket_id or str(ticket_id) != body.interrupt_id or job.state.get("matrix_run"):
            raise changed
        if job.status in jobs.RUNNING:
            if not interrupts.request(ticket_id):
                raise changed
            return {"status": job.status, "interrupting": True}
        if job.status != "queued":
            raise changed
        state = job.state.get("delegation") or job.state
        if state.get("queue_order") != ticket_id:
            raise changed
        removed = db.query(dispatch.Ticket).filter_by(id=ticket_id, job_id=job.id, actor=user.username,
                                                      role="kasiqa", reserved=None).delete()
        if not removed:
            raise changed
        state.pop("queue_order")
        jobs.mark_interrupted(db, job)
        db.commit()
    dispatch.pump()
    return {"status": "interrupted", "interrupting": False}


class ResultRating(BaseModel, extra="forbid"):
    expected_revision: int | None = Field(default=None, strict=True, ge=1)
    rating: int = Field(strict=True, ge=0, le=5)


class ResultComment(BaseModel, extra="forbid"):
    expected_revision: int | None = Field(default=None, strict=True, ge=1)
    rating_comment: str = Field(max_length=1000, pattern=r"^[^\x00]*$")


@router.put("/jobs/{job_id}/rating")
def rate_result(job_id: str, body: ResultRating | ResultComment,
                user: User = Depends(require_qa), db: Session = Depends(get_db)):
    task_materials.feedback(db, user.username, job_id, body.expected_revision)
    changes = ({"rating_comment": body.rating_comment.strip()} if isinstance(body, ResultComment)
               else {"rating": body.rating})
    # A rating must not move a past conversation into today's work or overwrite its live state.
    changed = db.query(GenerationJob).filter_by(id=job_id, owner=user.username).update(
        {**changes, "updated_at": GenerationJob.updated_at},
        synchronize_session=False,
    )
    if not changed:
        raise HTTPException(404, "任务不存在")
    db.commit()
    return changes


@router.put("/jobs/{job_id}/rating/images")
def update_rating_images(job_id: str, images: list[UploadFile] = File(default_factory=list),
                         removed: list[int] = Form(default_factory=list),
                         expected_revision: int | None = Form(None, ge=1),
                         clear_comment: bool = Form(False),
                         rating_comment: str = Form("", max_length=1000, pattern=r"^[^\x00]*$"),
                         db: Session = Depends(get_db), user: User = Depends(require_qa)):
    if len(images) > 5 or len(removed) > 5:
        raise HTTPException(422, "每条评价最多上传 5 张图片")
    # Serialize edits to the same conversation. Keep the score and job timestamp intact.
    job = task_materials.feedback(db, user.username, job_id, expected_revision)
    existing = jobs.rating_images(db, [job_id]).get(job_id, [])
    if not set(removed).issubset(existing):
        raise HTTPException(409, "评价图片已变化，请重新打开对话后重试")
    kept = [key for key in existing if key not in removed]
    if len(kept) + len(images) > 5:
        raise HTTPException(422, "每条评价最多上传 5 张图片")
    maximum = min(5, max_upload_mb())
    additions = []
    for file in images:
        data, mime = read_screenshot(file, maximum)
        additions.append(RatingImage(job_id=job_id, data=data, media_type=mime))
    for image in additions:
        object_storage.store(db, image)
    if removed:
        object_storage.delete_rows(db, RatingImage, RatingImage.job_id == job_id, RatingImage.id.in_(removed))
    comment = "" if clear_comment else (rating_comment.strip() or job.rating_comment)
    if comment != job.rating_comment:
        db.query(GenerationJob).filter_by(id=job_id).update(
            {GenerationJob.rating_comment: comment, GenerationJob.updated_at: GenerationJob.updated_at},
            synchronize_session=False)
    db.add_all(additions)
    db.flush()
    ids = kept + [row.id for row in additions]
    db.commit()
    return {"rating_images": ids, "rating_comment": comment}


@router.get("/jobs/{job_id}/rating/images/{image_id}")
def rating_screenshot(job_id: str, image_id: int, db: Session = Depends(get_db),
                      user: User = Depends(current_user)):
    query = (db.query(RatingImage, GenerationJob.state["delivery_review"])
             .select_from(RatingImage).join(GenerationJob)
             .filter(RatingImage.id == image_id, RatingImage.job_id == job_id))
    if user.role != "admin":
        query = query.filter(GenerationJob.owner == user.username)
    row = query.first()
    if not row:
        raise HTTPException(404, "图片不存在")
    image, ref = row
    if ref:
        require_qa(user, db)
        delivery_review.authorize_review(db, user, **ref)
    return Response(content=object_storage.read(image), media_type=image.media_type,
                    headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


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
        if ref := job.state.get("delivery_review"):
            delivery_review.authorize_review(db, user, **ref)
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
        if db.get(Worker, worker_id).temporary:
            raise HTTPException(422, "临时员工由系统按需分配，请选择常驻员工")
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
            with job_process.capture(lambda _: None, job.owner, job.id), task_materials.bind(db, job):
                cursor = card["cursor"]
                matrix.extend(db,job,card,jobs.build_coverage)
                matrix_batches.record_process(job, card, cursor)
        card["revision"] = body.revision + 1
        jobs.save(job)
        tracing.snapshot(db, job, "核对覆盖矩阵", {"coverage":card}, kind="action")
        record(db,user.username,"核对覆盖矩阵",job_id,f"修订 {card['revision']}")
        db.commit()
        return matrix.display(db,job,card)


class RegressionQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=1, strict=True)
    source_id: int | None = Field(None, gt=0, strict=True)
    query: str = Field("", max_length=128)


@router.post("/jobs/{job_id}/matrix/regression")
def regression_matrix(job_id: str, body: RegressionQuery, user: User = Depends(require_qa)):
    with SessionLocal() as db:
        job = jobs.load(db, user.username, job_id)
        card = jobs.card_of(job, "coverage")
        if not card or card.get("revision", 1) != body.revision:
            raise HTTPException(409, "矩阵已更新，请重新打开任务")
        return regression_suggestions.preview(db, job, card, source_id=body.source_id, query=body.query)


class RefineMatrix(BaseModel):
    revision: int = Field(ge=1, strict=True)
    items: list[dict] | None = None
    undo: bool = False


class ElaboratePointRequest(BaseModel, extra="forbid"):
    revision: int = Field(ge=1, strict=True)
    point_id: str = Field(min_length=1, max_length=64)
    point: str = Field(min_length=1, max_length=600)
    business_object: str = Field(default="", max_length=600)
    precondition: str = Field(default="", max_length=2000)
    operation: str = Field(default="", max_length=2000)
    expected: str = Field(default="", max_length=2000)
    clarification: str = Field(default="", max_length=2000)


@router.post("/jobs/{job_id}/matrix/elaborate")
def elaborate_matrix_point(job_id: str, body: ElaboratePointRequest, db: Session = Depends(get_db),
                           user: User = Depends(require_qa)) -> dict:
    job = jobs.load(db, user.username, job_id)
    return matrix.elaborate_point(db, job, body.revision, body.model_dump())


@router.post("/jobs/{job_id}/matrix/refine")
def refine_matrix(job_id: str, body: RefineMatrix, user: User = Depends(require_qa)) -> dict:
    return refinement.refine(user.username, job_id, body.revision, body.items, body.undo)


class ScenarioRequest(BaseModel, extra="forbid"):
    revision: int = Field(ge=1, strict=True)
    undo: bool = Field(default=False, strict=True)


@router.post("/jobs/{job_id}/matrix/scenarios")
def group_scenarios(job_id: str, body: ScenarioRequest, user: User = Depends(require_qa)) -> dict:
    return refinement.scenarios(user.username, job_id, body.revision, body.undo)


@router.post("/jobs/{job_id}/matrix/flows")
def group_flows(job_id: str, body: ScenarioRequest, user: User = Depends(require_qa)) -> dict:
    return refinement.flows(user.username, job_id, body.revision, body.undo)


@router.post("/jobs/{job_id}/matrix/risk")
def assess_risk(job_id: str, body: ScenarioRequest, user: User = Depends(require_qa)) -> dict:
    return refinement.risk(user.username, job_id, body.revision, body.undo)


@router.post("/jobs/{job_id}/matrix/impact")
def assess_impact(job_id: str, body: ScenarioRequest, user: User = Depends(require_qa)) -> dict:
    return refinement.impact(user.username, job_id, body.revision, body.undo)


class RecoveryRequest(BaseModel, extra="forbid"):
    revision: int = Field(strict=True, ge=1)
    action: Literal["ack", "retry"]
    items: list[dict]
    basis: str = Field(default="", max_length=500)
    part_index: int | None = Field(default=None, strict=True, ge=0)


@router.post("/jobs/{job_id}/matrix/recovery")
def recover_matrix(job_id: str, body: RecoveryRequest, response: Response,
                   user: User = Depends(require_qa), auth_db=Depends(get_db)):
    owner = user.username
    auth_db.close()
    with matrix_batches.edit(job_id), SessionLocal() as db:
        result = matrix_batches.resolve(db, owner, job_id, body)
    if body.action == "ack":
        return result
    dispatch.pump()
    response.status_code = 202
    with SessionLocal() as db:
        return matrix_batches.progress(db, owner, job_id)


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
def matrix_progress(job_id: str, response: Response, user: User = Depends(require_qa)):
    response.headers["Cache-Control"] = "private, no-store"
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
        if ref := job.state.get("delivery_review"):
            try:
                delivery_review.authorize_review(db, user, **ref)
            except HTTPException as exc:
                if exc.status_code in (403, 404, 422):
                    return []
                raise
        from ..services import credential_guard
        if credential_guard.has_credentials(job.state):
            return []  # A case receipt cannot restore access to a quarantined source.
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


class SkipMissing(BaseModel):
    missing: list[str] = Field(min_length=1)


@router.post("/jobs/{job_id}/skip-missing")
def skip_missing(job_id: str, body: SkipMissing, user: User = Depends(require_qa)):
    with SessionLocal() as db:
        job = jobs.load(db, user.username, job_id, lock=True)
        card = jobs.recovery_card(job)
        if not card or card["recovery"]["missing"] != body.missing:
            raise HTTPException(409, "剩余测试点已变化，请重新打开任务")
        jobs.require_source(job)
        card.pop("recovery")
        job.state.pop("generated")
        job.state["skipped_points"] = body.missing
        if job.state.get("delegation"):
            job.state["delegation"].pop("reason", None)
        job.status = "drafts"
        note = "已跳过未生成的测试点（不计入正式覆盖）：" + "、".join(body.missing) + "。请人工核对草稿。"
        jobs.append(job, note, [card])
        if any(d.get("accepted_case_id") or d.get("discarded") for d in card["items"]):
            jobs.reviewed(job)
        jobs.record_generation(db, job, jobs.card_of(job, "coverage")["items"], card["items"])
        record(db, user.username, "跳过失败项", job.id)
        tracing.snapshot(db, job, "跳过失败项", {"points":body.missing}, kind="action")
        db.commit()
        return summary(job)


class Discard(BaseModel):
    draft_id: str | None = None
    draft_ids: list[str] | None = Field(default=None, min_length=1)


@router.post("/jobs/{job_id}/discard")
def discard(job_id: str, body: Discard, user: User = Depends(require_qa)):
    with SessionLocal() as db:
        job = jobs.load(db, user.username, job_id, lock=True)
        if (body.draft_id is None) == (body.draft_ids is None):
            raise HTTPException(422, "请指定单条或一组草稿")
        ids = list(dict.fromkeys(body.draft_ids or [body.draft_id]))
        drafts = jobs.draft_map(job)
        if any(key not in drafts or drafts[key].get("accepted_case_id") for key in ids):
            raise HTTPException(409, "草稿已变化，请刷新后再丢弃")
        for key in ids:
            draft = drafts[key]
            if not draft.get("discarded"):
                feedback(db, job, draft)
                draft["discarded"] = True
        from ..services import draft_assertions
        draft_assertions.refresh(job)
        jobs.reviewed(job)
        detail = ids[0] if len(ids) == 1 else f"{len(ids)} 条"
        record(db, user.username, "丢弃草稿", f"任务 {job_id} · {detail}")
        db.commit()
        result = summary(job)
        if proof := (jobs.recovery_card(job) or jobs.card_of(job, "case_drafts") or {}).get("assertion_coverage"):
            result["assertion_coverage"] = proof
        return result


@router.post("/jobs/{job_id}/review-ack")
def acknowledge_review(job_id: str, user: User = Depends(require_qa)):
    """Record human inspection only. This endpoint never accepts or changes a draft."""
    with SessionLocal() as db:
        job = jobs.load(db, user.username, job_id, lock=True)
        review = jobs.draft_review(job)
        if review.get("status") != "attention":
            raise HTTPException(409, "当前任务没有待核对的自检问题")
        matrix.ensure_current(db, job, jobs.card_of(job, "coverage"))
        if not review.get("acknowledged"):
            review["acknowledged"] = True
            job.state["delegation"].pop("reason", None)
            jobs.save(job)
            record(db, user.username, "核对自检问题", job_id, f"已核对 {len(review['issues'])} 项")
            db.commit()
        return {"acknowledged": True}


def log_job_failure(job, reason, started, cause=""):
    elapsed = int((monotonic()-started)*1000)
    stage = {"analyze":"需求分析", "confirm_generation":"测试点提取",
             "confirm_coverage":"生成与自检"}.get(job.state.get("stage"), "读取或调度")
    runtime_logs.write(dict(kind="business", actor=job.owner, ip="", rid=job.id, mode=current_mode(),
        path=f"任务 #{tracing.story_number(job) or '-'} · {stage}", ms=elapsed,
        slow=elapsed>runtime_logs.SLOW_MS, status=0, error=reason, location=cause))


def process(job_id, owner, queue, *, close_stream=True, ticket_id=None):
    from ..services.turn_guard import WorkerTurn, StaleTurn, lock_writes
    emit = queue.put if queue is not None else lambda event: None
    started = monotonic()
    def retry(event):
        job_process.retry(event)
        emit(event)

    with (track(owner, job_id), SessionLocal() as db, job_retries(retry),
          job_process.capture(emit, owner, job_id)):
        turn = None
        try:
            job = jobs.load(db, owner, job_id)
            turn = WorkerTurn(db, job, ticket_id)
            jobs.execute(db, job, emit)
        except StaleTurn:
            db.rollback()
        except Exception as exc:
            db.rollback()
            # A revoked membership must still let the worker persist its failure,
            # but an obsolete callback must never fail a later retry.
            lock_writes(db)
            job = jobs.load(db, owner, job_id, lock=True, authorize=False)
            if (job.status not in jobs.RUNNING or (turn and not turn.matches(job))
                    or (ticket_id is not None and job.state.get("interrupt_id") != ticket_id)):
                return
            interrupts.seal()
            log.exception("生成任务 %s 中断", job_id)
            message = str(exc) if isinstance(exc, jobs.MissingPoints) else "任务执行失败，请检查模型配置和资料后重试。"
            if isinstance(exc, HTTPException):
                message = str(exc.detail)
            reason = type(exc).__name__
            stage = job.state.get("stage", "")
            if isinstance(exc, CloudFailure):
                reason = str(exc)
                message = reason + ("。请稍后点击「重试」。" if exc.retryable else "。请管理员检查模型配置后再重试。")
            elif isinstance(exc, gateway.ContextLimit):
                reason = "单个测试点及依据超出模型容量"
                message = "已缩至单个测试点，仍超过模型容量。超限请求未发送，请调整可用模型容量后重试。"
            elif isinstance(exc, jobs.MissingPoints):
                reason = "模型返回的有效草稿覆盖不完整"
                message = reason + "。" + message
            if stage == "confirm_coverage":
                points = (jobs.card_of(job, "coverage") or {}).get("items", [])
                requested = [p["id"] for p in points if p.get("selected") and p.get("action") in ("新增", "补充")]
                drafts = job.state.get("generated", [])
                covered = {pid for d in drafts for pid in d.get("point_ids", [])}
                remaining = [pid for pid in requested if pid not in covered]
                if requested:
                    message += f" 已覆盖 {len(requested)-len(remaining)}/{len(requested)} 个测试点，已保留 {len(drafts)} 条草稿。"
                    if remaining and not isinstance(exc, jobs.MissingPoints):
                        message += "重试只补未完成的测试点：" + "、".join(remaining)
            log_job_failure(job, reason, started, exc.chain if isinstance(exc, CloudFailure) else "")
            job.status = "failed"
            tracing.snapshot(db, job, "阶段执行失败", {"error":tracing.error_info(exc),
                             "result":message,"stage":job.state.get("stage")}, kind="error",
                             status="error", summary=type(exc).__name__)
            if job.state.get("delegation"):
                job.state["delegation"]["reason"] = message
            jobs.append(job, message, process=job_process.finish(
                "任务执行失败", "请核对错误提示、资料和模型设置后重试。", "error"))
            db.commit()
            emit({"type": "error", "message": message})
        finally:
            if close_stream:
                emit(None)


def stream_job(job_id, queue, ticket_id):
    yield {"type": "job", "job_id": job_id, "interrupt_id": str(ticket_id),
           "interrupting": interrupts.pending(ticket_id)}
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
        # 在线提问排队时保持连接。只有转入后台的任务才发送 queued 让前端结束本轮接收。
        yield {"type": "step", "waiting": True, "label": "提问已排队，资源可用后将优先处理。"}
        while not live.ready.wait(timeout=1):
            yield {"type": "heartbeat"}
        yield {"type": "step", "waiting": False, "label": "已开始处理提问。"}

    # The synchronous model call can block between two run_chat yields.
    # Publish progress independently, only after acquiring the scheduler slot.
    pending = Queue()
    stopped = Event()

    def produce():
        with (use_mode(live.ai_mode), track(owner, body.job_id), SessionLocal() as db,
              job_process.capture(pending.put), ExitStack() as checks):
            actor = db.query(User).filter_by(username=owner).one()
            require_qa(actor, db)
            started = monotonic()
            tokens = []
            try:
                if body.job_id:
                    job = jobs.load(db, owner, body.job_id)
                    task_materials.authorize(db, job)
                    checks.enter_context(task_materials.bind(db, job))
                for event in run_chat(db, owner, body.message, body.session_id, body.library_id, body.module_id,
                                      attachment_ids=body.attachment_ids, card_action=body.card_action,
                                      skill_ids=body.skill_ids):
                    if stopped.is_set():
                        return
                    if body.job_id and event["type"] == "token":
                        tokens.append(event["text"])
                    pending.put(event)
                if body.job_id:
                    tracing.activity("需求内追问", {"question":body.message, "response":"".join(tokens)}, started)
            except Exception:
                job_process.finish("问答未完成", "请检查请求和服务状态。", "error")
                raise
            job_process.finish("本轮问答结束")

    # A detached question must not release its slot while its model is still
    # running. Never use the job executor here: it can itself be waiting for us.
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="qa-question") as pool:
        future = pool.submit(copy_context().run, produce)
        future.add_done_callback(lambda _: pending.put(None))
        try:
            while True:
                try:
                    event = pending.get(timeout=5)
                except Empty:
                    yield {"type":"heartbeat"}
                    continue
                if event is None:
                    future.result()
                    break
                yield event
        finally:
            stopped.set()


@router.post("/chat/stream", dependencies=[Depends(yuque_agent.select_reader)])
def chat_stream(body: ChatRequest, user: User = Depends(require_qa), auth_db=Depends(get_db)):
    check_request(user.username, "qa", body.message, standalone=(
        not body.new_job and not body.job_id and not has_conversation(user.username, body.session_id)))
    note = (body.card_action or {}).get("custom_note")
    if isinstance(note, str):
        check_request(user.username, "qa", note)
    owner = user.username
    # Free the authentication connection before queuing or serving an SSE stream.
    auth_db.close()
    action = (body.card_action or {}).get("type")
    question = None
    database = True
    review_only = False
    if not body.new_job and (not body.job_id or action == "question"):
        if not body.job_id and action in (None, "question") and (story_id := story_command_id(body.message)):
            raise HTTPException(422, f"已识别禅道研发需求 #{story_id}。请在上方输入 {story_id} 并点「读取内容」，"
                                     "或保存当前工作后刷新页面，再发送原指令。")
        if (body.attachment_ids or action not in (None, "question") or not body.message.strip()
                or not body.job_id and re.search(r"(生成|编写|新增|设计|写).{0,20}(用例|测试点)|^需求[：:]", body.message.strip())):
            raise HTTPException(422, jobs.STORY_REQUIRED)
        question = {}
    if body.job_id and not body.new_job and (action == "question" or (
            not body.card_action and body.message.strip() and not body.attachment_ids)):
        with SessionLocal() as db:
            job = jobs.load(db, owner, body.job_id)
            if action == "question" or job.status != "tasks":
                task_materials.authorize(db, job)
                database = matrix.source_allowed(job, "database")
                review_only = bool(job.state.get("delivery_review"))
                question = dict(session_id=f"question-{job.id}", attachment_ids=job.state["attachment_ids"],
                                library_id=job.state.get("library_id", body.library_id), project=job.state.get("project", ""))
                if "skill_ids" not in body.model_fields_set:
                    question["skill_ids"] = job.state.get("skill_ids", [])
    live = None
    if question is None:
        with matrix_batches.edit(body.job_id), SessionLocal() as db:
            job_id, ticket_id = jobs.prepare(db, owner, body)
        queue = Queue()
        dispatch.pump(ticket_id, queue)
        source = stream_job(job_id, queue, ticket_id)
    else:
        # A question can retrieve cases, but never open a decision or create drafts.
        body = body.model_copy(update={**question, "card_action": {
            "type": "question", "_scope_task_id": body.job_id, "_database": database, "_review_only": review_only, "project": question.get("project", body.project)}})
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


@router.get("/jobs/{job_id}/matrix/parts/{index}")
def matrix_part(job_id: str, index: int, revision: int, response: Response,
                user: User = Depends(require_qa)):
    from ..ai_platform.data_safety import redact

    # Rebuild the same character windows on demand. Never persist excerpts in chat cards.
    response.headers["Cache-Control"] = "private, no-store"
    with SessionLocal() as db:
        job = jobs.load(db, user.username, job_id)
        card = jobs.card_of(job, "coverage") or {}
        parts = card.get("parts", [])
        if not 0 <= index < len(parts):
            raise HTTPException(404, "分段不存在")
        if revision != card.get("revision", 1):
            raise HTTPException(409, "范围已更新，请重新打开任务")
        windows = matrix._windows(job, db)
        matrix.check_source(db, job, card, windows)
        if len(windows) != len(parts):
            raise HTTPException(409, "资料已变化，请重新核对来源")
        _, title, start, stop, _ = windows[index]
        part = parts[index]
        if title != part["title"] or part["range"] != f"{start + 1}–{stop}":
            raise HTTPException(409, "原文不可用，请核对来源")
        from ..services import source_windows
        visible = source_windows.masked(windows)
        info = source_windows.details(visible)[index]
        context = {k: redact(v) for k, v in info["context"].items()}
        return dict(text=redact(visible[index][-1]), context=context, location=info["location"])
