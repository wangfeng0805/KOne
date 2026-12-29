"""One completion boundary. Never persist requests, API keys, answers or source text."""
from contextlib import contextmanager
from contextvars import ContextVar
import logging
from datetime import datetime, timezone
from time import monotonic
import socket
import ssl
from uuid import uuid4

from ..config import settings
from ..db import SessionLocal
from .records import Run
from .interrupts import wait as sleep
from . import activity, billing, interrupts, model_settings, tracing
from .registry import AGENTS, Agent, prompt
from .model_mode import current_mode
from ..services import ollama

_active = ContextVar("ai_run", default=None)


@contextmanager
def collect(actor=None, trace=None, *, request_state=None):
    records = []
    token = _active.set((actor, (trace or uuid4().hex)[:64], records))
    try:
        with activity.window(request_state):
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


def current_actor():
    """Only copy the initiating username to an independent background worker."""
    ctx = _active.get()
    return (ctx[0] or activity.current_actor()) if ctx else None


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


_INTERNAL_AGENTS = {
    "workspace": Agent("首页意图识别", (), ("intent",), True),
    "guide": Agent("系统操作指引", (), ("answer", "image"), True),
}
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
    ctx = _active.get()
    sources = list(citations or _evidence.get())
    if ctx:
        event = activity.begin(ctx[0], ctx[1], at, key, provider, model, version, len(sources))
    try:
        yield result
        status = "ok"
    except Exception as exc:
        error = exc
        raise
    finally:
        if ctx:
            agent, task = key.split(".")
            response = result[0] if result else None
            usage = getattr(response,"usage",None)
            incoming = getattr(usage,"prompt_tokens",None)
            outgoing = 0 if task=="embedding" else getattr(usage,"completion_tokens",None)
            ctx[2].append(Run(id=event['id'], actor=ctx[0], trace=ctx[1], agent=agent, task=task, prompt=version,
                              created_at=at, mode=mode, model=model, status=status,
                              elapsed_ms=int((monotonic()-started)*1000),
                              input_tokens=incoming, output_tokens=outgoing,
                              **billing.charge(provider,model,incoming,outgoing,usage=usage,at=at),
                              citations=sources))
            activity.finish(event, ctx[2][-1])
            if params is not None:
                tracing.model_call(ctx[2][-1], params, response, error, local=provider=="local")


_retry_event = ContextVar("job_retry_event", default=None)
DELAYS = (3, 10, 30)


@contextmanager
def job_retries(notify):
    token = _retry_event.set(notify)
    try:
        yield
    finally:
        _retry_event.reset(token)


class CloudFailure(RuntimeError):
    """Expose categories and exception types, never SDK message bodies or URLs."""
    def __init__(self, exc, retries):
        status = getattr(exc, "status_code", None)
        self.status = status if isinstance(status, int) else 0
        self.retries = retries
        causes = []
        while exc is not None and len(causes) < 8:
            causes.append(exc)
            exc = exc.__cause__ or exc.__context__
        names = [type(e).__name__ for e in causes]
        self.chain = " → ".join(names)
        self.retryable = True
        if self.status == 429:
            reason = "云端模型限流"
        elif self.status == 408:
            reason = "云端模型请求超时"
        elif self.status >= 500:
            reason = "云端模型服务异常"
        elif self.status:
            self.retryable = False
            reason = "云端密钥或权限异常" if self.status in (401,403) else "云端模型请求被拒绝"
        elif any(isinstance(e, ssl.SSLError) for e in causes):
            reason, self.retryable = "云端 TLS 连接校验失败", False
        elif any(isinstance(e, socket.gaierror) for e in causes):
            reason = "云端地址 DNS 解析失败"
        elif any("Proxy" in n for n in names):
            reason = "云端代理连接失败"
        elif any("Timeout" in n for n in names):
            reason = "云端模型请求超时"
        elif any(isinstance(e, ConnectionError) or type(e).__name__ in (
                "APIConnectionError", "ConnectError", "ReadError", "WriteError", "RemoteProtocolError")
                 for e in causes):
            reason = "云端模型网络连接失败"
        else:
            reason, self.retryable = "云端模型调用失败，请检查模型配置", False
        super().__init__(reason + (f"（HTTP {self.status}）" if self.status else "") +
                         (f"，已自动重试 {retries} 次" if retries else ""))


def complete(client, key, *, citations=(), prompt_variant="", **kwargs):
    from ..services import llm
    agent, task = key.split(".")
    spec = _INTERNAL_AGENTS.get(agent) or AGENTS[agent]
    if task not in spec.tasks or (spec.readonly and ("tools" in kwargs or "functions" in kwargs)):
        raise ValueError("Agent capability unavailable")
    # A workflow can reuse the same model and budget while recording its own registered prompt.
    prompt_key = f"{key}.{prompt_variant}" if prompt_variant else key
    version = "guide.v1" if agent == "guide" else ("vision.v1" if task == "vision" else prompt(prompt_key)[1])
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
        interrupts.checkpoint()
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
        notify = _retry_event.get()
        for attempt in range(len(DELAYS)+1):
            interrupts.checkpoint()
            try:
                with meter(provider,model,key,version,citations,kwargs) as result:
                    if client is MANAGED:
                        try:
                            with llm.cloud_client(provider,state) as active:
                                response = active.chat.completions.create(**kwargs)
                        except Exception as exc:
                            raise CloudFailure(exc, attempt) from None
                    else:
                        response = client.chat.completions.create(**kwargs)
                    result.append(response)
                    return response
            except CloudFailure as failure:
                delay = DELAYS[attempt] if notify and failure.retryable and attempt<len(DELAYS) else 0
                logging.getLogger(__name__).warning(
                    "Cloud failure job=%s scene=%s cause=%s status=%s attempt=%s delay=%s",
                    _active.get()[1] if _active.get() else "-",key,failure.chain,failure.status,attempt+1,delay)
                if not delay:
                    raise
                label = f"{failure}，{delay} 秒后进行第 {attempt+1} 次重试"
                tracing.warning(label, task=key, cause=failure.chain)
                notify({"type":"step", "label":label})
                sleep(delay)
    raise RuntimeError("尚未配置可用模型")
