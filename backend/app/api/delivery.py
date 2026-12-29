"""研发管理。仅操作本地数据，测试计划引用沿用原权限。"""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from ..ai_platform import dispatch
from ..db import get_db
from ..models import User
from ..services.auth import current_user
from ..services import delivery as rd, delivery_patrol as patrol
from ..services import delivery_review, review_dispatch, collaboration, delivery_followup, prd_precheck
from ..services.audit import record
from ..services.delivery_products import case_module, create_product, portfolio

router = APIRouter(prefix='/api/delivery',tags=['研发管理'])


def _visible_entry(row: dict, qa: bool) -> dict:
    """Keep the requirement visible without exposing a provisional QA plan."""
    if not qa:
        if row.get("tracking_plan_id"):
            row = dict(row, has_tracking_plan=True)
            del row["tracking_plan_id"]
        if row.get("op") == "task_track_plan":
            row = dict(row, note="")
    return row


@router.get('/review-options')
def review_options(project_id: int = Query(gt=0, lt=2**31), library_id: int = Query(0, ge=0, lt=2**31),
                   db: Session = Depends(get_db), user: User = Depends(current_user)) -> dict:
    return delivery_review.options(db, user, project_id, library_id)


@router.get('/review-diff')
def review_diff(response: Response, project_id: int = Query(gt=0, lt=2**31),
                library_id: int = Query(gt=0, lt=2**31), feature_id: int = Query(gt=0, lt=2**31),
                revision_id: int = Query(gt=0, lt=2**31), story_id: int = Query(0, ge=0, lt=2**31),
                round_id: int = Query(0, ge=0, lt=2**31), db: Session = Depends(get_db),
                user: User = Depends(current_user)) -> dict:
    response.headers['Cache-Control'] = 'private, no-store'
    return delivery_review.comparison(db, user, project_id, library_id, feature_id, revision_id, story_id, round_id)


class ReviewPrecheck(BaseModel):
    model_config = ConfigDict(extra='forbid')
    confirmed: bool = Field(strict=True)
    op: Literal['story_submit'] = 'story_submit'
    project_id: int = Field(strict=True, gt=0, lt=2**31)
    revision: int = Field(strict=True, gt=0, lt=2**31)
    id: int = Field(strict=True, gt=0, lt=2**31)
    prd: str = Field('', max_length=4000)
    prototype: str = Field('', max_length=1000)
    library_id: int | None = Field(None, strict=True, gt=0, lt=2**31)
    prd_revisions: list[delivery_review.Selection] = Field(default_factory=list, max_length=10)


@router.post('/review-precheck')
def precheck(body: ReviewPrecheck, response: Response, db: Session = Depends(get_db),
             user: User = Depends(current_user)) -> dict:
    rd.check(body.confirmed, '请先确认使用 AI 预检')
    response.headers['Cache-Control'] = 'private, no-store'
    return prd_precheck.delivery(db, user, body.model_dump(exclude_none=True))


@router.get('/reviews')
def reviews(project_id: int = Query(gt=0, lt=2**31), story_id: int = Query(gt=0, lt=2**31),
            db: Session = Depends(get_db), user: User = Depends(current_user)) -> dict:
    return delivery_review.history(db, user, project_id, story_id)


@router.get('')
def workspace(project_id: int=0, db:Session=Depends(get_db), user:User=Depends(current_user),
              library_id: int=0, overview: bool=False):
    admin = user.role=='admin'
    projects = [p.data() for p in db.query(rd.Project).order_by(rd.Project.id)
                if admin or str(user.id) in p.settings['roles']]
    if project_id:
        p = next((row for row in projects if row['id'] == project_id), None)
        rd.require_access(p)
    else:
        p = None if overview else next(iter(projects), None)
    manager = admin or (p and '项目管理员' in p['roles'].get(str(user.id), []))
    if p and not manager:
        p['member_info'] = {uid: {k: v for k, v in row.items() if k != 'zentao'}
                            for uid, row in p.get('member_info', {}).items()}
    users = []
    if manager or p:
        accounts = db.query(User.id, User.username, User.display_name)
        if not manager:
            accounts = accounts.filter(User.id.in_([int(uid) for uid in p['roles']]))
        users = [dict(id=u.id, name=u.display_name or u.username, username=u.username)
                 for u in accounts.order_by(User.id)]
    data = {k:[] for k in rd.KINDS}
    qa = rd.can_qa(db,user)
    tracking = []
    if p:
        if qa and p['kind'] == 'product':
            rd.check(0 <= library_id < 2**31, '请检查用例库编号')
            p['case_module_id'] = case_module(db, p, library_id)
        for e in db.query(rd.Entry).filter_by(project_id=p['id']).order_by(rd.Entry.id):
            raw = dict(e.fields, id=e.id)
            data[e.kind].append(_visible_entry(raw, qa))
            if e.kind == 'tasks':
                tracking.append(raw)
        delivery_review.show_materials(db, user, p, data['stories'])
    report = patrol.inspect(db, [p], user.id, current=dict(data, tasks=tracking)) if p else patrol.inspect(db, projects, user.id)
    return dict(data, qa_automation=review_dispatch.settings(db, p, user), me=user.id,admin=admin,users=users,project=p,role_options=rd.ROLES,
                product_groups=rd.product_groups(db,user) if manager else {},
                projects=portfolio(db, projects, user), patrol=report,
                plans=rd.plans(db) if qa and p else [],can_qa=qa)


def _first_version(c):
    """Create the initial team and first version in the same transaction."""
    project = create_product(c)
    version = dict(c.b, op='version_create', revision=project.revision)
    result = rd.act(rd.Context(c.db, c.user, version, project))
    record(c.db, c.user.username, '研发管理', f"{project.id}/{project.id}", 'project_create')
    return project, result


@router.post('')
def command(body:dict,db:Session=Depends(get_db),user:User=Depends(current_user)):
    project = None
    if body.get('op') not in ('project_create', 'product_create', 'product_version_create'):
        pid = body.get('project_id')
        rd.check(type(pid) is int and 0 < pid < 2**31, "请选择产品或交付项目")
        project = db.query(rd.Project).filter_by(id=pid).with_for_update().first()
        rd.require_access(project)
    c = rd.Context(db,user,body,project)
    try:
        if project:
            project.revision += 1
        if c.op == 'product_version_create':
            project, result = _first_version(c)
        elif c.op == 'product_create':
            project = create_product(c)
            result = project.data()
        elif c.op in ('project_create','project_update'):
            project = rd.configure(c,project)
            db.flush()
            result = project.data()
        elif c.op == 'member_update':
            result = rd.update_member(c, project)
        else:
            result = rd.apply_entry(c)
        record(db,user.username,'研发管理',f"{project.id}/{result['id']}", c.op)
        revision, project_id = project.revision, project.id
        if result.get("tracking_plan_id"):
            result = _visible_entry(result, rd.can_qa(db, user))
        if result.get('review_round_id'):
            db.flush()
            delivery_review.show_materials(db, user, c.p, [result])
        if c.op not in ('comment','dispatch_mark','dispatch_lane'):
            patrol.refresh_decided(db, project)
        if c.op != 'comment':
            collaboration.sync_project(db, project)
        queued = False
        if c.op == 'story_tech' and body.get('passed') is True and result.get('review_round_id'):
            db.flush()
            queued = review_dispatch.on_approved(db, project, result)
        db.commit()
        if queued:
            dispatch.pump()
        return dict(record=result,revision=revision,project_id=project_id)
    except (StaleDataError,IntegrityError) as exc:
        db.rollback()
        raise HTTPException(409,"产品内项目名重复或记录已变更，请刷新后重试") from exc


class PatrolScope(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    project_id: int = Field(ge=0, lt=2**31)


class DecisionInput(PatrolScope):
    key: str = Field(min_length=1, max_length=64)
    token: str = Field(min_length=1, max_length=64)
    choice: str = Field(min_length=1, max_length=32)
    note: str = Field(default="", max_length=500)


def _save_patrol(db):
    try:
        db.commit()
    except (IntegrityError, StaleDataError) as exc:
        db.rollback()
        raise HTTPException(409, "巡检记录已更新，请刷新后核对") from exc


@router.post('/patrol/run')
def run_patrol(body: PatrolScope, db: Session = Depends(get_db), user: User = Depends(current_user)):
    query = db.query(rd.Project)
    if body.project_id:
        query = query.filter_by(id=body.project_id)
    # Serialize scans and decisions against edits to the same workspaces only.
    if user.role != 'admin':
        visible = [pid for pid, settings in query.with_entities(rd.Project.id, rd.Project.settings)
                   if str(user.id) in settings["roles"]]
        query = query.filter(rd.Project.id.in_(visible))
    projects = [p.data() for p in query.order_by(rd.Project.id).with_for_update()
                if user.role == 'admin' or str(user.id) in p.settings["roles"]]
    rd.require_access(not body.project_id or projects)
    report = patrol.inspect(db, projects, user.id, persist=True)
    _save_patrol(db)
    return dict(checked_at=report['checked_at'], teams=len(projects))


@router.post('/patrol/decision')
def patrol_decision(body: DecisionInput, db: Session = Depends(get_db), user: User = Depends(current_user)):
    project = db.query(rd.Project).filter_by(id=body.project_id).with_for_update().first()
    rd.require_access(project)
    result = patrol.decide(db, project, user, body)
    _save_patrol(db)
    return result



class FollowInput(PatrolScope):
    decision_id: int = Field(gt=0, lt=2**31)


class LinkInput(FollowInput):
    token: str = Field(min_length=1,max_length=64)


@router.post('/patrol/preview')
def preview_patrol(body: FollowInput, db: Session = Depends(get_db), user: User = Depends(current_user)):
    return delivery_followup.collaboration_for(db,user,body.project_id,body.decision_id)


@router.post('/patrol/link')
def link_patrol(body: LinkInput, db: Session = Depends(get_db), user: User = Depends(current_user)):
    try:
        answer = delivery_followup.collaboration_for(db,user,body.project_id,body.decision_id,body.token)
        db.commit()
        return answer
    except (IntegrityError, StaleDataError) as exc:
        db.rollback()
        raise HTTPException(409, "协作记录有更新，请重新预览") from exc
