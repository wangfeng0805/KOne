"""企业知识中心 · 历史文档搜索与纯化中心接口（底层归档池，严禁小卡自动召回）。"""
import json
from mimetypes import guess_type
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from ..db import get_db
from ..services.ai_safety import check_request
from ..models import ArchiveDocument, User
from ..services import archive_knowledge as ak, yuque_agent
from ..services.auth import check_transfer, require_admin, require_qa
from ..services.knowledge_acl import require_project, require_relabel
from ..services.object_response import private_file_response
from .enterprise import Label

router = APIRouter(prefix="/api/enterprise/archive", tags=["历史文档搜索与纯化中心"])


class ArchiveSearch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    library_id: int = Field(1, ge=1)
    q: str = Field("", max_length=512)
    repo: Label = ""
    doc_type: Label = ""
    product: Label = ""
    module_name: Label = ""
    project: Label = ""
    status: str = Field("", max_length=24)
    include_deprecated: bool = False
    include_release_logs: bool = False
    only_suspect: bool = False
    only_linked: bool = False
    sort: Literal["updated_desc", "updated_asc", "relevance"] = "updated_desc"
    boost_verified: bool = True
    page: int = Field(1, ge=1)
    size: int = Field(20, ge=1, le=100)


class ArchiveCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    library_id: int = Field(1, ge=1)
    title: str = Field(min_length=1, max_length=512)
    body_text: str = Field(min_length=1, max_length=500000)
    source_type: Literal["yuque", "feishu", "zentao", "manual"] = "manual"
    repo: Label = "人工补录"
    doc_type: Label = "PRD"
    folder_path: str = Field("", max_length=512)
    url: str = Field("", max_length=1024)
    product: Label = ""
    module_name: Label = ""
    module_names: list[Label] | None = None
    project: Label = ""
    doc_updated_at: str = Field("", max_length=40)
    status: Literal["unverified", "verified", "partial_deprecated", "deprecated"] = "unverified"
    deprecation_note: str = Field("", max_length=2000)


class ArchiveStatusUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    library_id: int = Field(1, ge=1)
    status: Literal["unverified", "verified", "partial_deprecated", "deprecated"]
    deprecation_note: str | None = Field(default=None, max_length=2000)
    replaced_by_id: int | None = Field(default=None, ge=1)
    clear_replaced_by: bool = False
    product: Label | None = None
    module_name: Label | None = None
    module_names: list[Label] | None = None
    project: Label | None = None
    doc_type: Label | None = None


class ArchivePromote(BaseModel):
    model_config = ConfigDict(extra="forbid")
    library_id: int = Field(1, ge=1)
    folder: Label = Field(min_length=1)
    product: Label = ""
    module: Label = ""
    project: Label = ""
    version: Label = ""
    domain: Label = ""
    knowledge_type: Label = "PRD"
    allow_ai: bool = Field(default=True, strict=True)
    allow_product: bool = Field(default=False, strict=True)
    team_confirmed: bool = Field(strict=True)


class ArchiveAnalyze(BaseModel):
    model_config = ConfigDict(extra="forbid")
    library_id: int = Field(1, ge=1)
    doc_ids: list[int] = Field(min_length=1, max_length=5)
    mode: Literal["compare", "summarize", "qa"] = "compare"
    question: str = Field("", max_length=1600)


@router.get("/stats")
def stats(library_id: int = Query(1, ge=1), db: Session = Depends(get_db), _: User = Depends(require_qa)):
    return ak.archive_stats(db, library_id)


@router.post("/search")
def search(body: ArchiveSearch, db: Session = Depends(get_db), _: User = Depends(require_qa)):
    return ak.search_archive(db, **body.model_dump())


@router.get("/{doc_id}/asset")
def asset(
    doc_id: int,
    ref: str = Query(min_length=1, max_length=512),
    library_id: int = Query(1, ge=1),
    db: Session = Depends(get_db),
    user: User = Depends(require_qa),
):
    asset = ak.resolve_asset(db, library_id, doc_id, ref)
    check_transfer(db, user, "download")
    headers = {"Cache-Control": "private, no-store"}
    if asset.path is not None:
        return FileResponse(asset.path, headers=headers)
    with asset.open() as stream:
        return private_file_response(stream.read(), media_type=guess_type(asset.name)[0] or "application/octet-stream",
                                     headers=headers)


class ArchiveParseImages(BaseModel):
    model_config = ConfigDict(extra="forbid")
    library_id: int = Field(1, ge=1)
    limit: int = Field(6, ge=1, le=10)


@router.post("/{doc_id}/parse-images")
def parse_images(
    doc_id: int,
    body: ArchiveParseImages,
    db: Session = Depends(get_db),
    user: User = Depends(require_qa),
):
    return ak.parse_archive_images(db, doc_id=doc_id, actor=user.username, **body.model_dump())


@router.get("/{doc_id}")
def detail(doc_id: int, library_id: int = Query(1, ge=1), db: Session = Depends(get_db), _: User = Depends(require_qa)):
    return ak.get_archive_doc(db, library_id, doc_id)


@router.post("", status_code=201)
def create(body: ArchiveCreate, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    require_project(db, user, body.library_id, body.project)
    return ak.create_archive_doc(db, actor=user.username, **body.model_dump())


@router.patch("/{doc_id}/status")
def set_status(doc_id: int, body: ArchiveStatusUpdate, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    require_relabel(db, user, ArchiveDocument, body.library_id, doc_id, body.project)
    return ak.update_status(db, doc_id=doc_id, actor=user.username, **body.model_dump())


class ArchiveDemote(BaseModel):
    model_config = ConfigDict(extra="forbid")
    library_id: int = Field(1, ge=1)


@router.post("/{doc_id}/promote")
def promote(doc_id: int, body: ArchivePromote, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    return ak.promote_to_enterprise(db, doc_id=doc_id, actor=user.username, **body.model_dump())


@router.post("/{doc_id}/demote")
def demote(doc_id: int, body: ArchiveDemote, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    return ak.demote_from_enterprise(db, doc_id=doc_id, actor=user.username, **body.model_dump())


class ArchiveImportLinks(BaseModel):
    model_config = ConfigDict(extra="forbid")
    library_id: int = Field(1, ge=1)
    urls: list[str] = Field(min_length=1, max_length=20)
    product: Label = ""
    module_names: list[Label] | None = None
    project: Label = ""
    doc_type: Label = "PRD"
    auto_promote: bool = True


@router.post("/import-links", dependencies=[Depends(yuque_agent.select_reader)])
def import_links(body: ArchiveImportLinks, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    require_project(db, user, body.library_id, body.project)
    return ak.import_archive_from_links(
        db,
        actor=user.username,
        can_promote=(user.role == "admin"),
        **body.model_dump(),
    )


@router.post("/upload-file")
def upload_file(
    file: UploadFile = File(...),
    library_id: int = Form(1, ge=1),
    product: str = Form(""),
    module_names_json: str = Form("[]"),
    project: str = Form("", max_length=128),
    doc_type: str = Form("PRD"),
    auto_promote: bool = Form(True),
    db: Session = Depends(get_db),
    user: User = Depends(require_qa),
):
    require_project(db, user, library_id, project)
    data = file.file.read(ak.max_upload_bytes()+1)
    try:
        parsed_mods = json.loads(module_names_json) if module_names_json else []
        mods = [str(x).strip()[:128] for x in parsed_mods if str(x).strip()] if isinstance(parsed_mods, list) else []
    except ValueError:
        mods = []
    return ak.upload_archive_file(
        db,
        library_id=library_id,
        actor=user.username,
        can_promote=(user.role == "admin"),
        filename=file.filename or "upload.md",
        mime=file.content_type or "",
        data=data,
        product=product.strip()[:128],
        module_names=mods,
        project=project.strip()[:128],
        doc_type=doc_type.strip()[:32] or "PRD",
        auto_promote=auto_promote,
    )


@router.post("/analyze")
def analyze(body: ArchiveAnalyze, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    check_request(user.username, "archive", body.question)
    return ak.analyze_archive_docs(db, actor=user.username, **body.model_dump())
