"""Interactive SSE. Only public task advice may emit filtered text before final verification."""
import asyncio
from contextvars import ContextVar
import json
import logging
from threading import Event
from time import monotonic
from types import SimpleNamespace as NS

from fastapi import HTTPException
from fastapi.responses import StreamingResponse

from . import activity
from ..db import SessionLocal
from ..models import User
from ..services.knowledge_acl import protect_session

TIMEOUT = 120
_workers = set()  # Retain background accounting until a disconnected worker has exited.
_current = ContextVar("interactive_response", default=None)


def current():
    return _current.get()


def check():
    session = current()
    if session:
        if session.stopped.is_set():
            raise asyncio.CancelledError
        if monotonic() >= session.deadline:
            raise HTTPException(504, "处理超时，请重试。")


class Progress:
    def __init__(self, loop, queue):
        self.loop, self.queue = loop, queue
        self.started = monotonic()
        self.deadline = self.started + TIMEOUT
        self.stopped = Event()
        self.close = None

    def publish(self, **event):
        check()
        self.loop.call_soon_threadsafe(self.queue.put_nowait, event)

    def step(self, stage, label):
        self.publish(type="step", stage=stage, label=label, elapsed_ms=int((monotonic()-self.started)*1000))


class Preview:
    """Only publish filtered, complete lines or sentences, never raw SDK deltas or evidence."""
    def __init__(self, turn, key):
        self.turn, self.key = turn, key
        self.text = self.sent = ""
        self.last = 0

    def add(self, part):
        check()
        if not part:
            return
        self.text += part
        if len(self.text) > 48000:
            raise HTTPException(502, "模型返回内容过长，请缩小范围后重试。")
        session = current()
        if self.key != "workspace.methods" or not self.turn.trace_content():
            if monotonic() - self.last >= 3:
                self.last = monotonic()
                session.step("writing", f"已生成 {len(self.text)} 字，等待核对")
            return
        boundaries = "\n。！？"
        if not any(mark in part for mark in boundaries):
            return
        # Re-scan the complete prefix, including multiline secrets and masked input echoes.
        clean = self.turn.cleaner
        safe = clean.mask_echoes(clean.clean(self.text))
        prefix = safe[:max(safe.rfind(mark) for mark in boundaries)+1]
        if prefix.startswith(self.sent) and len(prefix) > len(self.sent):
            session.publish(type="delta", text=prefix[len(self.sent):])
            self.sent = prefix


def read_cloud(stream, turn, key):
    session = current()
    session.close = stream.close
    output = Preview(turn, key)
    usage = finish = None
    try:
        check()
        for chunk in stream:
            check()
            if getattr(chunk, "usage", None):
                usage = chunk.usage
            if chunk.choices:
                choice = chunk.choices[0]
                output.add(choice.delta.content)
                finish = choice.finish_reason or finish
        check()
    finally:
        session.close = None
        stream.close()
    if finish != "stop" or not output.text.strip():
        raise HTTPException(502, "回答未完整生成，请缩小范围后重试。")
    return NS(usage=usage, choices=[NS(message=NS(content=output.text, tool_calls=[]), finish_reason=finish)])


def stream_response(db, user, state, respond):
    uid, bind = user.id, db.get_bind()
    db.close()

    async def events():
        queue = asyncio.Queue()
        session = Progress(asyncio.get_running_loop(), queue)

        def worker():
            token = _current.set(session)
            try:
                with SessionLocal(bind=bind) as conn:
                    actor = conn.get(User, uid)
                    if not actor or actor.username != state.metrics_actor:
                        raise HTTPException(401, "请重新登录")
                    protect_session(conn, actor)
                    check()
                    result = respond(conn, actor, session.step)
                session.publish(type="done", result=result, receipt=activity.receipt(state))
            except asyncio.CancelledError:
                if not session.stopped.is_set():
                    session.loop.call_soon_threadsafe(queue.put_nowait, dict(
                        type="error", status=503, message="问答已中断，请重试。"))
                return
            except HTTPException as exc:
                if not session.stopped.is_set():
                    session.loop.call_soon_threadsafe(queue.put_nowait, dict(
                        type="error", status=exc.status_code, message=exc.detail))
            except Exception as exc:
                logging.getLogger(__name__).warning("交互中断 (%s)", type(exc).__name__)
                if not session.stopped.is_set():
                    session.loop.call_soon_threadsafe(queue.put_nowait, dict(
                        type="error", status=500, message="本次处理未完成，请稍后重试。"))
            finally:
                _current.reset(token)

        task = asyncio.create_task(asyncio.to_thread(worker))
        _workers.add(task)
        task.add_done_callback(_workers.discard)
        try:
            while True:
                remaining = session.deadline - monotonic()
                if remaining <= 0:
                    event = dict(type="error", status=504, message="处理超时，请重试。")
                else:
                    try:
                        event = await asyncio.wait_for(queue.get(), timeout=min(5, remaining))
                    except asyncio.TimeoutError:
                        if monotonic() >= session.deadline:
                            continue
                        event = dict(type="heartbeat")
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
                if event["type"] in ("done", "error"):
                    return
        finally:
            session.stopped.set()
            close = session.close
            if not task.done() and close:
                session.loop.run_in_executor(None, close)

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "private, no-store", "X-Accel-Buffering": "no"})
