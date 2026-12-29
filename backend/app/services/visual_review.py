"""Revision-scoped image evidence. A read or a model response never publishes a rule."""
import asyncio
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import logging
from urllib.parse import urlencode
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import JSON, ForeignKey, String, or_
from sqlalchemy.orm import Mapped, mapped_column

from ..ai_platform.model_mode import current_mode, use_mode
from ..db import Base, SessionLocal
from ..models import ArchiveDocument, FeaturePrdImage, FeatureSpec, User
from . import object_storage, visual_engine
from .audit import record

log = logging.getLogger(__name__)


class ReadingBatch(Base):
    __tablename__ = "visual_reading_batches"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=lambda: uuid4().hex)
    actor: Mapped[str] = mapped_column(String(64))
    mode: Mapped[str] = mapped_column(String(16))
    budget: Mapped[int]
    remaining: Mapped[int]
    total: Mapped[int] = mapped_column(default=0)
    revision: Mapped[int] = mapped_column(default=1)
    __mapper_args__ = {"version_id_col": revision}


class Reading(Base):
    __tablename__ = "visual_readings"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    library_id: Mapped[int]
    feature_id: Mapped[int | None] = mapped_column(ForeignKey("feature_specs.id", ondelete="CASCADE"), index=True)
    archive_id: Mapped[int | None] = mapped_column(ForeignKey("archive_documents.id", ondelete="CASCADE"), index=True)
    batch_id: Mapped[str | None] = mapped_column(ForeignKey("visual_reading_batches.id"), index=True)
    status: Mapped[str] = mapped_column(String(16), index=True, default="idle")
    revision: Mapped[int] = mapped_column(default=1)
    attempts: Mapped[int] = mapped_column(default=0)
    updated: Mapped[datetime] = mapped_column(default=lambda: _now())
    message: Mapped[str] = mapped_column(String(300), default="")
    extraction: Mapped[dict | None] = mapped_column(JSON)
    approved: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    digest: Mapped[str] = mapped_column(String(64), index=True, default="")
    __mapper_args__ = {"version_id_col": revision}


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _key(*parts):
    return sha256(repr(parts).encode()).hexdigest()


def resources(db, doc, body=None):
    """Derive the complete set of accessible images from server state, never a posted path."""
    from . import archive_knowledge as ak, feature_prd as fp
    lib = doc.library_id
    seen = set()
    if isinstance(doc, FeatureSpec):
        for match in fp._IMAGE.finditer(doc.current_prd if body is None else body):
            parsed = fp._INTERNAL.fullmatch(match[2])
            if parsed and parsed[1] not in seen and match[2] == fp._image_path(doc.id, lib, parsed[1]):
                seen.add(parsed[1])
                yield dict(key=_key("feature", lib, doc.id, parsed[1]), label=match[1] or "插图",
                           image_id=parsed[1], url=match[2])
        return
    for img in ak.extract_local_images(doc):
        if not img["exists"] or img["ref"] in seen or img["ref"].lower().endswith(".svg"):
            continue
        seen.add(img["ref"])
        try:
            asset = ak.archive_asset(doc, img["ref"])
        except (OSError, HTTPException):
            continue
        # Retain the original mtime and size so previously approved readings stay attached.
        key = _key("archive", lib, doc.id, doc.source_key, doc.content_hash, img["ref"], asset.mtime_ns, asset.size)
        yield dict(key=key, label=img["alt"] or asset.name, ref=img["ref"],
                   url=f"/api/enterprise/archive/{doc.id}/asset?" + urlencode(dict(ref=img["ref"], library_id=lib)))


def _reading(db, doc, item):
    row = db.get(Reading, item["key"])
    if row is None:
        row = Reading(key=item["key"], library_id=doc.library_id,
                      feature_id=doc.id if isinstance(doc, FeatureSpec) else None,
                      archive_id=doc.id if isinstance(doc, ArchiveDocument) else None)
        db.add(row)
    return row


def enqueue(db, docs, actor, budget=0, *, key="", force=False, body=None, limit=500):
    from . import archive_knowledge as ak
    # Validate the whole selection before touching any queue entry.
    archives = {}
    for doc in docs:
        if isinstance(doc, ArchiveDocument):
            archives.setdefault(doc.library_id, []).append(doc.id)
    if any(ak.retired_origin_ids(db, lid, ids) for lid, ids in archives.items()):
        raise HTTPException(409, ak.RETIRED_PRD_REASON)
    batch = ReadingBatch(actor=actor, mode=current_mode() if budget else "local", budget=budget, remaining=budget)
    queued = skipped = 0
    seen = set()
    for doc in docs:
        for item in resources(db, doc, body):
            if key and key != item["key"] or item["key"] in seen:
                continue
            seen.add(item["key"])
            if queued >= limit:
                skipped += 1
                continue
            row = _reading(db, doc, item)
            previous = row.extraction or {}
            analyzed = not previous.get("incomplete") and (previous.get("calls") or previous.get("cached_visual"))
            if row.status in ("queued", "running") or (not force and
                    (row.approved or row.status == "ready" and (not budget or analyzed))):
                skipped += 1
                continue
            if not queued:
                db.add(batch)
                db.flush()
            row.status, row.batch_id, row.updated = "queued", batch.id, _now()
            row.message, row.attempts = "", 0
            queued += 1
    if key and not seen:
        raise HTTPException(409, "配图已变化，请刷新")
    batch.total = queued
    return dict(queued=queued, skipped=skipped, batch=batch.id, budget=budget)


def _get_input(db, row, batch):
    from . import archive_knowledge as ak
    from ..api.features import document_user, file_user
    from .auth import require_qa
    user = db.query(User).filter_by(username=batch.actor).populate_existing().first()
    if not user:
        raise HTTPException(403)
    if row.feature_id:
        document_user(row.feature_id, db, file_user(db, user))
        doc = db.get(FeatureSpec, row.feature_id)
    else:
        require_qa(user, db)
        doc = db.get(ArchiveDocument, row.archive_id)
    from .knowledge_acl import require_model_docs
    if doc:
        require_model_docs(db, user, type(doc), [doc.id])
    if not doc or doc.library_id != row.library_id:
        raise HTTPException(404)
    if row.archive_id and ak.is_retired_prd_origin(db, doc):
        raise HTTPException(409, ak.RETIRED_PRD_REASON)
    item = next((i for i in resources(db, doc) if i["key"] == row.key), None)
    if not item:
        raise HTTPException(409)
    if row.feature_id:
        img = db.query(FeaturePrdImage).filter_by(feature_id=row.feature_id, id=item["image_id"], attached=True).first()
        if not img:
            raise HTTPException(404)
        return object_storage.read(img)
    with ak.archive_asset(doc, item["ref"]).open() as f:
        return f.read(visual_engine.MAX_BYTES+1)


def run_one(db, *, batch_filter=None):
    """Reserve the worst case before releasing DB locks. A worker crash cannot overspend."""
    pending = db.query(Reading).filter(or_(Reading.status == "queued",
        (Reading.status == "running") & (Reading.updated < _now()-timedelta(hours=2))
    ))
    if batch_filter:
        pending = pending.filter_by(batch_id=batch_filter)
    row = pending.order_by(Reading.updated).with_for_update(skip_locked=True).first()
    if not row:
        return False
    if row.attempts >= 2:
        row.status, row.message = "failed", "后台处理超时，请重新解析"
        db.commit()
        return True
    batch = db.query(ReadingBatch).filter_by(id=row.batch_id).with_for_update().one()
    try:
        data = _get_input(db,row,batch)
    except (OSError, HTTPException) as exc:
        row.status, row.message = "failed", "图片、权限或正文发生变化，请刷新"
        if isinstance(exc, HTTPException) and exc.status_code == 503:
            row.message = "图片存储暂不可用，请稍后重新解析"
        db.commit()
        return True
    actor, mode, batch_id = batch.actor, batch.mode, batch.id
    digest = _key(sha256(data).hexdigest(), mode, bool(batch.budget))
    # Restrict reuse to identical bytes in this actor's batch. Never reuse human annotations.
    cached = db.query(Reading).filter_by(batch_id=batch_id, digest=digest, status="ready").first()
    if cached and not cached.extraction.get("incomplete"):
        row.status, row.digest = "ready", digest
        row.extraction = dict(cached.extraction, calls=0, cached_visual=bool(
            cached.extraction.get("calls") or cached.extraction.get("cached_visual")))
        row.message = "复用本批相同图片的解析"
        db.commit()
        return True
    reserve = min(batch.remaining, 25)
    if batch.budget and not reserve:
        row.status, row.message = "failed", "本批模型调用额度已用完，请增加额度重试"
        db.commit()
        return True
    batch.remaining -= reserve
    row.status, row.updated, row.attempts = "running", _now(), row.attempts+1
    key, lease = row.key, row.updated
    db.commit()
    result, message, used = None, "", reserve
    try:
        from ..ai_platform.data_safety import local_only
        with use_mode(mode), local_only():
            result = visual_engine.analyze(data, actor=actor, budget=reserve)
        used = result.get("calls", 0)
        if not any(result.get(k) for k in ("text", "nodes", "edges")):
            message = "没有识别出文字或流程，请核对原图或使用视觉解析"
    except ValueError:
        message = "图片格式或尺寸不支持，请检查原图"
    except Exception as exc:
        log.warning("Picture analysis failed batch=%s error=%s", batch_id, type(exc).__name__)
        message = "图文解析异常，请检查模型与服务后重试"
    row = db.query(Reading).filter_by(key=key).populate_existing().with_for_update().first()
    if not row or row.status != "running" or row.updated != lease or row.batch_id != batch_id:
        return True
    if used < reserve:
        db.query(ReadingBatch).filter_by(id=batch_id).update({
            ReadingBatch.remaining: ReadingBatch.remaining + reserve - used,
            ReadingBatch.revision: ReadingBatch.revision + 1,
        }, synchronize_session=False)
    batch = db.query(ReadingBatch).filter_by(id=batch_id).populate_existing().with_for_update().one()
    if result:
        from . import knowledge_acl as acl
        try:
            acl.require_model_docs(db, acl.actor(db, actor), FeatureSpec if row.feature_id else ArchiveDocument,
                                   [row.feature_id or row.archive_id])
        except HTTPException:
            result, message = None, "权限发生变化，请刷新"
    if row.archive_id:
        from . import archive_knowledge as ak
        if ak.retired_origin_ids(db, row.library_id, [row.archive_id]):
            result, message = None, ak.RETIRED_PRD_REASON
    row.status, row.updated, row.message = "failed" if message else "ready", _now(), message
    if message and row.attempts < 2 and (batch.remaining or not batch.budget) and message.startswith("图文解析异常"):
        row.status = "queued"
    if result:
        row.extraction, row.digest = result, digest
    db.commit()
    return True


def _step():
    with SessionLocal() as db:
        return run_one(db)


async def schedule():
    while True:
        try:
            if await asyncio.to_thread(_step):
                continue
        except Exception:
            log.exception("Visual reading queue unavailable")
        await asyncio.sleep(2)


def approved_graphs(db, library_id, kind, doc_id, body, *, exclude_key=None):
    doc = db.get(FeatureSpec if kind == "feature" else ArchiveDocument, doc_id)
    if not doc or doc.library_id != library_id or kind == "archive" and body != doc.body_text:
        return []
    col = Reading.feature_id if kind == "feature" else Reading.archive_id
    rows = db.query(Reading.key, Reading.approved).filter(col == doc_id, Reading.library_id == library_id,
                                                         Reading.approved.is_not(None)).all()
    accepted = {k:v for k,v in rows if v and k != exclude_key}
    if not accepted:
        return []
    return [accepted[i["key"]] for i in resources(db,doc,body) if i["key"] in accepted]


def notes(db, doc, body=None):
    kind = "feature" if isinstance(doc, FeatureSpec) else "archive"
    text = body if body is not None else doc.current_prd if kind == "feature" else doc.body_text
    return format_notes(approved_graphs(db, doc.library_id, kind, doc.id, text))


def prompt_excerpt(body, evidence, limit):
    """Reserve room for reviewed pictures even when the document is longer than the prompt."""
    if not evidence:
        return body[:limit], len(body) > limit
    supplement = "\n\n【本文图片/流程图解析补充】\n" + evidence.strip()
    reserved = min(len(supplement), limit // 3)
    excerpt = body[:limit-reserved]
    return excerpt + supplement[:limit-len(excerpt)], len(body) + len(supplement) > limit


def format_notes(graphs):
    return "\n\n".join("### 已核对配图 · "+g["label"]+"\n"+g["text"] for g in graphs)


def approve(db, doc, item, request, actor):
    row = _reading(db, doc, item)
    if row.status in ("running","queued") or (row.revision or 0) != request.revision:
        raise HTTPException(409, "图片正在处理或记录已更新，请刷新后核对")
    labels = {n.id:n.label.strip() for n in request.nodes}
    if len(labels) != len(request.nodes) or not all(labels.values()) or any(
            e.source not in labels or e.target not in labels for e in request.edges):
        raise HTTPException(422, "节点编号必须唯一，连线两端须指向有效节点")
    rules = [f'{labels[e.source]} → {labels[e.target]}'+(f'（{e.condition}）' if e.condition else '')
             for e in request.edges]
    connected = {v for e in request.edges for v in (e.source, e.target)}
    rules.extend(label for k,label in labels.items() if k not in connected)
    text = "\n".join([request.text.strip(), *rules]).strip()
    if not text:
        raise HTTPException(422,"请填写图片说明或流程")
    if len(text) > 60000:
        raise HTTPException(422, "说明与展开后的流程合计不能超过 6 万字，请拆分配图")
    others = approved_graphs(db, doc.library_id, "feature" if row.feature_id else "archive", doc.id,
                             doc.current_prd if row.feature_id else doc.body_text, exclude_key=row.key)
    if sum(len(g["text"]) for g in others) + len(text) > 300000:
        raise HTTPException(422, "单篇配图说明合计不能超过 30 万字，请拆分文档")
    row.approved = dict(text=text, description=request.text.strip(), label=item['label'][:160],
                        nodes=[n.model_dump() for n in request.nodes], edges=[e.model_dump() for e in request.edges],
                        actor=actor, at=_now().isoformat())
    row.status, row.message = "ready", ""
    record(db, actor, "确认图文解析", row.key[:12], f"节点 {len(labels)} · 连线 {len(rules)}")



def extract_upload(data, filename, text):
    """Keep original assets outside the public tree. Never resolve client paths."""
    import io
    from pathlib import Path
    from fastapi import UploadFile
    from . import document_flow
    from .uploads import read_screenshot
    ext = Path(filename).suffix.lower()
    if ext in (".png", ".jpg", ".jpeg", ".webp"):
        pictures = [("原图", data)]
    elif ext in (".docx", ".pdf"):
        pictures = document_flow.images(data,filename)
    else:
        return text, {}
    assets = {}
    for index, (label, blob) in enumerate(pictures,1):
        if not blob:
            text += "\n\n【图片提取提示】" + label
            continue
        try:
            _, mime = read_screenshot(UploadFile(file=io.BytesIO(blob)), 32, 64_000_000)
        except HTTPException:
            if ext not in (".docx", ".pdf"):
                raise
            text += f"\n\n【图片提取提示】第 {index} 张无法解码，请核验原图"
            continue
        name = f"image-{index}-{sha256(blob).hexdigest()[:16]}."+mime.split("/")[-1]
        assets[name] = blob
        text += f"\n\n![{label}]({name})"
    return text.strip(), assets

