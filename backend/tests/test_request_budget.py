"""AC04/10 budgets and task accounting. No provider or remote vocabulary."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from types import SimpleNamespace as NS
import json

import pytest

from app.ai_platform import gateway, interactive_quota, model_settings
from app.ai_platform.model_mode import use_mode
from app.config import settings
from app.db import SessionLocal
from app.models.platform import InteractiveUsage
from app.services import llm, ollama
from test_core import client

QUESTION = ("整卡转赠成功后剩余次数保持不变。" * 400)[:5000]
SCENE = "kasiqa.coverage"


def request(text=QUESTION, **opts):
    return dict(messages=[dict(role="user", content=text)], max_tokens=8192, **opts)


def test_preflight_chinese_and_full_tool_history(monkeypatch):
    monkeypatch.setattr(settings, "LOCAL_CHAT_CONTEXT", 32768)
    args = request()
    tools = [dict(type="function", function=dict(name="lookup", description="说明" * 1000))]
    with use_mode("local"):
        base = gateway.request_budget(None, SCENE, **args)
        assert base.fits and base.window == 32768 and 3500 < base.input_tokens < 7800
        assert base.margin > 0 and base.remaining == 32768 - base.margin - base.input_tokens - 8192
        assert interactive_quota.estimate(args) < 16000
        args.update(tools=tools)
        enhanced = gateway.request_budget(None, SCENE, **args)
        assert enhanced.input_tokens > base.input_tokens + 1500
        assert interactive_quota.estimate(args) > interactive_quota.estimate(request())
        args["messages"].extend(
            [
                dict(
                    role="assistant",
                    content="",
                    tool_calls=[
                        dict(
                            id="t1",
                            type="function",
                            function=dict(name="lookup", arguments=json.dumps({"ids": list(range(500))})),
                        )
                    ],
                ),
                dict(role="tool", tool_call_id="t1", content=QUESTION),
            ]
        )
        history = gateway.request_budget(None, SCENE, **args)
        assert history.input_tokens > enhanced.input_tokens + 5200
        args["messages"].append(
            dict(
                role="user",
                content=[dict(type="image_url", image_url={"url": "data:image/png;base64," + "A" * 90000})],
            )
        )
        images = gateway.request_budget(None, SCENE, **args)
        assert 4096 <= images.input_tokens - history.input_tokens < 4600
        args.update(max_tokens=20000)
        assert not gateway.request_budget(None, SCENE, **args).fits


def test_guard_blocks_before_egress_and_fallback(client, monkeypatch):
    monkeypatch.setattr(settings, "LOCAL_CHAT_MODEL", "long-budget-test")
    monkeypatch.setattr(settings, "LOCAL_CHAT_CONTEXT", 32768)
    monkeypatch.setattr(ollama, "_send", lambda _: pytest.fail("local send despite oversized request"))
    from app.ai_platform import activity

    events = []
    with activity.listen(events.append), gateway.track("limited", "blocked"), use_mode("hybrid"):
        with pytest.raises(gateway.ContextLimit) as err:
            gateway.complete(object(), SCENE, **request(QUESTION * 7))
        assert err.value.budget.remaining < 0
    with SessionLocal() as db:
        from app.ai_platform import billing
        from app.models.platform import Run

        usage = gateway.task_usage(db, "limited", "blocked")
        assert usage["blocked"] == 1 and usage["calls"] == usage["unknown_usage"] == 0
        assert usage["cost"] is None
        assert db.query(Run).filter_by(trace="blocked", actor="limited").one().cost is None
        totals = billing.report(db.query(Run).filter_by(trace="blocked", actor="limited"))["summary"]
        assert totals["calls"] == 0 and totals["cost"] is None
        from app.api import traces
        from app.services import matrix
        from datetime import datetime

        stats = matrix.new_analysis()
        matrix.count_usage(stats, db.query(Run).filter_by(trace="blocked", actor="limited"))
        row = NS(
            job_id="blocked",
            title="#123 合成",
            actor="limited",
            status="coverage",
            mode="hybrid",
            rating=None,
            rating_comment="",
            updated_at=datetime.now(),
        )
        assert stats["calls"] == traces._rows(db, [row], datetime.min)[0]["calls"] == 0
        from app.services import insights

        totals = insights.efficiency(db, NS(role="qa", username="limited", id=-1), 7)["current"]
        assert totals["calls"] == totals["unpriced"] == totals["errors"] == 0
        assert not events and not activity.personal(db, "limited")["items"]


def test_final_budget_matches_native_output_bound(monkeypatch):
    payloads = []

    def send(data):
        payloads.append(data)
        return dict(message=dict(content="ok"))

    monkeypatch.setattr(ollama, "_send", send)
    with use_mode("local"), gateway.collect("tester") as records:
        gateway.complete(None, SCENE, messages=request()["messages"], max_completion_tokens=730)
    assert payloads[0]["options"]["num_predict"] == records[0]._budget["output_reserve"] == 730


@pytest.mark.parametrize("outgoing", [18, None])
def test_incomplete_cloud_receipt_keeps_known_usage_only(monkeypatch, outgoing):
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "fixture-only")
    monkeypatch.setattr(model_settings, "_state", model_settings.State(mode="chatgpt"))

    @contextmanager
    def cloud(*_):
        usage = NS(input_tokens=62)
        if outgoing is not None:
            usage.output_tokens = outgoing
        yield NS(responses=NS(create=lambda **kwargs: NS(status="incomplete", usage=usage)))

    monkeypatch.setattr(llm, "cloud_client", cloud)
    tools = [dict(type="function", function=dict(name="lookup"))]
    with use_mode("chatgpt"), gateway.collect("tester") as records, pytest.raises(gateway.CloudFailure):
        gateway.complete(gateway.MANAGED, SCENE, **request(tools=tools))
    (attempt,) = records
    assert attempt.status == "error" and attempt.input_tokens == 62 and attempt.output_tokens == outgoing
    assert (attempt.cost is None) == (outgoing is None)


def test_preflight_respects_image_and_document_grants(monkeypatch):
    monkeypatch.setattr(settings, "LOCAL_CHAT_MODEL", "protected-budget")
    monkeypatch.setattr(settings, "AI_ALLOW_CLOUD_IMAGES", False)
    with use_mode("hybrid"):
        args = request([dict(type="image_url", image_url={"url": "data:image/png;base64,cGlj"})])
        assert gateway.request_budget(object(), "kasiqa.generate", **args).provider == "local"
        assert (
            gateway.request_budget(object(), "kasiqa.generate", citations=["ek:1:2:3"], **request()).provider
            == "local"
        )


def test_invalid_output_with_known_usage(client, monkeypatch):
    monkeypatch.setattr(settings, "LOCAL_CHAT_MODEL", "incomplete-local")
    monkeypatch.setattr(
        ollama,
        "_send",
        lambda _: dict(
            message=dict(content="截断"), done_reason="length", prompt_eval_count=5100, eval_count=90
        ),
    )
    with gateway.track("qa", "incomplete"), use_mode("local"):
        with pytest.raises(ollama.LocalModelError):
            gateway.complete(None, SCENE, **request())
    with SessionLocal() as db:
        usage = gateway.task_usage(db, "qa", "incomplete")
        assert usage["errors"] == 1 and usage["unknown_usage"] == 0
        assert usage["input_tokens"] == 5100 and usage["output_tokens"] == 90


def test_historic_unpriced_and_partially_reported_calls(client):
    with gateway.track("qa", "history"):
        with gateway.meter("cloud", "unpriced", "kasiqa.chat", "v0") as result:
            result.append(NS(usage=NS(prompt_tokens=150, completion_tokens=10)))
        with gateway.meter("cloud", "unpriced", "kasiqa.analyze", "v0") as result:
            result.append(NS(usage=NS(prompt_tokens=900, completion_tokens=None)))
    with SessionLocal() as db:
        summary = gateway.task_usage(db, "qa", "history")
        assert summary["calls"] == 2 and summary["unpriced"] == 1 and summary["unknown_usage"] == 1
        assert summary["cost"] is None and summary["estimated_input"] is None
        assert summary["input_tokens"] == 1050 and summary["output_tokens"] == 10


def test_final_output_and_explicit_window(monkeypatch):
    with use_mode("chatgpt"):
        estimate = gateway.request_budget(object(), SCENE, **request())
        assert estimate.provider == "openai" and estimate.output_reserve == 8192 + 2048
        monkeypatch.setattr(
            settings, "AI_CONTEXT_LIMITS_JSON", json.dumps({"openai:" + estimate.model: 15000})
        )
        with pytest.raises(gateway.ContextLimit):
            gateway.complete(object(), SCENE, **request())


def test_offline_tokenizer_and_calibration(monkeypatch, tmp_path):
    from tokenizers import Tokenizer, models

    name = "private-fixture"
    monkeypatch.setattr(settings, "LOCAL_CHAT_MODEL", name)
    with use_mode("local"):
        fallback = gateway.request_budget(None, SCENE, **request())
        tok = Tokenizer(models.WordLevel({"[UNK]": 0}, unk_token="[UNK]"))
        tok.enable_truncation(1)
        from tokenizers.pre_tokenizers import Whitespace

        tok.pre_tokenizer = Whitespace()
        path = tmp_path / "tokenizer.json"
        tok.save(str(path))
        monkeypatch.setattr(settings, "AI_TOKENIZER_FILES_JSON", json.dumps({"local:" + name: str(path)}))
        matched = gateway.request_budget(None, SCENE, **request("A " * 5000))
        assert matched.method != fallback.method and 5000 <= matched.input_tokens < 5500
        monkeypatch.setattr(settings, "AI_TOKENIZER_FILES_JSON", "{}")
        monkeypatch.setattr(
            ollama, "_send", lambda _: dict(message=dict(content="ok"), prompt_eval_count=6800, eval_count=5)
        )
        for _ in range(3):
            with gateway.collect("qa"):
                gateway.complete(None, SCENE, **request())
        assert gateway.request_budget(None, SCENE, **request()).input_tokens > fallback.input_tokens


def test_task_rollup_and_replayed_receipts(client, monkeypatch):
    from app.ai_platform.request_budget import RunBudget

    monkeypatch.setattr(settings, "AI_INTERACTIVE_DAILY_TOKENS", 0)
    monkeypatch.setattr(settings, "CHAT_API_KEY", "fake")
    monkeypatch.setattr(settings, "LOCAL_CHAT_MODEL", "budget-test")
    monkeypatch.setattr(model_settings, "chat_provider", lambda: "deepseek")
    monkeypatch.setattr(settings, "CHAT_MODEL", "deepseek-chat")
    monkeypatch.setattr(ollama, "_send", lambda _: (_ for _ in ()).throw(TimeoutError()))
    monkeypatch.setattr(gateway, "sleep", lambda _: None)
    counts = []

    def send(**kwargs):
        counts.append(1)
        if len(counts) == 1:
            raise TimeoutError()
        return NS(choices=[NS(message=NS(content="ok"))], usage=NS(prompt_tokens=5000, completion_tokens=80))

    @contextmanager
    def cloud(*_):
        yield NS(chat=NS(completions=NS(create=send)))

    monkeypatch.setattr(llm, "cloud_client", cloud)
    args = request()
    with use_mode("hybrid"), gateway.collect("qa", "task-1") as records, gateway.job_retries(lambda _: None):
        gateway.complete(gateway.MANAGED, SCENE, **args)
        gateway.complete(gateway.MANAGED, "kasiqa.generate", **args)
    assert len(records) == 4
    gateway.persist(records[:1], "qa")
    gateway.persist(records, "qa")
    with SessionLocal() as db:
        rows = db.query(RunBudget).filter(RunBudget.run_id.in_([r.id for r in records])).all()
        assert len(rows) == 4
        for row in rows:
            assert row.details["method"] and row.details["output_reserve"] == 8192
            assert row.details["remaining"] > 0 and QUESTION not in str(row.details)
        assert not db.query(InteractiveUsage).filter_by(actor="qa").count()
        summary = gateway.task_usage(db, "qa", "task-1")
        assert summary["calls"] == 4 and summary["unknown_usage"] == 2 and summary["unpriced"] == 0
        assert summary["cost"] > 0 and summary["estimated_input"] > 0
        assert summary["input_tokens"] == 10000 and summary["output_tokens"] == 160
        assert summary["retries"] == summary["fallbacks"] == 1
        assert summary["stages"]["kasiqa.generate"]["calls"] == 1
        assert gateway.task_usage(db, "another", "task-1")["calls"] == 0


def test_observation_quantiles_exclude_incomplete_usage():
    def sample(value, **changes):
        usage = dict(
            calls=1,
            models=["local:demo"],
            input_tokens=value,
            output_tokens=0,
            unknown_usage=0,
            unpriced=0,
            cost=float(value),
        )
        usage.update(changes)
        return dict(task_type="自己测试", document_count=2, usage=usage)

    groups = gateway.usage_groups(
        [
            sample(10),
            sample(20),
            sample(999, unknown_usage=1),
            sample(30, unpriced=1),
            sample(40, models=["cloud:other"]),
        ]
    )
    assert len(groups) == 2
    group = next(g for g in groups if g["tasks"] == 4)
    assert group["tokens_p50"] == 20 and 20 < group["tokens_p95"] <= 30
    assert group["unknown_tasks"] == group["unpriced_tasks"] == 1
    assert 10 <= group["cost_p50"] <= 20 and group["cost_p95"] <= 20


def test_parallel_settlement_is_idempotent(client):
    ticket = interactive_quota.reserve("settled", request())
    with ThreadPoolExecutor(max_workers=4) as workers:
        list(workers.map(lambda _: ticket.settle(4000, 123), range(10)))
    with SessionLocal() as db:
        assert db.query(InteractiveUsage).filter_by(actor="settled").one().tokens == 4123
