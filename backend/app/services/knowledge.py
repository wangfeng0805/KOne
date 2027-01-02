"""按原文件、提取文本和向量模型版本持久化索引。仅从当前可见附件进入检索。"""
from contextlib import nullcontext
import hashlib
import logging
import threading
from pathlib import Path
from urllib.parse import unquote

import numpy as np
from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..ai_platform import data_safety
from ..models import Attachment, DocumentChunk, KnowledgeDocument, TestCase
from . import cases, credential_guard, doc_parser, llm, object_storage
from .object_response import temporary_path
from .knowledge_files import IMAGES, check_sections, chunks, visual_features, visual_similarity
from .search_index import tokenize

log = logging.getLogger(__name__)
_cache_lock = threading.Lock()


def _visible(db: Session, username: str, library_id: int | None, project=""):
    # Cloned attachments share a logical source, even with independent object keys.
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
    credential_guard.check_files([att])
    credential_guard.check_source(unquote(getattr(att, "source_url", "") or ""))
    path = Path(att.stored_path)
    object_key = getattr(att, "object_key", None)
    stat = path.stat() if not object_key and path.is_file() else None
    key = (att.stored_path, att.filename, att.caption, att.extracted_text,
           (stat.st_size, stat.st_mtime_ns) if stat else object_key, info, "v1")
    fingerprint = hashlib.sha256(repr(key).encode()).hexdigest()
    doc = db.get(KnowledgeDocument, att.id)
    if doc and doc.fingerprint == fingerprint:
        # Cached content predates current detection rules. Do not return it unchecked.
        if "仅索引了前" in (doc.warning or ""):
            raise HTTPException(409, "历史检索缓存未读全，无法核对配置")
        check_sections([(part.location, part.body) for part in sorted(doc.parts, key=lambda p: p.id)])
        return doc
    # 本地临时降级不覆盖其他模式下已建立的附件向量。
    temporary = not data_safety.cloud_enabled() and not info.get("enabled")
    if doc is None or temporary:
        doc = KnowledgeDocument(attachment_id=att.id)
        if not temporary:
            db.add(doc)
    doc.fingerprint = fingerprint
    doc.visual = None
    doc.warning = ""
    # Fetch only on a cache miss. An object-backed record must not read a
    # stale disk copy even if the original is still retained for rollback.
    source = (temporary_path(object_storage.read_attachment(att), path.suffix)
              if object_key else nullcontext(path))
    available = bool(object_key or stat)
    with source as original:
        if image:
            if available:
                doc.visual = visual_features(original).tobytes()
            raw = att.extracted_text or (doc_parser.ocr_image(str(original)) if available else "") or att.caption
            sections = [("图片文字", raw)] if raw else []
            credential_guard.check_source(sections)
            truncated = False
        else:
            sections, truncated = chunks(original, path.suffix.lower(), att.extracted_text)
    if truncated:
        raise HTTPException(409, "文档超出检索上限，未读全，无法核对配置")
    if not sections and not image:
        doc.warning = "未提取到正文，仅支持按文件名查找"
    if not available:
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
    titles = {c.id: c.title for c in db.scalars(select(TestCase).where(TestCase.id.in_(groups)))
              if not credential_guard.restricted(c)}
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
    credential_guard.check_source(q)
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
                        # Check every authorized copy before cache lookup, including partial previews.
                        credential_guard.check_transfer_files(db, group)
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
                except HTTPException as exc:
                    if exc.status_code == 503:
                        warnings.append(f"附件 #{att.id} 暂不可用，请稍后重试")
                        continue
                    if exc.status_code != 409:
                        raise
                    # Never echo a restricted file name, path or parser detail.
                    warning = "已跳过含未脱敏配置或未读全的隔离资料。请核对原件后重新上传脱敏副本。"
                    if warning not in warnings:
                        warnings.append(warning)
                except Exception:
                    log.exception("Could not index attachment %s", att.id)
                    warnings.append(f"附件 #{att.id} 无法解析")
            if related:
                _related_cases(db, related, results)
            db.commit()
    results.sort(key=lambda hit: -hit["score"])
    return {"items": results[:limit], "warnings": warnings, "total": len(results)}
