"""One completion boundary. Never persist requests, API keys, answers or source text."""
from contextlib import contextmanager
from contextvars import ContextVar
import logging
from datetime import datetime, timezone
from time import monotonic
from uuid import uuid4

from ..config import settings
from ..db import SessionLocal
from .records import Run
from . import billing, model_settings, tracing
from .registry import AGENTS, Agent, prompt
from .model_mode import current_mode
from ..services import ollama

_active = ContextVar("ai_run", default=None)


@contextmanager
def collect(actor=None, trace=None):
    records = []
    token = _active.set((actor, (trace or uuid4().hex)[:64], records))
    try:
        yield records
    finally:
        _active.reset(token)


def persist(records, actor):
    if records and actor:
        try:
            with SessionLocal() as db:
                for run in records:
                    run.actor = actor
                db.add_all(records)
                db.commit()
        except Exception:
            logging.getLogger(__name__).warning("AI metrics unavailable; business result retained")


@contextmanager
def track(actor, trace=None):
    with collect(actor, trace) as records:
        try:
            with tracing.capture(actor, trace):
                yield records
        finally:
            persist(records, actor)


def pending_runs():
    """Calls in the current trace, before track() flushes the audit records."""
    ctx = _active.get()
    return tuple(ctx[2]) if ctx else ()


@contextmanager
def evidence(ids):
    token = _evidence.set(tuple(dict.fromkeys(ids)))
    try:
        yield
    finally:
        _evidence.reset(token)


_evidence = ContextVar("ai_evidence", default=())


_GUIDE = Agent("系统操作指引", (), ("answer", "image"), True)
MANAGED = object()


@contextmanager
def meter(provider, model, key, version, citations=(), params=None):
    """Record every attempt, including a failed local attempt before an automatic retry."""
    started = monotonic()
    at = datetime.now(timezone.utc)
    mode = current_mode()
    status = "error"
    result = []
    error = None
    try:
        yield result
        status = "ok"
    except Exception as exc:
        error = exc
        raise
    finally:
        ctx = _active.get()
        if ctx:
            agent, task = key.split(".")
            response = result[0] if result else None
            usage = getattr(response,"usage",None)
            incoming = getattr(usage,"prompt_tokens",None)
            outgoing = 0 if task=="embedding" else getattr(usage,"completion_tokens",None)
            ctx[2].append(Run(actor=ctx[0], trace=ctx[1], agent=agent, task=task, prompt=version,
                              created_at=at, mode=mode, model=model, status=status,
                              elapsed_ms=int((monotonic()-started)*1000),
                              input_tokens=incoming, output_tokens=outgoing,
                              **billing.charge(provider,model,incoming,outgoing,usage=usage,at=at),
                              citations=list(citations or _evidence.get())))
            if params is not None:
                tracing.model_call(ctx[2][-1], params, response, error, local=provider=="local")


def complete(client, key, *, citations=(), **kwargs):
    from ..services import llm
    agent, task = key.split(".")
    spec = _GUIDE if agent == "guide" else AGENTS[agent]
    if task not in spec.tasks or (spec.readonly and ("tools" in kwargs or "functions" in kwargs)):
        raise ValueError("Agent capability unavailable")
    version = "guide.v1" if agent == "guide" else ("vision.v1" if task == "vision" else prompt(key)[1])
    state = model_settings.snapshot()
    mode = current_mode()
    routes = model_settings.routes(state,mode,key)
    if client is ollama.LOCAL_ONLY or mode == "local" or (mode=="hybrid" and key=="guide.image"):
        routes = [r for r in routes if r.startswith("local:")]
    if mode == "cloud":
        routes = [r for r in routes if not r.startswith("local:")]
    if client is MANAGED and mode=="hybrid" and settings.LOCAL_CHAT_MODEL and not state.configured("chat") and (
        key not in model_settings.VISUAL and key not in state.choices.get(mode, {})):
        routes = ["local:" + settings.LOCAL_CHAT_MODEL]
    for i, route in enumerate(routes):
        provider, _, model = route.partition(":")
        kwargs["model"] = model
        if provider=="local":
            try:
                with meter(provider,model,key,version,citations,kwargs) as result:
                    response = ollama.complete(**kwargs)
                    result.append(response)
                    return response
            except ollama.LocalModelError:
                if (i+1 == len(routes) or current_mode()=="local" or client is None or
                    (client is MANAGED and not state.configured("vision" if key in model_settings.VISUAL else "chat"))):
                    raise
                tracing.warning("本地模型不可用，转至云端", task=key)
                continue
        if current_mode()=="local" or client is None or provider not in ("cloud","vision","deepseek"):
            raise RuntimeError("当前模式不允许使用此模型")
        if provider!="vision" and provider!=model_settings.chat_provider():
            raise RuntimeError("云端服务已变更，请重新选择模型")
        if provider=="deepseek" and model in ("deepseek-flash","deepseek-v4-flash","deepseek-v4-pro"):
            kwargs["extra_body"] = {"thinking":{"type":"disabled"}}
        with meter(provider,model,key,version,citations,kwargs) as result:
            if client is MANAGED:
                try:
                    with llm.cloud_client(provider,state) as active:
                        response = active.chat.completions.create(**kwargs)
                except Exception as exc:
                    # SDK errors can contain headers, request text, and credential fragments.
                    logging.getLogger(__name__).warning("Cloud model unavailable (%s)",type(exc).__name__)
                    raise RuntimeError("云端调用失败，请检查模型、密钥与服务状态") from None
            else:
                response = client.chat.completions.create(**kwargs)
            result.append(response)
            return response
    raise RuntimeError("尚未配置可用模型")
