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
from .request_budget import ContextLimit, RunBudget, calibrate, estimate, task_usage, usage_groups
from .interrupts import wait as sleep
from fastapi import HTTPException
from . import activity, billing, data_safety, interrupts, model_settings, tracing, interactive, interactive_quota
from .registry import AGENTS, Agent, prompt
from .model_mode import CLOUD_MODES, current_mode
from ..services import ollama

_active = ContextVar("ai_run", default=None)
_send_checks = ContextVar("ai_before_send", default=())


@contextmanager
def before_send(callback):
    """Recheck every enclosing task grant before each actual provider attempt."""
    token = _send_checks.set((*_send_checks.get(), callback))
    try:
        yield
    finally:
        _send_checks.reset(token)


def _check_send():
    for check in _send_checks.get():
        check()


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
                from sqlalchemy.dialects.postgresql import insert as pg_insert
                from sqlalchemy.dialects.sqlite import insert as sqlite_insert
                insert = sqlite_insert if db.get_bind().dialect.name == "sqlite" else pg_insert
                # A repeated flush may contain a mix of old and new attempt IDs.
                # Store each attempt and its numerical estimate in one transaction.
                rows, details = [], []
                for run in records:
                    run.actor = actor
                    rows.append({c.name: getattr(run, c.name) for c in Run.__table__.columns})
                    if hasattr(run, "_budget"):
                        details.append(dict(run_id=run.id, details=run._budget))
                db.execute(insert(Run.__table__).on_conflict_do_nothing(index_elements=["id"]), rows)
                if details:
                    db.execute(insert(RunBudget.__table__).on_conflict_do_nothing(index_elements=["run_id"]), details)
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
    token = _evidence.set(tuple(dict.fromkeys((*_evidence.get(), *ids))))
    try:
        yield
    finally:
        _evidence.reset(token)


_evidence = ContextVar("ai_evidence", default=())


def current_evidence():
    return _evidence.get()


_INTERNAL_AGENTS = {
    "workspace": Agent("首页助手", (), ("intent", "methods"), True),
    "guide": Agent("系统操作指引", (), ("answer", "image"), True),
}
MANAGED = object()
_MISSING_OPENAI_KEY = "未配置 OpenAI 密钥，请联系管理员在「模型配置」的「云端密钥」中添加"


def missing_model_notice(scene):
    """Use the actual scene provider, including overrides made in ChatGPT mode."""
    state = model_settings.snapshot()
    route = model_settings.choice(state, current_mode(), scene)
    if route.startswith("openai:") and not state.configured("openai"):
        return _MISSING_OPENAI_KEY
    return "未配置对话模型，请联系管理员核对「模型配置」中的场景模型和密钥"


@contextmanager
def meter(provider, model, key, version, citations=(), params=None, *, trace_content=True,
          budget=None, retry=False, fallback=False):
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
        # A blocked preflight belongs only in diagnostics, never the stream of sent calls.
        event = (activity.begin(ctx[0], ctx[1], at, key, provider, model, version, sources)
                 if budget is None or budget.fits else None)
    try:
        if budget is not None and not budget.fits:
            status = "blocked"
            raise ContextLimit(budget)
        yield result
        status = "ok"
    except Exception as exc:
        error = exc
        raise
    finally:
        if ctx:
            agent, task = key.split(".")
            response = result[0] if result else None
            usage = getattr(response, "usage", None)
            if response is None and isinstance(error, (ollama.LocalModelError, CloudFailure)):
                usage = getattr(error, "usage", None)
            incoming = getattr(usage,"prompt_tokens",None)
            outgoing = 0 if task=="embedding" else getattr(usage,"completion_tokens",None)
            if type(incoming) is not int or incoming < 0:
                incoming = None
            if type(outgoing) is not int or outgoing < 0:
                outgoing = None
            calibrate(budget, incoming)
            charge = (dict(provider=provider, pricing="blocked", cost=None) if status == "blocked" else
                      billing.charge(provider, model, incoming, outgoing, usage=usage, at=at))
            ctx[2].append(Run(id=event["id"] if event else uuid4().hex, actor=ctx[0], trace=ctx[1],
                              agent=agent, task=task, prompt=version,
                              created_at=at, mode=mode, model=model, status=status,
                              elapsed_ms=int((monotonic()-started)*1000),
                              input_tokens=incoming, output_tokens=outgoing,
                              **charge,
                              citations=sources))
            if budget is not None:
                ctx[2][-1]._budget = budget.details(retry=retry, fallback=fallback)
            if event:
                activity.finish(event, ctx[2][-1])
            if params is not None:
                # Keep timing/usage for protected turns without recording the evidence or answer.
                tracing.model_call(ctx[2][-1], params if trace_content else {},
                                   response if trace_content else None, error, local=provider=="local")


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
        self.usage = exc.usage if isinstance(exc, _IncompleteResponse) else None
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
        if any(isinstance(e, model_settings.CredentialUnavailable) for e in causes):
            reason, self.retryable = "模型密钥解密失败，请管理员检查数据目录和密钥文件权限", False
        elif self.status == 429:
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


def _openai_params(model, kwargs, *, evaluation):
    """Adapt Chat Completions only; never send another provider's sampling hints."""
    if "max_tokens" in kwargs:
        kwargs["max_completion_tokens"] = kwargs.pop("max_tokens")
    kwargs.pop("temperature", None)
    kwargs.pop("extra_body", None)
    # Luna requires none for tool calls. Keep the same fast profile for
    # small, structured tasks like intent classification (120 tokens).
    if model in ("gpt-6-luna", "gpt-6.1-terra"):
        kwargs["reasoning_effort"] = "none"
    elif model in ("gpt-6.2-sol", "gpt-6.3-astra"):
        # Sol/Astra do not accept none. Completion tokens include reasoning,
        # so leave headroom for the visible JSON. An evaluation's cap is fixed.
        kwargs["reasoning_effort"] = "low"
        if not evaluation and kwargs.get("max_completion_tokens"):
            kwargs["max_completion_tokens"] = min(128000, kwargs["max_completion_tokens"] + 2048)


class _IncompleteResponse(RuntimeError):
    def __init__(self, usage):
        self.usage = usage
        super().__init__("模型未完成工具请求")


def _cloud_completion(active, provider, kwargs):
    """Use stateless Responses for Sol/Astra tool turns, including the final synthesis."""
    from types import SimpleNamespace as NS
    messages = kwargs["messages"]
    if (provider != "openai" or kwargs["model"] not in ("gpt-6.2-sol", "gpt-6.3-astra")
            or not (kwargs.get("tools") or any(m["role"] == "tool" for m in messages))):
        return active.chat.completions.create(**kwargs)
    items = []
    for msg in messages:
        if msg["role"] == "tool":
            items.append(dict(type="function_call_output", call_id=msg["tool_call_id"], output=msg["content"]))
            continue
        if msg.get("content"):
            items.append(dict(role=msg["role"], content=msg["content"]))
        for call in msg.get("tool_calls") or []:
            items.append(dict(type="function_call", call_id=call["id"], **call["function"]))
    options = dict(model=kwargs["model"], store=False, input=items,
                   reasoning={"effort": kwargs["reasoning_effort"]})
    if kwargs.get("tools"):
        options["tools"] = [{"type":"function", "strict":False, **t["function"]} for t in kwargs["tools"]]
        options["tool_choice"] = kwargs.get("tool_choice", "auto")
    if kwargs.get("max_completion_tokens"):
        options["max_output_tokens"] = kwargs["max_completion_tokens"]
    response = active.responses.create(**options)
    usage = getattr(response, "usage", None)
    if usage:
        usage = NS(prompt_tokens=getattr(usage, "input_tokens", None),
                   completion_tokens=getattr(usage, "output_tokens", None),
                   total_tokens=getattr(usage, "total_tokens", None),
                   prompt_tokens_details=getattr(usage, "input_tokens_details", None))
    if response.status != "completed":
        raise _IncompleteResponse(usage)
    calls = [NS(id=item.call_id, type="function", function=NS(name=item.name, arguments=item.arguments))
             for item in response.output if item.type == "function_call"]
    message = NS(role="assistant", content=response.output_text or "", tool_calls=calls)
    return NS(model=response.model, choices=[NS(message=message, finish_reason="tool_calls" if calls else "stop")],
              usage=usage)


def _evaluation_route(state, client, scene, route):
    """One paid comparison call, independent of the live team's scene overrides."""
    from ..services.llm import route_ready
    if (client is not MANAGED or scene != "kasiqa.analyze" or not isinstance(route, str)
            or (route not in model_settings.OPENAI_MODELS and route != "deepseek:deepseek-flash")):
        raise ValueError("不支持该评测模型")
    if not data_safety.cloud_enabled():
        raise RuntimeError("当前配置不允许云端评测")
    if not route_ready(state, route):
        if route.startswith("openai:"):
            raise RuntimeError(_MISSING_OPENAI_KEY)
        raise RuntimeError("评测模型未配置密钥或服务不可用")
    return [route]


def request_budget(client, key, *, evaluation_route=None, allow_cloud=True, citations=(),
                   allow_cloud_image=False, standard_only=False, **kwargs):
    """Plan a batch without invoking a model or changing permissions.

    The send path always rechecks grants, masks inputs and estimates the actual route.
    """
    from ..services import llm
    state, mode = model_settings.snapshot(), current_mode()
    routes = (llm.managed_routes if client is MANAGED else model_settings.routes)(state, mode, key)
    if evaluation_route is not None:
        routes = _evaluation_route(state, client, key, evaluation_route)
    elif client is ollama.LOCAL_ONLY or mode == "local" or (mode == "hybrid" and key == "guide.image"):
        routes = [r for r in routes if r.startswith("local:")] or ["local:" + settings.LOCAL_CHAT_MODEL]
    elif mode in CLOUD_MODES:
        routes = [r for r in routes if not r.startswith("local:")]
    elif mode == "hybrid" and routes and not routes[0].startswith("local:"):
        # Planning must not emit redaction audits or perform any model I/O.
        # Include protected references found inside messages and tool arguments.
        turn = data_safety.Turn(current_actor(), (*_evidence.get(), *(citations or ())),
                                scope="learn" if standard_only else "product" if key.startswith("product.") else "qa",
                                allow_cloud=allow_cloud, allow_image=settings.AI_ALLOW_CLOUD_IMAGES)
        for message in kwargs.get("messages", []):
            for _, _, text in turn._fields(message, outgoing=False):
                turn.refs.update(data_safety.references((text,)))
        if not turn.can_send() and settings.LOCAL_CHAT_MODEL:
            routes = ["local:" + settings.LOCAL_CHAT_MODEL]
    if not routes:
        raise RuntimeError("尚未配置可用模型")
    provider, _, model = routes[0].partition(":")
    if provider == "openai":
        _openai_params(model, kwargs, evaluation=evaluation_route is not None)
    return estimate(provider, model, kwargs)


def complete(client, key, *, citations=(), prompt_variant="", allow_cloud=True,
             allow_cloud_image=False, standard_only=False, evaluation_route=None, **kwargs):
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
    # Only the gateway owns an upstream stream. Clients cannot request raw provider chunks.
    image_grant = allow_cloud_image if key == "guide.image" else settings.AI_ALLOW_CLOUD_IMAGES
    citations = tuple(citations or ())
    turn = data_safety.Turn(current_actor(), (*_evidence.get(), *citations),
                            scope="learn" if standard_only else "product" if agent == "product" else "qa",
                            allow_cloud=allow_cloud, allow_image=image_grant)
    if kwargs.get("stream"):
        turn.reject("unfiltered_stream")
    kwargs["messages"] = turn.prepare(kwargs.get("messages", []))
    if evaluation_route is not None:
        routes = _evaluation_route(state, client, key, evaluation_route)
        version = "model-evaluation.v1"
    else:
        routes = (llm.managed_routes if client is MANAGED else model_settings.routes)(state, mode, key)
    if client is ollama.LOCAL_ONLY or mode == "local" or (mode=="hybrid" and key=="guide.image"):
        routes = [r for r in routes if r.startswith("local:")]
    if mode in CLOUD_MODES:
        routes = [r for r in routes if not r.startswith("local:")]
    if any(not r.startswith("local:") for r in routes) and not turn.can_send():
        routes = [r for r in routes if r.startswith("local:")]
        # Many hybrid workflows normally use the cloud first. A protected document
        # can still be handled by the configured on-device model, with no further route.
        if evaluation_route is None and not routes and mode == "hybrid" and settings.LOCAL_CHAT_MODEL:
            routes = ["local:" + settings.LOCAL_CHAT_MODEL]
        if not routes:
            turn.reject("cloud_denied")
        data_safety.audit(turn.actor, "blocked", "cloud_fallback_denied")
    # Only the meter needs the narrower learning scope on replay. Keep the original
    # provider policy, prompts and cloud grant checks independent of this marker.
    pins = [f"learn:{ref}" for ref in citations] if standard_only else citations
    guarded = key in model_settings.INTERACTIVE and evaluation_route is None
    session = interactive.current() if guarded else None
    for i, route in enumerate(routes):
        interactive.check()
        interrupts.checkpoint()
        provider, _, model = route.partition(":")
        kwargs["model"] = model
        if provider=="local":
            budget = estimate(provider, model, kwargs)
            _check_send()
            try:
                with meter(provider, model, key, version, pins, kwargs, budget=budget,
                           trace_content=evaluation_route is None and turn.trace_content()) as result:
                    if session:
                        session.step("model", "正在使用本地模型生成回答")
                        preview = interactive.Preview(turn, key)
                        response = ollama.complete(**kwargs, preview=preview, _budget=budget)
                        result.append(response)
                        turn.finish(response)
                        interactive.check()
                    else:
                        response = ollama.complete(**kwargs, _budget=budget)
                        result.append(response)
                        turn.finish(response)
                    return response
            except ollama.LocalModelError:
                interactive.check()
                if session and preview.text:
                    raise HTTPException(502, "本地回答未完整生成，请重试。") from None
                if (i+1 == len(routes) or current_mode()=="local" or client is None or
                    (client is MANAGED and not llm.route_ready(state, routes[i+1]))):
                    raise
                tracing.warning("本地模型不可用，转至云端", task=key)
                continue
        if provider == "openai" and (client is None or client is MANAGED) and not state.configured("openai"):
            raise RuntimeError(_MISSING_OPENAI_KEY)
        if current_mode()=="local" or client is None or provider not in ("cloud","vision","deepseek","openai"):
            raise RuntimeError("当前模式不允许使用此模型")
        if provider in ("cloud", "deepseek") and provider != model_settings.chat_provider():
            raise RuntimeError("云端服务已变更，请重新选择模型")
        if provider == "openai":
            _openai_params(model, kwargs, evaluation=evaluation_route is not None)
        if provider=="deepseek" and model in ("deepseek-flash","deepseek-v4-flash","deepseek-v4-pro"):
            kwargs["extra_body"] = {"thinking":{"type":"disabled"}}
        notify = _retry_event.get() if evaluation_route is None else None
        for attempt in range(len(DELAYS)+1):
            interrupts.checkpoint()
            # Re-read current grants after a queue wait, local failure or cloud backoff.
            if not turn.can_send():
                turn.reject("cloud_denied")
            interactive.check()
            budget = estimate(provider, model, kwargs)
            # A task may have changed during backoff or local fallback. Denial is
            # neither a billable attempt nor a provider error eligible for retry.
            _check_send()
            ticket = (interactive_quota.reserve(current_actor(), kwargs, budget=budget)
                      if budget.fits and guarded and client is MANAGED else None)
            try:
                with meter(provider, model, key, version, pins, kwargs, budget=budget,
                           retry=attempt > 0, fallback=i > 0 and attempt == 0,
                           trace_content=evaluation_route is None and turn.trace_content()) as result:
                    if client is MANAGED:
                        try:
                            with llm.cloud_client(provider,state) as active:
                                interactive.check()
                                if session:
                                    session.step("model", f"正在使用 {model} 生成回答")
                                if session and provider in ("deepseek", "openai"):
                                    stream = _cloud_completion(active, provider, dict(kwargs, stream=True,
                                        stream_options={"include_usage": True}, timeout=min(90, settings.CHAT_TIMEOUT)))
                                    response = interactive.read_cloud(stream, turn, key)
                                else:
                                    response = _cloud_completion(active, provider, kwargs)
                                result.append(response)
                                if ticket:
                                    usage = getattr(response, "usage", None)
                                    ticket.settle(getattr(usage, "prompt_tokens", None),
                                                  getattr(usage, "completion_tokens", None))
                                interactive.check()
                        except HTTPException:
                            raise
                        except Exception as exc:
                            raise CloudFailure(exc, attempt) from None
                    else:
                        response = client.chat.completions.create(**kwargs)
                        result.append(response)
                    turn.finish(response)
                    return response
            except CloudFailure as failure:
                if session:
                    interactive.check()
                    if "超时" in str(failure):
                        raise HTTPException(504, "模型等待超时，请重试。") from None
                    raise HTTPException(502, str(failure)) from None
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
