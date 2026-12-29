"""Live authorization predicates shared by search, rehydration, reading and model calls."""
import re

from fastapi import HTTPException
from sqlalchemy import and_, event, exists, false, or_, select, true
from sqlalchemy.orm import Session, with_loader_criteria

from ..models import User
from ..models.business_rules import BusinessRule
from ..models.knowledge import (ArchiveDocument, ArchivePolicyBinding as Binding, EnterpriseSource as Source, FeatureSpec,
                                FeatureSpecDocument, KnowledgeGrant as Grant, KnowledgePolicy as Policy, PrdFile)


def actor(db, username):
    return db.query(User).filter_by(username=username).populate_existing().first()


def reader(db, username, *, product=False, learn=False):
    """Resolve the current role even when a previously authorized job resumes in a worker."""
    from ..ai_platform.registry import AGENTS, JOBS
    from ..models import Profile
    user = actor(db, username) if username else None
    if user and user.role != "admin":
        roles = JOBS if learn else AGENTS["product" if product else "kasiqa"].jobs
        profile = db.get(Profile, user.id, populate_existing=True)
        if not profile or not isinstance(profile.jobs, list) or not any(job in roles for job in profile.jobs):
            return None
    return user


def project_filter(entity, user, *, answer=False, confidential=False):
    if not user:
        return false()
    if user.role == "admin":
        return true()
    match = select(Grant.user_id).where(
        Grant.library_id == entity.library_id, Grant.project == entity.project, Grant.user_id == user.id,
        Grant.access.in_(["answer", "read"] if answer else ["read"]),
    ).correlate(entity)
    if confidential:
        return exists(match.where(Grant.confidential.is_(True)))
    return or_(entity.project == "", exists(match))


def _policy(*filters):
    return exists(select(Policy.source_id).where(Policy.source_id == Source.id, *filters).correlate(Source))


def source_filter(user, *, for_model=True, learn=False, answer=False):
    if not user:
        return false()
    gates = []
    if learn:
        gates.extend([Source.project == "", _policy(Policy.level == "public", Policy.revision == Source.revision)])
    if for_model:
        gates.extend([Source.allow_ai.is_(True), ~_policy(Policy.level == "restricted")])
    if user.role != "admin" or learn:
        # A legacy source can have a blank project despite a project-bound origin.
        # Check the origin independently of the request's filtered archive views.
        for model in (ArchiveDocument, FeatureSpec):
            origin = model.__table__.alias()
            allowed = exists(select(Grant.user_id).where(
                Grant.library_id == origin.c.library_id, Grant.project == origin.c.project,
                Grant.user_id == user.id, Grant.access.in_(["answer", "read"] if answer else ["read"]),
            ).correlate(origin))
            gates.append(~exists(select(origin.c.id).where(
                origin.c.promoted_source_id == Source.id, origin.c.project != "",
                true() if learn else ~allowed,
            ).correlate(Source)))
        gates.extend([project_filter(Source, user, answer=answer), ~_policy(Policy.level == "restricted"),
                      or_(~_policy(Policy.level == "confidential"),
                          project_filter(Source, user, answer=answer, confidential=True))])
        if not answer:
            gates.append(~_policy(Policy.allow_original.is_(False)))
    return and_(true(), *gates)


def raw_filter(entity, user, *, for_model=False):
    """A promoted source constrains its original and PRD derivatives as well."""
    authorized = select(Source.id).correlate(None).where(source_filter(user, for_model=for_model))
    gates = [project_filter(entity, user),
             or_(entity.promoted_source_id.is_(None), entity.promoted_source_id.in_(authorized))]
    if entity is ArchiveDocument:
        gates.append(~exists(select(Binding.archive_id).correlate(ArchiveDocument).where(
            Binding.archive_id == ArchiveDocument.id, Binding.source_id.not_in(authorized))))
    if entity is FeatureSpec:
        linked = select(ArchiveDocument.id).correlate(None).where(raw_filter(ArchiveDocument, user, for_model=for_model))
        gates += [~exists(select(PrdFile.feature_id).correlate(FeatureSpec).where(
                      PrdFile.feature_id == FeatureSpec.id, PrdFile.archive_id.is_not(None),
                      PrdFile.archive_id.not_in(linked))),
                  ~exists(select(FeatureSpecDocument.feature_id).correlate(FeatureSpec).where(
                      FeatureSpecDocument.feature_id == FeatureSpec.id, FeatureSpecDocument.archive_doc_id.not_in(linked)))]
    return and_(*gates)


def protect_session(db, user):
    """Apply access checks to all ORM reads in this request, including aggregations and nested views."""
    db.info["knowledge_actor"] = user
    db.info["knowledge_filters"] = () if user.role == "admin" else (
        with_loader_criteria(ArchiveDocument, raw_filter(ArchiveDocument, user), include_aliases=True),
        with_loader_criteria(FeatureSpec, raw_filter(FeatureSpec, user), include_aliases=True),
        with_loader_criteria(BusinessRule, project_filter(BusinessRule, user), include_aliases=True),
    )


@event.listens_for(Session, "do_orm_execute")
def _protect_reads(execution):
    filters = execution.session.info.get("knowledge_filters")
    if filters and execution.is_select and not execution.is_column_load:
        execution.statement = execution.statement.options(*filters)


def require_project(db, user, library_id, project):
    if not user or (user.role != "admin" and (project or "").strip() and not db.query(Grant).filter_by(
            user_id=user.id, library_id=library_id, project=project.strip(), access="read").first()):
        from .ai_safety import record_event
        record_event(user.username if user else "", "knowledge", "denied", "permission")
        raise HTTPException(403, "没有该项目的知识访问权限")


def cloud_permitted(db, citations, *, username, scope):
    """Fail closed on stale references and on raw, draft or unreviewed evidence."""
    from ..models.knowledge import EnterprisePassage
    if not citations or not username or scope not in {"qa", "product", "learn"}:
        return False
    keys = set(citations)
    if any(not isinstance(k, str) or not re.fullmatch(r"ek:\d{1,18}:\d{1,18}:\d{1,8}", k) for k in keys):
        return False
    # Revoking a product grant must stop retries even for a user who is also QA.
    learn = scope == "learn"
    user = reader(db, username, product=scope == "product", learn=learn)
    if not user:
        return False
    filters = [source_filter(user, learn=learn)]
    if scope in {"product", "learn"}:
        from . import enterprise
        filters.extend(enterprise._scope(None, "", "", "", True, space_id="*", standard_only=learn))
    rows = db.query(EnterprisePassage.id, Source.revision).join(Source).join(Policy).filter(
        *filters,
        EnterprisePassage.id.in_(keys), Source.status == "active", Source.allow_ai.is_(True),
        Policy.revision == Source.revision, Policy.allow_cloud.is_(True), Policy.level.in_(["public", "internal"]),
    ).all()
    return len(rows) == len(keys) and all(int(key.split(":")[2]) == revision for key, revision in rows)


def approved_answers(db, user, query, *, project="", product="", version="", **kwargs):
    """Q&A-only readers never search, rank or send original text, URLs or locations."""
    from . import enterprise
    scope = enterprise._scope(None, project, product, version, True, **kwargs)
    learn = kwargs.get("standard_only", False)
    rows = db.query(Source.id, Source.revision, Source.product, Source.module, Source.version,
                    Source.project, Policy.summary).join(Policy).filter(
        *scope, source_filter(user, learn=learn, answer=True), ~source_filter(user, learn=learn),
        Policy.revision == Source.revision, Policy.summary != "",
    ).order_by(Source.id)
    terms = set(re.findall(r"(?=([\u4e00-\u9fff]{2}|[a-z0-9]{2,}))", query.lower()))
    ranked = sorted(((sum(t in r.summary.lower() for t in terms), r) for r in rows),
                    key=lambda pair: -pair[0])
    return [dict(id=f"ek:{r.id}:{r.revision}:summary", title="已核准的问答摘要", project=r.project,
                 product=r.product, version=r.version, module=r.module, text=r.summary, summary_only=True)
            for score, r in ranked[:5] if score]


def require_relabel(db, user, entity, library_id, item_id, project):
    if project is None or user.role == "admin":
        return
    current = db.query(entity.project).filter_by(library_id=library_id, id=item_id).first()
    if not current:
        raise HTTPException(404, "找不到此文档")
    if current.project != project.strip():
        raise HTTPException(403, "变更知识所属项目需要管理员权限")


def require_model_docs(db, user, entity, ids):
    """Long-running analysis must check current role and ownership as well as document policy."""
    if not ids:
        return
    from ..models import Profile
    user = db.get(User, user.id, populate_existing=True) if user else None
    query = db.query(entity.id).filter(entity.id.in_(ids), raw_filter(entity, user, for_model=True))
    if user and user.role != "admin":
        profile = db.get(Profile, user.id, populate_existing=True)
        roles = set(profile.jobs) if profile else set()
        if "QA" not in roles:
            if entity is FeatureSpec and "PM" in roles:
                query = query.join(PrdFile).filter(PrdFile.owner_id == user.id, FeatureSpec.library_id == 1)
            else:
                query = query.filter(false())
    if not user or query.count() != len(set(ids)):
        raise HTTPException(403, "部分文档不允许用于模型分析，请检查项目和文档授权")


def pin_archive_policy(db, source_id):
    """Index removal must not silently reset protected archives to ordinary internal access."""
    ids = db.query(ArchiveDocument.id).filter(ArchiveDocument.promoted_source_id == source_id,
        ArchiveDocument.id.not_in(select(Binding.archive_id).where(Binding.source_id == source_id)))
    for archive_id, in ids:
        db.add(Binding(archive_id=archive_id, source_id=source_id))
