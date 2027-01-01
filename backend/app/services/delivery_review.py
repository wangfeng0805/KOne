"""Versioned delivery reviews. Only the round number goes into the shared project ledger."""
from datetime import datetime
import json

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import ForeignKey, JSON, String, UniqueConstraint, func, or_, tuple_
from sqlalchemy.orm import Mapped, Query, Session, column_property, defer, load_only, mapped_column, relationship, selectinload

from ..ai_platform.registry import roles
from ..db import Base
from ..domain.product_catalog import canonical_product
from ..models import FeaturePrdRevision, FeatureSpec, GenerationJob, Library, Profile, User
from ..models.knowledge import PrdFile
from . import design_graph, feature_prd, prd_publication, review_diff, visual_review
from .delivery import Context, Entry, Project, ProjectRequest, check, require_access


class ReviewRound(Base):
    __tablename__ = 'rd_review_rounds'
    __table_args__ = (UniqueConstraint('project_id', 'story_id', 'round_id'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey('rd_projects.id'))
    story_id: Mapped[int] = mapped_column(ForeignKey('rd_entries.id'))
    round_id: Mapped[int]
    library_id: Mapped[int] = mapped_column(ForeignKey('libraries.id', ondelete='RESTRICT'))
    status: Mapped[str] = mapped_column(String(24))
    material: Mapped[dict] = mapped_column(JSON)
    documents: Mapped[list['ReviewDocument']] = relationship(order_by='ReviewDocument.position')


class ReviewDocument(Base):
    """The referenced revision is append-only. Its display metadata is mutable, so copy that."""
    __tablename__ = 'rd_review_documents'
    review_id: Mapped[int] = mapped_column(ForeignKey('rd_review_rounds.id'), primary_key=True)
    feature_id: Mapped[int] = mapped_column(ForeignKey('feature_specs.id', ondelete='RESTRICT'),
                                             primary_key=True, index=True)
    revision_id: Mapped[int] = mapped_column(ForeignKey('feature_prd_revisions.id', ondelete='RESTRICT'),
                                              index=True)
    position: Mapped[int]
    snapshot: Mapped[dict] = mapped_column(JSON)
    # 任务列表只取送审时的产品名做权限校验，避免加载评审正文和设计快照。
    reviewed_product = column_property(snapshot['product'].as_string())


class Selection(BaseModel):
    model_config = ConfigDict(extra='forbid')
    feature_id: int = Field(strict=True, gt=0, lt=2**31)
    revision_id: int = Field(strict=True, gt=0, lt=2**31)
    expected_updated_at: datetime


def _project(db: Session, user: User, project_id: int) -> dict:
    project = db.get(Project, project_id, populate_existing=True)
    require_access(project and (user.role == 'admin' or project.settings['roles'].get(str(user.id))))
    return project.data()


def _story(db: Session, project_id: int, story_id: int, *, missing: str = '当前项目中没有这条研发需求') -> dict:
    story = db.query(Entry.fields).filter_by(id=story_id, project_id=project_id, kind='stories').scalar()
    if not story:
        raise HTTPException(404, missing)
    return dict(story, id=story_id)


def _products(project: dict) -> set[str]:
    return {canonical_product(name) for name in project['products']}


def _features(db: Session, user: User, project: dict | None = None, library_id: int = 0,
              *, for_model: bool = False) -> Query[FeatureSpec] | None:
    """Mirror the PRD reader: admin/QA or a PM's own default-library file only."""
    jobs = roles(db, user)
    from .knowledge_acl import raw_filter
    query = db.query(FeatureSpec).filter(raw_filter(FeatureSpec, user, for_model=for_model))
    if user.role != 'admin' and 'QA' not in jobs:
        if 'PM' not in jobs or library_id not in (0, 1):
            return None
        query = query.join(PrdFile).filter(PrdFile.owner_id == user.id, FeatureSpec.library_id == 1)
    if project and project['library_id']:
        query = query.filter(FeatureSpec.library_id == project['library_id'])
    if library_id:
        query = query.filter(FeatureSpec.library_id == library_id)
    return query


def _selectable(db: Session, user: User, project: dict, lid: int):
    require_access(user.role == 'admin' or '产品' in project['roles'].get(str(user.id), []))
    query = _features(db, user, project, lid)
    require_access(query is not None)
    return query


def options(db: Session, user: User, project_id: int, library_id: int) -> dict:
    project = _project(db, user, project_id)
    lid = project['library_id'] or library_id or 1
    query = _selectable(db, user, project, lid)
    check(db.get(Library, lid), '请选择有效的资料库')
    f, r = FeatureSpec, FeaturePrdRevision
    features = (query.with_entities(f.id.label('feature_id'), f.product, f.module_name, f.name,
                                    f.version, f.updated_at).order_by(f.updated_at.desc(), f.id.desc()))
    products = _products(project)
    items = {row.feature_id: dict(row._asdict(), revisions=[]) for row in features
             if canonical_product(row.product) in products}
    if items:
        published = prd_publication.published_revisions(db, items)
        for key, item in items.items():
            item['published_revision_id'] = published.get(key)
        history = (db.query(r.feature_id, r.id, r.actor, r.created_at, func.length(r.current_prd).label('chars'))
                   .filter(r.feature_id.in_(items), func.length(func.trim(r.current_prd)) > 0)
                   .order_by(r.id.desc()))
        for row in history:
            items[row.feature_id]['revisions'].append(dict(id=row.id, actor=row.actor,
                                                          created_at=row.created_at, chars=row.chars))
    return dict(library_id=lid, items=[i for i in items.values() if i['revisions']])


def _rounds(db: Session, project_id: int, *, access_only: bool = False) -> Query[ReviewRound]:
    query = db.query(ReviewRound).filter_by(project_id=project_id)
    docs = selectinload(ReviewRound.documents)
    if access_only:
        return query.options(defer(ReviewRound.material), docs.defer(ReviewDocument.snapshot))
    return query.options(docs)


def _visible(db: Session, user: User, project: dict, reviews: list[ReviewRound]) -> dict:
    return _visible_rounds(db, user, {project['id']: project}, reviews)


def _visible_rounds(db: Session, user: User, projects: dict[int, dict], reviews: list[ReviewRound]) -> dict:
    """Fail closed for mixed permitted and inaccessible sources within a round."""
    ids = {d.feature_id for row in reviews for d in row.documents}
    query = _features(db, user)
    if not ids or query is None:
        return {}
    f = FeatureSpec
    products = {pid: _products(p) for pid, p in projects.items()}
    features = {row.id: row for row in query.with_entities(f.id, f.library_id, f.product, f.updated_at)
                .filter(f.id.in_(ids))}
    allowed = {}
    for row in reviews:
        project = projects.get(row.project_id)
        if not project or project['library_id'] not in (0, row.library_id):
            continue
        # 工作稿可能已改归其他产品。送审时和当前的产品都必须仍在项目授权范围内。
        if row.documents and all(
            (feat := features.get(d.feature_id)) and feat.library_id == row.library_id
            and canonical_product(feat.product) in products[row.project_id]
            and canonical_product(d.reviewed_product or '') in products[row.project_id] for d in row.documents
        ):
            allowed[row.id] = {d.feature_id: features[d.feature_id] for d in row.documents}
    return allowed


def comparison(db: Session, user: User, project_id: int, library_id: int, feature_id: int,
               revision_id: int, story_id: int, round_id: int) -> dict:
    """A reviewer may compare only the precise attachment of a fully readable round."""
    project = _project(db, user, project_id)
    check(bool(story_id) == bool(round_id), '请同时指定研发需求和评审轮次')
    if round_id:
        _story(db, project_id, story_id)
        row = (_rounds(db, project_id, access_only=True)
               .filter_by(story_id=story_id, round_id=round_id, library_id=library_id).first())
        require_access(row and row.id in _visible(db, user, project, [row]) and any(
            d.feature_id == feature_id and d.revision_id == revision_id for d in row.documents))
        query = db.query(FeatureSpec)
    else:
        query = _selectable(db, user, project, library_id)
    f, r = FeatureSpec, FeaturePrdRevision
    feat = (query.with_entities(f.id, f.library_id, f.product, f.promoted_source_id)
            .filter(f.id == feature_id, f.library_id == library_id).first())
    products = _products(project)
    require_access(feat and canonical_product(feat.product) in products)
    baseline = prd_publication.comparison_base(db, feat, products)
    # Never select the editor's current_prd, including when a newer draft exists.
    bodies = dict(db.query(r.id, r.current_prd).filter(r.feature_id == feature_id,
                                                     r.id.in_([revision_id, baseline])).all())
    require_access(bodies.get(revision_id, '').strip())
    if not baseline:
        return dict(available=False, reason='尚未发布或生效版已撤回，暂时无法对比。')
    require_access(bodies.get(baseline))
    return review_diff.compare(db, library_id, feature_id, baseline, revision_id, bodies)


def visible_jobs(db: Session, user: User, query: Query) -> Query:
    """Filter an owner-scoped listing before loading job state, without per-job lookups."""
    from .delivery_analysis import ReviewJob

    pairs = (db.query(ReviewRound, ReviewJob.job_id)
             .join(ReviewJob, ReviewJob.review_id == ReviewRound.id)
             .join(Entry, Entry.id == ReviewRound.story_id)
             .filter(ReviewJob.actor_id == user.id, ReviewRound.status == '已通过',
                     Entry.kind == 'stories', Entry.project_id == ReviewRound.project_id)
             .options(defer(ReviewRound.material), selectinload(ReviewRound.documents).defer(ReviewDocument.snapshot))
             .all())
    ordinary = GenerationJob.state['delivery_review'].as_string().is_(None)
    if not pairs:
        return query.filter(ordinary)
    ids = {row.project_id for row, _ in pairs}
    projects = {p.id: p.data() for p in db.query(Project).filter(Project.id.in_(ids)).populate_existing()
                if user.role == 'admin' or p.settings['roles'].get(str(user.id))}
    reviews = [row for row, _ in pairs if row.project_id in projects]
    allowed = _visible_rounds(db, user, projects, reviews)
    return query.filter(or_(ordinary, GenerationJob.id.in_([jid for row, jid in pairs if row.id in allowed])))


def show_materials(db: Session, user: User, project: dict, stories: list[dict]) -> None:
    """Hydrate the three existing form fields only for readers of the entire current round."""
    active = {s['id']: s for s in stories if s.get('review_round_id')}
    if not active:
        return
    keys = [(sid, story['review_round_id']) for sid, story in active.items()]
    r = ReviewRound
    reviews = (_rounds(db, project['id'], access_only=True)
               .filter(tuple_(r.story_id, r.round_id).in_(keys)).all())
    allowed = _visible(db, user, project, reviews)
    if not allowed:
        return
    # The list needs three text values, not the approval ledger or large design snapshots.
    fields = ('prd', 'prototype', 'design')
    columns = [r.material[key].as_string() for key in fields]
    for sid, *values in db.query(r.story_id, *columns).filter(r.id.in_(allowed)):
        active[sid].update(zip(fields, values))


def history(db: Session, user: User, project_id: int, story_id: int) -> dict:
    project = _project(db, user, project_id)
    _story(db, project_id, story_id)
    r, d = ReviewRound, ReviewDocument
    # Restricted rounds expose only their status and submission metadata. Read the
    # private columns in batches *after* verifying every attachment in each round.
    headers = (_rounds(db, project_id, access_only=True).filter_by(story_id=story_id)
               .add_columns(r.material['submitted_at'].as_string(), r.material['submitted_by'].as_integer())
               .order_by(r.round_id.desc()).all())
    rows = [row for row, _, _ in headers]
    allowed = _visible(db, user, project, rows)
    materials, snapshots = {}, {}
    if allowed:
        materials = dict(db.query(r.id, r.material).filter(r.id.in_(allowed)).all())
        docs = db.query(d.review_id, d.feature_id, d.snapshot).filter(d.review_id.in_(allowed))
        snapshots = {(rid, fid): value for rid, fid, value in docs}
    ids = {fid for features in allowed.values() for fid in features}
    rev = FeaturePrdRevision
    latest = dict(db.query(rev.feature_id, func.max(rev.id)).filter(rev.feature_id.in_(ids))
                  .group_by(rev.feature_id).all()) if ids else {}
    statuses = prd_publication.statuses(db, ids, by_review=True)
    items = []
    for row, submitted_at, submitted_by in headers:
        item = dict(round_id=row.round_id, status=row.status, restricted=row.id not in allowed,
                    submitted_at=submitted_at, submitted_by=submitted_by,
                    documents=[])
        if row.id in allowed:
            item.update(materials[row.id], library_id=row.library_id)
            publications = item.pop('publications', {})
            for doc in row.documents:
                feat = allowed[row.id][doc.feature_id]
                snapshot = snapshots[row.id, doc.feature_id]
                changed = (doc.revision_id != latest.get(doc.feature_id) or
                           snapshot['updated_at'] != feat.updated_at.isoformat())
                # Private structured evidence is consumed by the approved analysis only.
                public = {k: v for k, v in snapshot.items() if not k.startswith('_')}
                pub_id = publications.get(str(doc.feature_id))
                item['documents'].append(dict(public, updated=changed, publication_status=statuses.get(pub_id)))
        items.append(item)
    return dict(items=items)


def _approved(db: Session, user: User, project_id: int, story_id: int, round_id: int,
              *, historical: bool, access_only: bool) -> ReviewRound:
    # Workers can reuse a Session across approvals and role changes. Refresh only the
    # authorization records, leaving any pending job state in the same session untouched.
    user = db.get(User, user.id, populate_existing=True, options=[load_only(User.id, User.role)])
    require_access(user)
    cached = db.identity_map.get(db.identity_key(Profile, user.id))
    if cached is not None:
        db.expire(cached)
    project = _project(db, user, project_id)
    story = _story(db, project_id, story_id)
    if not historical and story.get('review_round_id') != round_id:
        raise HTTPException(409, '评审轮次已变更，请刷新后核对当前版本')
    row = (_rounds(db, project_id, access_only=access_only).populate_existing()
           .filter_by(story_id=story_id, round_id=round_id).first())
    check(row and row.status == '已通过', '请选择产品和技术评审均已通过的 PRD 评审轮次')
    require_access(row.id in _visible(db, user, project, [row]))
    return row


def is_current_round(db: Session, project_id: int, story_id: int, round_id: int) -> bool:
    """Only the active round authorizes new work. Historical results remain readable."""
    return _story(db, project_id, story_id).get("review_round_id") == round_id


def authorize_review(db: Session, user: User, project_id: int, story_id: int, round_id: int,
                     *, historical: bool = True) -> None:
    """Recheck previous QA results without loading document bodies, design data or review notes."""
    _approved(db, user, project_id, story_id, round_id, historical=historical, access_only=True)


def approved_review(db: Session, user: User, project_id: int, story_id: int, round_id: int,
                    *, historical: bool = False) -> dict:
    """Only a current, approved round can seed a new analysis."""
    row = _approved(db, user, project_id, story_id, round_id, historical=historical, access_only=False)
    rev = FeaturePrdRevision
    versions = db.query(rev).filter(rev.id.in_([d.revision_id for d in row.documents]))
    bodies = {(r.feature_id, r.id): r.current_prd for r in versions}
    documents = []
    for d in row.documents:
        body = bodies.get((d.feature_id, d.revision_id))
        check(body, '评审引用的 PRD 正文不可用')
        documents.append(dict(d.snapshot, current_prd=body))
    return dict(row.material, project_id=project_id, story_id=story_id, round_id=round_id,
                library_id=row.library_id, documents=documents)


def _next(c: Context, story: dict, lid: int, material: dict, documents: list[ReviewDocument]) -> ReviewRound:
    # The parent project is locked/versioned by delivery.command, the unique key also guards retries.
    pid = c.p['id']
    last = c.db.query(func.max(ReviewRound.round_id)).filter_by(project_id=pid, story_id=story['id']).scalar()
    row = ReviewRound(project_id=pid, story_id=story['id'], round_id=(last or 0) + 1,
                      status='待产品评审', library_id=lid, material=material, documents=documents)
    c.db.add(row)
    c.update(story, review_round_id=row.round_id, has_review_history=True)
    return row


def _freeze_analysis(db, feat, body, designs):
    """Pin evidence with the PRD revision. Never derive edges from OCR or from the caption."""
    approved = visual_review.approved_graphs(db, feat.library_id, 'feature', feat.id, body)
    flows, candidates, warnings = [], [], []
    # Each round holds at most ten PRDs. Count serialized bytes, excluding existing notes.
    remaining = 128 * 1024
    for graph in approved:
        if not graph.get("edges"):
            continue
        data = dict(label=graph["label"],
                    nodes=[dict(id=n["id"], label=n["label"]) for n in graph["nodes"]],
                    edges=[dict(source=e["source"], target=e["target"], condition=e.get("condition", ""))
                           for e in graph["edges"]])
        size = len(json.dumps(data))
        if size > remaining:
            warnings.append("配图流程超出快照容量，部分连线未计入覆盖，请对照评审原文。")
            continue  # Never keep a partial graph that could change the meaning of a branch.
        flows.append(data)
        remaining -= size

    remaining = 32 * 1024
    if len(designs) > 10:
        warnings.append("仅核对本篇前 10 份原型快照。")
    for design in designs[:10]:
        report = design_graph.report(db, feat.library_id, image_id=design["image_id"], include_shared=False)
        if not report["version"] or report["version"] != design["version"]:
            warnings.append("部分原型没有同版交互数据，请对照本轮快照。")
            continue
        if len(report["candidates"]) > 16:
            warnings.append("每份原型仅保留前 16 项关联建议。")
        for item in report["candidates"][:16]:
            candidate = {key: item[key] for key in ("module", "kind", "reason", "source", "point")}
            candidate["source"] = f"{design['title'][:100]} · {candidate['source']}"
            size = len(json.dumps(candidate))
            if size > remaining:
                warnings.append("原型建议超出快照容量，部分关联未列出。")
                break
            candidates.append(candidate)
            remaining -= size
    if designs:
        warnings.append("原型仅核对本轮单份快照内可见的画框，不跨文件或版本推断。")
    return dict(visual_evidence=visual_review.format_notes(approved),
                _regression_snapshot=dict(flows=flows, candidates=candidates,
                                          warnings=list(dict.fromkeys(warnings))))


def submission_materials(c: ProjectRequest, *, lock: bool) -> tuple[int, str, list[tuple[FeatureSpec, int, str]]]:
    """Share validation with preflight. Only the final submission locks editable PRDs."""
    raw = c.b.get('prd_revisions', [])
    check(isinstance(raw, list) and len(raw) <= 10, '每轮最多选择 10 篇 PRD')
    prd = c.text('prd', required=not raw)
    if not raw:
        return c.p['library_id'], prd, []
    try:
        refs = [Selection.model_validate(item) for item in raw]
    except ValidationError:
        raise HTTPException(422, '请选择已保存的 PRD 正文版本并核对更新时间') from None
    lid = c.num('library_id', c.p['library_id'] or 1)
    check(lid and (not c.p['library_id'] or lid == c.p['library_id']), '请选择当前项目的资料库')
    query = _features(c.db, c.user, c.p, lid, for_model=not lock)
    require_access(query is not None)
    ids = {ref.feature_id for ref in refs}
    check(len(ids) == len(refs), '同一篇 PRD 只能选择一个版本')
    allowed = query.filter(FeatureSpec.id.in_(ids))
    features = {}
    if lock:
        require_access(allowed.with_entities(FeatureSpec.id).count() == len(ids))
    else:
        # Precheck reads only the selected revisions, never the mutable editor drafts.
        rows = allowed.options(defer(FeatureSpec.current_prd), defer(FeatureSpec.clarification_notes))
        features = {f.id: f for f in rows.populate_existing()}
        require_access(features.keys() == ids)
    check(c.db.get(Library, lid), '请选择有效的资料库')
    # Keep the submission lock order consistent with edits/deletion.
    for ref in sorted(refs, key=lambda r: r.feature_id):
        if lock:
            features[ref.feature_id] = feature_prd.feature(c.db, lid, ref.feature_id, lock=True,
                                                          expected_updated_at=ref.expected_updated_at)
        else:
            feature_prd.check_updated_at(features[ref.feature_id], ref.expected_updated_at)
    products = _products(c.p)
    require_access(all(canonical_product(f.product) in products for f in features.values()))
    published = prd_publication.published_revisions(c.db, ids)
    for ref in refs:
        prd_publication.check_version(ref.revision_id, published.get(ref.feature_id))
    rev = FeaturePrdRevision
    revisions = c.db.query(rev).filter(rev.feature_id.in_(ids), rev.id.in_([r.revision_id for r in refs]))
    bodies = {(r.feature_id, r.id): r.current_prd for r in revisions}
    selected = []
    for ref in refs:
        feat = features[ref.feature_id]
        body = bodies.get((feat.id, ref.revision_id), '')
        check(body.strip(), '请选择本篇 PRD 已保存的非空正文版本')
        selected.append((feat, ref.revision_id, body))
    return lid, prd, selected


def submit(c: Context, story: dict, prototype: str) -> None:
    lid, prd, selected = submission_materials(c, lock=True)
    if 'precheck_token' in c.b:
        # An explicit manual submission is still supported. Never accept a stale AI report.
        from . import prd_precheck
        prd_precheck.verify_submission(c, story, prototype, lid, prd, selected)
    if not selected:
        c.update(story, review_round_id=0, prd=prd, prototype=prototype)
        return
    documents = []
    for position, (feat, revision_id, body) in enumerate(selected):
        designs = feature_prd.designs(c.db, lid, feat.id, body)
        for design in designs:
            design['image_id'] = design['url'].split('?')[0].rsplit('/', 1)[1]
        snapshot = dict(**_freeze_analysis(c.db, feat, body, designs),
                        library_id=lid, feature_id=feat.id, name=feat.name, product=feat.product,
                        project=feat.project, version=feat.version, module_name=feat.module_name,
                        _design_bindings=design_graph.freeze_bindings(c.db, feat, body), revision_id=revision_id,
                        updated_at=feat.updated_at.isoformat(), designs=jsonable_encoder(designs))
        documents.append(ReviewDocument(feature_id=feat.id, revision_id=revision_id,
                                        position=position, snapshot=snapshot))
    material = {k: story[k] for k in ('title', 'description', 'criteria', 'module', 'ui', 'priority')}
    material.update(prd=prd, prototype=prototype, design='', submitted_by=c.uid,
                    submitted_at=c.now, approved_at='')
    _next(c, story, lid, material, documents)
    c.update(story, prd='', prototype='', design='')


def _current(c: Context, story: dict, *, read: bool) -> ReviewRound:
    row = _rounds(c.db, c.p['id']).filter_by(story_id=story['id'], round_id=story['review_round_id']).first()
    check(row, '没有找到当前评审轮次')
    if read:
        require_access(row.id in _visible(c.db, c.user, c.p, [row]))
    return row


def changed(c: Context, story: dict) -> None:
    if story.get('review_round_id'):
        row = _current(c, story, read=False)
        if row.status not in ('产品退回', '技术退回', '已通过'):
            row.status = '已变更'
        c.update(story, review_round_id=0)


def decide(c: Context, story: dict, status: str, passed: bool, note: str) -> None:
    row = _current(c, story, read=passed)
    check(row.status == story['status'], '当前评审阶段已变更')
    technical = c.op == 'story_tech'
    if passed and c.op == 'story_review':
        # 不同项目可能同时评审同一批 PRD。按固定顺序加锁，等待期间权限或归属可能变化，锁定后再校验。
        docs = sorted(row.documents, key=lambda d: d.feature_id)
        features = {d.feature_id: feature_prd.feature(c.db, row.library_id, d.feature_id, lock=True)
                    for d in docs}
        require_access(row.id in _visible(c.db, c.user, c.p, [row]))
        publications = prd_publication.publish_round(c.db, docs, features, c.user.username)
        row.material = dict(row.material, publications=publications)
    row.status = '已通过' if technical and passed else status
    decision = dict(by=c.uid, at=c.now, passed=passed, note=note)
    row.material = dict(row.material, **{'technical_review' if technical else 'product_review': decision},
                        approved_at=c.now if row.status == '已通过' else '')


def design(c: Context, story: dict, text: str) -> None:
    row = _current(c, story, read=True)
    check(row.status == story['status'], '当前评审阶段已变更')
    if row.status == '技术退回':
        # Preserve both the rejected design and the product decision it was based on.
        docs = [ReviewDocument(feature_id=d.feature_id, revision_id=d.revision_id,
                               position=d.position, snapshot=d.snapshot) for d in row.documents]
        material = {k: v for k, v in row.material.items() if k != 'technical_review'}
        material.update(submitted_at=c.now, submitted_by=c.uid, previous_round_id=row.round_id)
        row = _next(c, story, row.library_id, material, docs)
    row.status = '待技术评审'
    row.material = dict(row.material, design=text, designer=c.uid, designed_at=c.now)
