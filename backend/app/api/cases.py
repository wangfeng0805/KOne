from ..services.uploads import read_upload
from ..services.field_search import requirement_filter
"""用例 CRUD、批量、历史、多模态附件解析、检索、导入导出、AI 草稿采纳。"""
import mimetypes
import uuid
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import TypeAdapter, ValidationError
from sqlalchemy import or_
from sqlalchemy.orm import Session, undefer_group

from ..config import settings
from ..db import get_db
from ..services import credential_guard
from ..models import CASE_TYPES, Attachment, CaseHistory, Library, TestCase, User
from ..schemas import BatchUpdate, CaseActivityFilters, CaseCreate, CaseUpdate, DraftAccept, SearchRequest, SimilarRequest
from ..services.audit import batch_item, batch_record, case_change, record
from ..schemas import ExpectationPreview, RestoreRequest, Step
from ..services import expectations, object_storage
from ..services.object_response import private_file_response, temporary_path
from ..services import case_reviews as review_svc, case_steps, test_plans as plan_svc
from ..services import cases as case_svc
from ..services import client_excel, doc_parser, importer, scope, zentao
from ..services.auth import current_user, check_transfer, require_qa
from ..services.llm import embed_info, embedding_enabled
from ..services.modules import ensure_path, module_paths, split_hierarchy, subtree_ids
from ..services.search_index import index

router = APIRouter(prefix="/api", tags=["cases"])
_IMG_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}


def _get(db: Session, case_id: int) -> TestCase:
    case = db.get(TestCase, case_id)
    if not case or case.status == "deleted":
        raise HTTPException(404, "用例不存在或已删除")
    return case


def _default_lib_id(db: Session, library_id: int | None) -> int:
    if library_id:
        return library_id
    lib = db.query(Library).order_by(Library.id).first()
    return lib.id if lib else 1


def _query(db: Session, library_id: int | None, module_id: int | None, status: str | None,
           priority: int | None, case_type: str | None, stage: str | None, source: str | None,
           version: str | None, requirement_ids: str | None, kw: str | None):
    q = db.query(TestCase).filter(TestCase.status != "deleted")
    if library_id:
        q = q.filter(TestCase.library_id == library_id)
    if module_id:
        q = q.filter(TestCase.module_id.in_(subtree_ids(db, module_id)))
    if status:
        q = q.filter(TestCase.status.in_(status.split(",")))
    if priority:
        q = q.filter(TestCase.priority == priority)
    if case_type:
        q = q.filter(TestCase.case_type == case_type)
    if stage:
        q = q.filter(TestCase.stage.like(f"%{stage}%"))
    if source:
        q = q.filter(TestCase.source == source)
    if version:
        q = q.filter(TestCase.version == version)
    if requirement_ids:
        q = q.filter(requirement_filter(db, requirement_ids))
    if kw:
        like = f"%{kw}%"
        q = q.filter(or_(TestCase.title.like(like), TestCase.keywords.like(like)))
    return q


@router.get("/cases")
def list_cases(library_id: int | None = None, module_id: int | None = None,
               status: str | None = "active,draft,investigate", priority: int | None = None,
               case_type: str | None = None, stage: str | None = None, source: str | None = None,
               version: str | None = None, requirement_ids: str | None = None,
               project: str = "", customer: str = "", tags: list[str] = Query(default=[], max_length=64),
               kw: str | None = None, page: int = Query(1, ge=1), size: int = Query(20, ge=1, le=200),
               activity: CaseActivityFilters = Depends(),
               db: Session = Depends(get_db), _: User = Depends(require_qa)):
    lib_id = _default_lib_id(db, library_id)
    q = _query(db, lib_id, module_id, status, priority, case_type, stage, source, version, requirement_ids, kw)
    q = scope.apply_filters(q, project, customer, tags)
    q = q.filter(*case_svc.activity_conditions(activity.model_dump(), db))
    total = q.count()
    rows = (q.options(undefer_group("case_activity")).order_by(TestCase.id.desc())
            .offset((page - 1) * size).limit(size).all())
    paths = module_paths(db, lib_id)
    cids = [c.id for c in rows]
    rev_badges = review_svc.batch_case_review_badges(db, cids)
    exec_sums = plan_svc.batch_case_exec_summaries(db, cids)
    return {
        "total": total,
        "items": [
            {
                **case_svc.brief(c, paths.get(c.module_id, "")),
                "review_badge": rev_badges.get(c.id),
                "exec_summary": exec_sums.get(c.id),
            }
            for c in rows
        ],
    }


def _export_rows(library_id: int | None = None, module_id: int | None = None,
                 status: str | None = "active,draft,investigate", ids: str | None = None,
                 priority: int | None = None, case_type: str | None = None, stage: str | None = None,
                 source: str | None = None, version: str | None = None, requirement_ids: str | None = None,
                 project: str = "", customer: str = "", tags: list[str] = Query(default=[], max_length=64),
                 activity: CaseActivityFilters = Depends(),
                 db: Session = Depends(get_db), user: User = Depends(current_user)):
    check_transfer(db, user, "export")
    lib_id = _default_lib_id(db, library_id)
    query = _query(db, lib_id, module_id, status, priority, case_type, stage, source,
                   version, requirement_ids, None)
    query = scope.apply_filters(query, project, customer, tags)
    query = query.filter(*case_svc.activity_conditions(activity.model_dump(), db)).options(undefer_group("case_activity"))
    if ids:
        id_list = [int(i) for i in ids.split(",") if i.strip().isdigit()]
        by_id = {c.id: c for c in query.filter(TestCase.id.in_(id_list))}
        rows = [by_id[i] for i in id_list if i in by_id]
    else:
        rows = query.order_by(TestCase.id).all()
    return rows


@router.get("/cases/export")
def export_cases(rows: list[TestCase] = Depends(_export_rows), db: Session = Depends(get_db)):
    return _excel_response(db, rows)


@router.post("/cases/export")
def export_customer_cases(layout: client_excel.Layout, preview: bool = False,
                          rows: list[TestCase] = Depends(_export_rows), db: Session = Depends(get_db)):
    return _excel_response(db, rows, layout, preview)


@router.post("/search/export")
def export_search(body: client_excel.SearchExport, preview: bool = False,
                  db: Session = Depends(get_db), user: User = Depends(current_user)):
    check_transfer(db, user, "export")
    if body.mode == "fuzzy":
        raise HTTPException(400, "语义搜索按结果编号导出")
    filters = body.filters.model_dump()
    filters["library_id"] = _default_lib_id(db, filters.get("library_id"))
    rows = case_svc.literal_query(db, body, filters).options(undefer_group("case_activity")).all()
    return _excel_response(db, rows, body.layout, preview)


def _excel_response(db, rows, layout=None, preview=False):
    credential_guard.check_cases(rows)
    if preview:
        if not layout:
            raise HTTPException(400, "预览需指定模板")
        return client_excel.render(db, rows, layout, True)
    data = client_excel.render(db, rows, layout, False) if layout else importer.export_xlsx(db, rows)
    name = quote(f"用例导出_{datetime.now():%Y%m%d%H%M}.xlsx")
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{name}", "Cache-Control": "private, no-store"})


def _bind_attachments(db: Session, case: TestCase, att_ids: list[int], owner: str, clone: bool = False,
                      *, explicit_fields=()) -> None:
    refs = case_steps.file_ids(case.steps)
    if not att_ids and not refs:
        return
    current = {a.id: a for a in case.attachments}
    if not refs.issubset(current.keys() | set(att_ids)):
        raise HTTPException(422, "步骤附件未关联到本用例，请重新选择")
    if not att_ids:
        return
    by_id = {a.id: a for a in db.query(Attachment).filter(Attachment.id.in_(att_ids))
             .order_by(Attachment.id).with_for_update().all()}
    if set(att_ids) != by_id.keys() or any(
        a.id not in current and (a.uploaded_by != owner or (a.case_id is not None and not clone))
        for a in by_id.values()
    ):
        raise HTTPException(422, "附件不存在或不可关联，请重新选择")
    atts = [by_id[i] for i in dict.fromkeys(att_ids)]
    credential_guard.check_transfer_files(db, atts)
    defaults = {key: value for key, value in zentao.attachment_documents(atts).items()
                if value and key not in explicit_fields and not getattr(case, key)}
    case_svc.prepare_documents(defaults)
    for key, value in defaults.items():
        setattr(case, key, value)
    linked = {a.stored_path: a for a in current.values()}
    for a in atts:
        if a.stored_path in linked:
            continue
        if not clone:
            a.case_id = case.id
            linked[a.stored_path] = a
        else:
            copy = Attachment(
                case_id=case.id, kind=a.kind, filename=a.filename, stored_path=a.stored_path,
                mime=a.mime, size=a.size, caption=a.caption, extracted_text=a.extracted_text,
                uploaded_by=a.uploaded_by, source_type=a.source_type, source_url=a.source_url,
            )
            # Accepted drafts receive independent object keys so deleting one
            # case cannot retire another case's copy or the original upload.
            if a.object_key or settings.OBJECT_STORAGE_BACKEND == "s3":
                object_storage.store_attachment(db, copy, object_storage.read_attachment(a))
            db.add(copy)
            linked[a.stored_path] = copy

    # Draft files are cloned per accepted case. Freeze its own file IDs in revision 1.
    history = next((o for o in db.new if isinstance(o, CaseHistory)
                    and o.case_id == case.id and o.revision == case.revision), None)
    if refs:
        if clone:
            db.flush()
        mapping = {aid: linked[a.stored_path].id for aid, a in {**current, **by_id}.items()}
        case.steps = [dict(s, attachment_ids=list(dict.fromkeys(mapping[i] for i in s["attachment_ids"])))
                      for s in case.steps]
    if history:
        history.snapshot = case_svc.snapshot_case(case)


@router.get("/cases/{case_id}")
def get_case(case_id: int, db: Session = Depends(get_db), _: User = Depends(require_qa)):
    case = _get(db, case_id)
    return case_svc.to_dict(case, module_paths(db).get(case.module_id, ""))


@router.post("/cases/preview-expectations")
def preview_expectations(body: ExpectationPreview, _: User = Depends(require_qa)):
    steps = [step.model_dump() for step in body.steps]
    expectations.validate_case(body.projects, body.environments, steps)
    context = dict(customer=body.customer, project=body.project, environment=body.environment)
    try:
        applies = expectations.applicable(body, **context)
        return {"applicable": applies, "steps": expectations.resolve_steps(steps, **context) if applies else []}
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/cases")
def create_case(body: CaseCreate, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    data = body.model_dump(exclude={"attachment_ids"})
    case_svc.prepare_documents(data)
    data["library_id"] = _default_lib_id(db, data.get("library_id"))
    case = case_svc.create_case(db, data, user.display_name or user.username, source=body.source)
    _bind_attachments(db, case, body.attachment_ids, user.username, explicit_fields=body.model_fields_set)
    case_change(db, user.username, "创建用例", case, {})
    db.commit()
    db.refresh(case)
    case_svc.sync_index(db, [case.id])
    return {"id": case.id}


@router.put("/cases/{case_id}")
def update_case(case_id: int, body: CaseUpdate, db: Session = Depends(get_db),
                user: User = Depends(require_qa)):
    case = _lock_case(db, case_id, body.expected_revision)
    before = case_svc.snapshot_case(case)
    data = body.model_dump(exclude={"expected_revision", "note", "attachment_ids"})
    for key in ("projects", "tags", "environments", "steps"):
        if key not in body.model_fields_set:
            data.pop(key, None)  # Legacy clients must not erase classification.
    for key in zentao.DOCUMENT_FIELDS:
        if key not in body.model_fields_set:
            data.pop(key, None)
    case_svc.prepare_documents(data, case)
    case_svc.update_case(db, case, data, user.display_name or user.username, body.note)
    _bind_attachments(db, case, body.attachment_ids or [], user.username, explicit_fields=body.model_fields_set)
    case_change(db, user.username, "编辑用例", case, before)
    db.commit()
    db.refresh(case)
    case_svc.sync_index(db, [case.id])
    return {"id": case.id, "revision": case.revision}


@router.delete("/cases/{case_id}")
def deprecate_case(case_id: int, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    """软删除：标记为已废弃，保留历史。"""
    case = _lock_case(db, case_id)
    before = case_svc.snapshot_case(case)
    case_svc.update_case(db, case, {"status": "deprecated"}, user.display_name or user.username, "废弃")
    case_change(db, user.username, "废弃用例", case, before)
    db.commit()
    case_svc.sync_index(db, [case.id])
    return {"ok": True}


@router.post("/cases/batch")
def batch_update(body: BatchUpdate, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    data = body.model_dump(exclude={"ids", "add_tags", "remove_tags", "expected_revisions", "expected_module_path"},
                           exclude_none=True)
    add, remove = body.add_tags or [], set(body.remove_tags or [])
    if remove.intersection(add):
        raise HTTPException(422, "同一标签不能同时添加及移除")
    if not data and not (add or remove):
        raise HTTPException(400, "没有要修改的字段")
    paths = None
    if body.module_id is not None:
        # Serialize against renames, then verify the selected case revisions before touching any row.
        from ..models import Module
        target_lib = db.query(Module.library_id).filter_by(id=body.module_id).scalar()
        if target_lib is None:
            raise HTTPException(409, "目标目录已不存在，请重新选择")
        db.query(Library.id).filter_by(id=target_lib).with_for_update().one()
        paths = module_paths(db, target_lib)
        if body.expected_module_path is not None and paths.get(body.module_id) != body.expected_module_path:
            raise HTTPException(409, "目标目录已变化，请刷新后重新选择")
    rows = db.query(TestCase).filter(TestCase.id.in_(body.ids)).order_by(TestCase.id).with_for_update().all()
    if len(rows) != len(set(body.ids)):
        raise HTTPException(409, "部分用例已不存在，请刷新列表")
    if paths is not None and any(c.library_id != target_lib for c in rows):
        raise HTTPException(422, "不能跨用例库移动用例")
    if body.expected_revisions is not None and any(body.expected_revisions.get(c.id) != c.revision for c in rows):
        raise HTTPException(409, "部分用例已有新修订，本次未移动，请刷新列表后重新选择")
    changes = []
    for case in rows:
        before = case_svc.snapshot_case(case)
        revision = case.revision
        row_data = dict(data)
        if add or remove:
            try:
                row_data["tags"] = scope.normalize([t for t in case.tags if t not in remove] + add)
            except ValueError as exc:
                raise HTTPException(422, f"用例 #{case.id} {exc}") from exc
        case_svc.update_case(db, case, row_data, user.display_name or user.username, "批量修改",
                             directory_paths=paths)
        if case.revision != revision:
            changes.append(batch_item(case, before))
    operation_id = batch_record(db, user.username, changes, len(rows))
    db.commit()
    case_svc.sync_index(db, [item["id"] for item in changes])
    return {"updated": len(changes), "operation_id": operation_id}


def _lock_case(db, case_id, expected=None):
    case = db.query(TestCase).filter_by(id=case_id).populate_existing().with_for_update().one_or_none()
    if not case or case.status == "deleted":
        raise HTTPException(404, "用例不存在或已删除")
    if expected is not None and case.revision != expected:
        raise HTTPException(409, "用例已有新修订，请重新打开并核对后再操作")
    return case


@router.post("/cases/{case_id}/restore")
def restore(case_id: int, body: RestoreRequest, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    case = _lock_case(db, case_id, body.expected_revision)
    target = db.query(CaseHistory).filter_by(case_id=case_id, revision=body.revision).first()
    if not target:
        raise HTTPException(404, "找不到该历史版本")
    before = case_svc.snapshot_case(case)
    note = f"从 R{case.revision} 回退到 R{body.revision}"
    snapshot = dict(target.snapshot)
    if credential_guard.display(case, snapshot) != snapshot:
        raise HTTPException(409, "历史版本含未脱敏配置，请核对脱敏资料后重新编辑用例")
    snapshot.setdefault("environments", [])
    # Restoring pre-feature snapshots must clear newer overrides.
    if "steps" in snapshot:
        steps = [dict(s, expected_overrides=s.get("expected_overrides") or []) for s in snapshot["steps"]]
        snapshot["steps"] = case_steps.keep_files(case_steps.read_steps(steps, case.id),
                                                  {a.id for a in case.attachments})
    case_svc.update_case(db, case, snapshot, user.display_name or user.username, note,
                         directory_paths=module_paths(db, case.library_id))
    if case.revision == body.expected_revision:
        raise HTTPException(409, "目标版本与当前内容相同，无需回退")
    case_change(db, user.username, "回退用例", case, before, note)
    db.commit()
    case_svc.sync_index(db, [case.id])
    return {"id": case.id, "revision": case.revision}


@router.get("/cases/{case_id}/history")
def history(case_id: int, db: Session = Depends(get_db), _: User = Depends(require_qa)):
    rows = db.query(CaseHistory).filter_by(case_id=case_id).order_by(CaseHistory.revision.desc()).all()
    if not rows:
        return []
    case = db.get(TestCase, case_id)
    if not case:
        return []
    return credential_guard.display(case, [
        dict(revision=h.revision, changed_by=h.changed_by, note=h.note,
             changed_at=h.changed_at, snapshot=h.snapshot) for h in rows
    ])


# ---------- 检索 ----------
def _attach_governance_badges(db: Session, items: list[dict]) -> list[dict]:
    cids = [it["id"] for it in items if isinstance(it.get("id"), int)]
    if not cids:
        return items
    rev_badges = review_svc.batch_case_review_badges(db, cids)
    exec_sums = plan_svc.batch_case_exec_summaries(db, cids)
    return [
        {
            **it,
            "review_badge": rev_badges.get(it.get("id")),
            "exec_summary": exec_sums.get(it.get("id")),
        }
        for it in items
    ]


@router.post("/search")
def search(body: SearchRequest, db: Session = Depends(get_db), _: User = Depends(require_qa)):
    f = body.filters.model_dump()
    f["library_id"] = _default_lib_id(db, f.get("library_id"))
    if body.mode != "fuzzy":
        q = case_svc.literal_query(db, body, f)
        raw_items = case_svc.literal_results(db, q, body.query, body.rules, body.offset, body.top_k)
        return {"total": q.order_by(None).count(), "mode": body.mode, "semantic": False,
                "items": _attach_governance_badges(db, raw_items)}
    items = _attach_governance_badges(db, case_svc.search(db, body.query, f, body.top_k, mode=body.mode))
    return {"total": len(items), "items": items, "mode": body.mode,
            "semantic": embedding_enabled(), "embed": embed_info(), "index": index.stats()}


@router.post("/cases/similar")
def similar(body: SimilarRequest, db: Session = Depends(get_db), _: User = Depends(require_qa)):
    lib_id = _default_lib_id(db, body.library_id)
    from ..services.advice import inspect_case
    return inspect_case(db, lib_id, body.model_dump(), body.exclude_id)["similar"]


@router.post("/cases/check")
def check(body: SimilarRequest, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    from ..services.advice import inspect_case
    from ..services.enterprise import retrieve
    library_id = _default_lib_id(db, body.library_id)
    result = inspect_case(db, library_id, body.model_dump(), body.exclude_id)
    # An editor may look at a team-readable rule without granting AI access.
    result["rules"] = retrieve(db, user.username, library_id, body.title, product=body.product,
                               version=body.version,project=body.projects[0] if len(body.projects)==1 else "",
                               for_model=False, limit=3)
    return result


# ---------- 附件 / PRD文档 / 研发设计文档 / UI图上传 ----------
def _save_upload(db: Session, user: User, file: UploadFile, kind: str, case_id: int | None) -> dict:
    if case_id is not None:
        case = _get(db, case_id)
    else:
        case = None
    content = read_upload(file)
    folder = Path(settings.DATA_DIR) / "attachments" / datetime.now().strftime("%Y%m")
    raw_name = file.filename or "upload.bin"
    suffix = Path(raw_name).suffix[:16]
    path = folder / f"{uuid.uuid4().hex}{suffix}"
    mime = file.content_type or mimetypes.guess_type(raw_name)[0] or "application/octet-stream"
    if kind in ("", "auto"):
        kind = "image" if (mime.startswith("image/") or suffix.lower() in _IMG_EXTS) else "attachment"
    if settings.OBJECT_STORAGE_BACKEND == "s3":
        with temporary_path(content, suffix) as temp:
            caption, extracted = doc_parser.parse_file(str(temp), raw_name, mime)
    else:
        folder.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        caption, extracted = doc_parser.parse_file(str(path), raw_name, mime)
    att = Attachment(case_id=case_id, kind=kind, filename=raw_name, stored_path=str(path),
                     mime=mime, size=len(content), caption=caption, extracted_text=extracted,
                     uploaded_by=user.username)
    object_storage.store_attachment(db, att, content)
    db.add(att)
    document_revision = None
    if case is not None:
        case = _lock_case(db, case_id)
        field = {"prd":"prd_doc", "design":"design_doc"}.get(kind)
        if field:
            documents = {field: [getattr(case, field), raw_name]}
            try:
                case_svc.prepare_documents(documents, case)
            except HTTPException:
                if not att.object_key:
                    path.unlink(missing_ok=True)
                raise
            if documents:
                case_svc.update_case(db, case, documents, user.display_name or user.username, "关联文档")
                document_revision = case.revision
    record(db, user.username, "上传附件", raw_name, f"用例 #{case_id}" if case_id else "待关联")
    db.commit()
    if case_id:
        case_svc.sync_index(db, [case_id])
    return {
        "id": att.id, "kind": att.kind, "filename": att.filename, "mime": att.mime,
        "size": att.size, "caption": att.caption,
        "text_length": len(extracted), "preview": extracted[:300],
        "document_revision": document_revision,
    }


@router.post("/attachments")
def upload_standalone(file: UploadFile = File(...), kind: str = Form("auto"),
                      case_id: int | None = Form(None),
                      db: Session = Depends(get_db), user: User = Depends(require_qa)):
    return _save_upload(db, user, file, kind, case_id)


@router.post("/cases/{case_id}/attachments")
def upload(case_id: int, file: UploadFile = File(...), kind: str = Form("auto"),
           db: Session = Depends(get_db), user: User = Depends(require_qa)):
    return _save_upload(db, user, file, kind, case_id)


def _read_attachment(db: Session, att_id: int, user: User) -> Attachment:
    # A copied link never delegates the uploader's access to pending attachments.
    att = db.query(Attachment).filter(
        Attachment.id == att_id,
        or_(
            (Attachment.case_id.is_(None)) & (Attachment.uploaded_by == user.username),
            Attachment.case.has(TestCase.status != "deleted"),
        ),
    ).first()
    if not att or (not att.object_key and not Path(att.stored_path).is_file()):
        raise HTTPException(404, "附件不存在")
    return att


@router.get("/attachments/{att_id}")
def attachment_info(att_id: int, response: Response, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    att = _read_attachment(db, att_id, user)
    credential_guard.check_transfer_files(db, [att])
    response.headers["Cache-Control"] = "private, no-store"
    return {**case_steps.file_metadata(att), "preview": (att.extracted_text or "")[:4000]}


_INLINE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp", "application/pdf", "text/plain"}


@router.get("/attachments/{att_id}/file")
def download(att_id: int, download: bool = False, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    att = _read_attachment(db, att_id, user)
    check_transfer(db, user, "download")
    credential_guard.check_transfer_files(db, [att])
    # Upload MIME is client-supplied. Never serve active formats like HTML or SVG inline.
    mime = att.mime.partition(";")[0].strip().lower()
    inline = mime in _INLINE_TYPES
    options = dict(
        media_type=mime if inline else "application/octet-stream", filename=att.filename,
        content_disposition_type="inline" if inline and not download else "attachment",
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"},
    )
    if att.object_key:
        return private_file_response(object_storage.read_attachment(att), **options)
    return FileResponse(att.stored_path, **options)


@router.delete("/attachments/{att_id}")
def delete_attachment(att_id: int, expected_revision: int | None = Query(None, ge=1),
                      db: Session = Depends(get_db), user: User = Depends(require_qa)):
    revision = None
    att = db.get(Attachment, att_id)
    if att and att.case_id is None and att.uploaded_by != user.username:
        raise HTTPException(404, "附件不存在")
    if att:
        case_id = att.case_id
        if case_id:
            case = _lock_case(db, case_id, expected_revision)
            if att_id in case_steps.file_ids(case.steps):
                steps = case_steps.keep_files(case.steps, {a.id for a in case.attachments} - {att_id})
                case_svc.update_case(db, case, {"steps": steps}, user.display_name or user.username,
                                     "删除步骤附件")
                revision = case.revision
        stored = att.stored_path
        db.delete(att)  # The same after_delete handler retires explicit and cascading object removals.
        record(db, user.username, "删除附件", att.filename, f"用例 #{case_id}" if case_id else "待关联")
        db.commit()
        if db.query(Attachment).filter_by(stored_path=stored).count() == 0:
            Path(stored).unlink(missing_ok=True)
        if case_id:
            case_svc.sync_index(db, [case_id])
    return {"ok": True, "revision": revision}


# ---------- 导入 ----------
@router.post("/imports/excel")
def import_excel(library_id: int = Form(1), file: UploadFile = File(...),
                 source: str = Form(""), status: str = Form("active"),
                 default_module: str = Form(""), dry_run: bool = Form(True),
                 smart: bool = Form(False), sheet: str = Form(""), columns: str = Form("{}"),
                 module_id: int | None = Form(None), token: str = Form(""),
                 db: Session = Depends(get_db), user: User = Depends(require_qa)):
    lib_id = _default_lib_id(db, library_id)
    if smart:
        from ..services.smart_import import analyze_import
        return analyze_import(db, user, lib_id, file.filename or "", read_upload(file),
                              source or "auto", status, sheet, columns, module_id, dry_run, token)
    source = source or "import"
    if source not in ("import", "zentao"):
        raise HTTPException(400, "source 只能是 import 或 zentao")
    content = read_upload(file)
    try:
        rows = importer.read_rows(file.filename or "", content)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"文件解析失败：{e}")
    return importer.import_rows(db, lib_id, rows, user.display_name or user.username,
                                status=status, source=source, dry_run=dry_run, default_module=default_module,
                                actor=user.username, filename=file.filename)


# ---------- AI 草稿采纳 ----------
@router.post("/drafts/accept")
def accept_drafts(body: DraftAccept, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    from ..models import DraftReceipt
    from ..services import jobs, matrix, draft_assertions, matrix_batches

    if not body.job_id:
        raise HTTPException(422, jobs.STORY_REQUIRED)
    # On SQLite both requests could otherwise read an unaccepted draft and
    # create a case before the unique receipt rejects the second transaction.
    job = matrix_batches.lock_job(db, user.username, body.job_id)
    jobs.require_source(job)
    stored = jobs.draft_map(job)
    review = jobs.draft_review(job)
    if review.get("status") == "attention" and not review.get("acknowledged"):
        raise HTTPException(409, "请先核对小卡自检发现的问题，再审核入库")
    if job and job.state["library_id"] != body.library_id:
        raise HTTPException(409, "用例库与任务不匹配")
    scope_card = jobs.card_of(job, "coverage")
    matrix.ensure_current(db, job, scope_card)
    required = draft_assertions.requirements(db, job, scope_card)
    name = user.display_name or user.username
    lib_id = _default_lib_id(db, body.library_id)
    ids = []
    accepted_ids = []
    for d in body.drafts:
        if job:
            original = stored.get(d.get("draft_id"))
            if not original or original.get("discarded"):
                raise HTTPException(409, "草稿不属于当前任务或已放弃")
            if original.get("accepted_case_id"):
                accepted_ids.append(original["accepted_case_id"])
                continue
            d = {**original, **d, "point_ids": original["point_ids"]}
            if not str(d.get("title") or "").strip() or not d.get("steps"):
                raise HTTPException(422, "请填写用例标题和步骤")
        try:
            priority = int(d.get("priority") or 3)
        except (TypeError, ValueError, OverflowError) as exc:
            raise HTTPException(422, "请将草稿优先级设为 1 至 4 的整数") from exc
        levels = [str(d.get(k) or "").strip() for k in ("product", "module_name", "menu_l1", "menu_l2")]
        mpath = str(d.get("module_path") or "").strip()
        if not any(levels) and mpath:
            p0, p1, p2, p3 = split_hierarchy(mpath)
            levels = [p0, p1, p2, p3]
        full_path = "/" + "/".join(x for x in levels if x) if any(levels) else mpath
        try:
            steps = TypeAdapter(list[Step]).validate_python(d.get("steps", []))
        except ValidationError as exc:
            raise HTTPException(422, "请核对草稿步骤及其附件") from exc
        data = {
            "library_id": lib_id,
            "module_id": ensure_path(db, lib_id, full_path) if full_path else None,
            "product": levels[0], "module_name": levels[1], "menu_l1": levels[2], "menu_l2": levels[3],
            "title": str(d.get("title", ""))[:512], "precondition": d.get("precondition", ""),
            "steps": [s.model_dump() for s in steps],
            "case_type": d.get("case_type") if d.get("case_type") in CASE_TYPES else "功能测试",
            "stage": str(d.get("stage") or "功能测试阶段")[:256],
            "priority": min(max(priority, 1), 4),
            "keywords": str(d.get("keywords") or "")[:512],
            "version": str(d.get("version") or "")[:64],
            "requirement_ids": str(d.get("requirement_ids") or "")[:512],
            "prd_doc": d.get("prd_doc"),
            "design_doc": d.get("design_doc"),
            "status": "active",
        }
        case_svc.prepare_documents(data)
        try:
            data["environments"] = expectations.normalize_environments(d.get("environments", []))
            data["projects"] = scope.normalize(d.get("projects", []), projects=True)
            data["tags"] = scope.normalize(d.get("tags", []))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if not data["title"]:
            continue
        if job:
            from ..services import bugs
            matrix.validate_acceptance(db, job, original, data)
            draft_assertions.validate_acceptance(db, job, original, data, required=required,
                                                 reviews=body.assertion_reviews.get(original["draft_id"]),
                                                 reviewer=user.username)
            bugs.prepare_draft(db, job, data)
        if job:
            # Bind formal cases to the requirement independently of generation provenance.
            from ..services import jobs as job_service
            story_card = job_service.card_of(job, "zentao_story") or {}
            requirement = (story_card.get("meta") or {}).get("requirement_ids", "")
            if not requirement:
                requirement = (job.state.get("confirmed") or {}).get("requirement_ids", "")
            if requirement:
                refs = [v.strip() for v in str(data["requirement_ids"]).replace("；", ",").split(",") if v.strip()]
                if str(requirement).lstrip("#") not in {v.lstrip("#") for v in refs}:
                    refs.append(str(requirement))
                data["requirement_ids"] = ",".join(refs)[:512]
        case = case_svc.create_case(db, data, name, source="ai", reviewer=name)
        att_ids = list(dict.fromkeys([*(body.attachment_ids or []), *(d.get("attachment_ids") or [])]))
        if job:
            source_ids = jobs.admission_ids(job)
            att_ids = list(dict.fromkeys(source_ids + att_ids))
            extras = set(att_ids) - set(source_ids)
            if any(a.source_type not in ("", "upload") for a in jobs.verify_files(db, user.username, extras)):
                raise HTTPException(409, "请使用本次任务的引用资料")
            jobs.verify_files(db, user.username, source_ids)
            db.add(DraftReceipt(job_id=job.id, draft_id=d["draft_id"], case_id=case.id))
            from ..ai_platform.records import feedback
            feedback(db, job, original, d, case.id)
            original.update(data, accepted_case_id=case.id, attachment_ids=att_ids)
        _bind_attachments(db, case, att_ids, user.username, clone=True, explicit_fields=d)
        case_change(db, user.username, "草稿入库", case, {})
        ids.append(case.id)
        accepted_ids.append(case.id)
    if job:
        draft_assertions.refresh(job)
        jobs.reviewed(job)

    proofs = {d["draft_id"]: stored[d["draft_id"]]["assertions"] for d in body.drafts
              if stored[d["draft_id"]].get("assertions")}
    result = {"created": ids, "accepted_ids": accepted_ids}
    if proofs:
        # An interrupted generation exposes a checkpoint, not a final message card.
        view = jobs.recovery_card(job) or jobs.card_of(job, "case_drafts")
        view = draft_assertions.display(db, job, view, required=required)
        result.update(proofs=proofs, assertion_coverage=view["assertion_coverage"])
    db.commit()
    case_svc.sync_index(db, ids)
    return result
