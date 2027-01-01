"""Preflight one actual model route. Store numerical evidence, never request bodies."""

from collections import defaultdict, deque
from dataclasses import asdict, dataclass
from functools import lru_cache
import json
import math
from pathlib import Path
import re
from threading import Lock

from sqlalchemy import ForeignKey, JSON
from sqlalchemy.orm import Mapped, mapped_column

from ..config import settings
from ..db import Base
from ..domain.usage import usage_groups as usage_groups
from .records import Run


class RunBudget(Base):
    """Optional one-to-one extension. Existing Run rows remain readable without a backfill."""

    __tablename__ = "ai_request_budgets"
    run_id: Mapped[str] = mapped_column(ForeignKey("ai_runs.id", ondelete="CASCADE"), primary_key=True)
    details: Mapped[dict] = mapped_column(JSON)


@dataclass(frozen=True)
class Budget:
    provider: str
    model: str
    window: int
    input_tokens: int
    output_reserve: int
    margin: int
    method: str
    calibration: float
    image_tokens: int

    @property
    def remaining(self):
        return self.window - self.input_tokens - self.output_reserve - self.margin

    @property
    def fits(self):
        return self.remaining >= 0

    def details(self, *, retry=False, fallback=False):
        return dict(asdict(self), remaining=self.remaining, retry=retry, fallback=fallback)


class ContextLimit(ValueError, RuntimeError):
    """A non-retryable capacity result. Never switch providers for this error."""

    def __init__(self, budget):
        self.budget = budget
        target = "本地模型" if budget and budget.provider == "local" else "模型"
        super().__init__(target + "上下文不足，请分段处理资料或缩短输入")


def _config(value, route):
    try:
        mapping = json.loads(value)
    except (TypeError, ValueError):
        return None
    return mapping.get(route) if isinstance(mapping, dict) else None


@lru_cache(maxsize=8)
def _tokenizer(path, mtime):
    from tokenizers import Tokenizer

    tokenizer = Tokenizer.from_file(path)
    tokenizer.no_padding()
    tokenizer.no_truncation()
    return tokenizer


# Keep numbers, code punctuation and short identifiers distinct. Count CJK characters
# individually, not by UTF-8 byte count. Extra margin and measured ratios cover overhead.
_ASCII = re.compile(r"[a-zA-Z]+|[0-9]+|[ \t]+|[\U00010000-\U0010ffff]")


def _count(text, route):
    filename = _config(settings.AI_TOKENIZER_FILES_JSON, route)
    if isinstance(filename, str) and filename:
        try:
            path = Path(filename)
            if path.is_file():
                stamp = path.stat().st_mtime_ns
                encoder = _tokenizer(str(path), stamp)
                return len(encoder.encode(text, add_special_tokens=False).ids), f"tokenizer.json@{stamp}"
        except Exception:
            # Invalid/missing local vocabularies must never trigger a remote fetch.
            pass
    tokens = len(text)
    for word in _ASCII.finditer(text):
        n = word.end() - word.start()
        if ord(text[word.start()]) > 0xFFFF:
            tokens += 2
        else:
            tokens -= n - math.ceil(n / 3)
    return tokens, "mixed-text-v1"


# Per-process, per-route rolling calibration. Do not reduce the estimate for a
# subsequent task merely because an earlier document was cheaper to tokenize.
_ratios = defaultdict(lambda: deque(maxlen=32))
_lock = Lock()


def calibrate(budget, incoming):
    if (
        budget is None
        or budget.image_tokens
        or budget.input_tokens < 512
        or type(incoming) is not int
        or incoming <= 0
    ):
        return
    ratio = incoming * budget.calibration / budget.input_tokens
    with _lock:
        _ratios[budget.provider, budget.model, budget.method].append(ratio)


def estimate(provider, model, params):
    route = f"{provider}:{model}"
    configured = _config(settings.AI_CONTEXT_LIMITS_JSON, route)
    window = configured if type(configured) is int and configured > 0 else None
    if provider == "local":
        window = min(window or settings.LOCAL_CHAT_CONTEXT, settings.LOCAL_CHAT_CONTEXT)
    # Policy ceiling for a remote deployment whose actual window wasn't configured.
    window = window or 32768
    output = params.get("max_completion_tokens") or params.get("max_tokens") or 4096
    if type(output) is not int or output < 1:
        raise ValueError("请设置有效的模型输出上限")
    messages, images = [], 0
    for msg in params.get("messages", []):
        if isinstance(msg.get("content"), list):
            parts = []
            for part in msg["content"]:
                if part.get("type") == "image_url":
                    images += 1
                else:
                    parts.append(part)
            msg = dict(msg, content=parts)
        messages.append(msg)
    # Include the entire conversation, nested tool arguments, responses, top-level
    # schemas and JSON response constraints. Transport flags do not enter the context.
    fields = (
        "tools",
        "tool_choice",
        "functions",
        "function_call",
        "response_format",
        "parallel_tool_calls",
        "reasoning_effort",
    )
    payload = dict(messages=messages, **{k: params[k] for k in fields if k in params})
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    counted, method = _count(text, route)
    with _lock:
        ratios = sorted(_ratios.get((provider, model, method), ()))
    factor = 1.0
    if len(ratios) >= 3:
        factor = max(1.0, min(2.0, ratios[math.ceil(len(ratios) * 0.95) - 1]))
    image_tokens = images * 4096
    raw = counted + 128 + len(messages) * 16
    return Budget(
        provider,
        model,
        window,
        math.ceil(raw * factor) + image_tokens,
        output,
        max(128, min(2048, window // 32)),
        method,
        factor,
        image_tokens,
    )


def _total():
    return dict(
        calls=0,
        errors=0,
        blocked=0,
        retries=0,
        fallbacks=0,
        unknown_usage=0,
        unpriced=0,
        input_tokens=0,
        output_tokens=0,
        estimated_input=None,
        cost=None,
    )


def task_usage(db, owner, job_id):
    """Bound to a previously authorized task. Each Run primary key is one attempt."""
    return _summarize(_runs(db, owner).filter(Run.trace == job_id))


def _runs(db, owner):
    return (
        db.query(Run, RunBudget.details)
        .outerjoin(RunBudget, RunBudget.run_id == Run.id)
        .filter(Run.actor == owner)
    )


def _summarize(rows):
    result, stages, models = _total(), {}, set()
    for row, details in rows:
        details = details or {}
        stage = stages.setdefault(f"{row.agent}.{row.task}", _total())
        for item in (result, stage):
            if row.status == "blocked":
                item["blocked"] += 1
                continue
            models.add(f"{row.provider or 'unknown'}:{row.model}")
            item["calls"] += 1
            item["errors"] += int(row.status != "ok")
            item["retries"] += int(details.get("retry", False))
            item["fallbacks"] += int(details.get("fallback", False))
            if details:
                item["estimated_input"] = (item["estimated_input"] or 0) + details["input_tokens"]
            if row.input_tokens is None or row.output_tokens is None:
                item["unknown_usage"] += 1
            elif row.cost is None:
                item["unpriced"] += 1
            if row.cost is not None:
                item["cost"] = (item["cost"] or 0.0) + row.cost
            item["input_tokens"] += row.input_tokens or 0
            item["output_tokens"] += row.output_tokens or 0
    return dict(result, stages=stages, models=sorted(models))


def observation(db, user):
    """Rolling 14-day cohort by first request. No messages, evidence or per-job IDs in the report."""
    from datetime import datetime, timedelta, timezone
    from itertools import groupby
    from sqlalchemy import func
    from ..models import GenerationJob as Job
    from ..services import delivery_review

    since = datetime.now(timezone.utc) - timedelta(days=14)
    recent = (
        db.query(Run.trace)
        .filter(Run.actor == user.username, Run.status != "blocked")
        .group_by(Run.trace)
        .having(func.min(Run.created_at) >= since)
    )
    columns = (
        Job.id,
        Job.state["attachment_ids"],
        Job.state["delivery_review"]["story_id"].as_integer(),
        Job.state["delegation"]["employee"].as_string(),
        Job.state["review_source_count"].as_integer(),
    )
    query = db.query(*columns).filter(Job.owner == user.username, Job.id.in_(recent))
    visible = delivery_review.visible_jobs(db, user, query)
    kinds = {}
    for key, files, review, assigned, count in visible:
        kind = "研发双审" if review else "数字员工" if assigned else "自己测试"
        kinds[key] = (kind, (count or 0) if review else len(files or []))
    rows = (
        _runs(db, user.username)
        .filter(Run.trace.in_(visible.with_entities(Job.id)))
        .order_by(Run.trace)
        .yield_per(200)
    )
    samples = []
    for key, group in groupby(rows, key=lambda pair: pair[0].trace):
        if key in kinds:
            kind, count = kinds[key]
            samples.append(dict(task_type=kind, document_count=count, usage=_summarize(group)))
    return dict(days=14, groups=usage_groups(samples))
