"""Bridge one approved delivery round to a private, resumable QA matrix."""
import re

from fastapi import HTTPException
from sqlalchemy import ForeignKey
from sqlalchemy.orm import Mapped, mapped_column, undefer

from ..db import Base
from ..domain.enums import MatrixAction
from ..models import FeaturePrdImage, User
from . import delivery_review, external_docs, feature_prd, object_storage


class ReviewJob(Base):
    """Deletion of a conversation frees its slot without recycling an old assignment ID."""
    __tablename__ = 'rd_review_jobs'
    review_id: Mapped[int] = mapped_column(ForeignKey('rd_review_rounds.id'), primary_key=True)
    actor_id: Mapped[int] = mapped_column(ForeignKey('users.id'), primary_key=True)
    job_id: Mapped[str] = mapped_column(ForeignKey('generation_jobs.id', ondelete='CASCADE'), unique=True)


def _label(doc):
    return f"PRD《{doc['name']}》修订 {doc['revision_id']}"


def initialize(job, review, *, automatic=False):
    """Set the confirmed scope on the server. Never accept material or answers from the POST."""
    ref = {k: review[k] for k in ('project_id', 'story_id', 'round_id')}
    docs = review['documents']
    labels = [_label(d) for d in docs]
    references = '、'.join(labels)
    if len(references) > 1024:
        references = '、'.join(f"PRD {d['feature_id']} 修订 {d['revision_id']}" for d in docs)
    design_count = sum(len(doc['designs']) for doc in docs)
    title = f"研发需求 SR #{ref['story_id']} · 第 {ref['round_id']} 轮"
    message = f"{title}《{review['title']}》\n{review['description']}\n验收标准：{review['criteria']}"
    action = dict(type='confirm_generation', answers=[], selected_scopes=[], project='',
                  hierarchy=dict(product=docs[0]['product'], module_name=review['module']),
                  meta=dict(requirement_ids=f"SR-{ref['story_id']}", version=docs[0]['version'],
                            prd_doc=references, design_doc=f'{title} 技术设计'))
    job.state.update(delivery_review=ref, confirmed=action, stage='confirm_generation',
                     review_source_count=2 + len(docs) + design_count + int(bool(review.get('prd')))
                     + sum(bool(doc.get('visual_evidence')) for doc in docs),
                     message=message, library_id=review['library_id'], module_id=None, project='',
                     design_sources=[], delegation=dict(employee='kasiqa', worker_id=None, priority=1,
                     delivery=True, auto_dispatch=automatic, sources=[], include_tasks=False, note=''))
    trigger = "已按团队设置自动委派" if automatic else "已委派"
    return (f"{trigger}小卡分析{title}。本轮产品及技术评审均已通过。\n"
            f"分析依据：需求与验收标准、{'、'.join(labels)}、技术设计和 {design_count} 张 Figma 快照。"
            "仅使用本轮评审资料，依据明确时自动生成草稿并自检。疑点请在待办核对，用例须人工采纳才入库。")


def sources(db, job, *, allow_ocr=True):
    """Resolve immutable revisions once per worker turn, retaining only OCR with the job."""
    if hasattr(job, '_review_sources'):
        return job._review_sources
    user = db.query(User).filter_by(username=job.owner).one()
    review = delivery_review.approved_review(db, user, **job.state['delivery_review'], historical=True)
    label = f"第 {review['round_id']} 轮"
    items = [(f"研发需求 SR #{review['story_id']} · {label}",
              f"{review['title']}\n{review['description']}\n验收标准：{review['criteria']}")]
    if review.get('prd'):
        items.append(('产品评审补充说明', review['prd']))
    words = job.state.setdefault('delivery_ocr', {})
    for doc in review['documents']:
        items.append((_label(doc), feature_prd.for_ai(doc['current_prd'])))
        if doc.get("visual_evidence"):
            items.append((_label(doc) + ' · 提交时已核对配图', doc["visual_evidence"]))
        for design in doc['designs']:
            key = design['image_id']
            if key not in words and allow_ocr:
                image = db.query(FeaturePrdImage).options(undefer(FeaturePrdImage.data)).filter_by(
                    id=key, feature_id=doc['feature_id'], attached=True).first()
                data = object_storage.read(image) if image else None
                if not data:
                    raise HTTPException(409, '本轮引用的 Figma 快照不可用，请核对评审资料')
                words[key] = external_docs.ocr_image_bytes(data).strip()
            title = (f"Figma《{design['title']}》节点 {design['node_id']} 版本 {design['version']}"
                     f" · {_label(doc)}")
            # Empty text yields an explicit pending item in build_coverage. Never fetch the live file.
            items.append((title, words.get(key, '')))
    design_text = review['design']
    if re.fullmatch(r'https?://\S+', design_text, re.I):
        # A link is only a pointer, never treat it as a technical requirement.
        items.append((f'技术设计 · {label}（仅提供链接，需人工核对）', ''))
    else:
        items.append((f'技术设计 · {label}', design_text))
    result = dict(enumerate(items, start=1))
    if allow_ocr:
        job._review_sources = result
    return result


def review_visuals(rows, parts):
    """Screen text is evidence to verify, not approval of a rule or a sample value."""
    for title, text in parts.values():
        if not title.startswith('Figma《'):
            continue
        points = [r for r in rows if r.get('source', '').startswith(title)]
        if not points:
            point = dict(source=title, dimension='界面核对', candidates=[],
                         case_id=None, case_title='', point='请对照设计快照核对字段、状态和交互。')
            rows.append(point)
            points = [point]
        for point in points:
            if not text:
                point['point'] = '快照未识别出文字，请对照原图核对字段、状态和交互。'
            point.update(action=MatrixAction.PENDING, suggested=MatrixAction.PENDING,
                         selected=False, unclear=True, reason='请对照评审快照确认，图片示例不作为验收规则。')
