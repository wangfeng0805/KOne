"""按原文件、提取文本和向量模型版本持久化索引。仅从当前可见附件进入检索。"""
import hashlib
import logging
import threading
from pathlib import Path

import numpy as np
from sqlalchemy import ForeignKey, LargeBinary, String, Text, or_, select
from sqlalchemy.orm import Mapped, Session, mapped_column, relationship

from ..ai_platform.model_mode import current_mode
from ..db import Base
from ..models import Attachment, TestCase
from . import cases, doc_parser, llm
from .knowledge_files import IMAGES, chunks, visual_features, visual_similarity
from .search_index import tokenize

log = logging.getLogger(__name__)
_cache_lock = threading.Lock()


class KnowledgeDocument(Base):
    __tablename__ = "knowledge_documents"
    attachment_id: Mapped[int] = mapped_column(ForeignKey("attachments.id", ondelete="CASCADE"), primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64))
    visual: Mapped[bytes | None] = mapped_column(LargeBinary)
    warning: Mapped[str] = mapped_column(Text, default="")
    parts: Mapped[list["DocumentChunk"]] = relationship(cascade="all, delete-orphan", lazy="selectin")


class DocumentChunk(Base):
    __tablename__ = "document_chunks"
    id: Mapped[int] = mapped_column(primary_key=True)
    attachment_id: Mapped[int] = mapped_column(
        ForeignKey("knowledge_documents.attachment_id", ondelete="CASCADE"), index=True)
    location: Mapped[str] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)
    embedding: Mapped[bytes | None] = mapped_column(LargeBinary)


def _visible(db: Session, username: str, library_id: int | None, project=""):
    # An attachment cloned on acceptance shares a file with all derived cases.
    shared = TestCase.status.notin_(["deprecated", "deleted"])
    if library_id:
        shared &= TestCase.library_id == library_id
    if project:
        from .scope import apply_filters
        shared &= TestCase.id.in_(apply_filters(db.query(TestCase.id),project).statement)
    mine = (Attachment.case_id.is_(None)) & (Attachment.uploaded_by == username)
    query = (select(Attachment).outerjoin(TestCase, TestCase.id == Attachment.case_id)
             .where(or_(shared, mine)).order_by(Attachment.case_id.is_(None), Attachment.id))
    files = {}
    for att in db.scalars(query):
        files.setdefault(att.stored_path, []).append(att)
    return files.values()


def _index_document(db, att, image, info):
    path = Path(att.stored_path)
    stat = path.stat() if path.is_file() else None
    key = (att.stored_path, att.filename, att.caption, att.extracted_text,
           (stat.st_size, stat.st_mtime_ns) if stat else None, info, "v1")
    fingerprint = hashlib.sha256(repr(key).encode()).hexdigest()
    doc = db.get(KnowledgeDocument, att.id)
    if doc and doc.fingerprint == fingerprint:
        return doc
    # 本地临时降级不覆盖其他模式下已建立的附件向量。
    temporary = current_mode() == "local" and not info.get("enabled")
    if doc is None or temporary:
        doc = KnowledgeDocument(attachment_id=att.id)
        if not temporary:
            db.add(doc)
    doc.fingerprint = fingerprint
    doc.visual = None
    doc.warning = ""
    if image:
        if stat:
            doc.visual = visual_features(path).tobytes()
        raw = att.extracted_text or (doc_parser.ocr_image(str(path)) if stat else "") or att.caption
        sections = [("图片文字", raw)] if raw else []
        truncated = False
    else:
        sections, truncated = chunks(path, path.suffix.lower(), att.extracted_text)
    if truncated:
        doc.warning = "文件较长，仅索引了前 4096 个片段"
    if not sections and not image:
        doc.warning = "未提取到正文，仅支持按文件名查找"
    if not stat:
        doc.warning = "原文件缺失，仅能检索已保存文字"
    doc.parts = [DocumentChunk(location=label, body=text) for label, text in sections]
    if info.get("enabled"):
        for start in range(0, len(doc.parts), 64):
            group = doc.parts[start:start + 64]
            vectors = llm.embed([f"{part.location}\n{part.body}" for part in group])
            if vectors is None:
                doc.warning = "暂时只能按关键词检索"
                doc.fingerprint = ""  # retry failed embeddings at next search
                break
            for part, vector in zip(group, vectors):
                part.embedding = vector.astype(np.float32).tobytes()
    if not temporary:
        db.flush()
    return doc


def _excerpt(body, terms):
    lower = body.lower()
    pos = min((lower.index(t) for t in terms if t in lower), default=0)
    start = max(0, pos - 48)
    return ("…" if start else "") + body[start:start + 190]


def _text_hit(query, terms, query_vec, part):
    haystack = (part.location + "\n" + part.body).lower()
    exact = bool(query and query in haystack)
    lexical = len([term for term in terms if term in haystack]) / max(len(terms), 1)
    score = 1.0 if exact else (.25 + .55 * lexical if lexical else 0.)
    if query_vec is not None and part.embedding:
        vec = np.frombuffer(part.embedding, dtype=np.float32)
        if vec.shape == query_vec.shape:
            semantic = float(vec @ query_vec)
            if semantic >= .58:
                score = max(score, .9 * semantic + .1 * lexical)
    return min(score, 1.)


def _best_hit(att, doc, image, query, terms, query_vec, visual):
    title_match = query and query in att.filename.lower()
    score = .95 if title_match else 0.
    location = "文件名"
    snippet = att.caption or att.filename
    for part in doc.parts:
        candidate = _text_hit(query, terms, query_vec, part)
        if candidate > score:
            score, location, snippet = candidate, part.location, _excerpt(part.body, [query, *terms])
    if image and visual is not None and doc.visual:
        similarity = visual_similarity(visual, np.frombuffer(doc.visual, dtype=np.float32))
        if similarity >= .25 and similarity >= score:
            location = "界面布局与颜色"
            score = similarity
        elif score:
            # Pages often share the same toolbar text. Use layout to break OCR ties.
            score = .65 * score + .35 * similarity
    if not score:
        return None
    return dict(kind="image" if image else "document", title=att.filename, snippet=snippet,
                location=location, case_id=att.case_id, attachment_id=att.id,
                source_url=att.source_url, score=round(score, 4))


def _related_cases(db, groups, results):
    """A single PRD or page image may be referenced by many cases."""
    titles = dict(db.execute(select(TestCase.id, TestCase.title).where(TestCase.id.in_(groups))).all())
    by_id = {item["case_id"]: item for item in results if item["kind"] == "case"}
    for case_id, hit in groups.items():
        if case_id not in titles:
            continue
        result = dict(hit, kind="case", case_id=case_id, title=titles[case_id],
                      location=f'{hit["title"]} · {hit["location"]}')
        previous = by_id.get(case_id)
        if previous is None:
            results.append(result)
        elif previous["score"] < hit["score"]:
            previous.update(result)


def search(db, username, q, visual, kind, library_id, limit, project=""):
    results, warnings = [], []
    if q and kind in ("all", "case"):
        filters = {"project":project, "status": ["active", "draft", "investigate"], "library_id": library_id}
        for hit in cases.search(db, q, filters, top_k=limit):
            score = max(hit["similarity"] or 0, .8 * hit["keyword_rel"])
            if "id" in hit["hits"] or q.lower() in hit["title"].lower():
                score = 1.
            results.append(dict(kind="case", title=hit["title"], snippet=hit["snippet"],
                                score=round(min(score, 1.), 4), case_id=hit["id"], attachment_id=None,
                                location=hit["module_path"], source_url=""))
    if kind != "case" or visual is not None:
        related = {}
        info = llm.embed_info()
        query = q.lower()
        terms = set(tokenize(query))
        qvec = llm.embed([q], is_query=True) if q and info.get("enabled") else None
        # Local Qdrant runs in one process. Serialize cold builds until commit so that
        # concurrent first searches cannot insert two rows with the same attachment ID.
        with _cache_lock:
            for group in _visible(db, username, library_id,project):
                att = group[0]
                image = att.mime.startswith("image/") or Path(att.stored_path).suffix.lower() in IMAGES
                if kind != "all" and image != (kind in ("image", "case")):
                    continue
                try:
                    with db.begin_nested():
                        doc = _index_document(db, att, image, info)
                        hit = _best_hit(att, doc, image, query, terms, None if qvec is None else qvec[0], visual)
                        if hit and kind != "case":
                            results.append(hit)
                        if hit and visual is not None and image and kind in ("all", "case"):
                            for linked in group:
                                cid = linked.case_id
                                if cid and (cid not in related or related[cid]["score"] < hit["score"]):
                                    related[cid] = dict(hit, attachment_id=linked.id)
                        if doc.warning:
                            warnings.append(f"{att.filename}：{doc.warning}")
                except Exception:
                    log.exception("Could not index attachment %s", att.id)
                    warnings.append(f"{att.filename}：文件无法解析")
            if related:
                _related_cases(db, related, results)
            db.commit()
    results.sort(key=lambda hit: -hit["score"])
    return {"items": results[:limit], "warnings": warnings, "total": len(results)}
