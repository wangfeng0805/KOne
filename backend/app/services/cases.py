"""用例业务服务：增改、历史、索引同步、Qdrant 向量补算、双模式检索与相似用例。"""
import logging
import threading

from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..models import CaseHistory, TestCase
from . import llm
from .modules import module_paths, split_hierarchy, subtree_ids, sync_hierarchy_fields
from .search_index import case_text, index, text_hash

log = logging.getLogger(__name__)

_FIELDS = ["library_id", "module_id", "product", "module_name", "menu_l1", "menu_l2",
           "title", "precondition", "steps", "case_type", "stage",
           "priority", "keywords", "version", "requirement_ids", "prd_doc", "design_doc",
           "bug_ids", "status"]


def to_dict(case: TestCase, path: str = "") -> dict:
    d = {f: getattr(case, f) for f in _FIELDS}
    if not d["product"] and path:
        d["product"], d["module_name"], d["menu_l1"], d["menu_l2"] = split_hierarchy(path)
    d.update(id=case.id, module_path=path, source=case.source, zentao_id=case.zentao_id,
             owner=case.owner, reviewer=case.reviewer, revision=case.revision,
             created_at=case.created_at, updated_at=case.updated_at,
             attachments=[{"id": a.id, "kind": a.kind or "attachment", "filename": a.filename,
                           "mime": a.mime, "size": a.size, "caption": a.caption}
                          for a in case.attachments])
    return d


def brief(case: TestCase, path: str) -> dict:
    p0, p1, p2, p3 = (case.product, case.module_name, case.menu_l1, case.menu_l2)
    if not p0 and path:
        p0, p1, p2, p3 = split_hierarchy(path)
    atts = case.attachments or []
    img_cnt = sum(1 for a in atts if (a.mime or "").startswith("image/") or a.kind == "image")
    return {
        "id": case.id, "title": case.title, "module_path": path,
        "product": p0, "module_name": p1, "menu_l1": p2, "menu_l2": p3,
        "priority": case.priority, "case_type": case.case_type, "stage": case.stage,
        "version": case.version, "keywords": case.keywords,
        "requirement_ids": case.requirement_ids, "prd_doc": case.prd_doc, "design_doc": case.design_doc,
        "attachment_count": len(atts), "image_count": img_cnt,
        "status": case.status, "source": case.source,
        "owner": case.owner, "updated_at": case.updated_at,
    }


def _snapshot(case: TestCase) -> dict:
    return {f: getattr(case, f) for f in _FIELDS}


def create_case(db: Session, data: dict, user: str, source: str = "manual",
                zentao_id: str = "", reviewer: str = "", case_id: int | None = None) -> TestCase:
    lib_id = int(data.get("library_id") or 1)
    data = sync_hierarchy_fields(db, lib_id, dict(data))
    kwargs = {k: v for k, v in data.items() if k in _FIELDS}
    if case_id is not None:
        kwargs["id"] = case_id
    case = TestCase(**kwargs, source=source, owner=user, zentao_id=zentao_id, reviewer=reviewer)
    db.add(case)
    db.flush()
    db.add(CaseHistory(case_id=case.id, revision=1, snapshot=_snapshot(case),
                       changed_by=user, note="创建"))
    return case


def update_case(db: Session, case: TestCase, data: dict, user: str, note: str = "") -> TestCase:
    data = dict(data)
    if any(k in data for k in ("module_id", "product", "module_name", "menu_l1", "menu_l2")):
        # 若只传了 module_id 且未显式改 4 级文本，按新 module_id 反算 4 级文本
        if "module_id" in data and data["module_id"] != case.module_id and not any(
                data.get(k) != getattr(case, k) for k in ("product", "module_name", "menu_l1", "menu_l2") if k in data):
            for k in ("product", "module_name", "menu_l1", "menu_l2"):
                data.pop(k, None)
        data = sync_hierarchy_fields(db, case.library_id, data)
    changed = False
    for k in _FIELDS:
        if k in data and data[k] != getattr(case, k):
            setattr(case, k, data[k])
            changed = True
    if changed:
        case.revision += 1
        db.add(CaseHistory(case_id=case.id, revision=case.revision, snapshot=_snapshot(case),
                           changed_by=user, note=note or "编辑"))
    return case


def sync_index(db: Session, case_ids: list[int], embed_async: bool = True) -> None:
    """写库后调用：更新内存与 Qdrant 索引，并补算向量。"""
    if not case_ids:
        return
    paths = module_paths(db)
    batch_vecs = []
    for case in db.query(TestCase).filter(TestCase.id.in_(case_ids)):
        vec = index.upsert(case, paths.get(case.module_id, ""), sync_qdrant=False)
        if vec is not None:
            batch_vecs.append((case.id, vec))
    if batch_vecs:
        index.set_vectors_batch(batch_vecs)
    if llm.embedding_enabled():
        run_sync = not embed_async or (llm.active_embed_provider() == "local" and len(case_ids) <= 600)
        if run_sync:
            embed_cases(list(case_ids))
        else:
            threading.Thread(target=embed_cases, args=(list(case_ids),), daemon=True).start()


def embed_cases(case_ids: list[int]) -> int:
    db = SessionLocal()
    try:
        paths = module_paths(db)
        todo = []
        for case in db.query(TestCase).filter(TestCase.id.in_(case_ids)):
            text = case_text(case, paths.get(case.module_id, ""))
            h = text_hash(text)
            if case.embed_hash != h or not case.embedding:
                todo.append((case, text, h))
        done = 0
        for i in range(0, len(todo), 64):
            chunk = todo[i:i + 64]
            vecs = llm.embed([t for _, t, _ in chunk], is_query=False)
            if vecs is None:
                break
            qdrant_pairs = []
            for (case, _, h), vec in zip(chunk, vecs):
                case.embedding, case.embed_hash = vec.tobytes(), h
                qdrant_pairs.append((case.id, vec))
                done += 1
            db.commit()
            index.set_vectors_batch(qdrant_pairs)
        if done:
            log.info("Embedded %d test cases into Qdrant", done)
        return done
    finally:
        db.close()


def rebuild_index(db: Session) -> None:
    paths = module_paths(db)
    cached_pairs = []
    missing = []
    for case in db.query(TestCase).yield_per(500):
        vec = index.upsert(case, paths.get(case.module_id, ""), sync_qdrant=False)
        if vec is not None:
            cached_pairs.append((case.id, vec))
        else:
            missing.append(case.id)
    for i in range(0, len(cached_pairs), 128):
        index.set_vectors_batch(cached_pairs[i:i + 128])
    if missing and llm.embedding_enabled():
        if len(missing) <= 1000:
            embed_cases(missing)
        else:
            threading.Thread(target=embed_cases, args=(missing,), daemon=True).start()


def search(db: Session, query: str, filters: dict, top_k: int = 50, mode: str = "fuzzy") -> list[dict]:
    f = {k: v for k, v in filters.items() if k != "module_id"}
    if filters.get("module_id"):
        f["module_ids"] = set(subtree_ids(db, filters["module_id"]))
    qvec = llm.embed([query], is_query=True) if mode == "fuzzy" else None
    hits = index.search(query, f, top_k, None if qvec is None else qvec[0], mode=mode)
    if not hits:
        return []
    cases = {c.id: c for c in db.query(TestCase).filter(TestCase.id.in_([h["id"] for h in hits]))}
    paths = module_paths(db)
    out = []
    for h in hits:
        c = cases.get(h["id"])
        if c:
            item = brief(c, paths.get(c.module_id, ""))
            item.update(score=h["score"], hits=h["hits"], similarity=h["similarity"],
                        keyword_rel=h["keyword_rel"], snippet=h["snippet"],
                        steps_preview=h["snippet"])
            out.append(item)
    return out


def similar(db: Session, title: str, precondition: str, steps: list[dict],
            library_id: int | None, exclude_id: int | None = None, top_k: int = 5) -> list[dict]:
    text = "\n".join([title, precondition] + [f"{s.get('step', '')} {s.get('expected', '')}" for s in steps])
    filters = {"library_id": library_id, "status": ["active", "draft", "investigate"], "exclude_id": exclude_id}
    hits = search(db, text, filters, top_k, mode="fuzzy")
    if llm.embedding_enabled():
        return [h for h in hits if (h["similarity"] or 0) >= 0.72 or h["keyword_rel"] >= 0.85]
    return [h for h in hits if h["keyword_rel"] >= 0.6]
