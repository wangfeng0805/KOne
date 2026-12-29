"""Team-curated rule statements, separate from document sharing and publication."""
from datetime import datetime, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload
from sqlalchemy.orm.exc import StaleDataError

from ..ai_platform.registry import roles
from ..db import get_db
from ..models import Library, User
from ..models.business_rules import BusinessRule as Rule, RuleVersion
from ..services import business_rules as rules
from ..services.archive_knowledge import product_options
from ..services.audit import record
from ..services.auth import current_user

router = APIRouter(prefix="/api/business-rules", tags=["业务规则"])
Label = Annotated[str, StringConstraints(max_length=128, pattern=r"^[^\x00-\x1f]*$")]
Short = Annotated[str, StringConstraints(max_length=64, pattern=r"^[^\x00-\x1f]*$")]


class BaseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    library_id: int = Field(default=1, ge=1)


class Statement(BaseRequest):
    title: Label = Field(min_length=1)
    content: str = Field(min_length=1, max_length=1600)
    owner: Label = Field(min_length=1)
    source: str = Field(min_length=1, max_length=500)


class Create(Statement):
    code: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,47}$")
    product: Label = Field(min_length=1)
    module: Label = ""
    project: Label = ""
    version: Short = ""
    environment: Short = ""


class Update(BaseRequest):
    revision: int = Field(ge=1)
    action: Literal["revise", "approve", "deploy", "retire"]
    title: Label = ""
    content: str = Field("", max_length=1600)
    owner: Label = ""
    source: str = Field("", max_length=500)
    allow_ai: bool = Field(False, strict=True)
    allow_product: bool = Field(False, strict=True)
    evidence: str = Field("", max_length=500)

    @model_validator(mode="after")
    def validate_action(self):
        if self.action == "revise" and not all([self.title, self.content, self.owner, self.source]):
            raise ValueError("请填写规则名称、规则内容、依据及责任人")
        if self.action in ("deploy", "retire") and not self.evidence:
            raise ValueError("请填写上线凭据或停用原因")
        if self.allow_product and not self.allow_ai:
            raise ValueError("产品助手引用需要同时授权 AI")
        return self


def access(db, user, library_id):
    jobs = roles(db, user)
    admin = user.role == "admin"
    pm = "PM" in jobs and library_id == 1
    if not (admin or pm or "QA" in jobs):
        raise HTTPException(403, "需要本资料库的产品、测试或管理员权限")
    if not db.get(Library, library_id):
        raise HTTPException(404, "资料库不存在")
    return admin, admin or pm


def _visible(db, user, library_id):
    admin, writer = access(db, user, library_id)
    q = db.query(Rule).filter_by(library_id=library_id)
    if not admin:
        approved = Rule.approved.is_not(None)
        q = q.filter(approved | (Rule.author_id == user.id) if writer else approved)
    return q


def _read(db, user, library_id, rule_id):
    row = _visible(db, user, library_id).filter_by(id=rule_id).first()
    if row is None:
        raise HTTPException(404, "未找到业务规则")
    return row


def _statement(body, username, number):
    return RuleVersion(number=number, author=username, created_at=datetime.now(timezone.utc),
                       title=body.title, content=body.content, owner=body.owner, source=body.source)


def _describe(version):
    return {k: getattr(version, k) for k in (
        "number", "title", "content", "source", "owner", "author", "created_at",
        "approved_at", "approved_by", "deployed_at", "deployed_by", "evidence",
        "retired_at", "retired_by", "retirement", "allow_ai", "allow_product")}


def _summary(row, user, writer):
    edit = writer and (user.role == "admin" or row.author_id == user.id)
    result = {k: getattr(row, k) for k in (
        "id", "library_id", "product", "code", "project", "module", "version", "environment", "revision")}
    current = {v.number: _describe(v) for v in row.versions}
    return dict(result, can_edit=edit, approved=current.get(row.approved), deployed=current.get(row.deployed),
                draft=current.get(row.draft) if edit else None, last=current[max(current)] if edit else None)


def _save(db, row, user, action):
    try:
        db.flush()
        record(db, user.username, "业务规则" + action, f"#{row.id} {row.code}", f"资料库 {row.library_id} · 修订 {row.revision}")
        db.commit()
    except (IntegrityError, StaleDataError):
        db.rollback()
        raise HTTPException(409, "该范围已有同编号规则，或内容已更新，请刷新后重试") from None
    return _summary(row, user, True)


@router.get("")
def listing(library_id: int = Query(1, ge=1), user: User = Depends(current_user), db: Session = Depends(get_db)):
    admin, writer = access(db, user, library_id)
    q = _visible(db, user, library_id).options(selectinload(Rule.versions)).order_by(Rule.id.desc())
    return dict(can_approve=admin, can_create=writer, items=[_summary(r, user, writer) for r in q],
                catalog=product_options(db, library_id)["product_modules"])


@router.get("/resolve")
def resolve(library_id: int = Query(1, ge=1), product: str = Query(min_length=1, max_length=128),
            module: Label = "", project: Label = "", version: Short = "", environment: Short = "",
            stage: Literal["approved", "deployed"] = "deployed",
            user: User = Depends(current_user), db: Session = Depends(get_db)):
    access(db, user, library_id)
    hits = rules.resolve(db, library_id, product=product, module=module, project=project,
                         version=version, environment=environment, stage=stage, audience="human")
    return {"items": [dict(code=r.code, project=r.project, module=r.module, version=r.version,
                           environment=r.environment, **_describe(v)) for r, v in hits]}


@router.get("/{rule_id}/history")
def history(rule_id: int, library_id: int = Query(1, ge=1), user: User = Depends(current_user),
            db: Session = Depends(get_db)):
    row = _read(db, user, library_id, rule_id)
    admin, writer = access(db, user, library_id)
    return {"items": [_describe(v) for v in row.versions if admin or (writer and row.author_id == user.id)
                      or v.approved_at]}


@router.post("", status_code=201)
def create(body: Create, user: User = Depends(current_user), db: Session = Depends(get_db)):
    from ..services.knowledge_acl import require_project
    require_project(db, user, body.library_id, body.project)
    if not access(db, user, body.library_id)[1]:
        raise HTTPException(403, "仅产品或管理员可以新建规则")
    catalog = product_options(db, body.library_id)["product_modules"]
    if body.product not in catalog or (body.module and body.module not in catalog[body.product]):
        raise HTTPException(422, "请从当前产品与模块目录中选择")
    row = Rule(library_id=body.library_id, product=body.product, code=body.code.upper(), module=body.module,
               version=body.version, project=body.project, environment=body.environment, author_id=user.id, draft=1)
    row.versions.append(_statement(body, user.username, 1))
    db.add(row)
    return _save(db, row, user, "新建")


@router.post("/{rule_id}")
def update(rule_id: int, body: Update, user: User = Depends(current_user), db: Session = Depends(get_db)):
    admin, writer = access(db, user, body.library_id)
    if not admin and (not writer or body.action != "revise"):
        raise HTTPException(403, "只有管理员可批准设计、登记上线或停用")
    # Serialize conflict checks against other rules with the same code, including
    # simultaneous approvals of different scopes. SQLite ignores FOR UPDATE,
    # so acquire its writer lock before reading peers on that backend.
    if db.get_bind().dialect.name == "sqlite":
        db.query(Rule).filter_by(id=rule_id, library_id=body.library_id).update(
            {Rule.revision: Rule.revision}, synchronize_session=False)
    else:
        db.query(Library).filter_by(id=body.library_id).with_for_update().first()
    row = _read(db, user, body.library_id, rule_id)
    if not admin and row.author_id != user.id:
        raise HTTPException(403, "仅可修订自己创建的规则")
    if row.revision != body.revision:
        raise HTTPException(409, "规则已更新，请刷新后重试")
    now = datetime.now(timezone.utc)
    versions = {v.number: v for v in row.versions}
    if body.action == "revise":
        row.draft = max(versions) + 1
        row.versions.append(_statement(body, user.username, row.draft))
        label = "修订"
    elif body.action == "approve" and row.draft:
        rules.check_conflicts(db, row)
        v = versions[row.draft]
        v.approved_at, v.approved_by = now, user.username
        v.allow_ai, v.allow_product = body.allow_ai, body.allow_product
        row.approved, row.draft = row.draft, None
        label = "批准设计"
    elif body.action == "deploy" and row.approved and row.approved != row.deployed:
        v = versions[row.approved]
        v.deployed_at, v.deployed_by, v.evidence = now, user.username, body.evidence
        row.deployed = row.approved
        label = "登记上线"
    elif body.action == "retire" and (row.approved or row.draft):
        for number in {row.draft, row.approved, row.deployed} - {None}:
            v = versions[number]
            v.retired_at, v.retired_by, v.retirement = now, user.username, body.evidence
        row.approved = row.draft = row.deployed = None
        label = "停用"
    else:
        raise HTTPException(409, "当前规则状态不支持该操作，请刷新后核对")
    return _save(db, row, user, label)
