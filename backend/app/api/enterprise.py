"""Team product corpus. Links are approved by administrators, never crawled from personal tabs."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from ..db import get_db
from ..domain.product_catalog import OFFICIAL_PRODUCT_CATALOG, canonical_product
from ..models import ArchiveDocument, Library, Module, User
from ..services import audit, enterprise as ek, knowledge_acl as acl, yuque_agent
from ..services.archive_knowledge import RETIRED_PRD_REASON
from ..services.auth import require_qa, require_admin
from ..services.external_docs import classify_link

router = APIRouter(prefix="/api/enterprise", tags=["AnTank 企业知识服务"])
Label = Annotated[str, StringConstraints(strip_whitespace=True, max_length=128, pattern=r"^[^\x00-\x1f]*$")]
Url = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1024)]


class Scope(BaseModel):
    model_config = ConfigDict(extra="forbid")
    library_id: int = Field(1, ge=1)
    product: Label = ""
    module: Label = ""
    project: Label = ""
    version: Label = ""
    domain: Label = ""
    knowledge_type: Label = ""


class Search(Scope):
    query: str = Field(min_length=1, max_length=2000)
    limit: int = Field(12, ge=1, le=50)


class Revision(BaseModel):
    library_id: int = Field(1, ge=1)
    revision: int = Field(ge=1)


class Target(BaseModel):
    id: int = Field(ge=1)
    revision: int = Field(ge=1)


class Sync(Scope):
    knowledge_type: Label = "PRD"
    allow_product: bool = Field(default=False, strict=True)
    folder: Label = ""
    module: Label = ""
    urls: list[Url] = Field(default_factory=list, max_length=30)
    targets: list[Target] = Field(default_factory=list, max_length=30)
    team_confirmed: bool = Field(strict=True)
    allow_ai: bool = Field(default=False, strict=True)
    reauthorize: bool = Field(default=False, strict=True)

    @field_validator("urls")
    @classmethod
    def clean(cls, values: list[str]) -> list[str]:
        return [ek.canonical_url(value) for value in values]

    @model_validator(mode="after")
    def check(self):
        if self.allow_product and not self.allow_ai:
            raise ValueError("产品助手引用需同时允许模型使用")
        if not self.team_confirmed:
            raise ValueError("需确认本批资料允许团队共享")
        if bool(self.urls) == bool(self.targets) or (self.urls and not self.folder):
            raise ValueError("请提供目录与文档链接，或选择同步已有资料")
        if self.reauthorize and (len(self.targets) != 1 or not self.folder):
            raise ValueError("重新授权须逐份确认目录和适用范围")
        return self


def _summary(doc: ek.Source) -> dict:
    return {
        name: getattr(doc, name)
        for name in (
            "id",
            "title",
            "source",
            "url",
            "folder",
            "revision",
            "status",
            "module",
            "product",
            "project",
            "version",
            "allow_ai", "allow_product", "domain", "knowledge_type",
            "checked_at",
            "parts",
            "reason",
            "model",
        )
    }


def _source(db: Session, library: int, doc_id: int) -> ek.Source:
    doc = db.query(ek.Source).filter_by(library_id=library, id=doc_id).first()
    if not doc:
        raise HTTPException(404, "找不到此文档")
    return doc


@router.get("/sources")
def sources(library_id: int = 1, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    admin = user.role == "admin"
    query = db.query(ek.Source).filter_by(library_id=library_id)
    if not admin:
        query = query.filter_by(status="active").filter(acl.source_filter(user, for_model=False))
    labels = {field: set() for field in ("product", "module", "version", "project", "domain", "knowledge_type")}
    items, active = [], 0
    catalog: dict[str, set[str]] = {}
    for doc in query.order_by(ek.Source.folder, ek.Source.id):
        if admin:
            items.append(_summary(doc))
        if doc.status == "active":
            active += 1
            for field in labels:
                if value := getattr(doc, field):
                    labels[field].add(value)
            if doc.product:
                catalog.setdefault(doc.product, set())
                if doc.module:
                    catalog[doc.product].add(doc.module)
    # Merge Official R&D Dashboard Master Dictionary + Case Library module tree (alias-mapped) + archive products
    for name, _, _ in OFFICIAL_PRODUCT_CATALOG:
        catalog.setdefault(name, set())
    mods = db.query(Module).filter_by(library_id=library_id).order_by(Module.sort, Module.id).all()
    by_id = {m.id: m for m in mods}
    for m in mods:
        if m.parent_id is None:
            catalog.setdefault(canonical_product(m.name), set())
        elif m.parent_id in by_id and by_id[m.parent_id].parent_id is None:
            catalog.setdefault(canonical_product(by_id[m.parent_id].name), set()).add(m.name)
    for (p_name,) in db.query(ArchiveDocument.product).filter(
        ArchiveDocument.library_id == library_id, ArchiveDocument.product != ""
    ).distinct().all():
        catalog.setdefault(canonical_product(p_name), set())
    return {
        "can_manage": admin,
        "items": items,
        "active": active,
        "options": {k: sorted(v) for k, v in labels.items()},
        "catalog": {k: sorted(v) for k, v in sorted(catalog.items())},
    }


@router.post("/search")
def search(body: Search, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    return {"items": ek.retrieve(db, user.username, for_model=False, **body.model_dump())}


@router.post("/read-yuque", dependencies=[Depends(yuque_agent.select_reader)])
def synchronize(body: Sync, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    """A directory is the explicit link manifest. Do not visit unselected siblings or attachments."""
    if not db.get(Library, body.library_id):
        raise HTTPException(404, "资料库不存在")
    labels = body.model_dump(include={"folder", "module", "project", "product", "version", "allow_ai", "allow_product", "domain", "knowledge_type"})
    seen, items = set(), []
    actor = user.username
    for key in body.urls or body.targets:
        try:
            if isinstance(key, Target):
                doc = _source(db, body.library_id, key.id)
                url = doc.url
                if doc.revision != key.revision:
                    items.append(dict(result="skipped", url=url, reason="版本已变化，请刷新目录"))
                    continue
                if ek.is_local_snapshot_url(url) or doc.source not in ("yuque", "feishu"):
                    items.append(dict(result="skipped", url=url, reason="本地归档或禅道快照无线上源链接，已跳过在线重拉并保留现有向量"))
                    continue
                if body.reauthorize and doc.reason == RETIRED_PRD_REASON:
                    raise HTTPException(409, RETIRED_PRD_REASON)
                if body.reauthorize:
                    if doc.status != "revoked":
                        raise HTTPException(409, "请先撤回旧授权")
                    for name, value in labels.items():
                        setattr(doc, name, value)
                    doc.status = "pending"
            else:
                url = key
                if ek.is_local_snapshot_url(url):
                    items.append(dict(result="skipped", url=url, reason="请从原 PRD 或归档管理本地快照"))
                    continue
                doc = db.query(ek.Source).filter_by(library_id=body.library_id, url=url).first()
                if not doc:
                    doc = ek.Source(
                        library_id=body.library_id,
                        source=classify_link(url),
                        url=url,
                        status="pending",
                        **labels,
                    )
                elif any(getattr(doc, name) != value for name, value in labels.items()):
                    items.append(
                        dict(result="skipped", url=url, reason="已有不同的适用范围或授权，请从目录维护")
                    )
                    continue
            if url in seen or doc.status == "revoked":
                why = "本批链接重复" if url in seen else "已撤回，需重新授权"
                items.append(dict(result="skipped", url=url, reason=why))
                continue
            seen.add(url)
            from ..ai_platform.spaces import bind
            doc.space_id = bind(db, body.library_id).id
            result = ek.sync(db, doc, actor)
            db.commit()
            items.append(dict(result=result, **_summary(doc)))
        except (IntegrityError, StaleDataError):
            db.rollback()
            items.append(dict(result="skipped", url=url, reason="同步期间原资料发生变化，请刷新目录"))
    return {"items": items}


@router.post("/sources/{source_id}/revoke")
def revoke(
    source_id: int, body: Revision, db: Session = Depends(get_db), user: User = Depends(require_admin)
):
    doc = _source(db, body.library_id, source_id)
    if body.revision != doc.revision or doc.status == "revoked":
        raise HTTPException(409, "状态已变化，请刷新目录")
    try:
        ek.revoke(db, doc, user.username)
        db.commit()
    except StaleDataError:
        db.rollback()
        raise HTTPException(409, "同步状态已变化，请刷新目录") from None
    return _summary(doc)


@router.get("/sources/{source_id}/history")
def history(
    source_id: int, library_id: int = 1, db: Session = Depends(get_db), _: User = Depends(require_admin)
):
    doc = _source(db, library_id, source_id)
    changes = db.query(ek.Change).filter_by(source_id=doc.id).order_by(ek.Change.id.desc()).limit(100)
    return {
        "items": [
            {
                "revision": h.revision,
                "at": h.at,
                "actor": h.actor,
                "result": h.result,
                "parts": h.parts,
                "allow_ai": h.allow_ai,
            }
            for h in changes
        ]
    }


class ProductGrant(Revision):
    enabled: bool = Field(strict=True)
    expected: bool = Field(strict=True)


@router.post("/sources/{source_id}/product")
def product_grant(source_id: int, body: ProductGrant, db: Session = Depends(get_db),
                  user: User = Depends(require_admin)):
    """Grant the additional consumer without invalidating QA's existing citations."""
    from ..services.audit import record

    doc = _source(db, body.library_id, source_id)
    if (not doc.allow_ai or doc.status != "active" or doc.revision != body.revision
            or doc.allow_product != body.expected or body.expected == body.enabled):
        raise HTTPException(409, "资料或授权已变化，请刷新目录")
    doc.allow_product = body.enabled
    record(db, user.username, "产品助手授权" if body.enabled else "取消产品助手授权",
           f"文档 #{doc.id} R{doc.revision}")
    try:
        db.commit()
    except StaleDataError:
        db.rollback()
        raise HTTPException(409, "授权已变化，请刷新目录") from None
    return _summary(doc)


class ProjectAccess(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    library_id: int = Field(ge=1)
    user_id: int = Field(ge=1)
    project: Label
    access: Literal["none", "answer", "read"]
    confidential: bool = False
    revision: int = Field(ge=0)


class DocumentAccess(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    library_id: int = Field(ge=1)
    source_id: int = Field(ge=1)
    revision: int = Field(ge=0)
    expected: int = Field(ge=0)
    level: Literal["public", "internal", "confidential", "restricted"]
    allow_cloud: bool
    allow_original: bool
    summary: str = Field("", max_length=400)


def _save_access(db, user, row, target, description):
    from ..services.ai_safety import record_event
    record_event(user.username, "knowledge", "updated", "permission", db=db)
    audit.record(db, user.username, "知识访问策略", target, description)
    db.add(row)
    try:
        db.commit()
    except (StaleDataError, IntegrityError):
        db.rollback()
        raise HTTPException(409, "策略已变化，请重新载入") from None


@router.get("/access")
def access(library_id: int = 1, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    grants = db.query(acl.Grant).filter_by(library_id=library_id)
    policies = db.query(acl.Policy).join(ek.Source).filter(ek.Source.library_id == library_id)
    users = db.query(User).filter(User.role != "admin").order_by(User.username)
    projects = {p for model in (acl.Grant, acl.BusinessRule, ArchiveDocument, acl.FeatureSpec, ek.Source)
                for p, in db.query(model.project).filter_by(library_id=library_id).distinct() if p}
    return dict(projects=sorted(projects), grants=[ProjectAccess.model_validate(g, from_attributes=True) for g in grants],
                users=[dict(id=u.id, username=u.username, name=u.display_name) for u in users],
                policies=[dict(library_id=library_id, **{k:getattr(p, k) for k in DocumentAccess.model_fields
                                                         if k != "library_id"}) for p in policies])


@router.put("/access/grant")
def project_access(body: ProjectAccess, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    target = db.get(User, body.user_id)
    if not target or target.role == "admin" or not db.get(Library, body.library_id):
        raise HTTPException(404, "账号或资料库不存在")
    if not body.project:
        raise HTTPException(422, "授权项目不能为空")
    keys = body.model_dump(include={"user_id", "library_id", "project"})
    row = db.query(acl.Grant).filter_by(**keys).first()
    if (row.revision if row else 0) != body.revision:
        raise HTTPException(409, "授权已变化，请重新载入")
    row = row or acl.Grant(**keys)
    row.access = body.access
    row.confidential = body.access != "none" and body.confidential
    _save_access(db, user, row, f"library:{body.library_id}/user:{body.user_id}",
                 f"{body.project} {row.access} confidential={row.confidential}")
    return dict(revision=row.revision)


@router.put("/access/document")
def document_access(body: DocumentAccess, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    source = _source(db, body.library_id, body.source_id)
    row = db.get(acl.Policy, source.id)
    if source.revision != body.revision or body.expected != (row.expected if row else 0):
        raise HTTPException(409, "文档版本或策略已变化，请重新载入")
    if body.level == "public" and source.project:
        raise HTTPException(422, "项目专属资料不能设为公开")
    if body.allow_cloud and (body.level not in ("public", "internal") or not source.allow_ai):
        raise HTTPException(422, "仅允许已授权 AI 使用的公开或内部资料发送到云端")
    row = row or acl.Policy(source_id=source.id)
    for key, value in body.model_dump(exclude={"expected", "library_id", "source_id"}).items():
        setattr(row, key, value)
    acl.pin_archive_policy(db, source.id)
    source.lock_version += 1
    _save_access(db, user, row, f"source:{source.id}/rev:{source.revision}",
                 f"{row.level} original={row.allow_original} cloud={row.allow_cloud}")
    return dict(expected=row.expected)
