"""企业知识中心 · 产品-模块-功能点 PRD 澄清工作区接口。"""
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from ..db import get_db
from ..services.ai_safety import check_request
from ..services.knowledge_acl import require_project, require_relabel
from ..models import FeatureSpec, User
from ..services.archive_knowledge import product_options
from ..services import (
    feature_extractor as fe, feature_prd, feature_specs as fs, object_storage, prd_templates, prd_precheck,
)
from ..ai_platform.registry import roles
from ..models.knowledge import PrdFile
from ..services.auth import check_transfer, current_user, require_admin, require_qa
from .enterprise import Label

router = APIRouter(prefix="/api/enterprise/features", tags=["功能点 PRD 澄清工作区"])


class FeatureCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    library_id: int = Field(1, ge=1)
    product: Label = Field(min_length=1)
    module_name: Label = ""
    module_id: int | None = Field(default=None, ge=1)
    name: str = Field(min_length=1, max_length=256)
    project: Label = ""
    version: str = Field("", max_length=64)
    status: Literal["draft", "verified", "deprecated"] = "draft"
    summary: str = Field("", max_length=500)
    current_prd: str = Field("", max_length=300000)
    clarification_notes: str = Field("", max_length=20000)
    doc_ids: list[int] = Field(default_factory=list, max_length=30)


class FeatureUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_updated_at: datetime | None = None
    library_id: int = Field(1, ge=1)
    product: Label | None = None
    module_name: Label | None = None
    module_id: int | None = None
    name: str | None = Field(default=None, min_length=1, max_length=256)
    project: Label | None = None
    version: str | None = Field(default=None, max_length=64)
    status: Literal["draft", "verified", "deprecated"] | None = None
    summary: str | None = Field(default=None, max_length=500)
    current_prd: str | None = Field(default=None, max_length=300000)
    clarification_notes: str | None = Field(default=None, max_length=20000)


class BindDocs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_updated_at: datetime | None = None
    library_id: int = Field(1, ge=1)
    doc_ids: list[int] = Field(min_length=1, max_length=30)
    relation: Literal["primary", "reference", "supplement"] = "reference"
    note: str = Field("", max_length=300)


class SynthesizeReq(BaseModel):
    model_config = ConfigDict(extra="forbid")
    library_id: int = Field(1, ge=1)
    doc_ids: list[int] | None = Field(default=None, max_length=6)
    instruction: str = Field("", max_length=1600)


class PromoteFeatureReq(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_source_revision: int | None = Field(None, gt=0)
    expected_updated_at: datetime | None = None
    library_id: int = Field(1, ge=1)
    folder: Label = Field(min_length=1)
    version: str = Field("", max_length=64)
    domain: Label = ""
    allow_ai: bool = Field(default=True, strict=True)
    allow_product: bool = Field(default=False, strict=True)
    team_confirmed: bool = Field(strict=True)


class AutoExtractReq(BaseModel):
    model_config = ConfigDict(extra="forbid")
    library_id: int = Field(1, ge=1)
    product: str = Field("", max_length=128)


class EnsureScopeReq(BaseModel):
    model_config = ConfigDict(extra="forbid")
    library_id: int = Field(1, ge=1)
    product: str = Field(min_length=1, max_length=128)
    module_name: str = Field("", max_length=128)


@router.post("/ensure-scope")
def ensure_scope(body: EnsureScopeReq, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    return fs.ensure_scope_feature(
        db,
        library_id=body.library_id,
        actor=user.username,
        product=body.product,
        module_name=body.module_name,
    )


@router.post("/auto-extract")
def auto_extract(body: AutoExtractReq, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    norm = fe.normalize_archive_products(db, library_id=body.library_id, actor=user.username)
    ext_res = fe.extract_features_from_archive(db, library_id=body.library_id, actor=user.username, product=body.product)
    return {"normalized": norm, "extracted": ext_res}


@router.get("/tree")
def tree(library_id: int = Query(1, ge=1), db: Session = Depends(get_db), _: User = Depends(require_qa)):
    return fs.feature_tree(db, library_id)


@router.get("")
def listing(
    library_id: int = Query(1, ge=1),
    product: str = "",
    module_name: str = "",
    status: str = "",
    q: str = "",
    db: Session = Depends(get_db),
    _: User = Depends(require_qa),
):
    return fs.list_features(db, library_id=library_id, product=product, module_name=module_name, status=status, q=q)


@router.post("", status_code=201)
def create(body: FeatureCreate, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    require_project(db, user, body.library_id, body.project)
    return fs.create_feature(db, actor=user.username, **body.model_dump())


class FileCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    library_id: int = Field(1, ge=1)
    product: Label
    module_name: Label = ""
    name: str = Field(min_length=1, max_length=256)
    project: Label = ""
    version: str = Field("", max_length=64)
    summary: str = Field("", max_length=500)
    archive_id: int | None = Field(None, gt=0)
    template_id: str | None = Field(None, max_length=64)


def author_only(db: Session, user: User) -> bool:
    return user.role != "admin" and "QA" not in roles(db, user)


def file_user(db: Session = Depends(get_db), user: User = Depends(current_user)):
    if author_only(db, user) and "PM" not in roles(db, user):
        raise HTTPException(403, "需要产品或测试角色")
    return user


def document_user(feature_id: int, db: Session = Depends(get_db), user: User = Depends(file_user)):
    if author_only(db, user):
        file = db.get(PrdFile, feature_id)
        if not file or file.owner_id != user.id:
            raise HTTPException(403, "仅可访问本人创建的 PRD")
    return user


@router.get("/templates")
def templates(db: Session = Depends(get_db), _: User = Depends(file_user)):
    return prd_templates.catalog(db)


@router.put("/templates")
def save_templates(body: prd_templates.Settings, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    return prd_templates.save(db, body, user.username)


class TemplateSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    library_id: int = Field(1, ge=1)
    template_id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=256)
    product: Label
    module_name: Label = ""
    version: str = Field("", max_length=64)
    project: Label = ""


@router.post("/{feature_id}/template")
def render_template(feature_id: int, body: TemplateSelection, db: Session = Depends(get_db),
                    user: User = Depends(document_user)):
    feat = feature_prd.feature(db, body.library_id, feature_id)
    file = db.get(PrdFile, feature_id)
    author = db.get(User, file.owner_id) if file and file.owner_id else user
    return {"body": prd_templates.render(db, body, author or user, feat.created_at)}


@router.get("/file-options")
def file_options(library_id: int = Query(1, ge=1), db: Session = Depends(get_db), user: User = Depends(file_user)):
    if author_only(db, user) and library_id != 1:
        raise HTTPException(403, "产品角色仅可访问默认资料库的产品目录")
    return product_options(db, library_id)


@router.get("/files")
def files(library_id: int = Query(1, ge=1), product: str = "", module_name: str = "",
          db: Session = Depends(get_db), user: User = Depends(file_user)):
    return fs.list_files(db, library_id, product, module_name, user.id if author_only(db, user) else None)


@router.post("/files", status_code=201)
def create_file(body: FileCreate, db: Session = Depends(get_db), user: User = Depends(file_user)):
    restricted = author_only(db, user)
    require_project(db, user, body.library_id, body.project)
    if restricted and (body.library_id != 1 or body.archive_id is not None):
        raise HTTPException(403, "产品角色仅可在默认资料库中新建独立 PRD")
    if body.archive_id is not None:
        # The editable PRD imports archive images at their original resolution.
        check_transfer(db, user, "download")
    modules = product_options(db, body.library_id)["product_modules"].get(body.product)
    if modules is None or (body.module_name and body.module_name not in modules):
        raise HTTPException(422, "请从系统目录选择产品及对应模块")
    content = "" if body.archive_id else prd_templates.render(db, body, user)
    return fs.create_feature(db, actor=user.username, file_owner_id=user.id, current_prd=content,
                             author_only=restricted, **body.model_dump(exclude={"template_id"}))


@router.get("/{feature_id}")
def detail(feature_id: int, library_id: int = Query(1, ge=1), db: Session = Depends(get_db),
           user: User = Depends(document_user)):
    return fs.get_feature_detail(db, library_id, feature_id, author_only=author_only(db, user))


@router.put("/{feature_id}")
def update(feature_id: int, body: FeatureUpdate, db: Session = Depends(get_db), user: User = Depends(document_user)):
    restricted = author_only(db, user)
    require_relabel(db, user, FeatureSpec, body.library_id, feature_id, body.project)
    if restricted and (body.status is not None or body.module_id is not None):
        raise HTTPException(403, "产品角色不能更改核验状态或用例库关联")
    return fs.update_feature(db, feature_id=feature_id, actor=user.username, author_only=restricted, **body.model_dump())


@router.delete("/{feature_id}")
def remove(feature_id: int, library_id: int = Query(1, ge=1), expected_updated_at: datetime | None = None,
           db: Session = Depends(get_db), user: User = Depends(require_qa)):
    return fs.delete_feature(db, library_id=library_id, feature_id=feature_id, actor=user.username,
                             expected_updated_at=expected_updated_at)


@router.post("/{feature_id}/docs")
def bind(feature_id: int, body: BindDocs, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    return fs.bind_docs(db, feature_id=feature_id, actor=user.username, **body.model_dump())


@router.delete("/{feature_id}/docs/{doc_id}")
def unbind(
    feature_id: int,
    doc_id: int,
    expected_updated_at: datetime | None = None,
    library_id: int = Query(1, ge=1),
    db: Session = Depends(get_db),
    user: User = Depends(require_qa),
):
    return fs.unbind_doc(db, library_id=library_id, feature_id=feature_id, doc_id=doc_id, actor=user.username,
                         expected_updated_at=expected_updated_at)


@router.post("/{feature_id}/synthesize")
def synthesize(feature_id: int, body: SynthesizeReq, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    check_request(user.username, "prd", body.instruction)
    return fs.synthesize_prd(db, feature_id=feature_id, actor=user.username, **body.model_dump())


@router.post("/{feature_id}/promote")
def promote(feature_id: int, body: PromoteFeatureReq, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    return fs.promote_feature(db, feature_id=feature_id, actor=user.username, **body.model_dump())


class FigmaImport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str = Field(min_length=1, max_length=4096)


@router.post("/{feature_id}/figma")
def import_figma(feature_id: int, body: FigmaImport, library_id: int = Query(1, ge=1),
                 db: Session = Depends(get_db), user: User = Depends(document_user)):
    return feature_prd.import_figma(db, library_id, feature_id, user.username, body.url)


@router.post("/{feature_id}/images", status_code=201)
def upload_image(feature_id: int, file: UploadFile, library_id: int = Query(1, ge=1), diagram: bool = False,
                 db: Session = Depends(get_db), user: User = Depends(document_user)):
    return feature_prd.upload(db, library_id, feature_id, user.username, file, diagram=diagram)


@router.get("/{feature_id}/images/{image_id}")
def get_image(feature_id: int, image_id: str, library_id: int = Query(1, ge=1),
              db: Session = Depends(get_db), user: User = Depends(document_user)):
    image = feature_prd.read_image(db, library_id, feature_id, user.username, image_id)
    prd = db.get(PrdFile, feature_id)
    if prd and prd.archive_id is not None:
        check_transfer(db, user, "download")
    return Response(object_storage.read(image), media_type=image.media_type, headers={
        "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'",
    })


@router.get("/{feature_id}/revisions")
def revisions(feature_id: int, library_id: int = Query(1, ge=1),
              db: Session = Depends(get_db), _: User = Depends(document_user)):
    return feature_prd.revisions(db, library_id, feature_id)


@router.get("/{feature_id}/revisions/{revision_id}")
def revision(feature_id: int, revision_id: int, library_id: int = Query(1, ge=1),
             db: Session = Depends(get_db), _: User = Depends(document_user)):
    return feature_prd.revisions(db, library_id, feature_id, revision_id)


@router.get("/{feature_id}/engagement")
def engagement(feature_id: int, library_id: int = Query(1, ge=1),
               db: Session = Depends(get_db), user: User = Depends(document_user)):
    return feature_prd.get_engagement(db, library_id, feature_id, user)


@router.post("/{feature_id}/like")
def like(feature_id: int, library_id: int = Query(1, ge=1),
         db: Session = Depends(get_db), user: User = Depends(document_user)):
    return feature_prd.toggle_like(db, library_id, feature_id, user)


class CommentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str = Field(default="", max_length=4000)
    image_urls: list[str] = Field(default_factory=list, max_length=6)


@router.post("/{feature_id}/comments", status_code=201)
def create_comment(feature_id: int, body: CommentCreate, library_id: int = Query(1, ge=1),
                   db: Session = Depends(get_db), user: User = Depends(document_user)):
    return feature_prd.add_comment(db, library_id, feature_id, user,
                                   content=body.content, image_urls=body.image_urls)


@router.delete("/{feature_id}/comments/{comment_id}")
def remove_comment(feature_id: int, comment_id: int, library_id: int = Query(1, ge=1),
                   db: Session = Depends(get_db), user: User = Depends(document_user)):
    return feature_prd.delete_comment(db, library_id, feature_id, comment_id, user)


class PrdPrecheckReq(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmed: bool = Field(strict=True)
    library_id: int = Field(1, strict=True, gt=0, lt=2**31)
    expected_updated_at: datetime


@router.post("/{feature_id}/precheck")
def precheck_prd(feature_id: int, body: PrdPrecheckReq, response: Response, db: Session = Depends(get_db),
                 user: User = Depends(document_user)):
    if not body.confirmed:
        raise HTTPException(422, "请先确认使用 AI 预检")
    response.headers["Cache-Control"] = "private, no-store"
    return prd_precheck.editor(db, user, feature_id, body.library_id, body.expected_updated_at)


class PrdAskReq(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=2000)
    excerpt: str = Field(default="", max_length=2500)
    current_prd: str = Field(default="", max_length=300000)
    history: list[dict] = Field(default_factory=list, max_length=12)


@router.post("/{feature_id}/ask")
def ask_prd_ai(feature_id: int, body: PrdAskReq, library_id: int = Query(1, ge=1),
               db: Session = Depends(get_db), user: User = Depends(document_user)):
    check_request(user.username, "prd", body.question)
    return feature_prd.ask_ai(db, library_id, feature_id, user, **body.model_dump())
