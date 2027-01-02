"""用例库在线评审（魏梦-2）与用例活性监测自动复核提醒（代保络-2）服务。"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import cast, func, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session, load_only

from . import credential_guard
from ..ai_platform.pool import numbers as extract_req_numbers
from ..models import (
    COMMENT_RESOLUTIONS,
    REVIEW_ITEM_STATUSES,
    REVIEW_STATUSES,
    CaseFreshnessCheck,
    CaseReview,
    CaseReviewComment,
    CaseReviewItem,
    Library,
    TestCase,
    TestExecutionLog,
    TestPlanCase,
    User,
    UserRequirement,
)
from . import case_steps, cases as case_svc
from .audit import batch_item, batch_record, record
from .modules import module_paths, split_hierarchy, subtree_ids

TARGET_FIELDS = {
    "general": "整条用例",
    "title": "用例名称",
    "precondition": "前置条件",
    "step": "操作步骤",
    "expected": "预期结果",
}

CLOSED_ABORT_REASONS = {
    "cancel": "已取消",
    "willnotdo": "不做",
    "duplicate": "重复",
}


def _load_review(db: Session, review_id: int, *, write=False, reopen=False) -> CaseReview:
    # Serialize writes on the review itself, including comments and status changes.
    rev = db.get(CaseReview, review_id, with_for_update=write, populate_existing=write)
    if not rev:
        raise HTTPException(404, "在线评审单不存在")
    if write and rev.status == "closed" and not reopen:
        raise HTTPException(409, "评审单已关闭，如需修改请先重新开启")
    return rev


def _validate_reviewers(db: Session, reviewers: list[str]) -> list[str]:
    cleaned = [r.strip() for r in dict.fromkeys(reviewers or []) if isinstance(r, str) and r.strip()]
    if not cleaned:
        raise HTTPException(422, "请至少指定一位评审人")
    known = {u for (u,) in db.query(User.username).filter(User.username.in_(cleaned)).all()}
    unknown = [u for u in cleaned if u not in known]
    if unknown:
        raise HTTPException(422, f"评审人账号不存在：{', '.join(unknown)}")
    return cleaned


def _review_card(rev: CaseReview, ic: dict[str, int], open_comments: int) -> dict:
    total = sum(ic.values())
    done = ic.get("approved", 0) + ic.get("rejected", 0)
    return {
        "id": rev.id,
        "library_id": rev.library_id,
        "title": rev.title,
        "status": rev.status,
        "status_label": REVIEW_STATUSES.get(rev.status, rev.status),
        "counts": {
            "total": total,
            "pending": ic.get("pending", 0),
            "approved": ic.get("approved", 0),
            "changes_requested": ic.get("changes_requested", 0),
            "modified": ic.get("modified", 0),
            "rejected": ic.get("rejected", 0),
            "decided": done,
            "open_comments": open_comments,
        },
    }


def _review_summary(rev: CaseReview, item_counts: dict[str, int], open_comments: int, umap: dict[str, str]) -> dict:
    return {
        **_review_card(rev, item_counts, open_comments),
        "description": rev.description,
        "reviewers": rev.reviewers or [],
        "reviewer_labels": [umap.get(u, u) for u in (rev.reviewers or [])],
        "due_date": rev.due_date,
        "created_by": rev.created_by,
        "created_by_label": umap.get(rev.created_by, rev.created_by),
        "created_at": rev.created_at.isoformat() if rev.created_at else None,
        "updated_at": rev.updated_at.isoformat() if rev.updated_at else None,
    }


def _user_display_map(db: Session) -> dict[str, str]:
    return {u.username: (u.display_name or u.username) for u in db.query(User).all()}


def _review_query(db: Session, library_id: int, reviewer: str):
    query = db.query(CaseReview).filter(CaseReview.library_id == library_id)
    if reviewer:
        # Exact array membership, shared by the review list and the homepage inbox.
        if db.get_bind().dialect.name == "postgresql":
            query = query.filter(cast(CaseReview.reviewers, JSONB).contains([reviewer]))
        else:
            names = func.json_each(CaseReview.reviewers).table_valued("value")
            query = query.filter(select(1).select_from(names).where(names.c.value == reviewer).exists())
    return query.order_by(CaseReview.updated_at.desc(), CaseReview.id.desc())


def assigned_reviews(db: Session, *, library_id: int, reviewer: str) -> list[dict]:
    if not reviewer:
        return []
    rows = (_review_query(db, library_id, reviewer)
            .filter(CaseReview.status.in_(("open", "in_progress")))
            .options(load_only(CaseReview.id, CaseReview.library_id, CaseReview.title, CaseReview.status))
            .all())
    items, comments = _review_stats(db, [r.id for r in rows])
    return [_review_card(r, items[r.id], comments[r.id]) for r in rows]


def list_reviews(
    db: Session,
    *,
    library_id: int = 1,
    status: str = "",
    reviewer: str = "",
    created_by: str = "",
    q: str = "",
) -> dict:
    query = _review_query(db, library_id, reviewer)
    if status:
        query = query.filter(CaseReview.status == status)
    if created_by:
        query = query.filter(CaseReview.created_by == created_by)
    if q.strip():
        like = f"%{q.strip()}%"
        query = query.filter((CaseReview.title.ilike(like)) | (CaseReview.description.ilike(like)))

    reviews = query.all()
    item_stats, open_comments = _review_stats(db, [r.id for r in reviews])
    umap = _user_display_map(db)
    return {
        "items": [_review_summary(r, item_stats[r.id], open_comments[r.id], umap) for r in reviews],
        "total": len(reviews),
        "statuses": REVIEW_STATUSES,
        "item_statuses": REVIEW_ITEM_STATUSES,
        "resolutions": COMMENT_RESOLUTIONS,
    }


def _review_stats(db: Session, rev_ids: list[int]):
    item_stats: dict[int, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    open_comments: dict[int, int] = defaultdict(int)
    if rev_ids:
        for rid, st, cnt in (
            db.query(CaseReviewItem.review_id, CaseReviewItem.review_status, func.count(CaseReviewItem.id))
            .join(TestCase, TestCase.id == CaseReviewItem.case_id)
            .filter(CaseReviewItem.review_id.in_(rev_ids), TestCase.status != "deleted")
            .group_by(CaseReviewItem.review_id, CaseReviewItem.review_status)
            .all()
        ):
            item_stats[rid][st] += cnt
        for rid, cnt in (
            db.query(CaseReviewComment.review_id, func.count(CaseReviewComment.id))
            .filter(
                CaseReviewComment.review_id.in_(rev_ids),
                CaseReviewComment.parent_id.is_(None),
                CaseReviewComment.resolution.in_(["open", "fixed"]),
            )
            .group_by(CaseReviewComment.review_id)
            .all()
        ):
            open_comments[rid] = cnt

    return item_stats, open_comments


def create_review(
    db: Session,
    *,
    library_id: int,
    actor: str,
    title: str,
    case_ids: list[int],
    reviewers: list[str],
    description: str = "",
    due_date: str = "",
) -> dict:
    if not db.get(Library, library_id):
        raise HTTPException(404, "用例库不存在")
    clean_title = (title or "").strip()
    if not clean_title:
        raise HTTPException(422, "评审主题不能为空")
    unique_ids = list(dict.fromkeys(case_ids or []))
    if not unique_ids:
        raise HTTPException(422, "请至少选择一条要评审的用例")
    clean_reviewers = _validate_reviewers(db, reviewers)

    cases = (
        db.query(TestCase)
        .filter(
            TestCase.library_id == library_id,
            TestCase.id.in_(unique_ids),
            TestCase.status != "deleted",
        )
        .order_by(TestCase.id)
        .all()
    )
    if not cases:
        raise HTTPException(404, "所选用例不存在或不属于当前用例库")

    rev = CaseReview(
        library_id=library_id,
        title=clean_title[:256],
        description=(description or "").strip(),
        reviewers=clean_reviewers,
        status="open",
        due_date=(due_date or "").strip()[:16],
        created_by=actor,
    )
    db.add(rev)
    db.flush()

    for c in cases:
        db.add(CaseReviewItem(
            review_id=rev.id,
            case_id=c.id,
            initial_revision=c.revision,
            reviewed_revision=c.revision,
            review_status="pending",
            decisions={},
        ))

    record(
        db,
        actor,
        "发起用例在线评审",
        f"#{rev.id} {rev.title}",
        f"共 {len(cases)} 条用例 · 评审人 {', '.join(clean_reviewers)}",
    )
    db.commit()
    return get_review(db, rev.id)


def update_review(
    db: Session,
    *,
    review_id: int,
    actor: str,
    title: str | None = None,
    description: str | None = None,
    reviewers: list[str] | None = None,
    status: str | None = None,
    due_date: str | None = None,
    add_case_ids: list[int] | None = None,
) -> dict:
    reopen = status == "in_progress" and all(
        value is None for value in (title, description, reviewers, due_date, add_case_ids)
    )
    rev = _load_review(db, review_id, write=True, reopen=reopen)
    if status is not None:
        if status not in REVIEW_STATUSES:
            raise HTTPException(422, "不支持的评审状态")
        rev.status = status
    if title is not None:
        if not title.strip():
            raise HTTPException(422, "评审主题不能为空")
        rev.title = title.strip()[:256]
    if description is not None:
        rev.description = description.strip()
    if reviewers is not None:
        rev.reviewers = _validate_reviewers(db, reviewers)
    if due_date is not None:
        rev.due_date = due_date.strip()[:16]

    if add_case_ids:
        existing = {cid for (cid,) in db.query(CaseReviewItem.case_id).filter_by(review_id=rev.id).all()}
        cases = (
            db.query(TestCase)
            .filter(
                TestCase.library_id == rev.library_id,
                TestCase.id.in_(list(dict.fromkeys(add_case_ids))),
                TestCase.status != "deleted",
            )
            .all()
        )
        for c in cases:
            if c.id not in existing:
                db.add(CaseReviewItem(
                    review_id=rev.id,
                    case_id=c.id,
                    initial_revision=c.revision,
                    reviewed_revision=c.revision,
                    review_status="pending",
                    decisions={},
                ))
    rev.updated_at = datetime.now()
    record(db, actor, "更新用例评审单", f"#{rev.id} {rev.title}", f"状态 {REVIEW_STATUSES.get(rev.status, rev.status)}")
    db.commit()
    return get_review(db, rev.id)


def _format_comment(c: CaseReviewComment, umap: dict[str, str], replies: list[dict] | None = None) -> dict:
    return {
        "id": c.id,
        "review_id": c.review_id,
        "item_id": c.item_id,
        "case_id": c.case_id,
        "parent_id": c.parent_id,
        "target_field": c.target_field,
        "target_label": (
            f"步骤 #{(c.step_index or 0) + 1} · {TARGET_FIELDS.get(c.target_field, '步骤')}"
            if c.step_index is not None
            else TARGET_FIELDS.get(c.target_field, "整条用例")
        ),
        "step_index": c.step_index,
        "target_snapshot": c.target_snapshot,
        "content": c.content,
        "resolution": c.resolution,
        "resolution_label": COMMENT_RESOLUTIONS.get(c.resolution, c.resolution),
        "resolved_revision": c.resolved_revision,
        "author": c.author,
        "author_label": umap.get(c.author, c.author),
        "resolved_by": c.resolved_by,
        "resolved_by_label": umap.get(c.resolved_by, c.resolved_by) if c.resolved_by else "",
        "created_at": c.created_at.isoformat() if c.created_at else None,
        "updated_at": c.updated_at.isoformat() if c.updated_at else None,
        "replies": replies or [],
    }


def get_review(db: Session, review_id: int) -> dict:
    rev = _load_review(db, review_id)
    umap = _user_display_map(db)
    paths = module_paths(db, rev.library_id)

    rows = (
        db.query(CaseReviewItem, TestCase)
        .options(case_steps.STEP_FILES)
        .join(TestCase, TestCase.id == CaseReviewItem.case_id)
        .filter(CaseReviewItem.review_id == rev.id, TestCase.status != "deleted")
        .order_by(CaseReviewItem.id.asc())
        .all()
    )
    comments = (
        db.query(CaseReviewComment)
        .filter(CaseReviewComment.review_id == rev.id)
        .order_by(CaseReviewComment.created_at.asc(), CaseReviewComment.id.asc())
        .all()
    )
    replies_by_parent: dict[int, list[dict]] = defaultdict(list)
    roots_by_item: dict[int, list[CaseReviewComment]] = defaultdict(list)
    for cm in comments:
        if cm.parent_id:
            replies_by_parent[cm.parent_id].append(_format_comment(cm, umap))
        else:
            roots_by_item[cm.item_id].append(cm)

    item_counts: dict[str, int] = defaultdict(int)
    open_comments_total = 0
    items_out = []
    for item, c in rows:
        item_counts[item.review_status] += 1
        item_threads = [
            _format_comment(root, umap, replies_by_parent.get(root.id, []))
            for root in roots_by_item.get(item.id, [])
        ]
        open_in_item = sum(1 for t in item_threads if t["resolution"] in ("open", "fixed"))
        open_comments_total += open_in_item
        path = paths.get(c.module_id, "")
        p0, p1, p2, p3 = split_hierarchy(path) if path else (c.product, c.module_name, c.menu_l1, c.menu_l2)
        items_out.append({
            "id": item.id,
            "review_id": rev.id,
            "case_id": c.id,
            "title": c.title,
            "priority": c.priority,
            "case_type": c.case_type,
            "case_status": c.status,
            "version": c.version,
            "module_path": path,
            "product": p0,
            "module_name": p1,
            "menu_l1": p2,
            "menu_l2": p3,
            "precondition": c.precondition,
            "steps": case_steps.read_steps(c.steps, c.id),
            "attachments": case_steps.step_files(c),
            "requirement_ids": c.requirement_ids,
            "owner": c.owner,
            "initial_revision": item.initial_revision,
            "reviewed_revision": item.reviewed_revision,
            "current_revision": c.revision,
            "revision_changed": c.revision > item.initial_revision,
            "review_status": item.review_status,
            "review_status_label": REVIEW_ITEM_STATUSES.get(item.review_status, item.review_status),
            "conclusion": item.conclusion,
            "decided_by": item.decided_by,
            "decided_by_label": umap.get(item.decided_by, item.decided_by) if item.decided_by else "",
            "decided_at": item.decided_at.isoformat() if item.decided_at else None,
            "decisions": item.decisions or {},
            "comment_count": len(item_threads),
            "open_comment_count": open_in_item,
            "comments": item_threads,
        })

    out = _review_summary(rev, item_counts, open_comments_total, umap)
    out["items"] = [credential_guard.display(c, item, include_files=False) for (_, c), item in zip(rows, items_out)]
    return out


def _extract_target_snapshot(case: TestCase, target_field: str, step_index: int | None) -> str:
    if target_field == "title":
        return (case.title or "")[:500]
    if target_field == "precondition":
        return (case.precondition or "")[:500]
    steps = case_steps.read_steps(case.steps, case.id)
    if step_index is not None and 0 <= step_index < len(steps):
        st = steps[step_index]
        if target_field == "expected":
            return f"预期：{st.get('expected') or ''}"[:500]
        return f"步骤：{st.get('step') or ''} | 预期：{st.get('expected') or ''}"[:500]
    return ""


def add_comment(
    db: Session,
    *,
    review_id: int,
    case_id: int,
    actor: str,
    content: str,
    target_field: str = "general",
    step_index: int | None = None,
    parent_id: int | None = None,
) -> dict:
    clean_content = (content or "").strip()
    if not clean_content:
        raise HTTPException(422, "评论内容不能为空")
    if target_field not in TARGET_FIELDS:
        raise HTTPException(422, "不支持的评论定位字段")
    rev = _load_review(db, review_id, write=True)
    item = db.query(CaseReviewItem).filter_by(review_id=rev.id, case_id=case_id).first()
    if not item:
        raise HTTPException(404, "该用例不在当前评审单中")
    case = db.get(TestCase, case_id)
    if not case or case.status == "deleted":
        raise HTTPException(404, "用例不存在或已删除")

    if parent_id is not None:
        parent = db.get(CaseReviewComment, parent_id)
        if not parent or parent.item_id != item.id:
            raise HTTPException(404, "回复的原评论不存在")
        if parent.parent_id is not None:
            parent_id = parent.parent_id  # Keep flat 2-level thread for clarity
        target_field = parent.target_field
        step_index = parent.step_index

    snapshot = _extract_target_snapshot(case, target_field, step_index) if parent_id is None else ""
    cm = CaseReviewComment(
        review_id=rev.id,
        item_id=item.id,
        case_id=case_id,
        parent_id=parent_id,
        target_field=target_field,
        step_index=step_index,
        target_snapshot=snapshot,
        content=clean_content,
        resolution="open",
        author=actor,
    )
    db.add(cm)
    if rev.status == "open":
        rev.status = "in_progress"
    rev.updated_at = datetime.now()
    db.flush()
    record(
        db,
        actor,
        "回复评审意见" if parent_id else "添加用例评审评论",
        f"评审 #{rev.id} · 用例 #{case_id}",
        clean_content[:80],
    )
    db.commit()
    umap = _user_display_map(db)
    return _format_comment(cm, umap)


def update_comment_resolution(
    db: Session,
    *,
    comment_id: int,
    actor: str,
    resolution: str,
) -> dict:
    if resolution not in COMMENT_RESOLUTIONS:
        raise HTTPException(422, "不支持的修改跟踪状态")
    cm = db.get(CaseReviewComment, comment_id)
    if not cm:
        raise HTTPException(404, "评审评论不存在")
    rev = _load_review(db, cm.review_id, write=True)
    case = db.get(TestCase, cm.case_id)
    cm.resolution = resolution
    cm.resolved_by = actor if resolution != "open" else ""
    cm.resolved_revision = (case.revision if case else None) if resolution in ("fixed", "verified") else None
    cm.updated_at = datetime.now()

    rev.updated_at = datetime.now()

    record(
        db,
        actor,
        "更新评审意见状态",
        f"评论 #{cm.id} (用例 #{cm.case_id})",
        COMMENT_RESOLUTIONS[resolution],
    )
    db.commit()
    umap = _user_display_map(db)
    return _format_comment(cm, umap)


def decide_review_item(
    db: Session,
    *,
    review_id: int,
    case_id: int,
    actor: str,
    review_status: str,
    conclusion: str = "",
) -> dict:
    if review_status not in REVIEW_ITEM_STATUSES:
        raise HTTPException(422, "不支持的用例评审结论")
    # Case edits lock the case first and may then update the review.
    case = db.get(TestCase, case_id, with_for_update=True)
    if not case or case.status == "deleted":
        raise HTTPException(404, "用例不存在或已删除")
    rev = _load_review(db, review_id, write=True)
    item = db.query(CaseReviewItem).filter_by(review_id=rev.id, case_id=case_id).first()
    if not item:
        raise HTTPException(404, "该用例不在当前评审单中")

    now = datetime.now()
    decisions = dict(item.decisions or {})
    decisions[actor] = {
        "status": review_status,
        "conclusion": (conclusion or "").strip()[:300],
        "revision": case.revision,
        "at": now.isoformat(),
    }
    item.decisions = decisions
    item.review_status = review_status
    item.conclusion = (conclusion or "").strip()[:500]
    item.reviewed_revision = case.revision
    item.decided_by = actor
    item.decided_at = now

    if review_status == "approved":
        case.reviewer = actor
        if case.status == "draft":
            case.status = "active"
    db.flush()

    # Auto-update parent review lifecycle
    all_items = (
        db.query(CaseReviewItem.review_status)
        .join(TestCase, TestCase.id == CaseReviewItem.case_id)
        .filter(CaseReviewItem.review_id == rev.id, TestCase.status != "deleted")
        .all()
    )
    open_cm = (
        db.query(func.count(CaseReviewComment.id))
        .filter(
            CaseReviewComment.review_id == rev.id,
            CaseReviewComment.parent_id.is_(None),
            CaseReviewComment.resolution.in_(["open", "fixed"]),
        )
        .scalar()
        or 0
    )
    statuses = [s for (s,) in all_items]
    if statuses and all(s in ("approved", "rejected") for s in statuses) and open_cm == 0:
        rev.status = "completed"
    elif rev.status == "open":
        rev.status = "in_progress"
    rev.updated_at = now

    record(
        db,
        actor,
        "提交用例评审结论",
        f"评审 #{rev.id} · 用例 #{case_id}",
        f"{REVIEW_ITEM_STATUSES[review_status]}" + (f"：{item.conclusion}" if item.conclusion else ""),
    )
    db.commit()
    return get_review(db, rev.id)


def on_case_updated(db: Session, case: TestCase) -> None:
    """当作者修改并保存了被标记为「需修改」的用例（产生新修订号）时，自动标记评审项为「已修改待复审」。"""
    pending_items = (
        db.query(CaseReviewItem)
        .join(CaseReview, CaseReview.id == CaseReviewItem.review_id)
        .filter(
            CaseReviewItem.case_id == case.id,
            CaseReviewItem.review_status == "changes_requested",
            CaseReview.status.in_(["open", "in_progress"]),
            CaseReviewItem.reviewed_revision < case.revision,
        )
        .order_by(CaseReview.id)
        .with_for_update()
        .all()
    )
    for item in pending_items:
        item.review_status = "modified"


def case_review_history(db: Session, case_id: int) -> dict:
    """获取单条用例参与过的所有在线评审结论与评论明细。"""
    umap = _user_display_map(db)
    rows = (
        db.query(CaseReviewItem, CaseReview)
        .join(CaseReview, CaseReview.id == CaseReviewItem.review_id)
        .filter(CaseReviewItem.case_id == case_id)
        .order_by(CaseReview.updated_at.desc(), CaseReviewItem.id.desc())
        .all()
    )
    comments = (
        db.query(CaseReviewComment)
        .filter(CaseReviewComment.case_id == case_id)
        .order_by(CaseReviewComment.created_at.asc(), CaseReviewComment.id.asc())
        .all()
    )
    replies_by_parent: dict[int, list[dict]] = defaultdict(list)
    roots_by_item: dict[int, list[CaseReviewComment]] = defaultdict(list)
    for cm in comments:
        if cm.parent_id:
            replies_by_parent[cm.parent_id].append(_format_comment(cm, umap))
        else:
            roots_by_item[cm.item_id].append(cm)

    return {
        "reviews": [
            {
                "review_id": rev.id,
                "review_title": rev.title,
                "review_status": rev.status,
                "review_status_label": REVIEW_STATUSES.get(rev.status, rev.status),
                "reviewers": rev.reviewers or [],
                "item_status": item.review_status,
                "item_status_label": REVIEW_ITEM_STATUSES.get(item.review_status, item.review_status),
                "conclusion": item.conclusion,
                "initial_revision": item.initial_revision,
                "reviewed_revision": item.reviewed_revision,
                "decided_by": item.decided_by,
                "decided_by_label": umap.get(item.decided_by, item.decided_by) if item.decided_by else "",
                "decided_at": item.decided_at.isoformat() if item.decided_at else None,
                "comments": [
                    _format_comment(root, umap, replies_by_parent.get(root.id, []))
                    for root in roots_by_item.get(item.id, [])
                ],
            }
            for item, rev in rows
        ]
    }


def batch_case_review_badges(db: Session, case_ids: list[int]) -> dict[int, dict]:
    if not case_ids:
        return {}
    rows = (
        db.query(CaseReviewItem, CaseReview.title, CaseReview.status)
        .join(CaseReview, CaseReview.id == CaseReviewItem.review_id)
        .filter(CaseReviewItem.case_id.in_(case_ids))
        .order_by(CaseReviewItem.id.desc())
        .all()
    )
    open_cm_map: dict[int, int] = defaultdict(int)
    for cid, cnt in (
        db.query(CaseReviewComment.case_id, func.count(CaseReviewComment.id))
        .filter(
            CaseReviewComment.case_id.in_(case_ids),
            CaseReviewComment.parent_id.is_(None),
            CaseReviewComment.resolution.in_(["open", "fixed"]),
        )
        .group_by(CaseReviewComment.case_id)
        .all()
    ):
        open_cm_map[cid] = cnt

    out: dict[int, dict] = {}
    for item, rtitle, rstatus in rows:
        if item.case_id in out:
            continue
        out[item.case_id] = {
            "review_id": item.review_id,
            "review_title": rtitle,
            "parent_status": rstatus,
            "status": item.review_status,
            "status_label": REVIEW_ITEM_STATUSES.get(item.review_status, item.review_status),
            "conclusion": item.conclusion,
            "open_comments": open_cm_map.get(item.case_id, 0),
        }
    return out


# ---------------------------------------------------------------- 用例活性监测与自动复核提醒（代保络-2）

def inspect_stale_cases(
    db: Session,
    *,
    library_id: int = 1,
    owner: str | None = None,
    summary_only: bool = False,
    inactive_days: int = 90,
    min_executions: int = 1,
    check_requirements: bool = True,
    reason_filter: str = "",
    module_id: int | None = None,
    q: str = "",
    page: int = 1,
    size: int = 30,
) -> dict:
    """根据最后执行时间、近期执行频率、关联禅道需求状态自动识别待复核的长期未使用/过期用例。"""
    now = datetime.now()
    cutoff = now - timedelta(days=max(1, inactive_days))
    # The homepage uses the same signals as the governance page. Keep the
    # projection narrow: no case steps, embeddings or select-in attachments.
    case_q = db.query(
        TestCase.id, TestCase.title, TestCase.priority, TestCase.status, TestCase.version,
        TestCase.module_id, TestCase.product, TestCase.module_name, TestCase.menu_l1,
        TestCase.menu_l2, TestCase.owner, TestCase.requirement_ids, TestCase.created_at,
    ).filter(
        TestCase.library_id == library_id,
        TestCase.status.notin_(["deleted", "deprecated"]),
    )
    if summary_only:
        case_q = case_q.with_entities(TestCase.id, TestCase.requirement_ids, TestCase.created_at)
    if owner is not None:
        case_q = case_q.filter(TestCase.owner == owner, TestCase.owner != "")
        # Younger cases without linked requirements cannot produce any signal.
        case_q = case_q.filter((TestCase.created_at < cutoff) | (TestCase.requirement_ids != ""))
    if module_id is not None:
        case_q = case_q.filter(TestCase.module_id.in_(subtree_ids(db, module_id)))
    if q.strip():
        like = f"%{q.strip()}%"
        case_q = case_q.filter(
            (TestCase.title.ilike(like))
            | (TestCase.requirement_ids.ilike(like))
            | (TestCase.keywords.ilike(like))
        )
    cases = case_q.order_by(TestCase.id.asc()).all()
    if not cases:
        return {
            "total": 0,
            "summary": {
                "total_stale": 0,
                "req_cancelled": 0,
                "req_changing": 0,
                "req_closed_unexecuted": 0,
                "never_executed": 0,
                "long_unexecuted": 0,
                "low_frequency": 0,
            },
            "thresholds": {"inactive_days": inactive_days, "min_executions": min_executions},
            "items": [],
            "page": page,
            "size": size,
        }

    paths = {} if summary_only else module_paths(db, library_id)
    case_ids = [c.id for c in cases]

    # 1. Execution stats (all-time last_executed_at & total count + recent window count)
    all_exec: dict[int, tuple[int, datetime | None]] = {}
    for cid, total_cnt, last_at in (
        db.query(
            TestExecutionLog.case_id,
            func.count(TestExecutionLog.id),
            func.max(TestExecutionLog.executed_at),
        )
        .filter(TestExecutionLog.case_id.in_(case_ids))
        .group_by(TestExecutionLog.case_id)
        .all()
    ):
        all_exec[cid] = (int(total_cnt or 0), last_at)

    recent_exec: dict[int, int] = {}
    for cid, win_cnt in (
        db.query(TestExecutionLog.case_id, func.count(TestExecutionLog.id))
        .filter(TestExecutionLog.case_id.in_(case_ids), TestExecutionLog.executed_at >= cutoff)
        .group_by(TestExecutionLog.case_id)
        .all()
    ):
        recent_exec[cid] = int(win_cnt or 0)

    # Also check TestPlanCase in case legacy rows exist without logs
    for cid, p_cnt, p_last in (
        db.query(
            TestPlanCase.case_id,
            func.coalesce(func.sum(TestPlanCase.execution_count), 0),
            func.max(TestPlanCase.executed_at),
        )
        .filter(TestPlanCase.case_id.in_(case_ids), TestPlanCase.exec_status != "unexecuted")
        .group_by(TestPlanCase.case_id)
        .all()
    ):
        prev_cnt, prev_last = all_exec.get(cid, (0, None))
        merged_last = max(filter(None, [prev_last, p_last]), default=None)
        all_exec[cid] = (max(prev_cnt, int(p_cnt or 0)), merged_last)

    # 2. Freshness acknowledgment records
    checks = {
        chk.case_id: chk
        for chk in db.query(CaseFreshnessCheck).filter(CaseFreshnessCheck.case_id.in_(case_ids)).all()
    }

    # 3. Linked Zentao requirements status map
    req_codes_by_case: dict[int, list[str]] = {}
    all_req_codes: set[str] = set()
    if check_requirements:
        for c in cases:
            if c.requirement_ids:
                codes = extract_req_numbers(c.requirement_ids)
                if codes:
                    req_codes_by_case[c.id] = codes
                    all_req_codes.update(codes)
    req_map: dict[str, UserRequirement] = {}
    if all_req_codes:
        for ur in (
            db.query(UserRequirement)
            .options(load_only(UserRequirement.external, UserRequirement.title, UserRequirement.status,
                               UserRequirement.stage, UserRequirement.closed_reason, UserRequirement.imported_at))
            .filter(UserRequirement.library_id == library_id, UserRequirement.external.in_(list(all_req_codes)))
            .all()
        ):
            req_map[ur.external] = ur

    summary = {
        "total_stale": 0,
        "req_cancelled": 0,
        "req_changing": 0,
        "req_closed_unexecuted": 0,
        "never_executed": 0,
        "long_unexecuted": 0,
        "low_frequency": 0,
    }
    flagged = []

    for c in cases:
        total_cnt, last_exec_at = all_exec.get(c.id, (0, None))
        win_cnt = recent_exec.get(c.id, 0)
        chk = checks.get(c.id)
        recently_checked = bool(chk and chk.checked_at and chk.checked_at >= cutoff)

        reasons: list[dict] = []
        linked_reqs_out: list[dict] = []

        # Evaluate linked requirement signals
        for code in req_codes_by_case.get(c.id, []):
            ur = req_map.get(code)
            if not ur:
                continue
            linked_reqs_out.append({
                "external": ur.external,
                "title": ur.title,
                "status": ur.status,
                "stage": ur.stage,
                "closed_reason": ur.closed_reason,
            })
            cr = (ur.closed_reason or "").lower()
            if cr in CLOSED_ABORT_REASONS:
                # Only suppress if explicitly checked AFTER the requirement was imported/updated
                checked_after = bool(chk and chk.checked_at and ur.imported_at and chk.checked_at >= ur.imported_at)
                if not checked_after:
                    reasons.append({
                        "code": "req_cancelled",
                        "severity": "danger",
                        "label": f"关联需求 #{ur.external} 已{CLOSED_ABORT_REASONS[cr]}",
                    })
            elif ur.status == "changing" and not recently_checked:
                reasons.append({
                    "code": "req_changing",
                    "severity": "warning",
                    "label": f"关联需求 #{ur.external} 变更中",
                })
            elif ur.status == "closed" and total_cnt == 0 and not recently_checked:
                reasons.append({
                    "code": "req_closed_unexecuted",
                    "severity": "warning",
                    "label": f"关联需求 #{ur.external} 已关闭但从未执行",
                })

        # Evaluate execution recency & frequency signals
        is_old_case = bool(c.created_at and c.created_at < cutoff)
        if not recently_checked and is_old_case:
            if total_cnt == 0:
                days_idle = (now - c.created_at).days
                reasons.append({
                    "code": "never_executed",
                    "severity": "warning",
                    "label": f"创建 {days_idle} 天从未执行",
                })
            elif last_exec_at and last_exec_at < cutoff:
                days_idle = (now - last_exec_at).days
                reasons.append({
                    "code": "long_unexecuted",
                    "severity": "warning",
                    "label": f"已 {days_idle} 天未执行",
                })
            elif min_executions > 0 and win_cnt < min_executions:
                reasons.append({
                    "code": "low_frequency",
                    "severity": "info",
                    "label": f"近 {inactive_days} 天仅执行 {win_cnt} 次（低于 {min_executions} 次）",
                })

        if not reasons:
            continue

        # Deduplicate reason codes per case for summary tallies
        seen_codes = {r["code"] for r in reasons}
        summary["total_stale"] += 1
        for rc in seen_codes:
            if rc in summary:
                summary[rc] += 1

        if reason_filter and reason_filter not in seen_codes:
            continue

        severity_rank = 0 if "req_cancelled" in seen_codes else (1 if ("req_changing" in seen_codes or "long_unexecuted" in seen_codes or "never_executed" in seen_codes) else 2)
        idle_ref = last_exec_at or c.created_at or now
        if summary_only:
            flagged.append((severity_rank, idle_ref, {"case_id": c.id}))
            continue
        path = paths.get(c.module_id, "")
        p0, p1, p2, p3 = split_hierarchy(path) if path else (c.product, c.module_name, c.menu_l1, c.menu_l2)
        flagged.append((
            severity_rank,
            idle_ref,
            {
                "case_id": c.id,
                "title": c.title,
                "priority": c.priority,
                "status": c.status,
                "version": c.version,
                "module_id": c.module_id,
                "module_path": path,
                "product": p0,
                "module_name": p1,
                "menu_l1": p2,
                "menu_l2": p3,
                "owner": c.owner,
                "requirement_ids": c.requirement_ids,
                "linked_requirements": linked_reqs_out,
                "created_at": c.created_at.isoformat() if c.created_at else None,
                "last_executed_at": last_exec_at.isoformat() if last_exec_at else None,
                "execution_count": total_cnt,
                "recent_execution_count": win_cnt,
                "last_checked_at": chk.checked_at.isoformat() if chk and chk.checked_at else None,
                "last_checked_by": chk.checked_by if chk else "",
                "reasons": reasons,
            },
        ))

    flagged.sort(key=lambda t: (t[0], t[1]))
    total_filtered = len(flagged)
    page_items = [item for _, _, item in flagged[(page - 1) * size : page * size]]
    return {
        "total": total_filtered,
        "summary": summary,
        "thresholds": {"inactive_days": inactive_days, "min_executions": min_executions},
        "items": page_items,
        "page": page,
        "size": size,
    }


def acknowledge_freshness(
    db: Session,
    *,
    library_id: int,
    actor: str,
    display_actor: str,
    case_ids: list[int],
    action: str = "keep",
    note: str = "",
) -> dict:
    """批量处理待复核用例：keep（确认仍有效，记录复核时间）或 deprecate（批量标记为已废弃，带完整可回退修订日志）。"""
    unique_ids = list(dict.fromkeys(case_ids or []))
    if not unique_ids:
        raise HTTPException(422, "请至少选择一条待复核用例")
    if action not in ("keep", "deprecate"):
        raise HTTPException(422, "不支持的复核动作")

    cases = (
        db.query(TestCase)
        .filter(
            TestCase.library_id == library_id,
            TestCase.id.in_(unique_ids),
            TestCase.status != "deleted",
        )
        .order_by(TestCase.id)
        .all()
    )
    if not cases:
        raise HTTPException(404, "所选用例不存在")

    now = datetime.now()
    clean_note = (note or "").strip()[:240]

    if action == "keep":
        existing = {
            chk.case_id: chk
            for chk in db.query(CaseFreshnessCheck).filter(CaseFreshnessCheck.case_id.in_([c.id for c in cases])).all()
        }
        for c in cases:
            chk = existing.get(c.id)
            if chk is None:
                db.add(CaseFreshnessCheck(case_id=c.id, checked_by=actor, checked_at=now, note=clean_note))
            else:
                chk.checked_by = actor
                chk.checked_at = now
                chk.note = clean_note
        record(db, actor, "复核确认用例有效", f"共 {len(cases)} 条用例", clean_note or "人工复核保留")
        db.commit()
        return {"processed": len(cases), "action": "keep"}

    # action == "deprecate"
    changes = []
    paths = module_paths(db, library_id)
    for c in cases:
        if c.status == "deprecated":
            continue
        before = case_svc.snapshot_case(c)
        rev_before = c.revision
        case_svc.update_case(
            db,
            c,
            {"status": "deprecated"},
            display_actor,
            clean_note or "活性复核标记废弃",
            directory_paths=paths,
        )
        if c.revision != rev_before:
            changes.append(batch_item(c, before))
    op_id = batch_record(db, actor, changes, len(cases))
    db.commit()
    if changes:
        case_svc.sync_index(db, [item["id"] for item in changes])
    return {"processed": len(changes), "action": "deprecate", "operation_id": op_id}
