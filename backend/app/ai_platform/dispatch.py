"""Durable, role-scoped queue for the single-process workbench.

One ticket covers one uninterrupted turn. The assignment survives the ticket:
waiting for a person frees the worker, resuming pins the next turn to them.
"""
import logging
from collections import Counter, defaultdict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from functools import wraps
from queue import Queue
from time import sleep
from threading import Event, Lock
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import String, false, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Mapped, Session, mapped_column
from sqlalchemy.orm.attributes import flag_modified

from .workforce import Assignment, Worker, apply_residency, list_workers, temporary_worker
from .model_mode import current_mode, use_mode
from . import scheduling
from ..db import Base, SessionLocal, engine
from ..models import GenerationJob, User

log = logging.getLogger(__name__)
# Threads are created lazily. Every reservation uses the live policy, including
# after an administrator raises the limit above its startup value.
executor = ThreadPoolExecutor(max_workers=32, thread_name_prefix="generation")
policy_lock = Lock()


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class AccountTurn(Base):
    """Across all roles, remember who received the last slot even after release."""
    __tablename__ = "ai_account_turns"
    actor: Mapped[str] = mapped_column(String(64), primary_key=True)
    last_served: Mapped[datetime]


class Ticket(Base):
    __tablename__ = "ai_work_queue"
    __table_args__ = {"sqlite_autoincrement": True}
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[str] = mapped_column(String(64), index=True)
    actor: Mapped[str] = mapped_column(String(64))
    role: Mapped[str] = mapped_column(String(32))
    stage: Mapped[str] = mapped_column(String(24))
    preferred: Mapped[str | None] = mapped_column(String(32))
    # A unique reservation, held only while the turn is running.
    reserved: Mapped[str | None] = mapped_column(String(32), unique=True)
    origin: Mapped[str] = mapped_column(String(128), default="")
    priority: Mapped[int] = mapped_column(default=1, server_default="1")
    enqueued_at: Mapped[datetime | None] = mapped_column(default=_now)
    started_at: Mapped[datetime | None]
    personal: Mapped[bool] = mapped_column(default=False, server_default=false())
    admitted_priority: Mapped[int | None]
    # Admission-time flag for paired history. Live borrowing is computed from
    # current account usage, even if a permanent employee finishes first.
    borrowed: Mapped[bool] = mapped_column(default=False, server_default=false())
    # Transient snapshot from job.state at claim time. Older jobs used the cloud.
    ai_mode = "cloud"


Handler = Callable[[Ticket, Queue | None], None]
_handlers: dict[str, Handler] = {}
_failures: dict[str, Callable[[GenerationJob], None]] = {}


def register(role: str, handler: Handler, on_failure: Callable[[GenerationJob], None]) -> None:
    _handlers[role] = handler
    _failures[role] = on_failure


def _retry_busy(fn: Callable) -> Callable:
    """A slow SQLite attachment write must not strand a worker reservation."""
    @wraps(fn)
    def retry(*args, **kwargs):
        while True:
            try:
                return fn(*args, **kwargs)
            except OperationalError as exc:
                if engine.dialect.name != "sqlite" or "database is locked" not in str(exc.orig):
                    raise
                log.warning("数据库正在写入，稍后重试数字员工调度")
                sleep(.25)
    return retry


def _check_capacity(db: Session, actor: str):
    # The caller flushes its write before counting, taking SQLite's writer lock.
    # PostgreSQL locks just this account until the ticket and job commit together.
    db.flush()
    if db.get_bind().dialect.name == "postgresql":
        db.execute(select(User.id).filter_by(username=actor).with_for_update())
    limit = scheduling.get_config(db).queue_limit
    if db.query(Ticket).filter_by(actor=actor, reserved=None).count() >= limit:
        raise HTTPException(429, f"你的排队任务已达上限（{limit} 项），请稍后再提交。")


def enqueue(db: Session, job: GenerationJob, *, origin: str = "", priority: int = 1,
            personal_role: str | None = None, continuing_batch: bool = False) -> int:
    """Caller commits ticket, job transition and any human decisions atomically."""
    delegation = job.state.get("delegation")
    role = delegation["employee"] if delegation else personal_role
    if not role or role not in _handlers:
        raise HTTPException(409, "当前角色尚未开放任务调度")
    preferred = delegation.get("worker_id") if delegation else None
    # A batch already admitted is yielding its slot, not a new submission.
    if not continuing_batch:
        _check_capacity(db, job.owner)
    if delegation:
        workers = list_workers(db, job.owner, role)
        if preferred:
            worker = next((w for w in workers if w["id"] == preferred), None)
            if worker is None:
                raise HTTPException(404, "找不到指定的数字员工")
            if worker["temporary"] and db.get(Assignment, job.id) is None:
                raise HTTPException(422, "临时员工由系统按需分配，请选择常驻员工或自动分配")
    ticket = Ticket(job_id=job.id, actor=job.owner, role=role, stage=job.status,
                    preferred=preferred, origin=origin, priority=priority, personal=not delegation)
    db.add(ticket)
    db.flush()
    (delegation or job.state)["queue_order"] = ticket.id
    if not continuing_batch:
        # Pin the request mode atomically with its queue order, including retries.
        job.state["ai_mode"] = current_mode()
    job.status = "queued"
    flag_modified(job, "state")
    return ticket.id


class Question:
    """Live SSE requests keep their body in the HTTP request, never in the queue."""
    def __init__(self, ticket: Ticket):
        self.ticket = ticket
        self.ai_mode = current_mode()
        self.ready = Event()

    @_retry_busy
    def close(self):
        with policy_lock, SessionLocal() as db:
            if _questions.get(self.ticket.id) is not self:
                return
            row = db.get(Ticket, self.ticket.id)
            if row and row.job_id == self.ticket.job_id:
                scheduling.record_finish(db, row, _now())
                _release(db, row)
                db.commit()
            del _questions[self.ticket.id]
        pump()


_questions: dict[int, Question] = {}


@_retry_busy
def reserve_question(actor: str, role: str) -> Question:
    with policy_lock, SessionLocal() as db:
        if role not in _handlers:
            raise HTTPException(409, "当前角色尚未开放任务调度")
        if db.get_bind().dialect.name == "sqlite":
            db.execute(text("BEGIN IMMEDIATE"))
        _check_capacity(db, actor)
        ticket = Ticket(job_id=uuid4().hex, actor=actor, role=role, stage="question",
                        personal=True, priority=0)
        db.add(ticket)
        db.commit()
        live = _questions[ticket.id] = Question(ticket)
    try:
        pump()
    except Exception:
        live.close()
        raise
    return live


def _wait(ticket, now):
    end = ticket.started_at or now
    return max(0, int((end - (ticket.enqueued_at or end)).total_seconds()))


def _priority(ticket, config, now):
    if ticket.admitted_priority is not None:
        return ticket.admitted_priority
    return max(0, ticket.priority - _wait(ticket, now) // (config.aging_minutes * 60))


_NEW_TEMPORARY = object()


class _Pool:
    """Read the queue and employee availability once per scheduling decision."""

    def __init__(self, db, config):
        self.config = config
        self.now = _now()
        self.limit = config.burst_limit if config.borrowing_enabled else config.user_limit
        self.rows = db.scalars(select(Ticket).order_by(Ticket.id)).all()
        busy = {t.reserved for t in self.rows if t.reserved}
        self.active_jobs = {t.job_id for t in self.rows if t.reserved}
        self.running = Counter(t.actor for t in self.rows if t.reserved)
        self.total = len(busy)
        self.workers = {}
        self.idle = defaultdict(list)
        actors = {t.actor for t in self.rows}
        if actors:
            roster = select(Worker).where(Worker.actor.in_(actors)).order_by(
                Worker.temporary, Worker.last_idle_at.asc().nulls_first(), Worker.number)
            for w in db.scalars(roster):
                self.workers[w.id] = w
                if w.id not in busy:
                    self.idle[w.actor, w.role].append(w)

    def available(self, t):
        if t.role not in _handlers:
            return None, "等待角色服务就绪"
        if self.running[t.actor] >= self.limit:
            return None, "达到个人并发上限"
        if t.job_id in self.active_jobs:
            return None, "等待上一轮完成"
        # Personal analysis uses the same capacity, without taking a named employee.
        if t.personal:
            return f"self-{t.id}", "等待调度"
        idle = self.idle[t.actor, t.role]
        if t.preferred:
            idle = [w for w in idle if w.id == t.preferred]
            if not idle:
                return None, "等待指定员工空闲"
            # A previous assignee may resume within the account's base quota
            # even after the administrator has switched off borrowing.
            return idle[0].id, "等待调度"
        if idle and not idle[0].temporary:
            return idle[0].id, "等待调度"
        if not self.config.borrowing_enabled:
            return None, "等待常驻员工空闲"
        # Do not create an employee for every candidate while comparing users.
        return (idle[0].id if idle else _NEW_TEMPORARY), "等待调度"

    def reason(self, t):
        reservation, reason = self.available(t)
        if reservation is not None and self.total >= self.config.global_limit:
            return "等待全局并发额度"
        return reason

    def usage(self):
        """Project how many active slots will return as other accounts catch up.

        Allocate at most 32 slots in rounds. Count only runnable demand, not
        pinned jobs behind an occupied worker. Never interrupt a running turn.
        """
        demand = self.running.copy()
        pinned = set()
        automatic = Counter()
        active = defaultdict(list)
        for t in self.rows:
            if t.reserved:
                active[t.actor].append(t)
                continue
            if demand[t.actor] >= self.limit or self.available(t)[0] is None:
                continue
            if t.preferred:
                if t.preferred in pinned:
                    continue
                pinned.add(t.preferred)
            elif not t.personal and not self.config.borrowing_enabled:
                automatic[t.actor, t.role] += 1
                continue
            demand[t.actor] += 1
        for key, count in automatic.items():
            free = sum(not w.temporary and w.id not in pinned for w in self.idle[key])
            demand[key[0]] += min(count, free)
        target = Counter()
        for _ in range(self.config.global_limit):
            # Preserve an existing slot when dividing a remainder equally.
            users = (a for a, n in demand.items() if target[a] < min(n, self.limit))
            actor = min(users, key=lambda a: (target[a], target[a] >= self.running[a], a), default=None)
            if actor is None:
                break
            target[actor] += 1
        borrowed, reclaiming = set(), set()
        for actor, turns in active.items():
            # Slots are fungible. A release can reduce usage even when the
            # worker that finishes happens to be a permanent one.
            turns.sort(key=lambda t: (t.borrowed, t.started_at or datetime.min, t.id), reverse=True)
            borrowed.update(t.id for t in turns[:max(0, len(turns) - self.config.user_limit)])
            reclaiming.update(t.id for t in turns[:max(0, len(turns) - target[actor])])
        return borrowed, reclaiming

    def choose(self, db):
        if self.total >= self.config.global_limit:
            return None
        # Skip a blocked named employee. Pick the highest aged priority for each
        # account, then balance active slots, rotating ties across all roles.
        candidates = {}
        for t in self.rows:
            if t.reserved:
                continue
            worker, _ = self.available(t)
            if worker is None:
                continue
            rank = (_priority(t, self.config, self.now), t.id)
            if t.actor not in candidates or rank < candidates[t.actor][0]:
                candidates[t.actor] = (rank, t, worker)
        if not candidates:
            return None
        turns = dict(db.query(AccountTurn.actor, AccountTurn.last_served)
                     .filter(AccountTurn.actor.in_(list(candidates))).all())
        actor = min(candidates, key=lambda a: (self.running[a], turns.get(a, datetime.min),
                                               candidates[a][1].id))
        _, ticket, worker = candidates[actor]
        return ticket, worker


def snapshot(db: Session, config: scheduling.Config, actor: str | None = None) -> list[dict]:
    # Computing returns requires global load. Filter private details before projection.
    pool = _Pool(db, config)
    borrowed, reclaiming = pool.usage()
    rows = []
    active = dict(db.query(GenerationJob.id, GenerationJob.status)
                  .filter(GenerationJob.id.in_(pool.active_jobs)).all()) if pool.active_jobs else {}
    for t in pool.rows:
        if actor is not None and actor != t.actor:
            continue
        worker = pool.workers.get(t.reserved or t.preferred)
        stage = active.get(t.job_id, t.stage) if t.reserved else t.stage
        rows.append(dict(id=t.job_id, actor=t.actor, role=t.role,
                         stage=stage if stage in ("analysis", "reading", "generating", "reviewing") else t.stage,
                         worker_name="本人操作" if t.personal else worker.name if worker else "",
                         status="running" if t.reserved else "queued", priority=t.priority,
                         effective_priority=_priority(t, config, pool.now), wait_seconds=_wait(t, pool.now),
                         run_seconds=max(0, int((pool.now - (t.started_at or pool.now)).total_seconds())),
                         temporary=bool(worker and worker.temporary), borrowed=t.id in borrowed,
                         reclaiming=t.id in reclaiming, reason="" if t.reserved else pool.reason(t)))
    return rows


def _reserve(db, ticket, reservation, pool):
    ticket.reserved = reservation
    ticket.borrowed = pool.running[ticket.actor] >= pool.config.user_limit
    ticket.admitted_priority = _priority(ticket, pool.config, pool.now)
    ticket.started_at = _now()
    db.merge(AccountTurn(actor=ticket.actor, last_served=ticket.started_at))
    worker = pool.workers.get(reservation)
    if ticket.borrowed or (worker and worker.temporary):
        scheduling.record_resource(db, ticket, worker, "borrow", ticket.started_at)


@_retry_busy
def _claim() -> Ticket | None:
    # Never hold this lock over model calls, document reads or executor submission.
    with policy_lock, SessionLocal() as db:
        while True:
            if db.get_bind().dialect.name == "sqlite":
                db.execute(text("BEGIN IMMEDIATE"))
            pool = _Pool(db, scheduling.get_config(db))
            choice = pool.choose(db)
            if choice is None:
                return None
            ticket, reservation = choice
            if ticket.personal and ticket.stage == "question":
                live = _questions.get(ticket.id)
                if not live:
                    db.delete(ticket)
                    db.commit()
                    continue
                _reserve(db, ticket, reservation, pool)
                db.commit()
                live.ready.set()
                continue
            job = db.query(GenerationJob).filter_by(id=ticket.job_id, owner=ticket.actor).with_for_update().first()
            delegation = (job.state.get("delegation") or {}) if job else {}
            state = job.state if job and ticket.personal else delegation
            if not job or job.status != "queued" or state.get("queue_order") != ticket.id:
                # A queued batch may have been paused while we waited for the job lock.
                db.query(Ticket).filter_by(id=ticket.id, reserved=None).delete()
                db.commit()
                continue
            if reservation is _NEW_TEMPORARY:
                worker = temporary_worker(db, ticket.actor, ticket.role)
                pool.workers[worker.id] = worker
                reservation = worker.id
            _reserve(db, ticket, reservation, pool)
            if not ticket.personal:
                if not db.get(Assignment, job.id):
                    db.add(Assignment(job_id=job.id, worker_id=reservation, actor=job.owner, role=ticket.role))
                delegation["worker_id"] = reservation
            state.pop("queue_order")
            ticket.ai_mode = job.state.get("ai_mode", "cloud")
            job.status = ticket.stage
            flag_modified(job, "state")
            db.commit()
            return ticket


def _release(db: Session, ticket: Ticket, *, interrupted=False) -> None:
    now = _now()
    if ticket.reserved:
        worker = None if ticket.personal else db.get(Worker, ticket.reserved)
        if worker:
            worker.last_idle_at = now
        if ticket.borrowed or (worker and worker.temporary):
            scheduling.record_resource(db, ticket, worker, "recover" if interrupted else "return", now)
        if worker:
            # Changes to the resident count take effect after this turn's
            # release has been recorded under its original identity.
            apply_residency(worker, scheduling.get_config(db))
    db.delete(ticket)


def recover(db: Session) -> None:
    """Called on startup after interrupted jobs have been checkpointed."""
    # Live request streams cannot reconnect across a server restart.
    db.query(Ticket).filter_by(personal=True, stage="question", reserved=None).delete()
    for ticket in db.query(Ticket).filter(Ticket.reserved.is_not(None)):
        _release(db, ticket, interrupted=True)
    db.commit()


@_retry_busy
def _finish(ticket: Ticket, failed: bool = False) -> None:
    with policy_lock, SessionLocal() as db:
        current = db.get(Ticket, ticket.id)
        if not current or current.job_id != ticket.job_id:
            return
        if failed:
            job = db.query(GenerationJob).filter_by(id=ticket.job_id, owner=ticket.actor).first()
            if job:
                _failures[ticket.role](job)
        scheduling.record_finish(db, current, _now())
        _release(db, current)
        db.commit()


def _run(ticket: Ticket, events: Queue | None) -> None:
    failed = False
    try:
        with use_mode(ticket.ai_mode):
            _handlers[ticket.role](ticket, events)
    except Exception:
        log.exception("数字员工任务中断 %s", ticket.job_id)
        failed = True
        if events is not None:
            events.put(dict(type="error", message="后台处理暂时中断，请重试。"))
    finally:
        try:
            _finish(ticket, failed)
        finally:
            if events is not None:
                events.put(None)
        pump()


def pump(stream_ticket: int | None = None, events: Queue | None = None) -> None:
    """Fill available slots. A queued continuation does not keep the HTTP stream open."""
    streamed = False
    while ticket := _claim():
        target = events if ticket.id == stream_ticket else None
        try:
            executor.submit(_run, ticket, target)
            streamed |= target is not None
        except RuntimeError:
            log.exception("数字员工暂时无法接单 %s", ticket.job_id)
            _finish(ticket, failed=True)
            if target is not None:
                target.put(dict(type="error", message="后台处理暂时中断，请重试。"))
                target.put(None)
                streamed = True
            break
    if events is not None and not streamed:
        events.put(dict(type="step", queued=True, label="已排队，资源可用后将自动继续处理。"))
        events.put(None)
