"""Personal QA follow-ups. Read local state only; no transitions or remote calls."""
from collections import Counter
from datetime import datetime, timezone

from sqlalchemy import and_, or_
from sqlalchemy.orm import Session, aliased

from ..models import (CaseReview, CaseReviewComment, CaseReviewItem, TestCase,
                      TestPlan, TestPlanCase, User)
from . import case_reviews, expectations, pilot_defects, test_plans
from .execution_center import ExecutionBatch, ExecutionRun
from .pilot_defects import PilotDefect


def _card(kind, target_id, title, summary, action, **fields):
    return dict(key=f"qa:{kind}:{target_id}", kind=kind, target_id=target_id,
                title=title, summary=summary, action=action, **fields)


def _reviews(db, username, library_id):
    # Reviewers already receive a card via case_reviews.assigned_reviews.
    # Only root threads have their own resolution workflow.
    comment = CaseReviewComment
    item = CaseReviewItem
    review = CaseReview
    rows = (db.query(review.id, review.title, review.reviewers, item.case_id, item.review_status,
                     TestCase.owner, comment.resolution, comment.author)
            .select_from(review)
            .join(item, item.review_id == review.id)
            .join(TestCase, TestCase.id == item.case_id)
            .outerjoin(comment, and_(comment.item_id == item.id, comment.review_id == review.id,
                                     comment.case_id == item.case_id, comment.parent_id.is_(None),
                                     comment.resolution.in_(("open", "fixed"))))
            .filter(review.library_id == library_id, TestCase.library_id == library_id,
                    review.status.in_(("open", "in_progress")), TestCase.status != "deleted",
                    or_(and_(TestCase.owner == username,
                             or_(item.review_status == "changes_requested", comment.resolution == "open")),
                        and_(comment.author == username, comment.resolution == "fixed")))
            .order_by(review.updated_at.desc(), review.id.desc(), item.id))
    reviews = {}
    for row in rows:
        if username in (row.reviewers or []):
            continue
        title, changes, confirms = reviews.setdefault(row.id, (row.title, set(), set()))
        if row.owner == username and (row.review_status == "changes_requested" or row.resolution == "open"):
            changes.add(row.case_id)
        if row.author == username and row.resolution == "fixed":
            confirms.add(row.case_id)
    for rid, (title, changes, confirms) in reviews.items():
        labels = []
        if changes:
            labels.append(f"{len(changes)} 条需修改")
        if confirms:
            labels.append(f"{len(confirms)} 条用例的修改待确认")
        yield _card("review", rid, f"用例评审 #{rid} · {title}", " · ".join(labels),
                    "处理意见" if changes else "去确认", case_id=min(changes or confirms))


def _plans(db, username, library_id, active_runs):
    pc = TestPlanCase
    rows = (db.query(TestPlan.id, TestPlan.name, TestPlan.customer, TestPlan.project, TestPlan.environment,
                     pc.case_id, pc.assignee, pc.exec_status, TestCase.projects, TestCase.environments)
            .select_from(TestPlan).join(pc, pc.plan_id == TestPlan.id)
            .join(TestCase, TestCase.id == pc.case_id)
            .filter(TestPlan.library_id == library_id, TestCase.library_id == library_id,
                    TestPlan.status == "active", TestCase.status.notin_(("deleted", "deprecated")),
                    or_(and_(pc.assignee == username, pc.exec_status.in_(("unexecuted", "blocked"))),
                        and_(TestPlan.owner == username, pc.assignee == "", pc.executed_by == "",
                             pc.exec_status == "unexecuted")))
            .order_by(TestPlan.updated_at.desc(), TestPlan.id.desc()))
    plans = {}
    for row in rows:
        if (row.id, row.case_id) in active_runs:
            continue
        if not expectations.applicable(row, customer=row.customer, project=row.project, environment=row.environment):
            continue
        counts = plans.setdefault((row.id, row.name), Counter())
        counts[row.exec_status if row.assignee else "unassigned"] += 1
    for (pid, name), counts in plans.items():
        labels = {"unexecuted": "待执行", "blocked": "阻塞待处理", "unassigned": "待分派"}
        text = " · ".join(f"{counts[k]} 条{label}" for k, label in labels.items() if counts[k])
        assign_only = len(counts) == 1 and counts["unassigned"]
        yield _card("plan", pid, f"测试计划 #{pid} · {name}", text, "去分派" if assign_only else "去执行",
                    assignee=("__unassigned__" if assign_only else "" if counts["unassigned"] else username),
                    exec_status="" if counts["blocked"] else "unexecuted")


def _execution_action(row, now):
    if row.state == "review":
        return "结果与证据待人工复核", "去复核"
    if row.state == "ready":
        return "待执行", "去执行"
    if row.state in ("paused", "pairing", "running") and row.expires_at and row.expires_at <= now:
        return "执行器已超时，待接管", "去处理"
    if row.state == "paused":
        return "执行已暂停，待接管", "继续执行"
    if row.state == "pairing":
        return "等待执行器配对", "去配对"
    if row.state != "done":
        return None
    if row.outcome == "failed" and row.status:
        status = pilot_defects._status(row)
        if status == "draft":
            return "缺陷草稿待审核", "审核缺陷"
        if status == "unknown":
            return "缺陷提交结果待核对", "去核对"
        if status != "linked" or not row.fix_version:
            return None
    if row.retried or row.member_id is None or row.revision != row.case_revision:
        return None
    if row.baseline.get("pc_id", row.member_id) != row.member_id:
        return None
    expected = row.baseline.get("expectation")
    if expected and expected != test_plans._expectation_key(row, row):
        return None
    if not expectations.applicable(row, customer=row.customer, project=row.project, environment=row.environment):
        return None
    if row.fix_version:
        return f"缺陷已修复 · {row.fix_version} 待复测", "去复测"
    return ("执行失败，待跟进缺陷或复测" if row.outcome == "failed" else "执行阻塞，待复测"), "去处理"


def _executions(db, user_id, library_id, active_runs):
    batch, run = ExecutionBatch, ExecutionRun
    retry, child_batch = aliased(run), aliased(batch)
    retried = (db.query(retry.id).join(child_batch, child_batch.id == retry.batch_id)
               .filter(retry.parent_id == run.id, child_batch.owner_id == user_id,
                       child_batch.library_id == library_id).exists())
    # Use the same plan membership prerequisites as the retest action. The
    # original frozen results can still be reviewed if a plan has since closed.
    rows = (db.query(run.id, run.batch_id, run.case_id, run.case_title, run.state, run.outcome,
                     run.expires_at, run.environment, batch.name, batch.plan_id,
                     PilotDefect.status, PilotDefect.submitted_at, PilotDefect.fix_version,
                     retried.label("retried"), TestPlanCase.id.label("member_id"),
                     TestCase.revision, run.case_revision, run.baseline,
                     TestPlan.customer, TestPlan.project, TestCase.projects, TestCase.environments)
            .select_from(batch).join(run, run.batch_id == batch.id)
            .outerjoin(PilotDefect, PilotDefect.run_id == run.id)
            .outerjoin(TestPlan, and_(TestPlan.id == batch.plan_id, TestPlan.library_id == library_id,
                                      TestPlan.status == "active"))
            .outerjoin(TestCase, and_(TestCase.id == run.case_id, TestCase.library_id == library_id,
                                      TestCase.status.notin_(("deleted", "deprecated"))))
            .outerjoin(TestPlanCase, and_(TestPlanCase.plan_id == TestPlan.id, TestPlanCase.case_id == TestCase.id))
            .filter(batch.owner_id == user_id, batch.library_id == library_id,
                    run.mode.in_(("manual", "live")),
                    or_(run.state.in_(("review", "ready", "paused", "pairing", "running")),
                        and_(run.state == "done", run.outcome.in_(("failed", "blocked")))))
            .order_by(run.id.desc()))
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    for row in rows:
        action = _execution_action(row, now)
        if action or row.state != "done":
            active_runs.add((row.plan_id, row.case_id))
        if action:
            yield _card("execution", row.id, f"执行 #{row.id} · {row.case_title}",
                        f"{row.name} · {action[0]}", action[1], batch_id=row.batch_id, state=row.state)


def inbox(db: Session, user: User, library_id: int) -> list[dict]:
    if not user.id or not user.username or not library_id:
        return []
    result = list(_reviews(db, user.username, library_id))
    active_runs = set()
    result.extend(_executions(db, user.id, library_id, active_runs))
    result.extend(_plans(db, user.username, library_id, active_runs))
    stale = case_reviews.inspect_stale_cases(db, library_id=library_id, owner=user.username, size=1, summary_only=True)
    if stale["total"]:
        result.append(_card("governance", stale["items"][0]["case_id"], "用例活性复核",
                            f"我维护的用例中有 {stale['total']} 条待复核", "去复核"))
    return result
