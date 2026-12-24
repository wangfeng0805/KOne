"""企业知识中心 · 产品-模块-功能点 PRD 澄清工作区接口。"""
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import User
from ..services import feature_extractor as fe, feature_specs as fs
from ..services.auth import require_admin, require_qa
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
    return fs.create_feature(db, actor=user.username, **body.model_dump())


@router.get("/{feature_id}")
def detail(feature_id: int, library_id: int = Query(1, ge=1), db: Session = Depends(get_db), _: User = Depends(require_qa)):
    return fs.get_feature_detail(db, library_id, feature_id)


@router.put("/{feature_id}")
def update(feature_id: int, body: FeatureUpdate, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    return fs.update_feature(db, feature_id=feature_id, actor=user.username, **body.model_dump())


@router.delete("/{feature_id}")
def remove(feature_id: int, library_id: int = Query(1, ge=1), db: Session = Depends(get_db), user: User = Depends(require_qa)):
    return fs.delete_feature(db, library_id=library_id, feature_id=feature_id, actor=user.username)


@router.post("/{feature_id}/docs")
def bind(feature_id: int, body: BindDocs, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    return fs.bind_docs(db, feature_id=feature_id, actor=user.username, **body.model_dump())


@router.delete("/{feature_id}/docs/{doc_id}")
def unbind(
    feature_id: int,
    doc_id: int,
    library_id: int = Query(1, ge=1),
    db: Session = Depends(get_db),
    user: User = Depends(require_qa),
):
    return fs.unbind_doc(db, library_id=library_id, feature_id=feature_id, doc_id=doc_id, actor=user.username)


@router.post("/{feature_id}/synthesize")
def synthesize(feature_id: int, body: SynthesizeReq, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    return fs.synthesize_prd(db, feature_id=feature_id, actor=user.username, **body.model_dump())


@router.post("/{feature_id}/promote")
def promote(feature_id: int, body: PromoteFeatureReq, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    return fs.promote_feature(db, feature_id=feature_id, actor=user.username, **body.model_dump())
