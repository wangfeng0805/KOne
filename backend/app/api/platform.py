from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..ai_platform import pool, product, registry, scheduling, work_report, workforce
from ..ai_platform.records import Profile, Space, Run, RequirementLink, Feedback
from ..db import get_db
from ..models import User
from ..services.auth import current_user, require_admin, require_qa
from ..services.audit import record
from ..services.enterprise import Source
from .enterprise import Label

router = APIRouter(prefix="/api/platform", tags=["AnTank AI"])


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    space_id: str = Field(default="*", min_length=1, max_length=32)
    question: str = Field(min_length=1, max_length=1600)
    conversation: str = Field(default="", max_length=32)
    project: Label = ""
    version: Label = ""
    product: Label = ""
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
        fields = ("product","project","version","domain","knowledge_type")
        for space in db.query(Space).order_by(Space.name):
            docs = db.query(*(getattr(Source,f) for f in fields)).filter_by(
                space_id=space.id, status="active", allow_ai=True, allow_product=True).distinct().all()
            options = {k: sorted({d[i] for d in docs if d[i]}) for i,k in enumerate(fields)}
            spaces.append(dict(id=space.id, name=space.name, options=options))
    return dict(agents=agents, spaces=spaces, jobs=registry.roles(db,user))


@router.get("/jobs")
def assignments(user: User=Depends(require_admin), db: Session=Depends(get_db)):
    profiles = {r.user_id:r.jobs for r in db.query(Profile)}
    return dict(options=registry.JOBS, labels=registry.JOB_LABELS, users=[dict(id=u.id, role=u.role, name=u.display_name or u.username,
            username=u.username, jobs=profiles.get(u.id,["QA"])) for u in db.query(User).order_by(User.id)])


@router.put("/jobs")
def assign(body: Assignment, user: User=Depends(require_admin), db: Session=Depends(get_db)):
    target = db.get(User,body.user_id)
    if not target or set(body.jobs)-set(registry.JOBS):
        raise HTTPException(422,"请核对用户和岗位")
    if target.role=="admin":
        raise HTTPException(409,"管理员可查看全部助手，无需配置业务角色")
    jobs = registry.validate_jobs(body.jobs)
    db.merge(Profile(user_id=target.id,jobs=jobs))
    record(db,user.username,"设置助手岗位",target.username,", ".join(jobs))
    db.commit()
    return {"jobs":jobs}


@router.post("/product")
def answer(body: Question, user: User=Depends(current_user), db: Session=Depends(get_db)):
    if registry.visible(db, user).get("product", {}).get("planned", True):
        raise HTTPException(403,"未开放产品知识助手")
    if body.space_id != "*" and not db.get(Space,body.space_id):
        raise HTTPException(404,"知识空间不存在")
    result = product.ask(db, user, **body.model_dump())
    work_report.record_work(db, user.username, **{result["mode"]: 1})
    db.commit()
    return result


@router.get("/scheduler")
def scheduler(user: User = Depends(require_admin), db: Session = Depends(get_db)) -> dict:
    return scheduling.dashboard(db)


@router.put("/scheduler")
def update_scheduler(body: scheduling.Config, user: User = Depends(require_admin),
                     db: Session = Depends(get_db)) -> dict:
    from ..ai_platform import dispatch

    # Authentication did a read. Return its connection before waiting for
    # dispatch, which takes the policy lock before obtaining a connection.
    actor = user.username
    db.rollback()
    with dispatch.policy_lock:
        if not scheduling.save_config(db, body):
            db.rollback()
            raise HTTPException(409, "调度设置已被其他管理员修改，请刷新后重试")
        record(db, actor, "调整数字员工调度", f"R{body.revision + 1}",
               f"全局并发 {body.global_limit}，账号并发 {body.user_limit}，"
               f"排队上限 {body.queue_limit}，每 {body.aging_minutes} 分钟提升优先级")
        db.commit()
    dispatch.pump()
    return scheduling.dashboard(db)


@router.get("/work-report")
def my_work_report(user: User = Depends(current_user), db: Session = Depends(get_db)):
    report = work_report.today(db, user)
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
            worker = (db.query(workforce.Worker).filter_by(
                actor=user.username, role=body.role, id=worker_id).with_for_update().one_or_none())
            if worker is None:
                raise HTTPException(404, "找不到该数字员工")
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
                     status: str = "", analysis: str = "", page: int = Query(1, ge=1),
                     size: int = Query(15, ge=1, le=100), user: User = Depends(require_qa),
                     db: Session = Depends(get_db)):
    return pool.page_of(db, user.username, library_id, q, status, analysis, page, size)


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
    agents = {}
    for agent,total,inp,out,charged,cost in runs.with_entities(Run.agent,func.count(),func.sum(Run.input_tokens),
            func.sum(Run.output_tokens),func.count(Run.cost),func.sum(Run.cost)).group_by(Run.agent):
        agents[agent] = dict(calls=total,input=inp,output=out,cost=cost,priced=charged)
    counts = feedback.with_entities(Feedback.decision,func.count()).group_by(Feedback.decision).all()
    return dict(agents=agents, feedback=dict(counts), recent=runs.order_by(Run.created_at.desc()).limit(30).all())


@router.get('/rule-points')
def rule_points(requirement: str = Query('', max_length=256),
                db: Session = Depends(get_db), user: User = Depends(require_qa)):
    from ..models import GenerationJob, DraftReceipt, TestCase
    from ..services import jobs
    result = []
    for job in db.query(GenerationJob).filter_by(owner=user.username).order_by(GenerationJob.updated_at.desc()):
        if requirement.strip() and requirement.strip().lstrip('#').casefold() not in job.title.casefold():
            continue
        card = jobs.card_of(job, 'coverage')
        if not card:
            continue
        draft_card = jobs.card_of(job, "case_drafts") or {}
        drafts = {d["draft_id"]: d for d in draft_card.get("items", [])}
        accepted = {}
        for receipt in db.query(DraftReceipt).filter_by(job_id=job.id):
            for point in drafts.get(receipt.draft_id, {}).get('point_ids', []):
                accepted.setdefault(point, []).append(receipt.case_id)
        for point in card.get('items', []):
            ids = list(dict.fromkeys(accepted.get(point['id'], []) + point.get('case_ids', [])))
            cases = db.query(TestCase).filter(TestCase.status != "deleted",TestCase.id.in_(ids)).all() if ids else []
            result.append(dict(key=job.id+':'+point['id'], requirement=job.title, job_id=job.id,
                rule_id=point.get('rule_id',''), rule=point.get('quote') or point.get('source',''),
                point_id=point['id'], point=point.get('point',''), dimension=point.get('dimension',''),
                action=point.get('action',''), cases=[dict(id=c.id,title=c.title,status=c.status) for c in cases]))
    return {'items': result}
