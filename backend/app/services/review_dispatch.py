"""One consenting QA owner per team. Share the existing queue and per-round receipt."""
import logging

from fastapi import HTTPException
from sqlalchemy import ForeignKey, String, func, update
from sqlalchemy.orm import Mapped, mapped_column

from ..ai_platform import dispatch, model_mode, model_settings, tracing
from ..ai_platform.work_report import DELEGATED_ANALYSIS
from ..db import Base
from ..models import GenerationJob, User
from . import delivery_analysis, delivery_review, jobs
from .audit import record
from .delivery import Entry, Project, can_qa, require_access

log = logging.getLogger(__name__)


class Subscription(Base):
    __tablename__ = 'rd_qa_subscriptions'
    project_id: Mapped[int] = mapped_column(ForeignKey('rd_projects.id', ondelete='CASCADE'), primary_key=True)
    actor_id: Mapped[int] = mapped_column(ForeignKey('users.id', ondelete='CASCADE'))
    mode: Mapped[str] = mapped_column(String(16))


class MissedReview(Base):
    """Failed admissions are private and survive subsequent approvals and policy changes."""
    __tablename__ = 'rd_qa_missed_reviews'
    review_id: Mapped[int] = mapped_column(ForeignKey('rd_review_rounds.id', ondelete='CASCADE'), primary_key=True)
    actor_id: Mapped[int] = mapped_column(ForeignKey('users.id', ondelete='CASCADE'), index=True)
    reason: Mapped[str] = mapped_column(String(32))


def lock_project(db, pid):
    # Serialize manual requests, approvals and opt-ins even where FOR UPDATE is ignored.
    if db.get_bind().dialect.name == 'sqlite':
        db.execute(update(Project).where(Project.id == pid).values(revision=Project.revision))
    return db.query(Project).filter_by(id=pid).populate_existing().with_for_update().first()


def _team_actor(project, actor):
    if not actor:
        return False
    roles = project['roles'].get(str(actor.id), [])
    return (actor.id != project.get('shared') and '公共账号' not in roles
            and (actor.role == 'admin' or '测试' in roles))


def eligible(db, project, actor):
    return _team_actor(project, actor) and can_qa(db, actor)


def _missed(db, ids, actor):
    # Start at this owner's small set of failed admissions. Never hydrate review documents.
    review = delivery_review.ReviewRound
    return (db.query(review.project_id)
            .select_from(MissedReview)
            .join(review, MissedReview.review_id == review.id)
            .join(Entry, Entry.id == review.story_id)
            .filter(MissedReview.actor_id == actor.id, review.project_id.in_(ids), review.status == '已通过',
                    Entry.project_id == review.project_id, Entry.kind == 'stories',
                    Entry.fields['review_round_id'].as_integer() == review.round_id))


def missed_counts(db, projects, actor):
    """Only the owner may see failed admissions, even in an administrator's cockpit."""
    ids = [p['id'] for p in projects if _team_actor(p, actor)]
    if not ids or not can_qa(db, actor):
        return {}
    pid = delivery_review.ReviewRound.project_id
    return dict(_missed(db, ids, actor).with_entities(pid, func.count()).group_by(pid).all())


def settings(db, project, actor):
    if not project or not eligible(db, project, actor):
        return None
    pid = project['id']
    sub = db.get(Subscription, pid)
    mine = bool(sub and sub.actor_id == actor.id)
    review = delivery_review.ReviewRound
    missing = (_missed(db, [pid], actor)
               .with_entities(review.story_id, review.round_id, MissedReview.reason)
               .order_by(review.id.desc()))
    return dict(enabled=bool(sub), mine=mine, can_change=not sub or mine or actor.role == 'admin',
                mode=sub.mode if mine else None, current_mode=model_mode.current_mode(),
                missed=[dict(row._mapping) for row in missing])


def configure(db, actor, pid, enabled, expected_mode):
    project = lock_project(db, pid)
    require_access(project and eligible(db, project.data(), actor))
    sub = db.get(Subscription, pid)
    if enabled:
        if expected_mode != model_mode.current_mode():
            raise HTTPException(409, '模型模式已变化，请刷新后重新确认资料授权')
        if sub and sub.actor_id != actor.id:
            raise HTTPException(409, '本团队已有测试负责人开启自动委派，请刷新页面核对')
        if not sub:
            sub = Subscription(project_id=pid, actor_id=actor.id)
            db.add(sub)
        sub.mode = expected_mode
    elif sub:
        require_access(sub.actor_id == actor.id or actor.role == 'admin')
        db.delete(sub)
    record(db, actor.username, '开启评审自动委派' if enabled else '关闭评审自动委派',
           pid, f'账号 #{sub.actor_id} · {sub.mode}' if sub else '')
    db.flush()
    return settings(db, project.data(), actor)


def existing(db, user, ref):
    link = delivery_analysis.ReviewJob
    rid = db.query(delivery_review.ReviewRound.id).filter_by(**ref).scalar()
    job = (db.query(GenerationJob).join(link, link.job_id == GenerationJob.id)
           .filter(link.review_id == rid, link.actor_id == user.id, GenerationJob.owner == user.username).first())
    return rid, job


def enqueue(db, user, ref, *, automatic=False):
    """Caller holds the project lock. Never commit, pump or accept drafts here."""
    review = delivery_review.approved_review(db, user, **ref)
    rid, job = existing(db, user, ref)
    if job:
        return job
    title = f"研发需求 SR #{ref['story_id']} · 第 {ref['round_id']} 轮 · {review['title']}"
    job = jobs.create(db, user.username, title, 'analysis', [])
    jobs.append(job, delivery_analysis.initialize(job, review, automatic=automatic))
    db.flush()
    db.add(delivery_analysis.ReviewJob(review_id=rid, actor_id=user.id, job_id=job.id))
    db.query(MissedReview).filter_by(review_id=rid, actor_id=user.id).delete(synchronize_session=False)
    record(db, user.username, '委派测试任务', job.id, f"SR-{ref['story_id']} · 第 {ref['round_id']} 轮")
    record(db, user.username, '提交需求分析', job.id, DELEGATED_ANALYSIS)
    if automatic:
        from ..ai_platform.work_report import record_work
        record_work(db, user.username, job=job, delegated=True, dispatched=1)
    tracing.snapshot(db, job, '自动委派小卡' if automatic else '研发评审委派小卡', ref, kind='action')
    dispatch.enqueue(db, job)
    return job


def on_approved(db, project, story):
    """Failure to enqueue must not undo a valid technical approval."""
    sub = db.get(Subscription, project.id)
    if not sub:
        return False
    ref = dict(project_id=project.id, story_id=story['id'], round_id=story['review_round_id'])
    rid = db.query(delivery_review.ReviewRound.id).filter_by(**ref, status='已通过').scalar()
    if not rid or db.get(MissedReview, rid):
        return False
    owner = db.get(User, sub.actor_id, populate_existing=True)
    if owner is None:
        return False
    reason = '权限已变化'
    if eligible(db, project.data(), owner):
        # A non-admin's subscription cannot override a later platform policy change.
        if owner.role != 'admin' and sub.mode != model_settings.snapshot().mode:
            reason = '请重新确认模型模式'
        else:
            try:
                with db.begin_nested(), model_mode.use_mode(sub.mode):
                    enqueue(db, owner, ref, automatic=True)
                return True
            except HTTPException as exc:
                reason = {429:'排队已满', 403:'权限已变化'}.get(exc.status_code, '请核对资料或调度设置')
            except Exception as exc:
                log.warning('自动委派未入队，评审轮次 %s，%s', rid, type(exc).__name__)
                reason = '调度异常'
    db.add(MissedReview(review_id=rid, actor_id=sub.actor_id, reason=reason))
    record(db, owner.username, '自动委派未入队', rid, reason)
    return False
