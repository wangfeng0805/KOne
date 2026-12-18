"""用例 CRUD、批量、历史、多模态附件解析、检索、导入导出、AI 草稿采纳。"""
import mimetypes
import uuid
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response
from sqlalchemy import or_
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..models import CASE_TYPES, Attachment, CaseHistory, Library, TestCase, User
from ..schemas import BatchUpdate, CaseCreate, CaseUpdate, DraftAccept, SearchRequest, SimilarRequest
from ..services import cases as case_svc
from ..services import doc_parser, importer
from ..services.auth import current_user
from ..services.llm import embed_info, embedding_enabled
from ..services.modules import ensure_path, module_paths, split_hierarchy, subtree_ids
from ..services.search_index import index

router = APIRouter(prefix="/api", tags=["cases"])
_IMG_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}


def _get(db: Session, case_id: int) -> TestCase:
    case = db.get(TestCase, case_id)
    if not case:
        raise HTTPException(404, "用例不存在")
    return case


def _default_lib_id(db: Session, library_id: int | None) -> int:
    if library_id:
        return library_id
    lib = db.query(Library).order_by(Library.id).first()
    return lib.id if lib else 1


def _query(db: Session, library_id: int | None, module_id: int | None, status: str | None,
           priority: int | None, case_type: str | None, stage: str | None, source: str | None,
           version: str | None, requirement_ids: str | None, kw: str | None):
    q = db.query(TestCase)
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
        q = q.filter(TestCase.requirement_ids.like(f"%{requirement_ids}%"))
    if kw:
        like = f"%{kw}%"
        q = q.filter(or_(TestCase.title.like(like), TestCase.keywords.like(like)))
    return q


@router.get("/cases")
def list_cases(library_id: int | None = None, module_id: int | None = None,
               status: str | None = "active,draft,investigate", priority: int | None = None,
               case_type: str | None = None, stage: str | None = None, source: str | None = None,
               version: str | None = None, requirement_ids: str | None = None,
               kw: str | None = None, page: int = Query(1, ge=1), size: int = Query(20, ge=1, le=200),
               db: Session = Depends(get_db), _: User = Depends(current_user)):
    lib_id = _default_lib_id(db, library_id)
    q = _query(db, lib_id, module_id, status, priority, case_type, stage, source, version, requirement_ids, kw)
    total = q.count()
    rows = q.order_by(TestCase.id.desc()).offset((page - 1) * size).limit(size).all()
    paths = module_paths(db, lib_id)
    return {"total": total, "items": [case_svc.brief(c, paths.get(c.module_id, "")) for c in rows]}


@router.get("/cases/export")
def export_cases(library_id: int | None = None, module_id: int | None = None,
                 status: str | None = "active,draft,investigate", ids: str | None = None,
                 db: Session = Depends(get_db), _: User = Depends(current_user)):
    lib_id = _default_lib_id(db, library_id)
    if ids:
        id_list = [int(i) for i in ids.split(",") if i.strip().isdigit()]
        by_id = {c.id: c for c in db.query(TestCase).filter(TestCase.id.in_(id_list)).all()}
        rows = [by_id[i] for i in id_list if i in by_id]
    else:
        rows = _query(db, lib_id, module_id, status, None, None, None, None, None, None, None).order_by(TestCase.id).all()
    data = importer.export_xlsx(db, rows)
    name = quote(f"用例导出_{datetime.now():%Y%m%d%H%M}.xlsx")
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{name}"})


def _bind_attachments(db: Session, case: TestCase, att_ids: list[int], clone: bool = False) -> None:
    if not att_ids:
        return
    atts = db.query(Attachment).filter(Attachment.id.in_(att_ids)).all()
    existing_paths = {a.stored_path for a in (case.attachments or [])}
    for a in atts:
        if a.kind == "prd" and not case.prd_doc and a.source_type != "zentao_story":
            case.prd_doc = a.source_url or a.filename
        elif a.kind == "design" and not case.design_doc:
            case.design_doc = a.source_url or a.filename
        if a.stored_path in existing_paths:
            continue
        if not clone and (a.case_id is None or a.case_id == case.id):
            a.case_id = case.id
        else:
            db.add(Attachment(
                case_id=case.id, kind=a.kind, filename=a.filename, stored_path=a.stored_path,
                mime=a.mime, size=a.size, caption=a.caption, extracted_text=a.extracted_text,
                uploaded_by=a.uploaded_by, source_type=a.source_type, source_url=a.source_url,
            ))
        existing_paths.add(a.stored_path)


@router.get("/cases/{case_id}")
def get_case(case_id: int, db: Session = Depends(get_db), _: User = Depends(current_user)):
    case = _get(db, case_id)
    return case_svc.to_dict(case, module_paths(db).get(case.module_id, ""))


@router.post("/cases")
def create_case(body: CaseCreate, db: Session = Depends(get_db), user: User = Depends(current_user)):
    data = body.model_dump(exclude={"attachment_ids"})
    data["library_id"] = _default_lib_id(db, data.get("library_id"))
    case = case_svc.create_case(db, data, user.display_name or user.username, source=body.source)
    _bind_attachments(db, case, body.attachment_ids, clone=False)
    db.commit()
    db.refresh(case)
    case_svc.sync_index(db, [case.id])
    return {"id": case.id}


@router.put("/cases/{case_id}")
def update_case(case_id: int, body: CaseUpdate, db: Session = Depends(get_db),
                user: User = Depends(current_user)):
    case = _get(db, case_id)
    data = body.model_dump(exclude={"note", "attachment_ids"})
    case_svc.update_case(db, case, data, user.display_name or user.username, body.note)
    if body.attachment_ids:
        _bind_attachments(db, case, body.attachment_ids, clone=False)
    db.commit()
    db.refresh(case)
    case_svc.sync_index(db, [case.id])
    return {"id": case.id, "revision": case.revision}


@router.delete("/cases/{case_id}")
def deprecate_case(case_id: int, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """软删除：标记为已废弃，保留历史。"""
    case = _get(db, case_id)
    case_svc.update_case(db, case, {"status": "deprecated"}, user.display_name or user.username, "废弃")
    db.commit()
    case_svc.sync_index(db, [case.id])
    return {"ok": True}


@router.post("/cases/batch")
def batch_update(body: BatchUpdate, db: Session = Depends(get_db), user: User = Depends(current_user)):
    data = body.model_dump(exclude={"ids"}, exclude_none=True)
    if not data:
        raise HTTPException(400, "没有要修改的字段")
    for case in db.query(TestCase).filter(TestCase.id.in_(body.ids)):
        case_svc.update_case(db, case, data, user.display_name or user.username, "批量修改")
    db.commit()
    case_svc.sync_index(db, body.ids)
    return {"updated": len(body.ids)}


@router.get("/cases/{case_id}/history")
def history(case_id: int, db: Session = Depends(get_db), _: User = Depends(current_user)):
    rows = db.query(CaseHistory).filter_by(case_id=case_id).order_by(CaseHistory.revision.desc()).all()
    return [{"revision": h.revision, "changed_by": h.changed_by, "note": h.note,
             "changed_at": h.changed_at, "snapshot": h.snapshot} for h in rows]


# ---------- 检索 ----------
@router.post("/search")
def search(body: SearchRequest, db: Session = Depends(get_db), _: User = Depends(current_user)):
    f = body.filters.model_dump()
    f["library_id"] = _default_lib_id(db, f.get("library_id"))
    items = case_svc.search(db, body.query, f, body.top_k, mode=body.mode)
    return {"total": len(items), "items": items, "mode": body.mode,
            "semantic": embedding_enabled(), "embed": embed_info(), "index": index.stats()}


@router.post("/cases/similar")
def similar(body: SimilarRequest, db: Session = Depends(get_db), _: User = Depends(current_user)):
    lib_id = _default_lib_id(db, body.library_id)
    return case_svc.similar(db, body.title, body.precondition, [s.model_dump() for s in body.steps],
                            lib_id, body.exclude_id)


# ---------- 附件 / PRD文档 / 研发设计文档 / UI图上传 ----------
async def _save_upload(db: Session, user: User, file: UploadFile, kind: str, case_id: int | None) -> dict:
    if case_id is not None:
        case = _get(db, case_id)
    else:
        case = None
    content = await file.read()
    if len(content) > settings.MAX_UPLOAD_MB * 1024 * 1024:
        raise HTTPException(400, f"文件不能超过 {settings.MAX_UPLOAD_MB}MB")
    folder = Path(settings.DATA_DIR) / "attachments" / datetime.now().strftime("%Y%m")
    folder.mkdir(parents=True, exist_ok=True)
    raw_name = file.filename or "upload.bin"
    suffix = Path(raw_name).suffix[:16]
    path = folder / f"{uuid.uuid4().hex}{suffix}"
    path.write_bytes(content)
    mime = file.content_type or mimetypes.guess_type(raw_name)[0] or "application/octet-stream"
    if kind in ("", "auto"):
        kind = "image" if (mime.startswith("image/") or suffix.lower() in _IMG_EXTS) else "attachment"
    caption, extracted = doc_parser.parse_file(str(path), raw_name, mime)
    att = Attachment(case_id=case_id, kind=kind, filename=raw_name, stored_path=str(path),
                     mime=mime, size=len(content), caption=caption, extracted_text=extracted,
                     uploaded_by=user.username)
    db.add(att)
    if case is not None:
        if kind == "prd" and not case.prd_doc:
            case.prd_doc = raw_name
        elif kind == "design" and not case.design_doc:
            case.design_doc = raw_name
    db.commit()
    if case_id and caption:
        case_svc.sync_index(db, [case_id])
    return {
        "id": att.id, "kind": att.kind, "filename": att.filename, "mime": att.mime,
        "size": att.size, "caption": att.caption,
        "text_length": len(extracted), "preview": extracted[:300],
    }


@router.post("/attachments")
async def upload_standalone(file: UploadFile = File(...), kind: str = Form("auto"),
                            case_id: int | None = Form(None),
                            db: Session = Depends(get_db), user: User = Depends(current_user)):
    return await _save_upload(db, user, file, kind, case_id)


@router.post("/cases/{case_id}/attachments")
async def upload(case_id: int, file: UploadFile = File(...), kind: str = Form("auto"),
                 db: Session = Depends(get_db), user: User = Depends(current_user)):
    return await _save_upload(db, user, file, kind, case_id)


@router.get("/attachments/{att_id}/file")
def download(att_id: int, db: Session = Depends(get_db), user: User = Depends(current_user)):
    att = db.get(Attachment, att_id)
    if not att or (att.case_id is None and att.uploaded_by != user.username) or not Path(att.stored_path).exists():
        raise HTTPException(404, "附件不存在")
    return FileResponse(att.stored_path, media_type=att.mime, filename=att.filename,
                        content_disposition_type="inline")


@router.delete("/attachments/{att_id}")
def delete_attachment(att_id: int, db: Session = Depends(get_db), user: User = Depends(current_user)):
    att = db.get(Attachment, att_id)
    if att and att.case_id is None and att.uploaded_by != user.username:
        raise HTTPException(404, "附件不存在")
    if att:
        case_id = att.case_id
        stored = att.stored_path
        db.delete(att)
        db.commit()
        if db.query(Attachment).filter_by(stored_path=stored).count() == 0:
            Path(stored).unlink(missing_ok=True)
        if case_id:
            case_svc.sync_index(db, [case_id])
    return {"ok": True}


# ---------- 导入 ----------
@router.post("/imports/excel")
async def import_excel(library_id: int = Form(1), file: UploadFile = File(...),
                       source: str = Form("import"), status: str = Form("active"),
                       default_module: str = Form(""), dry_run: bool = Form(True),
                       db: Session = Depends(get_db), user: User = Depends(current_user)):
    lib_id = _default_lib_id(db, library_id)
    if source not in ("import", "zentao"):
        raise HTTPException(400, "source 只能是 import 或 zentao")
    try:
        rows = importer.read_rows(file.filename or "", await file.read())
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"文件解析失败：{e}")
    return importer.import_rows(db, lib_id, rows, user.display_name or user.username,
                                status=status, source=source, dry_run=dry_run, default_module=default_module)


# ---------- AI 草稿采纳 ----------
@router.post("/drafts/accept")
def accept_drafts(body: DraftAccept, db: Session = Depends(get_db), user: User = Depends(current_user)):
    from ..models import DraftReceipt
    from ..services import jobs

    job = jobs.load(db, user.username, body.job_id, lock=True) if body.job_id else None
    if not job and any(len(str(d.get("draft_id", ""))) == 32 for d in body.drafts):
        raise HTTPException(409, "请从对应生成任务采纳草稿")
    stored = jobs.draft_map(job) if job else {}
    if job and job.state["library_id"] != body.library_id:
        raise HTTPException(409, "用例库与任务不匹配")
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
        levels = [str(d.get(k) or "").strip() for k in ("product", "module_name", "menu_l1", "menu_l2")]
        mpath = str(d.get("module_path") or "").strip()
        if not any(levels) and mpath:
            p0, p1, p2, p3 = split_hierarchy(mpath)
            levels = [p0, p1, p2, p3]
        full_path = "/" + "/".join(x for x in levels if x) if any(levels) else mpath
        data = {
            "library_id": lib_id,
            "module_id": ensure_path(db, lib_id, full_path) if full_path else None,
            "product": levels[0], "module_name": levels[1], "menu_l1": levels[2], "menu_l2": levels[3],
            "title": str(d.get("title", ""))[:512], "precondition": d.get("precondition", ""),
            "steps": [{"step": s.get("step", ""), "expected": s.get("expected", ""), "level": int(s.get("level", 0))}
                      for s in d.get("steps", [])],
            "case_type": d.get("case_type") if d.get("case_type") in CASE_TYPES else "功能测试",
            "stage": str(d.get("stage") or "功能测试阶段")[:256],
            "priority": min(max(int(d.get("priority") or 3), 1), 4),
            "keywords": str(d.get("keywords") or "")[:512],
            "version": str(d.get("version") or "")[:64],
            "requirement_ids": str(d.get("requirement_ids") or "")[:512],
            "prd_doc": str(d.get("prd_doc") or "")[:1024],
            "design_doc": str(d.get("design_doc") or "")[:1024],
            "status": "active",
        }
        if not data["title"]:
            continue
        case = case_svc.create_case(db, data, name, source="ai", reviewer=name)
        att_ids = list({*(body.attachment_ids or []), *(d.get("attachment_ids") or [])})
        if job:
            att_ids = list(set(job.state["attachment_ids"]) | set(att_ids))
            extras = set(att_ids) - set(job.state["attachment_ids"])
            if any(a.source_type not in ("", "upload") for a in jobs.verify_files(db, user.username, extras)):
                raise HTTPException(409, "请使用本次任务的引用资料")
            jobs.verify_files(db, user.username, job.state["attachment_ids"])
            db.add(DraftReceipt(job_id=job.id, draft_id=d["draft_id"], case_id=case.id))
            original.update(data, accepted_case_id=case.id, attachment_ids=att_ids)
        if att_ids:
            _bind_attachments(db, case, att_ids, clone=True)
        ids.append(case.id)
        accepted_ids.append(case.id)
    if job:
        jobs.reviewed(job)
    db.commit()
    case_svc.sync_index(db, ids)
    return {"created": ids, "accepted_ids": accepted_ids}
