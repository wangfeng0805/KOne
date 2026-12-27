"""Publish immutable product review evidence inside the delivery command transaction."""
from datetime import datetime
from hashlib import sha256

from fastapi import HTTPException
from sqlalchemy import DateTime, ForeignKey, Index, func
from sqlalchemy.orm import Mapped, Session, mapped_column

from ..ai_platform.spaces import bind
from ..db import Base
from ..domain.product_catalog import canonical_product
from ..domain.errors import SourceError
from ..models import ArchiveDocument, EnterpriseSource, FeaturePrdRevision, FeatureSpec
from . import archive_knowledge, design_graph, enterprise, feature_prd
from .audit import record


class PrdPublication(Base):
    """保留正文修订与评审快照的关联。历次发布可回查，同一篇 PRD 只维护一个可检索的知识来源。"""
    __tablename__ = 'prd_publications'
    __table_args__ = (Index('ix_prd_publication_feature', 'feature_id', 'id'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    feature_id: Mapped[int] = mapped_column(ForeignKey('feature_specs.id', ondelete='RESTRICT'))
    revision_id: Mapped[int] = mapped_column(ForeignKey('feature_prd_revisions.id', ondelete='RESTRICT'))
    review_id: Mapped[int] = mapped_column(ForeignKey('rd_review_rounds.id', ondelete='RESTRICT'))
    source_id: Mapped[int] = mapped_column(ForeignKey('enterprise_sources.id', ondelete='RESTRICT'))
    source_revision: Mapped[int]
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


def latest_publication(db: Session, feature_id: int):
    return (db.query(PrdPublication).filter_by(feature_id=feature_id)
            .order_by(PrdPublication.id.desc()).first())


def published_revisions(db, ids):
    p = PrdPublication
    return dict(db.query(p.feature_id, func.max(p.revision_id)).filter(p.feature_id.in_(ids))
                .group_by(p.feature_id).all()) if ids else {}


def check_version(revision_id, published):
    if published and revision_id < published:
        raise HTTPException(409, f'正文 R{revision_id} 早于已发布的 R{published}，请退回并重新选择版本')


def _status(publication, source):
    if not source or source.status != 'active' or source.revision != publication.source_revision:
        return 'revoked'
    return 'current' if source.allow_ai else 'restricted'


def comparison_base(db, feat, products):
    """Document readers may compare a published PRD even if AI retrieval is disabled."""
    pub = latest_publication(db, feat.id)
    if not pub:
        return None
    source = EnterpriseSource
    src = (db.query(source.id, source.library_id, source.url, source.product, source.status,
                    source.revision, source.allow_ai).filter(source.id == pub.source_id).first())
    if _status(pub, src) == 'revoked':
        return None
    if (feat.promoted_source_id != src.id or src.library_id != feat.library_id
            or src.url != canonical(feat) or canonical_product(src.product) not in products):
        raise HTTPException(403, '生效版不在本项目可访问的文档范围内')
    return pub.revision_id


def summary(db, feat):
    pub = latest_publication(db, feat.id)
    if pub:
        return dict(revision_id=pub.revision_id, published_at=pub.published_at,
                    status=_status(pub, db.get(EnterpriseSource, pub.source_id)))


def statuses(db, ids, *, by_review=False):
    """Only called for authorized documents. Re-check revocation on every read."""
    if not ids:
        return {}
    p = PrdPublication
    rows = (db.query(p, EnterpriseSource).join(EnterpriseSource, EnterpriseSource.id == p.source_id)
            .filter(p.feature_id.in_(ids)).order_by(p.id.desc()))
    seen, result = set(), {}
    for pub, source in rows:
        key = pub.id if by_review else pub.revision_id
        result.setdefault(key, 'archived' if pub.feature_id in seen else _status(pub, source))
        seen.add(pub.feature_id)
    return result


def canonical(feat):
    return f'https://www.yuque.com/feature-spec/lib-{feat.library_id}/f-{feat.id}'


def source_for(db, feat):
    """The same feature lock protects both manual sync and automatic publication."""
    query = (db.query(EnterpriseSource).filter_by(library_id=feat.library_id, url=canonical(feat))
             .populate_existing().with_for_update())
    src = query.first()
    if ((src.id if src else None) != feat.promoted_source_id
            or (src and db.query(ArchiveDocument.id).filter_by(promoted_source_id=src.id).first())):
        raise HTTPException(409, 'PRD 知识来源与文档不一致，请管理员核对后重试')
    return src


def _payload(db, doc):
    # 送审后编辑器仍可保存草稿，发布和恢复授权都只能读取本轮锁定的正文及图文说明。
    body = (db.query(FeaturePrdRevision.current_prd)
            .filter_by(feature_id=doc.feature_id, id=doc.revision_id).scalar())
    snap = doc.snapshot
    if not body or not body.strip() or 'project' not in snap:
        raise HTTPException(409, '送审正文或适用范围不完整，请退回后重新关联 PRD 版本')
    title = ' · '.join(filter(None, (snap['product'], snap['module_name'], snap['name'])))[:256]
    text = (feature_prd.for_ai(body.strip()) + '\n\n' + snap.get('visual_evidence', '')).strip()
    return title, text


def _write(db, feat, doc, src, actor, title, text):
    snap = doc.snapshot
    src.product, src.module = snap['product'], snap['module_name']
    src.project, src.version = snap['project'], snap['version']
    src.knowledge_type = 'PRD'
    src.space_id = bind(db, feat.library_id).id
    try:
        # Equal prose can still describe a different revision or design snapshot.
        result = enterprise.promote_text(db, src, title, text, actor, refresh=True)
    except SourceError as exc:
        raise HTTPException(422, f'PRD R{doc.revision_id} 同步失败，本轮未发布。{exc}') from exc
    design_graph.publish_feature(db, feat, src, frozen=snap.get('_design_bindings', {}))
    feat.promoted_source_id = src.id
    return result


def _publish(db, feat, doc, actor):
    snap = doc.snapshot
    if feat.status == 'deprecated':
        raise HTTPException(409, '该 PRD 已废弃，请退回并重新选择')
    previous = latest_publication(db, feat.id)
    check_version(doc.revision_id, previous and previous.revision_id)
    title, text = _payload(db, doc)
    src = source_for(db, feat)
    if previous and (not src or src.id != previous.source_id):
        raise HTTPException(409, '原发布来源已变化，请管理员核对')
    if src is None:
        src = EnterpriseSource(library_id=feat.library_id, source='yuque', url=canonical(feat),
                               folder='产品评审 PRD', allow_ai=True, allow_product=False, status='pending')
    elif src.status != 'active' or (previous and previous.source_revision != src.revision):
        raise HTTPException(409, '该 PRD 的 AI 知识库授权已撤回或发生变化，请管理员核对并恢复授权后重试')
    if previous and previous.revision_id == doc.revision_id:
        # The same saved text can be submitted with different scope or UI evidence.
        from .delivery_review import ReviewDocument
        original = db.get(ReviewDocument, (previous.review_id, feat.id)).snapshot
        if (src.fingerprint == sha256((title + '\n' + text).encode()).hexdigest()
                and all(original.get(k) == snap.get(k) for k in
                        ('product', 'module_name', 'project', 'version', 'name', '_design_bindings', '_regression_snapshot'))):
            # 相同内容复用索引，但须记住最新轮次，防止更早送审的另一套适用范围随后覆盖它。
            previous.review_id = max(previous.review_id, doc.review_id)
            return previous.id
        if previous.review_id > doc.review_id:
            raise HTTPException(409, '此版本已通过更新的评审，请退回并核对适用范围及设计稿')
    _write(db, feat, doc, src, actor, title, text)
    archive_knowledge.retire_prd_origin(db, feat, actor)
    pub = PrdPublication(feature_id=feat.id, revision_id=doc.revision_id, review_id=doc.review_id,
                         source_id=src.id, source_revision=src.revision, published_at=src.checked_at)
    db.add(pub)
    record(db, actor, '产品评审发布 PRD', f'PRD #{feat.id} · R{doc.revision_id}',
           f'评审 #{doc.review_id} · 知识来源 #{src.id} · R{src.revision}')
    db.flush()
    return pub.id


def publish_round(db, docs, features, actor):
    """由研发评审统一提交事务。任一篇失败时，评审结果、索引替换和原归档撤回一起回滚。"""
    return {str(d.feature_id): _publish(db, features[d.feature_id], d, actor) for d in docs}


def restore(db, feat, pub, src, actor, allow_ai, allow_product):
    """Admin reauthorization reloads the frozen review, even if the editor now holds another draft."""
    from .delivery_review import ReviewDocument
    if not src or src.id != pub.source_id or (src.status == 'active' and src.allow_ai):
        raise HTTPException(409, '该 PRD 由产品评审自动发布，请提交新版本评审')
    if not allow_ai:
        raise HTTPException(422, '恢复评审版授权需要允许小卡引用')
    doc = db.get(ReviewDocument, (pub.review_id, feat.id))
    if not doc or doc.revision_id != pub.revision_id:
        raise HTTPException(409, '评审版本不一致，请核对发布记录')
    src.allow_ai, src.allow_product = True, allow_product
    result = _write(db, feat, doc, src, actor, *_payload(db, doc))
    pub.source_revision = src.revision
    record(db, actor, '恢复 PRD 评审版授权', f'PRD #{feat.id} · R{pub.revision_id}',
           f'知识来源 #{src.id} · R{src.revision} · allow_product={allow_product}')
    return result


def released_feature(db):
    """For scoped source queries, only manual releases depend on a verified working copy."""
    p = PrdPublication
    releases = db.query(p.id).filter(p.feature_id == FeatureSpec.id).correlate(FeatureSpec, EnterpriseSource)
    current = releases.filter(p.source_id == EnterpriseSource.id,
                              p.source_revision == EnterpriseSource.revision).exists()
    return ((FeatureSpec.promoted_source_id == EnterpriseSource.id)
            & ((current & (FeatureSpec.status != 'deprecated'))
               | (~releases.exists() & (FeatureSpec.status == 'verified'))))
