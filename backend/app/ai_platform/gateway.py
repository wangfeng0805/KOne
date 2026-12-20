"""One completion boundary. Never persist requests, API keys, answers or source text."""
from contextlib import contextmanager
from contextvars import ContextVar
import json
import logging
import math
from time import monotonic
from uuid import uuid4

from ..config import settings
from ..db import SessionLocal
from .records import Run
from .registry import AGENTS, prompt

_active = ContextVar("ai_run", default=None)


@contextmanager
def track(actor, trace=None):
    records = []
    token = _active.set((actor, (trace or uuid4().hex)[:64], records))
    try:
        yield records
    finally:
        _active.reset(token)
        if records:
            try:
                with SessionLocal() as db:
                    db.add_all(records)
                    db.commit()
            except Exception:
                logging.getLogger(__name__).warning("AI metrics unavailable; business result retained")


def pending_runs():
    """Calls in the current trace, before track() flushes the audit records."""
    ctx = _active.get()
    return tuple(ctx[2]) if ctx else ()


def _cost(model, incoming, outgoing):
    try:
        pricing = json.loads(settings.AI_PRICES_JSON)[model]
        a,b = float(pricing["input"]),float(pricing["output"])
        cost = (incoming*a + outgoing*b) / 1_000_000
        return cost if min(a,b) >= 0 and math.isfinite(cost) else None
    except (TypeError, KeyError, ValueError):
        return None


@contextmanager
def evidence(ids):
    token = _evidence.set(tuple(dict.fromkeys(ids)))
    try:
        yield
    finally:
        _evidence.reset(token)


_evidence = ContextVar("ai_evidence", default=())


def complete(client, key, *, citations=(), **kwargs):
    agent, task = key.split(".")
    spec = AGENTS[agent]
    if task not in spec.tasks or (spec.readonly and ("tools" in kwargs or "functions" in kwargs)):
        raise ValueError("Agent capability unavailable")
    try:
        override = json.loads(settings.AI_TASK_MODELS_JSON).get(key)
    except (ValueError, AttributeError):
        override = None
    if isinstance(override,str) and override.strip():
        kwargs["model"] = override.strip()
    model = kwargs.setdefault("model", settings.CHAT_MODEL)
    version = prompt(key)[1] if task != "vision" else "vision.v1"
    started = monotonic()
    usage, status = None, "error"
    try:
        response = client.chat.completions.create(**kwargs)
        usage = getattr(response, "usage", None)
        status = "ok"
        return response
    finally:
        ctx = _active.get()
        if ctx:
            incoming = getattr(usage, "prompt_tokens", None)
            outgoing = getattr(usage, "completion_tokens", None)
            ctx[2].append(Run(actor=ctx[0], trace=ctx[1], agent=agent, task=task, prompt=version,
                              model=model, status=status, elapsed_ms=int((monotonic()-started)*1000),
                              input_tokens=incoming, output_tokens=outgoing,
                              cost=_cost(model,incoming,outgoing), citations=list(citations or _evidence.get())))
