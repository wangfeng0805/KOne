"""Cooperative stop signals for one turn of the single-process dispatcher."""
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Event, Lock
import time


class Interrupted(BaseException):
    """Escape model fallback and ordinary failure handlers, like asyncio cancellation."""

    process: list[dict] | None = None


_signals: dict[int, Event] = {}
_lock = Lock()
_current = ContextVar("current_turn_stop", default=None)


def register(ticket_id):
    with _lock:
        _signals[ticket_id] = Event()


def release(ticket_id):
    with _lock:
        _signals.pop(ticket_id, None)


def request(ticket_id):
    with _lock:
        event = _signals.get(ticket_id)
        if event is None:
            return False
        event.set()
        return True


def pending(ticket_id):
    with _lock:
        event = _signals.get(ticket_id)
        return event is not None and event.is_set()


@contextmanager
def bind(ticket_id):
    with _lock:
        event = _signals.get(ticket_id)
    token = _current.set((ticket_id, event) if event else None)
    try:
        yield
    finally:
        _current.reset(token)


def checkpoint():
    turn = _current.get()
    if turn and turn[1].is_set():
        raise Interrupted()


def wait(seconds):
    turn = _current.get()
    if not turn:
        time.sleep(seconds)
    elif turn[1].wait(seconds):
        raise Interrupted()


def seal():
    """Atomically choose between a stop request and publishing a terminal result."""
    turn = _current.get()
    if turn:
        release(turn[0])
        checkpoint()
