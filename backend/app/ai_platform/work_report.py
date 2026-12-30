"""Private daily activity and outstanding work for enabled digital employees."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from itertools import chain
from zoneinfo import ZoneInfo

from sqlalchemy import and_, case, func, or_
from sqlalchemy.dialects import postgresql, sqlite

from . import registry, scheduling
from .records import WorkEvent
from .workforce import Assignment, list_workers
from ..models import GenerationJob, Operation
from ..services import case_reviews, delivery_review, jobs, matrix, review_groups


DELEGATED_ANALYSIS = "测试数字员工 · 小卡"
RUNNING = jobs.RUNNING
PENDING = ("tasks", "decision", "coverage", "drafts", "partial", "failed", "interrupted")


def now():
    return datetime.now(ZoneInfo("Asia/Shanghai"))


def record_work(db, actor, *, delegated=False, job=None, **counts):
    # Commit together with the final draft card. A replay, even after midnight, is not new work.
    day = now().date()
    delegation = (job.state.get("delegation") or {}) if delegated and job else {}
    rows = [dict(actor=actor, day=day, kind=f"delegated.{kind}" if delegated else kind,
                 amount=amount, job_id=job.id if job else None, worker_id=delegation.get("worker_id"))
            for kind, amount in counts.items() if amount]
    if rows:
        dialect = sqlite if db.get_bind().dialect.name == "sqlite" else postgresql
        db.execute(dialect.insert(WorkEvent).values(rows).on_conflict_do_nothing(
            index_elements=["actor", "job_id", "kind"]))


def _day_start(db, start):
    # Operation timestamps are naive server time (UTC for SQLite).
    if db.get_bind().dialect.name == "sqlite":
        start = start.astimezone(timezone.utc)
    return start.replace(tzinfo=None)


def _analyses(db, actor, start, end):
    # The first submission survives job deletion. Keep pre-roster analyses unattributed
    # even if a worker later picks up a continuation of the same job.
    first = func.min(Operation.created_at)
    delegated = func.max(case((Operation.detail == DELEGATED_ANALYSIS, 1), else_=0))
    tasks = (db.query(Operation.target, first.label("submitted"), delegated.label("delegated"))
             .filter_by(actor=actor, action="提交需求分析")
             .group_by(Operation.target)
             .having(first >= start, first < end).subquery())
    counts = (db.query(tasks.c.delegated, Assignment.worker_id, func.count())
              .outerjoin(Assignment, and_(Assignment.job_id == tasks.c.target, Assignment.actor == actor,
                                         Assignment.role == "kasiqa", Assignment.assigned_at <= tasks.c.submitted))
              .group_by(tasks.c.delegated, Assignment.worker_id))
    personal, workers = 0, Counter()
    for delegated, worker_id, count in counts:
        if delegated:
            workers[worker_id] += count
        else:
            personal += count
    return personal, workers


def _pending(db, job):
    reviews = clarifications = conflicts = 0
    if job.status in ("drafts", "partial"):
        card = jobs.card_of(job, "case_drafts") or {}
        reviews = sum(1 for draft in card.get("items", [])
                      if not draft.get("accepted_case_id") and not draft.get("discarded"))
    elif job.status == "decision":
        card = jobs.card_of(job, "decision_card") or {}
        ignored = card.get("_ignoredQuestionIds", [])
        ids = card.get("pending_ids", [q.get("id") for q in card.get("questions", [])])
        clarifications = sum(1 for qid in ids if qid not in ignored)
    elif job.status == "coverage":
        card = jobs.card_of(job, "coverage") or {}
        points = [p for p in card.get("items", [])
                  if not p.get("exclusion") and not p.get("clarification")]
        evidence = matrix.suggested_sources(db, job, points)
        pending = set(card.get("pending_ids", []))
        for point in points:
            needs_decision = point["id"] in pending and not point.get("selected")
            if not point.get("confirm_new") and (needs_decision or point.get("unclear") or point.get("action") == "待确认"):
                clarifications += 1
            if evidence and matrix.point_conflicts(point, evidence):
                conflicts += 1
    return dict(id=job.id, title=job.title, status=job.status, reviews=reviews,
                clarifications=clarifications, conflicts=conflicts)


def _stats(tasks, analyses, totals, prefix=""):
    return dict(analyses=analyses, generated=totals.get(prefix + "generated", 0),
                reused=totals.get(prefix + "reused", 0), tasks=tasks,
                **{k: sum(t[k] for t in tasks) for k in ("reviews", "clarifications", "conflicts")})


def _add_turns(db, actor, *groups):
    from . import dispatch

    config = scheduling.get_config(db)
    rows = [r for r in dispatch.snapshot(db, config, actor=actor) if r["actor"] == actor]
    live = {(row["id"], row["status"]): row for row in rows if row["role"] == "kasiqa"}
    for collection in ("running", "queued"):
        for item in chain.from_iterable(group[collection] for group in groups):
            turn = live.get((item["id"], collection))
            if turn:
                item.update({key: turn[key] for key in scheduling.TURN_FIELDS})
                item.update({key: bool(turn.get(key)) for key in scheduling.RESOURCE_FIELDS})
            else:
                # Pre-queue jobs and jobs changing state during a refresh.
                item.update(priority=1, effective_priority=1, wait_seconds=0, run_seconds=0,
                            reason="调度信息暂不可用", borrowed=False, reclaiming=False, temporary=False)
    return dict(user_limit=config.user_limit, burst_limit=config.burst_limit,
                global_limit=config.global_limit, borrowing_enabled=config.borrowing_enabled,
                running=sum(r["status"]=="running" for r in rows),
                borrowed=sum(bool(r.get("borrowed")) for r in rows),
                reclaiming=sum(bool(r.get("reclaiming")) for r in rows))


def _testing(db, user, start, totals, worker_totals):
    actor = user.username
    workers = list_workers(db, actor, "kasiqa")
    names = {w["id"]: w["name"] for w in workers}
    start = _day_start(db, start)
    end = start + timedelta(days=1)
    personal_count, analyses = _analyses(db, actor, start, end)
    assigned = dict(db.query(Assignment.worker_id, func.count())
                    .filter_by(actor=actor, role="kasiqa")
                    .filter(Assignment.assigned_at >= start, Assignment.assigned_at < end)
                    .group_by(Assignment.worker_id).all())

    # Only completed work is day-limited. Unresolved tasks carry over at midnight.
    employee = GenerationJob.state["delegation"]["employee"].as_string()
    active = GenerationJob.status.in_((*RUNNING, "queued"))
    done = and_(GenerationJob.status == "completed",
                GenerationJob.updated_at >= start, GenerationJob.updated_at < end)
    rows = (db.query(GenerationJob).filter_by(owner=actor)
            .filter(or_(GenerationJob.status.in_(PENDING), active,
                        and_(employee == "kasiqa", done)))
            .order_by(GenerationJob.updated_at.desc(), GenerationJob.id).yield_per(25))
    personal, queue_order = dict(tasks=[], running=[], queued=[]), {}
    # Calculate pending counts only once per job. Unassigned and historical jobs
    # contribute to the aggregate but never to an arbitrary employee.
    grouped = defaultdict(lambda: dict(tasks=[], running=[], completed=[], queued=[]))
    for job in delivery_review.visible_jobs(db, user, rows):
        delegation = job.state.get("delegation") or {}
        if delegation and delegation.get("employee") != "kasiqa":
            continue
        worker_id = delegation.get("worker_id")
        if worker_id not in names:
            worker_id = None
        if job.status in PENDING:
            collection = "tasks"
            if not delegation:
                personal[collection].append(_pending(db, job))
                continue
            retry_read = not delegation.get("delivery") and job.status in ("tasks", "failed", "interrupted") and (
                not job.state.get("messages") or not jobs.card_of(job, "zentao_story"))
            item = dict(_pending(db, job), reason=delegation.get("reason", ""), retry_read=retry_read)
            review = jobs.draft_review(job)
            if review:
                groups = review.get("groups") or review_groups.groups(review["issues"])
                if review["status"] == "attention" and not review["acknowledged"]:
                    # Never display untrusted issue text on the home screen.
                    item["reason"] = "、".join(dict.fromkeys(group["title"] for group in groups))
                item["self_review"] = dict(
                    group_count=len(groups),
                    status=review["status"], checked=review["checked"], fixed=review["fixed"],
                    issue_count=len(review["issues"]), model_available=review["model_available"],
                    acknowledged=review["acknowledged"])
        else:
            collection = "running" if job.status in RUNNING else job.status
            item = dict(id=job.id, title=job.title, status=job.status)
            if job.status == "queued":
                queue_order[job.id] = (delegation or job.state).get("queue_order", 0)
            if not delegation:
                personal[collection].append(dict(item, worker_id=None, worker_name="本人操作"))
                continue
        item.update(worker_id=worker_id, worker_name=names.get(worker_id, ""))
        grouped[None][collection].append(item)
        if worker_id:
            grouped[worker_id][collection].append(item)

    # 本人任务和委派任务共用同一份调度快照，避免刷新时重复计数或显示不同的等待时间。
    # 分员工视图复用委派汇总里的任务对象，只需给汇总补一次实时状态。
    capacity = _add_turns(db, actor, personal, grouped[None])

    def queue_rank(item):
        # 与调度器一致，先看等待提级后的优先级，同级按入队顺序排列。
        return item["effective_priority"], queue_order[item["id"]]

    def summary(worker_id=None):
        group = grouped[worker_id]
        group["queued"].sort(key=queue_rank)
        return dict(_stats(group["tasks"], analyses[worker_id] if worker_id else sum(analyses.values()),
                           worker_totals[worker_id] if worker_id else totals, "delegated."),
                    assigned=assigned.get(worker_id, 0) if worker_id else sum(assigned.values()),
                    running=group["running"], completed=group["completed"], queued=group["queued"])

    personal["queued"].sort(key=queue_rank)
    return dict(kasiqa=dict(_stats(personal["tasks"], personal_count, totals),
                            running=personal["running"], queued=personal["queued"]),
                delegated=dict(summary(), capacity=capacity, workers=[dict(w, **summary(w["id"])) for w in workers]))


def today(db, user, *, library_id=1):
    start = now().replace(hour=0, minute=0, second=0, microsecond=0)
    report = {"date": start.date().isoformat()}
    enabled = {key for key, role in registry.visible(db, user).items() if not role["planned"]}
    events = (db.query(WorkEvent.worker_id, WorkEvent.kind, func.sum(WorkEvent.amount))
              .filter_by(actor=user.username, day=start.date()).group_by(WorkEvent.worker_id, WorkEvent.kind))
    totals, worker_totals = Counter(), defaultdict(Counter)
    for worker_id, kind, amount in events:
        totals[kind] += amount
        if worker_id:
            worker_totals[worker_id][kind] += amount
    if "product" in enabled:
        report["product"] = {k: totals[k] for k in ("model", "extract", "empty")}
    if "kasiqa" in enabled:
        report.update(_testing(db, user, start, totals, worker_totals))
        # Online assignments stay actionable across days, independently of generated drafts.
        report["case_reviews"] = case_reviews.assigned_reviews(db, library_id=library_id, reviewer=user.username)
    return report
