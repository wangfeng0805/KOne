"""用例业务服务：增改、历史、索引同步、Qdrant 向量补算、双模式检索与相似用例。"""
from contextlib import nullcontext
from datetime import date, datetime, time, timedelta
import logging
from fastapi import HTTPException
import threading

from sqlalchemy.orm import Session, undefer_group

from ..ai_platform import data_safety, gateway
from ..ai_platform.model_mode import current_mode, use_mode
from ..config import settings
from ..db import SessionLocal
from ..models import CaseHistory, TestCase
from . import credential_guard
from . import case_steps, expectations, llm, field_search, scope, zentao
from .modules import module_paths, split_hierarchy, subtree_ids, sync_hierarchy_fields
from .search_index import case_text, index, text_hash

log = logging.getLogger(__name__)

_FIELDS = ["library_id", "module_id", "product", "module_name", "menu_l1", "menu_l2",
           "title", "precondition", "steps", "case_type", "stage",
           "priority", "keywords", "version", "requirement_ids", "prd_doc", "design_doc",
           "bug_ids", "status", "projects", "tags", "environments"]


def prepare_documents(data, existing=None):
    if not isinstance(data, dict):
        raise HTTPException(422, "文档信息格式不正确")
    zentao.clean_document_fields(data)
    for field, label in zentao.DOCUMENT_FIELDS.items():
        if field not in data:
            continue
        if existing is not None:
            # Preserve work links stored alongside documents by older versions.
            old = zentao.split_references(**{field: getattr(existing, field)})
            if data[field] == old[field]:
                data.pop(field)
                continue
            data[field] = "；".join(filter(None, [data[field], *old["story_urls"], *old["task_urls"]]))
        if len(data.get(field, "")) > 1024:
            raise HTTPException(422, f"{label}合计不能超过 1024 个字符，请缩短名称或链接")


def activity_conditions(filters, db):
    """Use the same local calendar days as the timestamps displayed in the case table."""
    conditions = []
    if filters.get("environment"):
        conditions.append(scope.environment_condition(db, filters["environment"]))
    if filters.get("step_gap"):
        conditions.append(field_search.gap_condition(filters["step_gap"]))
    for key, column in (("created_by", TestCase.owner), ("updated_by", TestCase.updated_by)):
        if filters.get(key):
            conditions.append(column == filters[key])
    for prefix, label, column in (("created", "创建日期", TestCase.created_at),
                                  ("updated", "更新日期", TestCase.revised_at)):
        start, end = filters.get(prefix + "_from"), filters.get(prefix + "_to")
        if start and end and start > end:
            raise HTTPException(422, f"{label}的开始日期不能晚于结束日期")
        if start:
            conditions.append(column >= datetime.combine(start, time.min))
        if end and end < date.max:
            conditions.append(column < datetime.combine(end + timedelta(days=1), time.min))
    return conditions


def _activity(case):
    return dict(owner=case.owner, created_by=case.owner, updated_by=case.updated_by,
                created_at=case.created_at, updated_at=case.revised_at)


def to_dict(case: TestCase, path: str = "") -> dict:
    d = {f: getattr(case, f) for f in _FIELDS}
    d["steps"] = case_steps.read_steps(case.steps, case.id)
    d["execution_reference"] = dict(case_id=case.id, revision=case.revision,
                                    step_ids=[s["step_id"] for s in d["steps"]])
    if path:
        d["product"], d["module_name"], d["menu_l1"], d["menu_l2"] = split_hierarchy(path)
    d.update(zentao.split_references(case.prd_doc, case.design_doc))
    for att in case.attachments:
        if att.source_type in ("zentao_story", "zentao_task") and att.source_url:
            urls = d["story_urls" if att.source_type == "zentao_story" else "task_urls"]
            if att.source_url not in urls:
                urls.append(att.source_url)
    d.update(id=case.id, module_path=path, source=case.source, zentao_id=case.zentao_id,
             **_activity(case), reviewer=case.reviewer, revision=case.revision,
             attachments=[{"id": a.id, "source_type": a.source_type, "kind": a.kind or "attachment", "filename": a.filename,
                           "mime": a.mime, "size": a.size, "caption": a.caption}
                          for a in case.attachments])
    return credential_guard.display(case, d)


def brief(case: TestCase, path: str) -> dict:
    p0, p1, p2, p3 = (case.product, case.module_name, case.menu_l1, case.menu_l2)
    if path:
        p0, p1, p2, p3 = split_hierarchy(path)
    atts = case.attachments or []
    img_cnt = sum(1 for a in atts if (a.mime or "").startswith("image/") or a.kind == "image")
    return credential_guard.display(case, {
        "id": case.id, "revision": case.revision, "title": case.title, "module_path": path,
        "product": p0, "module_name": p1, "menu_l1": p2, "menu_l2": p3,
        "priority": case.priority, "case_type": case.case_type, "stage": case.stage,
        "version": case.version, "keywords": case.keywords,
        "projects": case.projects, "tags": case.tags, "environments": case.environments,
        "requirement_ids": case.requirement_ids, **zentao.split_references(case.prd_doc, case.design_doc),
        "attachment_count": len(atts), "image_count": img_cnt,
        "status": case.status, "source": case.source,
        **_activity(case),
    })


def snapshot_case(case: TestCase) -> dict:
    return {f: getattr(case, f) for f in _FIELDS}


_snapshot = snapshot_case


# 与本地编辑同一事务标记，避免早前排队或重启后的云端任务读取新内容。
_LOCAL_PENDING = "local-pending"


def create_case(db: Session, data: dict, user: str, source: str = "manual",
                zentao_id: str = "", reviewer: str = "", case_id: int | None = None, changed_by: str = "") -> TestCase:
    if data.get("status") == "deleted":
        raise HTTPException(422, "不能创建已删除的用例")
    lib_id = int(data.get("library_id") or 1)
    data = sync_hierarchy_fields(db, lib_id, dict(data))
    kwargs = {k: v for k, v in data.items() if k in _FIELDS}
    kwargs["steps"] = case_steps.prepare(kwargs.get("steps") or [])
    expectations.validate_case(kwargs.get("projects", []), kwargs.get("environments", []), kwargs["steps"])
    if case_id is not None:
        kwargs["id"] = case_id
    case = TestCase(**kwargs, source=source, owner=user, zentao_id=zentao_id, reviewer=reviewer)
    if not data_safety.cloud_enabled():
        case.embed_hash = _LOCAL_PENDING
    db.add(case)
    db.flush()
    from ..ai_platform.records import link_case
    link_case(db, case)
    db.add(CaseHistory(case_id=case.id, revision=1, snapshot=snapshot_case(case),
                       changed_by=changed_by or user, note="创建"))
    return case


def update_case(db: Session, case: TestCase, data: dict, user: str, note: str = "", *, lifecycle=False,
                directory_paths: dict[int, str] | None = None) -> TestCase:
    if not lifecycle and (case.status == "deleted" or data.get("status") == "deleted"):
        raise HTTPException(409, "请使用删除功能或从操作日志恢复用例")
    data = dict(data)
    if any(k in data for k in ("module_id", "product", "module_name", "menu_l1", "menu_l2")):
        # 若只传了 module_id 且未显式改 4 级文本，按新 module_id 反算 4 级文本
        if "module_id" in data and data["module_id"] != case.module_id and not any(
                data.get(k) != getattr(case, k) for k in ("product", "module_name", "menu_l1", "menu_l2") if k in data):
            for k in ("product", "module_name", "menu_l1", "menu_l2"):
                data.pop(k, None)
        if lifecycle and directory_paths is None and data.get("module_id") is not None:
            directory_paths = module_paths(db, case.library_id)
        data = sync_hierarchy_fields(db, case.library_id, data, paths=directory_paths)
    if "steps" in data and not lifecycle:
        previous = case_steps.read_steps(case.steps, case.id)
        data["steps"] = case_steps.prepare(data["steps"], previous)
        if data["steps"] == previous:
            data.pop("steps")
    if data.keys() & {"steps", "projects", "environments"}:
        expectations.validate_case(data.get("projects", case.projects), data.get("environments", case.environments),
                                   data.get("steps", case.steps))
    changed = False
    for k in _FIELDS:
        if k in data and data[k] != getattr(case, k):
            setattr(case, k, data[k])
            changed = True
    if changed:
        if not data_safety.cloud_enabled():
            case.embed_hash = _LOCAL_PENDING
        elif case.embed_hash == _LOCAL_PENDING:
            case.embed_hash = ""
        case.revision += 1
        from ..ai_platform.records import link_case
        link_case(db, case)
        db.add(CaseHistory(case_id=case.id, revision=case.revision, snapshot=snapshot_case(case),
                           changed_by=user, note=note or "编辑"))
        # Imports and interactive edits must advance open reviews in the same transaction.
        if case.status != "deleted":
            from .case_reviews import on_case_updated
            on_case_updated(db, case)
    return case


def _background_embeddings(case_ids: list[int]) -> None:
    mode = current_mode()
    actor = gateway.current_actor()
    network = data_safety.cloud_enabled()

    def run():
        with use_mode(mode), (nullcontext() if network else data_safety.local_only()), \
                (gateway.track(actor) if actor else nullcontext()):
            embed_cases(case_ids)

    threading.Thread(target=run, daemon=True).start()


def sync_index(db: Session, case_ids: list[int], embed_async: bool = True) -> None:
    """写库后调用：更新内存与 Qdrant 索引，并补算向量。"""
    if not case_ids:
        return
    paths = module_paths(db)
    documents = {}
    batch_vecs = []
    for case in db.query(TestCase).filter(TestCase.id.in_(case_ids)):
        if case.status == "deleted":
            index.remove(case.id)
            continue
        path = paths.get(case.module_id, "")
        entry = credential_guard.index_copy(case)
        documents[case.id] = field_search.document(entry, path)
        vec = index.upsert(entry, path, sync_qdrant=False)
        if entry is not case:
            continue
        if vec is not None:
            batch_vecs.append((case.id, vec))
        elif not data_safety.cloud_enabled():
            case.embed_hash = _LOCAL_PENDING
    field_search.refresh(db, documents)
    db.commit()
    if batch_vecs:
        index.set_vectors_batch(batch_vecs)
    if llm.embedding_enabled():
        run_sync = not embed_async or (llm.active_embed_provider() == "local" and len(case_ids) <= 600)
        if run_sync:
            embed_cases(list(case_ids))
        else:
            _background_embeddings(list(case_ids))


def embed_cases(case_ids: list[int]) -> int:
    local = not data_safety.cloud_enabled()
    if local and settings.QDRANT_URL.strip():
        return 0  # 避免将本地计算的向量留给下次启动时的外部索引
    db = SessionLocal()
    try:
        paths = module_paths(db)
        todo = []
        for case in db.query(TestCase).filter(TestCase.id.in_(case_ids)):
            if (case.status == "deleted" or (case.embed_hash == _LOCAL_PENDING and not local)
                    or credential_guard.restricted(case)):
                continue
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
                # 网络请求期间可能已切换模式并修改用例，旧回复不能覆盖新版本的索引标记。
                updated = db.query(TestCase).filter_by(
                    id=case.id, revision=case.revision, embed_hash=case.embed_hash
                ).update({"embedding": vec.tobytes(), "embed_hash": h}, synchronize_session=False)
                if not updated:
                    continue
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
    documents = {}
    cached_pairs = []
    missing = []
    for case in db.query(TestCase).filter(TestCase.status != "deleted").yield_per(500):
        path = paths.get(case.module_id, "")
        entry = credential_guard.index_copy(case)
        documents[case.id] = field_search.document(entry, path)
        vec = index.upsert(entry, path, sync_qdrant=False)
        if vec is not None:
            cached_pairs.append((case.id, vec))
        elif entry is case and case.embed_hash != _LOCAL_PENDING:
            missing.append(case.id)
        if len(documents) >= 500:
            field_search.refresh(db, documents)
            documents.clear()
    field_search.refresh(db, documents)
    db.commit()
    for i in range(0, len(cached_pairs), 128):
        index.set_vectors_batch(cached_pairs[i:i + 128])
    if missing and llm.embedding_enabled():
        if len(missing) <= 1000:
            embed_cases(missing)
        else:
            _background_embeddings(missing)


def search(db: Session, query: str, filters: dict, top_k: int = 50, mode: str = "fuzzy") -> list[dict]:
    f = {k: v for k, v in filters.items() if k != "module_id"}
    if filters.get("module_id"):
        f["module_ids"] = set(subtree_ids(db, filters["module_id"]))
    conditions = activity_conditions(f, db)
    if mode == "exact":
        q = field_search.query_cases(db, f, query, []).filter(*conditions)
        return literal_results(db, q, query, [], 0, top_k)
    requirement = f.pop("requirement_ids", None)
    if requirement:
        conditions = [*conditions, field_search.requirement_filter(db, requirement)]
    if conditions:
        # Restrict both retrieval channels before ranking so a rare match cannot
        # be crowded out by unrelated results in the top-k window.
        eligible = db.query(TestCase.id).filter(TestCase.status != "deleted", *conditions)
        if f.get("library_id"):
            eligible = eligible.filter(TestCase.library_id == f["library_id"])
        f["case_ids"] = {cid for cid, in eligible}
        if not f["case_ids"]:
            return []
    qvec = llm.embed([query], is_query=True) if mode == "fuzzy" else None
    hits = index.search(query, f, top_k, None if qvec is None else qvec[0])
    if not hits:
        return []
    query_rows = db.query(TestCase).options(undefer_group("case_activity")).filter(
        TestCase.status != "deleted", TestCase.id.in_([h["id"] for h in hits]), *conditions)
    cases = {c.id: c for c in scope.apply_filters(query_rows, f.get("project"), f.get("customer"), f.get("tags"))}
    paths = module_paths(db)
    out = []
    for h in hits:
        c = cases.get(h["id"])
        if c and not credential_guard.restricted(c):
            item = brief(c, paths.get(c.module_id, ""))
            item.update(score=h["score"], hits=h["hits"], similarity=h["similarity"],
                        keyword_rel=h["keyword_rel"], snippet=h["snippet"],
                        steps_preview=h["snippet"])
            out.append(item)
    return out


def literal_query(db, body, filters):
    if filters.get("module_id"):
        filters["module_ids"] = subtree_ids(db, filters["module_id"])
    return field_search.query_cases(db, filters, body.query, body.rules).filter(*activity_conditions(filters, db))


def literal_results(db, q, query, rules, offset, limit):
    paths = module_paths(db)
    results = []
    terms = query.lower().split()
    for c in q.options(undefer_group("case_activity")).offset(offset).limit(limit):
        path = paths.get(c.module_id, "")
        row = brief(c, path)
        if rules:
            hits = list(dict.fromkeys(r.field for r in rules))
        elif query.startswith('#'):
            hits = ['id']
        else:
            hits = list(dict.fromkeys(k for k,val in field_search.fields(c,path)
                        if val and k not in ('priority','case_type','version') and any(t in val.lower() for t in terms)))
        if credential_guard.restricted(c):
            row.update(score=1.0, hits=hits, similarity=None, keyword_rel=1.0,
                       snippet="配置资料已隔离", steps_preview="配置资料已隔离")
            results.append(row)
            continue
        lines = [c.precondition] + [f"{i}. {s.get('step','')} → {s.get('expected','')}" for i,s in enumerate(c.steps or [],1)]
        words = [r.value.lower() for r in rules if r.op in ('eq','contains')] or terms
        lines = [line for line in lines if line]
        lines.sort(key=lambda line: -sum(w in line.lower() for w in words))
        snippet = ' ｜ '.join(lines[:2])[:180]
        row.update(score=1.0, hits=hits, similarity=None, keyword_rel=1.0,
                   snippet=snippet, steps_preview=snippet)
        results.append(row)
    return results
