import asyncio
import json
import logging
from threading import Event
from time import monotonic

import anyio
from fastapi import UploadFile, APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..ai_platform import activity, pool, product, registry, scheduling, work_report, workforce
from ..ai_platform.records import Profile, Space, Run, RequirementLink, Feedback
from ..db import SessionLocal, get_db
from ..models import TransferGrant, User
from ..services.auth import current_user, require_admin, require_qa, transfer_flags
from ..services.audit import record
from ..services.enterprise import Source
from ..services import knowledge_acl as acl
from ..services import business_rules, work_skills
from .enterprise import Label

from ..services.ai_safety import check_request, record_event

router = APIRouter(prefix="/api/platform", tags=["AnTank AI"])


@router.get("/my-activity")
def my_activity(response: Response, before: str = Query("", max_length=32), failed: bool = False,
                user: User = Depends(current_user), db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = "private, no-store"
    return activity.personal(db, user.username, before, failed)


@router.get("/model-modes")
def model_modes(user: User = Depends(require_admin)):
    from ..ai_platform.model_mode import current_mode
    from ..config import settings
    from ..services import llm, ollama
    from ..ai_platform.model_settings import snapshot, routes
    state = snapshot()
    mode = current_mode()
    text = routes(state,mode,"kasiqa.generate")[0]
    points = routes(state,mode,"kasiqa.coverage")[0]
    local = points.partition(":")[2] if points.startswith("local:") else settings.LOCAL_CHAT_MODEL
    cloud = text if not text.startswith("local:") else routes(state,"cloud","kasiqa.generate")[0]
    available = ollama.available() if local == settings.LOCAL_CHAT_MODEL else local in (ollama.installed() or [])
    return dict(mode=mode, default_mode=state.mode, local_model=local, local_available=available,
                cloud_model=cloud.partition(":")[2], cloud_configured=llm.route_ready(state, cloud),
                chatgpt_configured=state.configured("openai"))


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    space_id: str = Field(default="*", min_length=1, max_length=32)
    attachment_text: str = Field(default="", max_length=12000)
    skill_ids: work_skills.SkillIds = Field(default_factory=list)
    question: str = Field(min_length=1, max_length=1600)
    conversation: str = Field(default="", max_length=32)
    project: Label = ""
    version: Label = ""
    product: Label = ""
    module: Label = ""
    environment: Label = ""
    domain: Label = ""
    knowledge_type: Label = ""


class Assignment(BaseModel):
    user_id: int
    jobs: list[str] = Field(min_length=1, max_length=len(registry.JOBS))


@router.get("")
def config(user: User=Depends(current_user), db: Session=Depends(get_db)):
    agents = registry.visible(db,user)
    spaces = []
    if "product" in agents:
        fields = ("product","project","version","domain","knowledge_type","module")
        for space in db.query(Space).order_by(Space.name):
            docs = db.query(*(getattr(Source,f) for f in fields)).filter_by(
                space_id=space.id, status="active", allow_ai=True, allow_product=True).filter(
                    acl.source_filter(user)).distinct().all()
            labels = {k: {d[i] for d in docs if d[i]} for i,k in enumerate(fields)}
            labels["environment"] = set()
            if space.legacy_library:
                business_rules.options(db, space.legacy_library, labels)
            spaces.append(dict(id=space.id, name=space.name, options={k: sorted(v) for k, v in labels.items()}))
    return dict(agents=agents, spaces=spaces, jobs=registry.roles(db,user))


@router.get("/jobs")
def assignments(user: User=Depends(require_admin), db: Session=Depends(get_db)):
    profiles = {r.user_id:r.jobs for r in db.query(Profile)}
    grants = {r.user_id:r for r in db.query(TransferGrant)}
    return dict(options=registry.JOBS, labels=registry.JOB_LABELS, users=[dict(id=u.id, role=u.role, name=u.display_name or u.username,
            username=u.username, jobs=profiles.get(u.id, []),
            transfer=transfer_flags(u, profiles.get(u.id, []), grants.get(u.id))) for u in db.query(User).order_by(User.id)])


class TransferAssignment(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    user_id: int
    download: bool
    export: bool


@router.put("/transfer")
def assign_transfer(body: TransferAssignment, user: User=Depends(require_admin), db: Session=Depends(get_db)):
    target = db.get(User, body.user_id, with_for_update=True)
    if not target or target.role == "admin" or "QA" not in registry.roles(db, target):
        raise HTTPException(409, "仅可为具有测试角色的普通成员设置下载和导出权限")
    db.merge(TransferGrant(**body.model_dump()))
    summary = "、".join(name for name, allowed in (("下载原件", body.download), ("导出用例", body.export)) if allowed)
    record(db, user.username, "设置下载与导出权限", target.username, summary or "全部撤销")
    record_event(user.username, "transfer", "updated", "permission", db=db)
    db.commit()
    return body.model_dump(exclude={"user_id"})


@router.put("/jobs")
def assign(body: Assignment, user: User=Depends(require_admin), db: Session=Depends(get_db)):
    target = db.get(User,body.user_id,with_for_update=True)
    if not target or set(body.jobs)-set(registry.JOBS):
        raise HTTPException(422,"请核对用户和岗位")
    if target.role=="admin":
        raise HTTPException(409,"管理员可查看全部助手，无需配置业务角色")
    jobs = registry.validate_jobs(body.jobs)
    if "QA" not in jobs and db.query(TransferGrant).filter_by(user_id=target.id).delete():
        record_event(user.username, "transfer", "updated", "permission", db=db)
        record(db, user.username, "设置下载与导出权限", target.username, "移除测试角色，全部撤销")
    db.merge(Profile(user_id=target.id,jobs=jobs))
    record(db,user.username,"设置助手岗位",target.username,", ".join(jobs))
    record_event(user.username, "roles", "updated", "permission", db=db)
    db.commit()
    return {"jobs":jobs}


def _check_product_access(body, user, db, standard_only):
    acl.protect_session(db, user)
    if standard_only:
        if user.role != "admin" and not registry.roles(db, user):
            record_event(user.username, "product", "denied", "permission")
            raise HTTPException(403, "需要授权岗位才能访问标准产品知识")
        allowed = {"space_id", "question", "conversation", "attachment_text", "skill_ids"}
        if body.space_id != "*" or any(body.model_dump(exclude=allowed).values()):
            raise HTTPException(422, "标准产品学习仅查询公开给员工的产品资料，不支持指定空间或筛选条件")
        return
    if registry.visible(db, user).get("product", {}).get("planned", True):
        record_event(user.username, "product", "denied", "permission")
        raise HTTPException(403,"未开放产品知识助手")
    if body.space_id != "*" and not db.get(Space,body.space_id):
        raise HTTPException(404,"知识空间不存在")


def _product_answer(body, user, db, standard_only, progress=None):
    result = product.ask(db, user, **body.model_dump(), standard_only=standard_only, progress=progress)
    if body.skill_ids:
        result["methods"] = work_skills.receipt(body.skill_ids, "model" if result["mode"] == "model" else "local")
    if not standard_only:
        work_report.record_work(db, user.username, **{result["mode"]: 1})
        db.commit()
    return result


async def _product_events(body, uid, bind, state, standard_only):
    # 同步检索和模型调用在同一工作线程完成。仅发送预定义的步骤和耗时，
    # 等资料版本、授权和引用再次核实后，才会一次性发出答案与原文。
    started = monotonic()
    loop = asyncio.get_running_loop()
    queue = asyncio.Queue()
    stopped = Event()

    def step(stage, label):
        if stopped.is_set():
            raise asyncio.CancelledError
        loop.call_soon_threadsafe(queue.put_nowait, {
            "type": "step", "stage": stage, "label": label,
            "elapsed_ms": int((monotonic() - started) * 1000),
        })

    def produce():
        try:
            with SessionLocal(bind=bind) as db:
                user = db.get(User, uid)
                if not user or user.username != state.metrics_actor:
                    raise HTTPException(401, "请重新登录")
                _check_product_access(body, user, db, standard_only)
                result = _product_answer(body, user, db, standard_only, step)
            step("complete", {"model": "回答已生成", "extract": "已整理原文供核对", "empty": "检索已完成"}[result["mode"]])
            event = {"type": "done", "result": result, "receipt": activity.receipt(state)}
        except asyncio.CancelledError:
            if stopped.is_set():
                return
            event = {"type": "error", "status": 503, "message": "问答已中断，请重试。"}
        except HTTPException as exc:
            event = {"type": "error", "status": exc.status_code, "message": exc.detail}
        except Exception as exc:
            logging.getLogger(__name__).warning("产品知识问答未完成 (%s)", type(exc).__name__)
            event = {"type": "error", "status": 500, "message": "产品知识问答暂时不可用，请稍后重试。"}
        loop.call_soon_threadsafe(queue.put_nowait, event)

    # to_thread 继承本次请求的模型模式和用量统计上下文，连接中断后也要释放会话。
    worker = asyncio.create_task(asyncio.to_thread(produce))
    try:
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), timeout=10)
            except asyncio.TimeoutError:
                event = {"type": "heartbeat"}
            yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
            if event["type"] in ("done", "error"):
                return
    finally:
        stopped.set()
        with anyio.CancelScope(shield=True):
            await worker


def _respond_product(request, body, user, db, *, standard_only):
    _check_product_access(body, user, db, standard_only)
    check_request(user.username, "product", (body.question + "\n" + body.attachment_text).strip())
    if "text/event-stream" not in request.headers.get("accept", ""):
        return _product_answer(body, user, db, standard_only)
    events = _product_events(body, user.id, db.get_bind(), request.state, standard_only)
    db.close()  # 等待模型期间不占用鉴权连接。
    return StreamingResponse(events, media_type="text/event-stream",
                             headers={"Cache-Control": "private, no-store", "X-Accel-Buffering": "no"})


@router.post("/product/attachment")
def preview_attachment(file: UploadFile, response: Response, learning: bool = False,
                       user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Extract text locally without creating a knowledge source or retaining the original."""
    from pathlib import Path
    from tempfile import NamedTemporaryFile
    from ..services import doc_parser, home_documents, uploads

    _check_product_access(Question(question="附件预览"), user, db, learning)
    response.headers["Cache-Control"] = "private, no-store"
    suffix = Path(file.filename or "").suffix.lower()
    if suffix in {".png", ".jpg", ".jpeg", ".webp"}:
        data, mime = uploads.read_screenshot(file, min(10, uploads.max_upload_mb()))
        with NamedTemporaryFile(suffix="." + mime.split("/")[-1]) as tmp:
            tmp.write(data)
            tmp.flush()
            text = doc_parser.ocr_image(tmp.name).strip()
        if not text:
            raise HTTPException(422, "本机未识别到图片文字，请换一张清晰截图或粘贴文字。")
    else:
        _, _, text = home_documents.read_document(file)
    return {"text": text[:12000], "length": len(text)}


@router.post("/product")
def answer(request: Request, body: Question, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return _respond_product(request, body, user, db, standard_only=False)


@router.post("/product/learn")
def learn(request: Request, body: Question, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return _respond_product(request, body, user, db, standard_only=True)


@router.get("/scheduler")
def scheduler(user: User = Depends(require_admin), db: Session = Depends(get_db)) -> dict:
    return scheduling.dashboard(db)


@router.put("/scheduler")
def update_scheduler(body: scheduling.ConfigUpdate, user: User = Depends(require_admin),
                     db: Session = Depends(get_db)) -> dict:
    from ..ai_platform import dispatch

    # Authentication did a read. Return its connection before waiting for
    # dispatch, which takes the policy lock before obtaining a connection.
    actor = user.username
    db.rollback()
    with dispatch.policy_lock:
        current = scheduling.get_config(db)
        if body.revision != current.revision:
            raise HTTPException(409, "调度设置已被其他管理员修改，请刷新后重试")
        try:
            body = scheduling.resolve_config(body, current)
        except ValueError as exc:
            raise HTTPException(422, "弹性上限不得低于单账号基础并发，请刷新配置并同时调整。") from exc
        if not scheduling.save_config(db, body):
            db.rollback()
            raise HTTPException(409, "调度设置已被其他管理员修改，请刷新后重试")
        if current.resident_count != body.resident_count:
            workforce.resize_residents(db, body)
        record(db, actor, "调整数字员工调度", f"R{body.revision + 1}",
               f"常驻员工 {body.resident_count}，"
               f"全局并发 {body.global_limit}，基础并发 {body.user_limit}，弹性上限 {body.burst_limit}，"
               f"自动借用{'开启' if body.borrowing_enabled else '关闭'}，"
               f"排队上限 {body.queue_limit}，每 {body.aging_minutes} 分钟提升优先级")
        db.commit()
    dispatch.pump()
    return scheduling.dashboard(db)


@router.get("/work-report")
def my_work_report(response: Response, user: User = Depends(current_user), db: Session = Depends(get_db),
                   library_id: int = Query(1, ge=1)):
    from ..services import home_inbox
    from ..services.delivery_patrol import inbox
    response.headers["Cache-Control"] = "private, no-store"
    report = work_report.today(db, user, library_id=library_id)
    assigned = home_inbox.collect(db, user, library_id, can_qa="kasiqa" in report)
    if assigned:
        report["inbox"] = assigned
    items = inbox(db, user)
    if items:
        report["patrol"] = items
    db.commit()  # Persist the default roster on first visit.
    return report


class WorkerProfile(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    role: str = Field(default="kasiqa", min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=32, pattern=r"^[^\x00-\x1f\x7f]+$")


@router.get("/workers")
def workers(role: str = "kasiqa", user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    workforce.require_role(db, user, role)
    rows = workforce.list_workers(db, user.username, role)
    db.commit()
    return {"workers": rows}


def _save_worker(db: Session, user: User, body: WorkerProfile, worker_id: str | None = None) -> dict:
    workforce.require_role(db, user, body.role)
    try:
        if worker_id is None:
            worker = workforce.add_worker(db, user.username, body.role, body.name)
            action = "新增数字员工"
        else:
            # Serialize name changes with temporary_worker choosing its next free name.
            if db.get_bind().dialect.name == "postgresql":
                db.query(User.id).filter_by(id=user.id).with_for_update().one()
            worker = (db.query(workforce.Worker).filter_by(
                actor=user.username, role=body.role, id=worker_id).with_for_update().one_or_none())
            if worker is None:
                raise HTTPException(404, "找不到该数字员工")
            if worker.temporary:
                raise HTTPException(409, "临时员工由系统自动管理，无法重命名")
            worker.name = body.name
            action = "重命名数字员工"
        record(db, user.username, action, worker.id, body.role)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "该角色下已有同名数字员工，请更换名称") from exc
    return workforce.public(worker)


@router.post("/workers", status_code=201)
def add_worker(body: WorkerProfile, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    from ..ai_platform import dispatch
    worker = _save_worker(db, user, body)
    dispatch.pump()
    return worker


@router.patch("/workers/{worker_id}")
def rename_worker(worker_id: str, body: WorkerProfile, user: User = Depends(current_user),
                  db: Session = Depends(get_db)) -> dict:
    return _save_worker(db, user, body, worker_id)


@router.get("/requirement-pool")
def requirement_pool(library_id: int = Query(1, ge=1), q: str = Query("", max_length=512),
                     status: str = "", analysis: str = "", kind: str = "",
                     project: str = "", product: str = "",
                     page: int = Query(1, ge=1),
                     size: int = Query(15, ge=1, le=100), user: User = Depends(require_qa),
                     db: Session = Depends(get_db)):
    return pool.page_of(db, user.username, library_id, q, status, analysis, page, size,
                        kind=kind, project=project, product=product)


class RequirementBatchImport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    library_id: int = Field(1, ge=1)
    items: list[dict] = Field(min_length=1, max_length=5000)


@router.post("/requirement-pool/import")
def import_requirements(body: RequirementBatchImport, user: User = Depends(require_admin),
                        db: Session = Depends(get_db)):
    from ..models import Library
    if not db.get(Library, body.library_id):
        raise HTTPException(404, "资料库不存在")
    return pool.import_zentao_records(db, body.library_id, body.items, actor=user.username)


@router.get("/requirement-pool/detail")
def requirement_detail(key: str = Query(min_length=1, max_length=600), library_id: int = Query(1, ge=1),
                       user: User = Depends(require_qa), db: Session = Depends(get_db)):
    row = pool.collect(db, user.username, library_id, key).get(key)
    if not row:
        raise HTTPException(404, "找不到该需求或无权查看")
    return row


@router.get("/requirements")
def links(external: str=Query(min_length=1,max_length=512),
          user: User=Depends(require_qa), db: Session=Depends(get_db)):
    return {"items":db.query(RequirementLink).filter_by(external=external.strip().lstrip("#")).order_by(
        RequirementLink.case_id,RequirementLink.revision.desc()).limit(200).all()}


@router.get("/metrics")
def metrics(user: User=Depends(current_user), db: Session=Depends(get_db)):
    runs, feedback = db.query(Run), db.query(Feedback)
    if user.role != "admin":
        runs = runs.filter_by(actor=user.username)
        feedback = feedback.filter_by(actor=user.username)
    from ..ai_platform import billing
    counts = feedback.with_entities(Feedback.decision,func.count()).group_by(Feedback.decision).all()
    return dict(feedback=dict(counts), **billing.report(runs))


@router.get('/rule-points')
def rule_points(requirement: str = Query('', max_length=256),
                db: Session = Depends(get_db), user: User = Depends(require_qa)):
    from ..models import GenerationJob, DraftReceipt, TestCase
    from ..services import delivery_review, jobs
    result = []
    query = delivery_review.visible_jobs(db, user, db.query(GenerationJob).filter_by(owner=user.username))
    receipts = {}
    for receipt in db.query(DraftReceipt).filter(DraftReceipt.job_id.in_(query.with_entities(GenerationJob.id).statement)):
        receipts.setdefault(receipt.job_id, []).append(receipt)
    case_ids = set()
    term = requirement.strip().lstrip('#').casefold()
    for job in query.order_by(GenerationJob.updated_at.desc()).yield_per(25):
        if term and term not in job.title.casefold():
            continue
        card = jobs.card_of(job, 'coverage')
        if not card:
            continue
        draft_card = jobs.card_of(job, "case_drafts") or {}
        drafts = {d["draft_id"]: d for d in draft_card.get("items", [])}
        accepted = {}
        for receipt in receipts.get(job.id, ()):
            for point in drafts.get(receipt.draft_id, {}).get('point_ids', []):
                accepted.setdefault(point, []).append(receipt.case_id)
        for point in card.get('items', []):
            ids = list(dict.fromkeys(accepted.get(point['id'], []) + point.get('case_ids', [])))
            case_ids.update(ids)
            result.append(dict(key=job.id+':'+point['id'], requirement=job.title, job_id=job.id,
                rule_id=point.get('rule_id',''), rule=point.get('quote') or point.get('source',''),
                point_id=point['id'], point=point.get('point',''), dimension=point.get('dimension',''),
                action=point.get('action',''), cases=ids))
    cases = {}
    if case_ids:
        rows = db.query(TestCase.id, TestCase.title, TestCase.status).filter(
            TestCase.status != 'deleted', TestCase.id.in_(case_ids))
        cases = {c.id: c._asdict() for c in rows}
    for item in result:
        item['cases'] = [cases[cid] for cid in item['cases'] if cid in cases]
    return {'items': result}
