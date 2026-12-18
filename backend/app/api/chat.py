import json
import logging
from concurrent.futures import ThreadPoolExecutor
from queue import Empty, Queue

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from ..agent.loop import run_chat
from ..db import SessionLocal
from ..models import GenerationJob, User
from ..schemas import ChatRequest
from ..services import jobs
from ..services.auth import current_user

router = APIRouter(prefix="/api", tags=["chat"])
workers = ThreadPoolExecutor(max_workers=3, thread_name_prefix="generation")
log = logging.getLogger(__name__)


def recover_interrupted(db):
    # The local Qdrant deployment runs a single server process.
    for job in db.query(GenerationJob).filter(GenerationJob.status.in_(["analysis", "generating"])):
        job.status = "failed"
        jobs.append(job, "服务重启中断了本次处理，可从上次保存的位置重试。")
    db.commit()


def summary(job):
    return dict(id=job.id, title=job.title, status=job.status, updated_at=job.updated_at,
                retryable=job.status == "failed")


@router.get("/jobs")
def list_jobs(user: User = Depends(current_user)):
    with SessionLocal() as db:
        rows = db.query(GenerationJob.id, GenerationJob.title, GenerationJob.updated_at,
                        GenerationJob.status).filter_by(owner=user.username)
        return [summary(j) for j in rows.order_by(GenerationJob.updated_at.desc())]


@router.get("/jobs/{job_id}")
def get_job(job_id: str, user: User = Depends(current_user)):
    with SessionLocal() as db:
        job = jobs.load(db, user.username, job_id)
        return dict(summary(job), messages=job.state["messages"])


class Discard(BaseModel):
    draft_id: str


@router.post("/jobs/{job_id}/discard")
def discard(job_id: str, body: Discard, user: User = Depends(current_user)):
    with SessionLocal() as db:
        job = jobs.load(db, user.username, job_id, lock=True)
        draft = jobs.draft_map(job).get(body.draft_id)
        if not draft or draft.get("accepted_case_id"):
            raise HTTPException(409, "此草稿无法放弃")
        draft["discarded"] = True
        jobs.reviewed(job)
        db.commit()
        return summary(job)


def process(job_id, owner, queue):
    with SessionLocal() as db:
        try:
            jobs.execute(db, jobs.load(db, owner, job_id), queue.put)
        except Exception as exc:
            db.rollback()
            log.exception("生成任务 %s 中断", job_id)
            message = str(exc) if isinstance(exc, jobs.MissingPoints) else "任务执行失败，请检查模型配置和资料后重试。"
            job = jobs.load(db, owner, job_id)
            job.status = "failed"
            jobs.append(job, message)
            db.commit()
            queue.put({"type": "error", "message": message})
        finally:
            queue.put(None)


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


def conversation(owner, body):
    with SessionLocal() as db:
        yield from run_chat(db, owner, body.message, body.session_id, body.library_id, body.module_id,
                            attachment_ids=body.attachment_ids, card_action=body.card_action)


@router.post("/chat/stream")
def chat_stream(body: ChatRequest, user: User = Depends(current_user)):
    owner = user.username
    if body.job_id and not body.card_action and body.message.strip() and not body.attachment_ids:
        with SessionLocal() as db:
            job = jobs.load(db, owner, body.job_id)
            if job.status != "tasks":
                body = body.model_copy(update={
                    "job_id": None, "session_id": f"question-{job.id}",
                    "attachment_ids": job.state["attachment_ids"], "library_id": job.state["library_id"],
                    "card_action": {"type": "question"},
                })
    if body.new_job or body.job_id:
        with SessionLocal() as db:
            job_id = jobs.prepare(db, owner, body)
        queue = Queue()
        workers.submit(process, job_id, owner, queue)
        source = stream_job(job_id, queue)
    else:
        with SessionLocal() as db:
            jobs.verify_files(db, owner, body.attachment_ids or (body.card_action or {}).get("attachment_ids", []))
        source = conversation(owner, body)

    def events():
        try:
            for ev in source:
                yield f"data: {json.dumps(ev, ensure_ascii=False, default=str)}\n\n"
            yield 'data: {"type": "done"}\n\n'
        except Exception:
            log.exception("对话中断")
            yield 'data: {"type":"error","message":"请求中断，请重新打开任务查看进度。"}\n\n'

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
