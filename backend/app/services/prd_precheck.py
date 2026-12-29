"""Read-only preflight for an editor draft or the exact revisions selected for delivery."""
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import hmac
import json
import re

from fastapi import HTTPException
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from ..ai_platform.registry import roles
from ..config import settings
from ..models import ArchiveDocument, EnterpriseSource as Source, FeatureSpec, Space, User
from . import business_rules, delivery_intake, delivery_review, enterprise, feature_prd, prd_precheck_engine, prd_publication
from .delivery import Project, ProjectRequest, check, require_access


@dataclass
class _Input:
    token: str
    documents: list[dict]
    scopes: list[tuple[enterprise.SourceSnapshot, tuple[int, int] | None]]
    warnings: list[str]
    approved_rules: list[list[dict]]


def _scope(db, user, lid, space, product, module, project='', version='', feat=None):
    """Constrain *before* searching, including for PM spaces where empty labels mean all."""
    def labels(label):
        return and_(*enterprise._scope(lid, project, product, label, True, module=module, space_id=space),
                    Source.version.in_(['', label]))

    eligible = labels(version)
    baseline = None
    if feat and feat.promoted_source_id:
        pub = prd_publication.latest_publication(db, feat.id)
        if pub and pub.source_id == feat.promoted_source_id:
            # 新稿升到 v2 时，同一篇 PRD 的 v1 可能仍在生效。仅对这篇文档的当前发布修订
            # 放宽版本匹配，其他来源仍按原范围检索，避免把历史归档当作现行规则。
            src = db.get(Source, pub.source_id)
            if src and src.revision == pub.source_revision:
                baseline = (src.id, src.revision)
                eligible = or_(eligible, and_(Source.id == src.id, Source.revision == pub.source_revision,
                                              labels(src.version)))
    archive = ArchiveDocument
    retired = select(archive.promoted_source_id).where(
        archive.promoted_source_id.is_not(None),
        or_(archive.status != 'verified', archive.replaced_by_id.is_not(None), archive.suspect_deprecated))
    # Manual releases depend on the verified working copy. A reviewed publication
    # stays valid independently of later edits, but only at its published revision.
    linked = db.query(FeatureSpec.id).filter(FeatureSpec.promoted_source_id == Source.id).correlate(Source)
    released = linked.filter(FeatureSpec.library_id == lid, prd_publication.released_feature(db))
    from .knowledge_acl import source_filter
    filters = [
        source_filter(user), eligible, Source.library_id == lid, Source.project.in_(['', project]), Source.module.in_(['', module]),
        or_(func.lower(Source.knowledge_type).in_(['prd', '需求', '产品需求', '产品需求文档', '需求文档']),
            Source.knowledge_type.contains('规则')),
        Source.id.not_in(retired), or_(~linked.exists(), released.exists()),
    ]
    return enterprise.SourceSnapshot.read(db, filters), baseline


def _snapshot(db, user, lid, selected, *, context=None, story=None, prd='', prototype=''):
    jobs = roles(db, user)
    qa = user.role == 'admin' or 'QA' in jobs
    require_access(qa or ('PM' in jobs and lid in (0, 1)))
    space = '' if qa else db.query(Space.id).filter_by(legacy_library=lid).scalar()
    # No space bound for a product-only account must never fall back to QA access.
    match_rules = bool(lid and (qa or space))
    documents, scopes, warnings, labels_by_doc = [], [], [], []
    # Share identical scopes only inside this read. A publication may extend the
    # version filter for its own PRD, so never share that exception with a sibling.
    by_scope = {}
    identity = [user.id, user.username, lid, qa, space]
    for feat, revision, body in selected:
        label = f'{feat.name} · R{revision}' if revision else feat.name
        documents.append(dict(name=label, text=body))
        # SQLite reads UTC datetimes back without tzinfo. Compare the same instant on both stores.
        stamp = feat.updated_at
        if stamp.tzinfo:
            stamp = stamp.astimezone(timezone.utc).replace(tzinfo=None)
        identity.append((feat.id, revision, stamp.isoformat(), feat.product, feat.module_name,
                         feat.project, feat.version, feat.status))
        if match_rules:
            labels = (feat.product, feat.module_name, feat.project, feat.version)
            labels_by_doc.append(labels)
            key = (labels, feat.id if feat.promoted_source_id else None)
            if key not in by_scope:
                by_scope[key] = _scope(db, user, lid, space, *labels, feat=feat)
            scopes.append(by_scope[key])
    if story:
        identity.append((context.p['id'], context.p['revision'], story['id'], story['module'], prd, prototype))
        text = f"{story['title']}\n{story['description']}\n验收标准\n{story['criteria']}"
        if prd:
            text += '\nPRD 补充\n' + prd
        documents.append(dict(name='研发需求与验收标准', text=text))
        if not selected:
            products = delivery_review._products(context.p)
            if match_rules and len(products) == 1:
                labels_by_doc.append((next(iter(products)), story['module'], '', ''))
                scopes.append(_scope(db, user, lid, space, *labels_by_doc[-1]))
            elif not lid or len(products) != 1:
                warnings.append('未关联 PRD，无法唯一确定产品和资料库。请关联已保存的版本后重试。')
    if prototype or any(re.search(r'https?://', d['text'], re.I) for d in documents):
        warnings.append('仅核对文字，未读取外链、原型或图片内容。')

    # 即使本次没有命中，预检后新增或重新授权的规则也可能改变结论。
    # 用整个适用范围的来源修订和授权状态生成校验值，正式送审时无需在事务中再次调用模型。
    for scope, baseline in scopes:
        identity.append((baseline, scope.revisions))
    # Include the effective, authorized design in the same live checks as PRD publications.
    # The editor has no environment selector, so environment-specific rules are excluded.
    approved = []
    for i, (product, module, project, version) in enumerate(labels_by_doc):
        doc = documents[i]
        query = prd_precheck_engine.search_excerpt(doc['name'] + ' ' + doc['text'], 1500)
        if story and selected:
            query += ' ' + prd_precheck_engine.search_excerpt(documents[-1]['text'], 450)
        approved.append(business_rules.evidence(
            db, lid, query, stage='approved', audience='qa' if qa else 'product',
            product=product, module=module, project=project, version=version,
            limit=min(4, max(1, 8 // len(labels_by_doc)))))
    if any(approved):
        identity.append(approved)
    data = json.dumps([identity, documents], ensure_ascii=False, separators=(',', ':')).encode()
    token = hmac.new(settings.JWT_SECRET.encode(), b'prd-precheck-v1\0' + data, hashlib.sha256).hexdigest()
    return _Input(token, documents, scopes, warnings, approved)


def _rules(db, snapshot):
    """Give each selected document a share of the context and keep the citation scope."""
    ordered = {}
    docs = snapshot.documents
    for i, (scope, baseline) in enumerate(snapshot.scopes, 1):
        doc = docs[i - 1]
        query = prd_precheck_engine.search_excerpt(doc['name'] + ' ' + doc['text'], 1500)
        if len(docs) > len(snapshot.scopes):
            query += ' ' + prd_precheck_engine.search_excerpt(docs[-1]['text'], 450)
        limit = min(8, 12 // len(snapshot.scopes))
        hits = enterprise.ranked_passages(db, scope, query[:2000], limit)
        if baseline and not any(h['source_id'] == baseline[0] for h in hits):
            # Even a renamed PRD with entirely new vocabulary has a known, authorized baseline.
            sid, rev = baseline
            own_scope = [*scope.filters, Source.id == sid, Source.revision == rev]
            own = enterprise.ranked_passages(db, own_scope, query[:2000], 1)
            if not own:
                own = enterprise._passages(db, [f'ek:{sid}:{rev}:1'], own_scope)
            hits = (own + hits)[:limit]
        for hit in snapshot.approved_rules[i - 1] + hits:
            linked = ordered.setdefault(hit['id'], dict(hit, documents=[]))['documents']
            linked.append(i)
    covered = {i for rule in ordered.values() for i in rule['documents']}
    if covered and len(covered) < len(snapshot.scopes):
        snapshot.warnings.append('部分 PRD 未匹配到可引用的现行规则，请人工核对这些文档的业务口径。')
    if len(docs) > len(snapshot.scopes):
        # The last input contains the shared story and acceptance criteria, never another PRD.
        for rule in ordered.values():
            rule['documents'].append(len(docs))
    return list(ordered.values())


def _verify(token, current):
    if not isinstance(token, str) or not hmac.compare_digest(token.encode(), current.token.encode()):
        raise HTTPException(409, '预检材料、现行规则或权限已变化，请核对后重新预检')


def _run(db: Session, user: User, load: Callable[[User], _Input]) -> dict:
    uid, actor = user.id, user.username
    snapshot = load(user)
    rules = _rules(db, snapshot)

    def verify_live():
        db.rollback()
        fresh = db.get(User, uid, populate_existing=True)
        require_access(fresh)
        current = load(fresh)
        _verify(snapshot.token, current)
        # 缓存和检索结果可能早于最近一次授权变更。发送给模型前和向用户返回前，
        # 只有复用同一份范围快照的 PRD 才能合并核验，不同范围引用同一段时仍分别校验。
        groups = {}
        for i, (scope, _) in enumerate(current.scopes, 1):
            groups.setdefault(scope, set()).add(i)
        for scope, positions in groups.items():
            # Rule statements are freshly resolved and compared in _verify above.
            used = [r for r in rules if not r['id'].startswith('br:') and positions.intersection(r['documents'])]
            live = enterprise._passages(db, [r['id'] for r in used], scope.filters)
            if [dict(r, documents=[]) for r in live] != [dict(r, documents=[]) for r in used]:
                raise HTTPException(409, '现行规则已变化，请重新预检')

    # Retrieval can involve a local embedding call. Recheck grants before model I/O and
    # discard the response if a document changed or a source was revoked during inference.
    verify_live()
    db.rollback()
    from ..ai_platform.data_safety import local_only
    with local_only():
        result = prd_precheck_engine.analyze(actor, snapshot.documents, rules)
    verify_live()
    return dict(result, token=snapshot.token, warnings=snapshot.warnings + result['warnings'])


def editor(db: Session, user: User, feature_id: int, library_id: int, expected_updated_at: datetime) -> dict:
    def load(actor):
        query = delivery_review._features(db, actor, library_id=library_id, for_model=True)
        require_access(query is not None)
        feat = query.filter(FeatureSpec.id == feature_id, FeatureSpec.library_id == library_id).populate_existing().first()
        require_access(feat)
        feature_prd.check_updated_at(feat, expected_updated_at)
        check(feat.current_prd.strip(), '请先保存非空 PRD 正文')
        return _snapshot(db, actor, library_id, [(feat, None, feat.current_prd)])
    return _run(db, user, load)


def delivery(db: Session, user: User, body: dict) -> dict:
    def load(actor):
        p = db.get(Project, body['project_id'], populate_existing=True)
        require_access(p)
        c = ProjectRequest(db, actor, body, p)
        c.require('产品')
        story = delivery_review._story(db, p.id, c.num('id'), missing='未找到当前工作区下的关联记录')
        check(story['status'] in ('草稿', '产品退回'), '当前需求不能提交产品评审')
        prototype = delivery_intake._prototype(c)
        lid, prd, selected = delivery_review.submission_materials(c, lock=False)
        return _snapshot(db, actor, lid, selected, context=c, story=story, prd=prd, prototype=prototype)
    return _run(db, user, load)


def verify_submission(c, story, prototype, lid, prd, selected):
    current = _snapshot(c.db, c.user, lid, selected, context=c, story=story, prd=prd, prototype=prototype)
    _verify(c.b['precheck_token'], current)
