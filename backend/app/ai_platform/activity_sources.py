"""Resolve server-recorded evidence at read time. Never expose arbitrary citation strings."""
from hashlib import sha256
import re
from collections.abc import Iterable

from sqlalchemy import and_
from sqlalchemy.orm import Session

from ..models import ArchiveDocument, FeatureSpec
from ..models.business_rules import BusinessRule, RuleVersion

from ..models.knowledge import EnterprisePassage as Passage, EnterpriseSource as Source, KnowledgePolicy as Policy
from ..services import enterprise, knowledge_acl as acl
from .data_safety import redact
from .registry import roles

_PASSAGE = re.compile(r"ek:([1-9][0-9]{0,9}):([0-9]{1,10}):([0-9]{1,8}|summary)")
_RULE = re.compile(r"br:([1-9][0-9]{0,9}):([1-9][0-9]{0,9})")


def clean(text: str) -> str:
    """Keep only a short, single-line label, never a raw URL or a local path."""
    if not isinstance(text, str):
        return ""
    text = re.sub(r"(?:[a-z]+://|/(?:Users|home|private|var)/)\S+", "[地址]", redact(text), flags=re.I)
    return " ".join(text.split())[:160]


def describe(row: dict, usage: str = "context") -> dict:
    """Callers must check the live grant and pinned version before projecting the row."""
    key = row.get("id")
    key = key if isinstance(key, str) else ""
    passage = _PASSAGE.fullmatch(key)
    rule = _RULE.fullmatch(key)
    if passage and passage[3] == "summary":
        return dict(kind="knowledge", title="已核准的问答摘要", usage=usage)
    kind = "document"
    if passage:
        kind = "prd" if str(row.get("knowledge_type")).lower() in {
            "prd", "产品需求", "产品需求文档", "需求文档"} else "knowledge"
    if rule:
        kind = "rule"
    result = dict(kind=kind, title=clean(row.get("title")) or "未命名资料", usage=usage)
    if match := passage or rule:
        result.update(id=key, revision=int(match[2]))
    if location := clean(row.get("location")):
        result["location"] = location
    return result


def _knowledge(db: Session, user, keys: set[str], scope: str, qa_scope: dict | None) -> dict:
    learn = scope == "learn"
    filters = [Source.status == "active"]
    if qa_scope is not None:
        filters = enterprise._scope(qa_scope.get("library_id"), qa_scope.get("project"), qa_scope.get("product"),
                                    qa_scope.get("version"), True)
    if scope in ("learn", "product", "product_review"):
        filters = enterprise._scope(None, "", "", "", True, space_id="*", standard_only=learn)
    rows = db.query(Passage.id, Passage.location, Source.title, Source.revision, Source.knowledge_type,
                    Source.id.label("source_id")).join(Source).filter(
        Passage.id.in_(keys), *filters, acl.source_filter(user, learn=learn))
    found = {}
    for row in rows:
        if row.id.startswith(f"ek:{row.source_id}:{row.revision}:"):
            found[row.id] = describe(row._mapping)
    # A summary never turns into a full-document grant, even if the reader was later upgraded.
    summaries = [int(m[1]) for key in keys if (m := _PASSAGE.fullmatch(key)) and m[3] == "summary"]
    if summaries and scope in ("product", "learn"):
        permitted = db.query(Source.id, Source.revision).join(Policy).filter(
            Source.id.in_(summaries), *filters, acl.source_filter(user, learn=learn, answer=True),
            Policy.revision == Source.revision, Policy.summary != "")
        for sid, revision in permitted:
            key = f"ek:{sid}:{revision}:summary"
            if key in keys:
                found[key] = describe(dict(id=key))
    return found


def _rules(db: Session, user, keys: set[str], scope: str) -> dict:
    ids = [int(m[1]) for key in keys if (m := _RULE.fullmatch(key))]
    if not ids or scope == "learn":
        return {}
    # Product Q&A uses the deployed version. QA and PRD prechecks consult approved designs.
    head = BusinessRule.deployed if scope == "product" else BusinessRule.approved
    rows = db.query(BusinessRule.id, BusinessRule.code, RuleVersion.number, RuleVersion.title).join(
        RuleVersion, and_(RuleVersion.rule_id == BusinessRule.id, RuleVersion.number == head)).filter(
        BusinessRule.id.in_(ids), RuleVersion.allow_ai.is_(True), RuleVersion.retired_at.is_(None),
        acl.project_filter(BusinessRule, user))
    if scope in ("product", "product_review"):
        rows = rows.filter(RuleVersion.allow_product.is_(True))
    found = {}
    for row in rows:
        key = f"br:{row.id}:{row.number}"
        if key in keys:
            found[key] = describe(dict(id=key, title=row.title, location=row.code))
    return found


def _pin(*fields: str) -> str:
    return sha256("\0".join(fields).encode()).hexdigest()[:24]


def guide_pin(key: str, text: str) -> str:
    return f"guide:{key}:" + _pin(text)


def _guide(keys: list[str], *, include_text=False) -> dict:
    from ..services.operation_guide import BY_ID
    found = {}
    for key in keys:
        namespace, _, ref = key.partition(":")
        chapter = BY_ID.get(ref.partition(":")[0])
        if namespace != "guide" or not chapter:
            continue
        title = chapter["title"]
        summary = title + "\n" + chapter["summary"]
        full = "\n".join([summary, *chapter["steps"], *chapter["tips"]])
        for label, text in (("仅标题", title), ("章节摘要", summary), ("完整步骤", full)):
            if key == guide_pin(chapter["id"], text):
                found[key] = dict(kind="guide", title=title, usage="context", location=label)
                if include_text:
                    found[key]["body_text"] = text
                break
    return found


def archive_pin(doc: ArchiveDocument) -> str:
    stamp = _pin(doc.title, doc.content_hash, doc.status, doc.deprecation_note, doc.project)
    return f"archive:{doc.id}:{stamp}"


def editor_pin(doc: FeatureSpec, *, prior=False) -> str:
    # The editor may have unsaved changes. Only identify the draft, never claim a saved revision.
    origin = "prior" if prior else "editor"
    return f"{origin}:{doc.id}:" + _pin(doc.name, doc.project, doc.version, doc.updated_at.isoformat())


def _documents(db: Session, user, keys: set[str]) -> dict:
    found = {}
    ids = [int(m[1]) for key in keys if (m := re.fullmatch(r"archive:([0-9]{1,10}):[a-f0-9]{24}", key))]
    if ids:
        doc = ArchiveDocument
        rows = db.query(doc.id, doc.title, doc.content_hash, doc.status, doc.deprecation_note, doc.project).filter(
            doc.id.in_(ids), acl.raw_filter(doc, user, for_model=True))
        for row in rows:
            key = archive_pin(row)
            if key in keys:
                found[key] = dict(kind="archive", title=clean(row.title), id=row.id, usage="context")
    return found


def resolve(db: Session, username: str, refs: Iterable[str], scope: str = "qa",
            *, qa_scope: dict | None = None) -> dict[str, dict]:
    keys = {k for k in refs if isinstance(k, str)}
    user = acl.reader(db, username, product=scope in ("product", "product_review"), learn=scope == "learn")
    if not user or not keys or (qa_scope is not None and scope != "qa"):
        return {}
    passages = {k for k in keys if _PASSAGE.fullmatch(k)}
    found = _knowledge(db, user, passages, scope, qa_scope) if passages else {}
    if qa_scope is not None:
        return found  # Task-scoped rules have additional precedence and assignment checks in matrix.py.
    found.update(_rules(db, user, keys, scope))
    if scope == "qa":
        found.update(_documents(db, user, keys))
    return found


def _editor(db: Session, user, keys: Iterable[str], *, prior=False) -> dict:
    from fastapi import HTTPException
    found = {}
    origin = "prior" if prior else "editor"
    for key in keys:
        if match := re.fullmatch(origin + r":([0-9]{1,10}):[a-f0-9]{24}", key):
            fid = int(match[1])
            try:
                acl.require_model_docs(db, user, FeatureSpec, [fid])
            except HTTPException:
                continue
            row = db.query(FeatureSpec.id, FeatureSpec.name, FeatureSpec.project, FeatureSpec.version,
                           FeatureSpec.updated_at).filter(FeatureSpec.id == fid).first()
            if row and editor_pin(row, prior=prior) == key:
                found[key] = dict(kind="prd", title=clean(row.name), usage="context",
                                  location="合成前的现行稿" if prior else "编辑中的草稿")
    return found


def details(db: Session, username: str, scene: str, refs: list | tuple, *,
            run_id: str | None = None, index: int | None = None) -> dict:
    from ..services import source_reader

    # Preserve input order. Old or malformed pins are counted without displaying their contents.
    keys = list(dict.fromkeys(k for k in refs if isinstance(k, str)))
    found = {}
    if scene in ("guide.answer", "guide.image"):
        found = _guide(keys, include_text=index is not None)
    elif keys and all(k.startswith("home:") for k in keys):
        # Home uploads are ephemeral. No filename, path, or text is persisted.
        for key in keys:
            if m := re.fullmatch(r"home:(prd|design|cases):([1-9][0-9]{0,2})", key):
                label = {"prd":"PRD", "design":"设计文档", "cases":"测试用例"}[m[1]]
                found[key] = dict(kind="prd" if m[1] == "prd" else "document",
                                  title=f"本次上传的 {label}", usage="context", location=f"第 1–{m[2]} 行")
    elif scene == "product.answer" and keys and all(k.startswith("learn:") for k in keys):
        visible = resolve(db, username, [k[6:] for k in keys], "learn")
        found = {"learn:" + k: v for k, v in visible.items()}
    elif keys:
        scope = "product" if scene == "product.answer" else "qa"
        editor = any(k.startswith("editor:") for k in keys)
        if scene == "product.review" or editor:
            user = acl.actor(db, username)
            jobs = roles(db, user) if user else []
            if not user or (user.role != "admin" and "QA" not in jobs and "PM" not in jobs):
                if index is not None:
                    raise source_reader.unavailable()
                return dict(sources=[], unavailable=len(refs))
            if user.role != "admin" and "QA" not in jobs:
                scope = "product_review"
            if editor:
                found = _editor(db, user, keys)
                if not found:
                    if index is not None:
                        raise source_reader.unavailable()
                    return dict(sources=[], unavailable=len(refs))
        found.update(resolve(db, username, keys, scope))
        if scene == "kasiqa.analyze" and any(k.startswith("prior:") for k in keys):
            if user := acl.reader(db, username):
                found.update(_editor(db, user, keys, prior=True))
    # Positions in the original attempt never change when permission to a sibling is revoked.
    for position, key in enumerate(keys):
        if key not in found or not run_id:
            continue
        item = found[key]
        ref = key.removeprefix("learn:")
        if not (ref.startswith(("archive:", "prior:", "guide:", "br:")) or
                (ref.startswith("ek:") and item.get("id") == ref)):
            continue
        if index == position:
            return source_reader.reference(db, ref, item)
        item["reader"] = f"/api/platform/my-activity/{run_id}/sources/{position}"
    if index is not None:
        raise source_reader.unavailable()
    unknown = len(keys) - len(found) + sum(not isinstance(k, str) for k in refs)
    return dict(sources=[found[k] for k in keys if k in found], unavailable=unknown)
