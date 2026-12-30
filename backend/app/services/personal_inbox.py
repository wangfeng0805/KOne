"""Read-only personal actions on local stories, independent of the current case library."""
from sqlalchemy.orm import Session, defer, selectinload

from ..models import User
from . import delivery, delivery_review, review_dispatch, story_impact


def _missed_reviews(db: Session, user: User) -> list[dict]:
    # Reuse the automatic hand-off's ownership and current-round rules. Read only
    # assignment metadata and the fields needed to recheck all source permissions.
    review = delivery_review.ReviewRound
    missed = review_dispatch.MissedReview
    project = delivery.Project
    fields = delivery.Entry.fields
    teams = (db.query(project).join(review, review.project_id == project.id)
             .join(missed, missed.review_id == review.id).filter(missed.actor_id == user.id))
    projects = {p.id: p.data() for p in teams
                if p.settings.get('project_status') != '已关闭' and review_dispatch._team_actor(p.settings, user)}
    if not projects or not delivery.can_qa(db, user):
        return []
    rows = (review_dispatch._missed(db, projects, user)
            .with_entities(review, missed.reason, fields['title'].as_string())
            .options(defer(review.material), selectinload(review.documents).defer(delivery_review.ReviewDocument.snapshot))
            .filter(fields['status'].as_string().in_(('待拆分', '开发中', '测试可启动', '测试中', '测试完毕')))
            .order_by(review.id.desc()).all())
    if not rows:
        return []
    visible = delivery_review._visible_rounds(db, user, projects, [r for r, _, _ in rows])
    return [
        dict(kind='missed_review', key=f'missed_review:{r.project_id}:{r.story_id}:{r.round_id}',
             project_id=r.project_id, story_id=r.story_id, target_id=r.story_id, round_id=r.round_id,
             target_kind='stories', title=f'研发需求 #{r.story_id} {title}',
             summary=f'小卡自动委派未入队 · 第 {r.round_id} 轮 · {reason}', action='去补派')
        for r, reason, title in rows if r.id in visible
    ]


def inbox(db: Session, user: User, library_id: int) -> list[dict]:
    """Project actions use the original review's permissions, even after switching libraries."""
    items = [
        dict(kind='recheck', key=f"recheck:{r['project_id']}:{r['story_id']}:{r['key']}",
             project_id=r['project_id'], story_id=r['story_id'], target_id=r['story_id'],
             title=f"研发需求 #{r['story_id']} {r['title']}",
             summary=f"{r['role']} · 变更待复核", action='去复核')
        for r in story_impact.mine(db, user)['items']
    ]
    return items + _missed_reviews(db, user)
