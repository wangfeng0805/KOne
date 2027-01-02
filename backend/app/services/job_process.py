"""Bounded per-reply execution summaries for the QA assistant.

Only fixed labels, numeric observations and authorized source badges enter this channel. The model gateway
owns its public metadata projection. Never copy raw SSE labels, diagnostics, tool
arguments, exceptions, or a model's answer here.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
import re
from threading import Lock
from time import monotonic
from uuid import uuid4

from ..ai_platform import activity, interrupts
from . import process_sources

_LIMIT = 96
_current = ContextVar('qa_process', default=None)
_active = {}
_lock = Lock()


def _row(kind, label, detail='', status='ok'):
    return dict(id=uuid4().hex, kind=kind, label=label, detail=detail, status=status,
                created_at=datetime.now(timezone.utc).isoformat())


class _Timeline:
    def __init__(self, emit):
        self.emit = emit
        self.rows = {}
        self.reset()

    def reset(self):
        self.started = monotonic()
        self.rows.clear()
        self.omitted = 0
        self.marker = _row('step', '已省略较早步骤', status='warning')
        self.warning = False

    def snapshot(self):
        head = [dict(self.marker, omitted=self.omitted,
                     detail=f'较早的 {self.omitted} 条记录已省略，仅保留最近 {_LIMIT} 条。')] if self.omitted else []
        return head + list(self.rows.values())

    def publish(self, row, sources=None):
        row, public = process_sources.attach(row, sources) if sources else (row, row)
        with _lock:
            self.rows[row['id']] = row
            if len(self.rows) > _LIMIT:
                # Keep open operations until their update, so a late finish
                # cannot appear twice in the count of omitted/retained rows.
                key = next((k for k, r in self.rows.items() if r['status'] != 'running'),
                           next(iter(self.rows)))
                del self.rows[key]
                self.omitted += 1
        self.emit(dict(type='process', event=public))

    def end(self, label, detail, status):
        event = _row('result', label, detail, 'warning' if status=='ok' and self.warning else status)
        self.publish(dict(event, elapsed_ms=int((monotonic()-self.started)*1000)))
        with _lock:
            saved = self.snapshot()
            self.reset()
        return saved


@contextmanager
def capture(emit, owner=None, job_id=None):
    """Follow the worker rather than the HTTP connection, including detached delegation."""
    key = (owner, job_id)
    timeline = _Timeline(emit)
    token = _current.set(timeline)
    if job_id:
        with _lock:
            _active[key] = timeline
    try:
        with activity.listen(timeline.publish):
            yield
    except interrupts.Interrupted as stop:
        # Save the public timeline with the stop message after the worker rolls back.
        stop.process = timeline.end("任务已中断", "已保留上次保存的进度。", "stopped")
        raise
    finally:
        if job_id:
            with _lock:
                if _active.get(key) is timeline:
                    del _active[key]
        _current.reset(token)


def capturing():
    return _current.get() is not None


def source_group(owner, job_id, event_id):
    """A live step can be opened before the worker persists the reply."""
    with _lock:
        timeline = _active.get((owner, job_id))
        return timeline.rows.get(event_id, {}).get('_pins') if timeline else None


def running(job, db=None):
    """Caller verifies ownership and current review permissions."""
    return running_for(job.owner, job.id, db)


def running_for(owner, job_id, db=None):
    with _lock:
        timeline = _active.get((owner, job_id))
        rows = timeline.snapshot() if timeline else []
    return process_sources.live(db, owner, job_id, rows)


def checkpoint(job, card, label, detail='', status='ok'):
    """Retain recent automatic batches together, not the whole growing matrix."""
    batch = finish(label, detail, status)
    if not batch:
        return
    previous = card.get('batch_process', [])
    combined = previous + batch
    omitted = sum(e.get('omitted', 0) for e in combined)
    events = [e for e in combined if not e.get('omitted')]
    omitted += max(0, len(events) - _LIMIT)
    card['batch_process'] = process_sources.store(job, events[-_LIMIT:], previous=previous)
    if omitted:
        summary = _row('step', '已省略较早步骤',
                       f'较早的 {omitted} 条记录已省略，仅保留最近 {_LIMIT} 条。', 'warning')
        card['batch_process'].insert(0, dict(summary, omitted=omitted))


def mark(label, detail='', *, warning=False, sources=None):
    timeline = _current.get()
    if timeline:
        timeline.warning |= warning
        timeline.publish(_row('step', label, detail, 'warning' if warning else 'ok'), sources)


def task_step(run_id, task_id, status, detail, elapsed_ms):
    """Concurrent delegated reads update their own row even when they finish out of order."""
    timeline = _current.get()
    if timeline:
        timeline.warning |= status in ("warning", "error", "stopped")
        row = _row("step", f"读取研发任务 #{task_id}", detail, status)
        timeline.publish(dict(row, id=f"{run_id}-{task_id}", elapsed_ms=elapsed_ms))


@contextmanager
def operation(label, detail='', *, kind='step'):
    """One operation, in place from start until success/failure."""
    timeline = _current.get()
    if not timeline:
        yield {}
        return
    started = monotonic()
    row = _row(kind, label, detail, 'running')
    timeline.publish(row)
    changes = {}
    try:
        yield changes
    except interrupts.Interrupted:
        changes.update(status='stopped', detail='当前步骤已停止。')
        raise
    except BaseException:
        changes.update(status='error', detail=f'未完成，请核对任务状态。{detail}' if detail else '未完成，请核对任务状态。')
        raise
    finally:
        status = changes.get('status', 'ok')
        timeline.warning |= status == 'warning'
        timeline.publish(dict(row, status=status, detail=changes.get('detail', detail),
                              elapsed_ms=int((monotonic()-started)*1000)), changes.get('sources'))


def retry(event):
    # Keep the legacy step event intact; the timeline needs only its counts.
    match = re.search(r'，(\d{1,4}) 秒后进行第 (\d{1,3}) 次重试$', event.get('label', ''))
    if match:
        mark('等待模型重试', f'{match[1]} 秒后进行第 {match[2]} 次重试')


def finish(label, detail='', status='ok'):
    timeline = _current.get()
    if timeline:
        return timeline.end(label, detail, status)


def job_result(status, cards):
    """Use only server-generated counts; a model-suggested title is never a progress label."""
    card = cards[0] if cards else {}
    if status == 'decision':
        return finish('已整理需求', f"可选范围 {len(card.get('scope_options', []))} 项，"
                      f"业务问题 {len(card.get('questions', []))} 项。")
    if status == 'coverage':
        items = card.get('items', [])
        pending = len(card['pending_ids']) if 'pending_ids' in card else sum(
            p.get('action') == '待确认' for p in items)
        return finish('已整理测试范围', f"测试点 {len(items)} 项，待确认 {pending} 项。"
                      f"已处理资料 {card.get('cursor', 0)} / {card.get('total_parts', 0)} 段。")
    if status in ('drafts', 'partial'):
        return finish('草稿待审核', f"共 {len(card.get('items', []))} 条草稿，请核对后采纳。")
    return finish('本阶段处理完成')
