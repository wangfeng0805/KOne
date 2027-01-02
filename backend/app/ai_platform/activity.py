"""User-visible model events. Only explicit metadata crosses this boundary.

The live window lasts until the existing accounting scope flushes. It is never
used to authorize a job or to retrieve the administrator's diagnostic snapshots.
"""
import base64
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
import json
import re
from threading import Lock
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import tuple_
from sqlalchemy.orm import Session

from .model_settings import SCENES
from .records import Run

_PAGE = 50
_live = {}
_lock = Lock()
_window = ContextVar("activity_window", default=None)
_listener = ContextVar("activity_listener", default=None)


@contextmanager
def listen(callback):
    token = _listener.set(callback)
    try:
        yield
    finally:
        _listener.reset(token)


@contextmanager
def window(state=None):
    """The request dependency runs before authentication, so resolve the actor lazily."""
    key = object()
    parent = _window.get()
    if state is None and parent:
        state = parent[1]
    token = _window.set((key, state))
    try:
        yield
    finally:
        _window.reset(token)
        with _lock:
            _live.pop(key, None)


def current_actor():
    scope = _window.get()
    return getattr(scope[1], 'metrics_actor', None) if scope else None


def label(scene, prompt='', trace=''):
    if scene in ('product.answer', 'kasiqa.analyze') and (trace or '').startswith('home-doc-'):
        return '首页文档分析'
    if scene == 'product.review' and (prompt or '').startswith('product.review.precheck.'):
        return 'PRD 预检'
    if scene == 'kasiqa.analyze' and trace:
        if trace.startswith('prd-ask-'):
            return 'PRD 问答'
        if trace.startswith('feat-syn-'):
            return '合成现行 PRD'
        if trace.startswith('archive-'):
            return '历史文档分析'
    other = {'platform.embedding':'向量化', 'kasiqa.prd_ask':'PRD 问答', 'kasiqa.memory':'提炼个人记忆'}
    return SCENES.get(scene, other.get(scene, '模型调用'))


def _model(name):
    # Only model identifiers, never arbitrary endpoints or credentials.
    if (not isinstance(name, str) or not re.fullmatch(r'[\w.][\w.:/+-]{0,95}', name)
            or re.search(r'://|(?:^|/)sk-|(?:token|secret|api[_-]?key)|[0-9a-f]{32}', name, re.I)):
        return '未提供'
    return name


def _count(value):
    return value if type(value) is int and value >= 0 else None


def _item(uid, created, scene, provider, model, prompt, trace, references, status='running',
          elapsed=None, incoming=None, outgoing=None):
    route = {'local':'本地','cloud':'云端','vision':'云端','deepseek':'云端','openai':'云端'}.get(provider,'未记录')
    created = created.replace(tzinfo=timezone.utc) if created.tzinfo is None else created.astimezone(timezone.utc)
    return dict(id=uid, kind='model', label=label(scene, prompt, trace), model=_model(model),
                route=route, status=status, created_at=created.isoformat(timespec='microseconds'),
                references=references, elapsed_ms=_count(elapsed), input_tokens=_count(incoming),
                output_tokens=_count(outgoing))


def _publish(item):
    callback = _listener.get()
    if callback is not None:
        try:
            callback(dict(item))
        except Exception:
            pass  # A disconnected observer must not affect model retries or billing.


def begin(actor, trace, created, scene, provider, model, prompt, references):
    item = _item(uuid4().hex, created, scene, provider, model, prompt, trace, len(references))
    scope = _window.get()
    if scope:
        key, state = scope
        actor = actor or getattr(state, 'metrics_actor', None)
        if actor:
            with _lock:
                if key not in _live:
                    _live[key] = (actor, {}, deque(maxlen=_PAGE))
                owner, running, _ = _live[key]
                if owner == actor:
                    # Never append private reference keys to a published event or a receipt.
                    running[item['id']] = (item, scene, tuple(references))
    _publish(item)
    return item


def finish(item, run):
    done = dict(item, status=run.status, elapsed_ms=_count(run.elapsed_ms),
                input_tokens=_count(run.input_tokens), output_tokens=_count(run.output_tokens))
    scope = _window.get()
    if scope:
        with _lock:
            slot = _live.get(scope[0])
            pending = slot and slot[1].pop(item['id'], None)
            if pending:
                slot[2].append((done, pending[1], pending[2]))
                state = scope[1]
                if state is not None and slot[0] == getattr(state, 'metrics_actor', None):
                    # Only the current request's own attempts, not unrelated work
                    # running at the same time under the same account.
                    state.ai_attempts = getattr(state, 'ai_attempts', 0) + 1
                    state.ai_recent = [*getattr(state, 'ai_recent', [])[-5:], done]
    _publish(done)


def receipt(state):
    """Bounded summary for successful JSON responses. Only opaque attempt IDs, never source IDs or payloads."""
    keys = ('label', 'elapsed_ms', 'status', 'route', 'model', 'references', 'input_tokens', 'output_tokens')
    events = [{k: r[k] for k in keys} | ({"id": r["id"]} if r["references"] else {})
              for r in getattr(state, 'ai_recent', ())]
    if events:
        payload = dict(total=state.ai_attempts, events=events)
        return base64.b64encode(json.dumps(payload, ensure_ascii=False, separators=(',',':')).encode()).decode()


def personal(db, actor, before='', failed=False):
    # Take the live snapshot before querying SQL so that a commit during this
    # read cannot create a gap. Deduplicate by the attempt ID, never by task.
    running, pending = [], []
    if not before:
        with _lock:
            for owner, active, finished in _live.values():
                if owner == actor:
                    running.extend(r for r, _, _ in active.values())
                    pending.extend(r for r, _, _ in finished if not failed or r['status']=='error')
    query = db.query(Run).filter(Run.actor == actor, Run.status != 'blocked')
    if failed:
        query = query.filter(Run.status == 'error')
    if before:
        # Compare both sides inside SQL. SQLite CURRENT_TIMESTAMP stores
        # whole seconds while rebinding a datetime may append .000000.
        cursor = query.with_entities(Run.created_at, Run.id).filter(Run.id == before)
        if not cursor.first():
            raise HTTPException(404, '记录已变化，请刷新后重试。')
        query = query.filter(tuple_(Run.created_at, Run.id) < cursor.scalar_subquery())
    rows = query.order_by(Run.created_at.desc(), Run.id.desc()).limit(_PAGE+1).all()
    def public(row):
        return _item(row.id, row.created_at, f'{row.agent}.{row.task}', row.provider, row.model,
                     row.prompt, row.trace, len(row.citations or []), 'ok' if row.status=='ok' else 'error',
                     row.elapsed_ms, row.input_tokens, row.output_tokens)
    saved = [public(row) for row in rows[:_PAGE]]
    ids = {item['id'] for item in saved}
    order = lambda item: (item['created_at'], item['id'])
    return dict(running=sorted(running,key=order,reverse=True),
                finishing=sorted((r for r in pending if r['id'] not in ids),key=order,reverse=True)[:_PAGE],
                items=saved, next=rows[_PAGE-1].id if len(rows)>_PAGE else None)


def sources(db: Session, actor: str, run_id: str, *, index: int | None = None) -> dict:
    """Follow a single attempt from in-flight to flushed without trusting any client source ID."""
    from . import activity_sources

    with _lock:
        live = next(((scene, refs) for owner, active, finished in _live.values() if owner == actor
                     for row, scene, refs in (*active.values(), *finished) if row["id"] == run_id), None)
    if live is None:
        row = db.query(Run.agent, Run.task, Run.citations).filter(
            Run.id == run_id, Run.actor == actor, Run.status != "blocked").first()
        if not row:
            raise HTTPException(404, "调用记录不可用，请刷新后重试。")
        live = (f"{row.agent}.{row.task}", row.citations or [])
    return activity_sources.details(db, actor, *live, run_id=run_id, index=index)
