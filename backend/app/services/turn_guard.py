"""Reject worker replies once their durable job has moved past the loaded checkpoint."""

from sqlalchemy import event, select
from sqlalchemy.orm import Session

from ..domain.enums import RUNNING_JOB_STATUSES
from ..models import GenerationJob
from .matrix_recovery import digest


class StaleTurn(Exception):
    """A newer attempt or checkpoint already owns this job. Do not report failure."""


def lock_writes(db: Session) -> None:
    # SQLite SELECT FOR UPDATE is a no-op. Only reserve the writer when a reply
    # is ready to persist, never while waiting for a remote document or model.
    conn = db.connection()
    if conn.dialect.name == "sqlite" and not conn.connection.driver_connection.in_transaction:
        conn.exec_driver_sql("BEGIN IMMEDIATE")


def _position(status, state):
    progress = state.get("coverage_progress") or {}
    scope = digest([state.get("message"), state.get("attachment_ids"), state.get("confirmed")])
    return (
        status,
        state.get("interrupt_id"),
        state.get("stage"),
        state.get("input_version"),
        scope,
        progress.get("cursor"),
        len(state.get("messages", [])),
        len(state.get("generated", [])),
    )


class WorkerTurn:
    """One guard per short-lived worker Session, covering every nested checkpoint."""

    def __init__(self, db: Session, job: GenerationJob, ticket_id: int | None):
        if (
            job.status not in RUNNING_JOB_STATUSES
            or job.state.get("matrix_run")
            or (ticket_id is not None and job.state.get("interrupt_id") != ticket_id)
        ):
            raise StaleTurn
        self.job = job
        self.position = _position(job.status, job.state)
        self.query = select(GenerationJob.status, GenerationJob.state).where(
            GenerationJob.id == job.id, GenerationJob.owner == job.owner
        )
        self.writing = False
        db.info["worker_turn"] = self
        event.listen(db, "before_flush", self._before_flush)
        event.listen(db, "after_commit", self._committed)
        event.listen(db, "after_rollback", self._rolled_back)

    def matches(self, job: GenerationJob) -> bool:
        return self.position == _position(job.status, job.state)

    def check(self, db: Session, *, lock=False) -> None:
        if self.writing:
            return
        if lock:
            lock_writes(db)
        # Read scalar columns, not the worker's dirty ORM instance.
        row = db.connection().execute(self.query.with_for_update() if lock else self.query).first()
        if not row or _position(*row) != self.position:
            raise StaleTurn

    def _before_flush(self, db, *_):
        if self.job in db.dirty:
            self.check(db, lock=True)
            self.writing = True

    def _committed(self, db):
        if self.writing:
            self.position = _position(self.job.status, self.job.state)
            self.writing = False

    def _rolled_back(self, db):
        self.writing = False
