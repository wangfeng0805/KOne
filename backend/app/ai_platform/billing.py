"""Per-request RMB estimates and scoped reports. Never save raw model responses."""
import json
import math
from datetime import datetime, timedelta, timezone

from sqlalchemy import case, func

from ..config import settings
from .records import Run

# Yuan per million tokens (input miss, input hit, output), peak rates.
# https://api-docs.deepseek.com/zh-cn/quick_start/pricing/ 2026-12-20
# Older deepseek-chat records are estimated with the Flash card, not an invoice.
_FLASH = (2, .04, 8)
_DEEPSEEK = {
    "deepseek-flash": _FLASH, "deepseek-v4-flash": _FLASH, "deepseek-v4-flash-vision-exp": _FLASH,
    "deepseek-chat": _FLASH, "deepseek-v4-pro": (9, .30, 27),
}


# Standard Chat Completions, USD per million tokens, verified 2026-12-29.
# https://developers.openai.com/api/docs/pricing
# https://developers.openai.com/api/docs/guides/prompt-caching
# The 272k boundary counts cache hits too. Mini has one rate for its full window.
def _openai_card(base, cached, output, *, writes=False, long_context=True):
    return dict(input=base, cached_input=cached, output=output,
                cache_write_input=base * 1.25 if writes else None,
                long_after=272_000 if long_context else None,
                long_input=base * 2 if long_context else None,
                long_cached_input=cached * 2 if long_context else None,
                long_cache_write_input=base * 2 * 1.25 if writes and long_context else None,
                long_output=output * 1.5 if long_context else None)


_OPENAI = {
    "gpt-6-luna": _openai_card(.1, .01, .5, writes=True),
    "gpt-6.1-terra": _openai_card(1, .05, 5, writes=True),
    "gpt-6.2-sol": _openai_card(2, .1, 10, writes=True),
    "gpt-6.3-astra": _openai_card(8, .4, 40, writes=True),
    "gpt-5.4": _openai_card(2.5, .25, 15),
    "gpt-5.4-mini": _openai_card(.75, .075, 4.5, long_context=False),
}


def openai_rates():
    """Expose reference USD prices and override flags, never the raw server config."""
    try:
        overrides = json.loads(settings.AI_PRICES_JSON)
    except (ValueError, TypeError):
        overrides = {}
    return [dict(model=model, configured=isinstance(overrides, dict) and model in overrides, **card)
            for model, card in _OPENAI.items()]


_BEIJING = timezone(timedelta(hours=8))
# Published holidays, including adjoining days off. Weekends always use off-peak.
# https://www.gov.cn/zhengce/zhengceku/202511/content_7047091.htm
# https://www.gov.cn/zhengce/content/202611/content_7085101.htm
_HOLIDAYS = {
    2026: {1: (1, 3), 2: (15, 23), 4: (4, 6), 5: (1, 5), 6: (19, 21), 9: (25, 27), 10: (1, 7)},
    2027: {1: (1, 3), 2: (5, 13), 4: (3, 5), 5: (1, 5), 6: (9, 9), 9: (15, 15), 10: (1, 7)},
}


def _peak(at):
    # SQLite stores a timezone-naive UTC timestamp.
    local = (at if at.tzinfo else at.replace(tzinfo=timezone.utc)).astimezone(_BEIJING)
    first, last = _HOLIDAYS.get(local.year, {}).get(local.month, (0, 0))
    return (local.weekday() < 5 and not first <= local.day <= last
            and (9 <= local.hour < 12 or 14 <= local.hour < 18))


def _field(obj, name):
    return obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)


def _cached(usage, incoming):
    if type(incoming) is not int or incoming < 0:
        return None
    hit = _field(usage, "prompt_cache_hit_tokens")
    if hit is None:
        hit = _field(_field(usage, "prompt_tokens_details"), "cached_tokens")
    if hit is None:
        miss = _field(usage, "prompt_cache_miss_tokens")
        if type(miss) is int:
            hit = incoming - miss
    return hit if type(hit) is int and 0 <= hit <= incoming else None


def charge(provider, model, incoming, outgoing, *, usage=None, at=None):
    """Return Run keyword arguments. Unavailable cloud usage is never labelled free."""
    cached = _cached(usage, incoming)
    fields = dict(provider=provider, cached_tokens=cached, pricing="unpriced", cost=None)
    if provider == "local":
        return dict(fields, cost=0.0, pricing="free")
    if any(type(n) is not int or n < 0 for n in (incoming, outgoing)):
        return fields
    try:
        writes = 0
        write_rate = 0
        overrides = json.loads(settings.AI_PRICES_JSON)
        if isinstance(overrides, dict) and model in overrides:
            card = overrides[model]
            rates = (card["input"], card.get("cached_input", card["input"]), card["output"])
            if any(isinstance(n, bool) for n in rates):
                return fields
            uncached, hit, output = map(float, rates)
            pricing = "configured"
        elif provider == "openai" and model in _OPENAI:
            card = _OPENAI[model]
            long = card["long_after"] is not None and incoming > card["long_after"]
            prefix = "long_" if long else ""
            pricing = "openai_long" if long else "openai_standard"
            fx = settings.AI_USD_CNY_RATE
            if not math.isfinite(fx) or fx <= 0:
                return fields
            uncached, hit, output = (card[prefix + key] * fx for key in ("input", "cached_input", "output"))
            details = _field(usage, "prompt_tokens_details")
            if _field(details, "cached_tokens") is not None and cached is None:
                return fields
            # GPT-6 default 30-minute cache writes are billed *instead of*
            # ordinary input. Completion tokens already include reasoning.
            count = _field(details, "cache_write_tokens")
            if card["cache_write_input"] is not None and count is not None:
                if type(count) is not int or not 0 <= count <= incoming - (cached or 0):
                    return fields
                writes, write_rate = count, card[prefix + "cache_write_input"] * fx
        elif provider == "deepseek" and model in _DEEPSEEK:
            peak = _peak(at or datetime.now(timezone.utc))
            uncached, hit, output = (v if peak else v / 2 for v in _DEEPSEEK[model])
            pricing = "deepseek_peak" if peak else "deepseek_offpeak"
        else:
            return fields
        if any(v < 0 or not math.isfinite(v) for v in (uncached, hit, output)):
            return fields
        # No cache data means no assumed discount.
        hits = cached or 0
        cost = ((incoming - hits - writes) * uncached + hits * hit
                + writes * write_rate + outgoing * output) / 1_000_000
        if math.isfinite(cost):
            return dict(fields, cost=cost, pricing=pricing)
    except (ValueError, TypeError, KeyError, OverflowError):
        pass
    return fields


def _legacy(row):
    """Read-only projection for data from before provider and mode were recorded."""
    if row.model in _DEEPSEEK:
        provider = "deepseek"
    elif row.model in {"qwen3.8:27b-q4_K_M", "qwen3:8b", "bge-m3:latest"}:
        provider = "local"
    else:
        provider = "unknown"
    if row.cost is not None:
        label = "free" if provider == "local" and row.cost == 0 else "legacy"
        return dict(provider=provider, cost=row.cost, pricing=label)
    fields = charge(provider, row.model, row.input_tokens, row.output_tokens, at=row.created_at)
    if fields["cost"] is not None and provider != "local":
        fields["pricing"] = "history_estimate"
    return fields


def _groups(runs):
    # Aggregate all new calls in SQL. Only older records without a stored
    # provider need per-timestamp projection for historical rates.
    for row in runs.filter(Run.provider.is_not(None)).with_entities(
        Run.provider, Run.model, Run.agent, Run.task, func.count().label("calls"),
        func.sum(case((Run.status != "ok", 1), else_=0)).label("errors"),
        func.sum(Run.input_tokens).label("input"), func.sum(Run.output_tokens).label("output"),
        func.sum(Run.cached_tokens).label("cached_input"),
        func.count(Run.cost).label("priced"), func.sum(Run.cost).label("cost"),
    ).group_by(Run.provider, Run.model, Run.agent, Run.task):
        yield row.provider, row.model, row.agent, row.task, row._asdict()

    for row in runs.filter(Run.provider.is_(None)).with_entities(
        Run.model, Run.agent, Run.task, Run.created_at, Run.input_tokens, Run.output_tokens, Run.cost, Run.status
    ).yield_per(500):
        estimate = _legacy(row)
        yield estimate["provider"], row.model, row.agent, row.task, dict(
            calls=1, errors=int(row.status != "ok"), input=row.input_tokens, output=row.output_tokens,
            cached_input=None, cost=estimate["cost"], priced=int(estimate["cost"] is not None),
            estimated_history=int(estimate["pricing"] == "history_estimate"),
        )


def _total(**labels):
    return dict(labels, calls=0, errors=0, input=None, output=None, cached_input=None,
                cost=None, priced=0, unpriced=0, estimated_history=0, local_calls=0, cloud_calls=0, unknown_calls=0)


def report(runs):
    """All queries derive from the same caller-scoped base query."""
    # A rejected preflight is useful for diagnostics but is not a provider attempt.
    runs = runs.filter(Run.status != "blocked")
    summary, agents, models, scenes = _total(), {}, {}, {}
    for provider, model, agent, task, group in _groups(runs):
        source = provider if provider in {"local", "unknown"} else "cloud"
        for item in (summary, agents.setdefault(agent, _total()),
                     models.setdefault((provider, model), _total(provider=provider, model=model)),
                     scenes.setdefault((agent, task, provider, model),
                                       _total(agent=agent, task=task, provider=provider, model=model))):
            item[source + "_calls"] += group["calls"]
            item["unpriced"] += group["calls"] - group["priced"]
            for field in ("calls", "errors", "input", "output", "cached_input", "cost", "priced", "estimated_history"):
                if group.get(field) is not None:
                    item[field] = (item[field] or 0) + group[field]
    recent = []
    for row in runs.order_by(Run.created_at.desc(), Run.id.desc()).limit(30):
        data = {c.name: getattr(row, c.name) for c in Run.__table__.columns}
        if row.provider is None:
            data.update(_legacy(row))
        recent.append(data)

    def by_volume(item):
        return -item["calls"], item["model"], item["provider"], item.get("agent"), item.get("task")

    return dict(summary=summary, agents=agents, models=sorted(models.values(), key=by_volume),
                scenes=sorted(scenes.values(), key=by_volume), recent=recent)
