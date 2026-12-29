"""Rate cards, classified usage and non-destructive legacy cost projection."""
from datetime import datetime, timezone
from types import SimpleNamespace as NS

import pytest
from sqlalchemy import create_engine, inspect, text

from app import db
from app.ai_platform import billing
from app.ai_platform.records import Run
from app.config import settings
from app.models import User
from app.services.auth import create_token
from test_core import client

PEAK = datetime(2026, 12, 21, 1, tzinfo=timezone.utc)  # Monday 09:00 in Beijing
LOCAL = "qwen3.8:27b-q4_K_M"


@pytest.mark.parametrize("model, base, cache, generation", [
    ("gpt-6-luna", .1, .01, .5),
    ("gpt-6.1-terra", 1, .05, 5),
    ("gpt-6.2-sol", 2, .1, 10),
    ("gpt-6.3-astra", 8, .4, 40),
    ("gpt-5.4", 2.5, .25, 15),
    ("gpt-5.4-mini", .75, .075, 4.5),
])
def test_openai_standard_long_and_displayed_rates(monkeypatch, model, base, cache, generation):
    monkeypatch.setattr(settings, "AI_USD_CNY_RATE", 7.2)
    rate = next(r for r in billing.openai_rates() if r["model"] == model)
    assert (rate["input"], rate["cached_input"], rate["output"]) == (base, cache, generation)
    assert rate["configured"] is False
    assert rate["long_after"] == (None if model == "gpt-5.4-mini" else 272_000)
    writes = 3_000 if model.startswith("gpt-6") else 0
    assert rate["cache_write_input"] == (base * 1.25 if writes else None)
    usage = NS(prompt_tokens_details=NS(cached_tokens=40_000, cache_write_tokens=writes))
    for n in (272_000, 272_001):
        # Cached tokens count toward the cutoff, which applies to the whole call.
        long = n > 272_000 and model != "gpt-5.4-mini"
        expected = ((n - 40_000 + .25 * writes) * base + 40_000 * cache) * (2 if long else 1)
        expected += 900 * generation * (1.5 if long else 1)
        row = billing.charge("openai", model, n, 900, usage=usage)
        assert row["cached_tokens"] == 40_000
        assert row["pricing"] == ("openai_long" if long else "openai_standard")
        assert row["cost"] == pytest.approx(expected * 7.2 / 1_000_000)
        if long:
            assert (rate["long_input"], rate["long_cached_input"], rate["long_output"]) == (
                2 * base, 2 * cache, 1.5 * generation)


def test_openai_usage_provider_and_override_isolation(monkeypatch):
    model = "gpt-6.2-sol"
    charge = billing.charge
    assert charge("cloud", model, 1, 1)["cost"] is None
    assert charge("openai", "gpt-unknown", 1, 1)["cost"] is None
    assert charge("openai", model, 10_000, 2_000)["cost"] == pytest.approx(.04 * settings.AI_USD_CNY_RATE)
    for incoming, outgoing in [(None, 5), (-1, 7), (7, None), (True, 0), (1, 2.2)]:
        assert charge("openai", model, incoming, outgoing)["pricing"] == "unpriced"
    for details in ({"cached_tokens": -3}, {"cache_write_tokens": False},
                    {"cached_tokens": 900, "cache_write_tokens": 101}):
        result = charge("openai", model, 1_000, 2, usage={"prompt_tokens_details": details})
        assert result["cost"] is None and result["pricing"] == "unpriced"
    monkeypatch.setattr(settings, "AI_PRICES_JSON", '{"gpt-6.2-sol":{"input":4,"cached_input":2,"output":8}}')
    assert [r["model"] for r in billing.openai_rates() if r["configured"]] == [model]
    # Explicit RMB rates are not converted or multiplied by OpenAI's long-context factor.
    row = charge("openai", model, 500_000, 10_000, usage={"prompt_tokens_details": {"cached_tokens": 100_000}})
    assert row["cost"] == pytest.approx(1.88) and row["pricing"] == "configured"
    for broken in ('{"gpt-6.2-sol":{"input":true,"output":1}}', '{"gpt-6.2-sol":"invalid"}', '{'):
        monkeypatch.setattr(settings, "AI_PRICES_JSON", broken)
        assert charge("openai", model, 1, 1)["cost"] is None
        assert len(billing.openai_rates()) == 6


def test_openai_estimate_stays_in_yuan_after_rate_changes(client, monkeypatch):
    model = "gpt-6.2-sol"
    monkeypatch.setattr(settings, "AI_USD_CNY_RATE", 7.0)
    with db.SessionLocal() as session:
        row = Run(trace="exchange-test", actor="price-check", agent="kasiqa", task="analyze",
                  prompt="v1", status="ok", elapsed_ms=100, model=model, mode="chatgpt",
                  input_tokens=10_000, output_tokens=2_000, citations=[],
                  **billing.charge("openai", model, 10_000, 2_000))
        session.add(row)
        session.flush()
        monkeypatch.setattr(settings, "AI_USD_CNY_RATE", 8.0)
        report = billing.report(session.query(Run).filter(Run.id == row.id))
        assert report["summary"]["cloud_calls"] == report["summary"]["priced"] == 1
        assert report["models"][0]["provider"] == "openai"
        assert report["recent"][0]["pricing"] == "openai_standard"
        assert report["summary"]["cost"] == pytest.approx(.28)
        assert billing.charge("openai", model, 10_000, 2_000)["cost"] == pytest.approx(.32)


@pytest.mark.parametrize("model, cost", [
    ("deepseek-flash", 5.02), ("deepseek-v4-flash", 5.02), ("deepseek-chat", 5.02),
    ("deepseek-v4-pro", 18.15),
])
def test_rates_cache_and_timezone(model, cost):
    def price(at, usage):
        return billing.charge("deepseek", model, 1_000_000, 500_000, at=at, usage=usage)

    charged = price(PEAK, NS(prompt_cache_hit_tokens=500_000))
    assert charged["pricing"] == "deepseek_peak" and charged["cached_tokens"] == 500_000
    assert charged["cost"] == pytest.approx(cost)
    for t in (PEAK.replace(hour=4), PEAK.replace(hour=10), PEAK.replace(day=20),
              PEAK.replace(month=10, day=1), PEAK.replace(year=2027, month=6, day=9)):
        charged = price(t, {"prompt_tokens_details": {"cached_tokens": 500_000}})
        assert charged["cost"] == pytest.approx(cost / 2)
        assert charged["pricing"] == "deepseek_offpeak"
    assert price(PEAK.replace(hour=6), NS(prompt_cache_miss_tokens=500_000))["cost"] == pytest.approx(cost)


def test_provider_local_unknown_errors_and_legacy_custom_rates(monkeypatch):
    monkeypatch.setattr(settings, "AI_PRICES_JSON",
                        '{"deepseek-chat":{"input":3,"cached_input":1,"output":5},"embed":{"input":1,"output":0}}')
    charge = billing.charge
    assert charge("local", "deepseek-chat", None, None)["cost"] == 0
    assert charge("cloud", LOCAL, 10, 0)["cost"] is None
    assert charge("vision", "gpt-image", 10, 2)["cost"] is None
    assert charge("deepseek", "deepseek-chat", None, None)["cost"] is None
    assert charge("deepseek", "deepseek-chat", -1, 2)["cost"] is None
    assert charge("deepseek", "deepseek-chat", 100, None)["cost"] is None
    assert charge("deepseek", "deepseek-chat", 10, 20, usage=NS(prompt_cache_hit_tokens=11))["cached_tokens"] is None
    assert charge("deepseek", "deepseek-chat", 1_000_000, 0,
                  usage=NS(prompt_cache_hit_tokens=500_000))["cost"] == 2
    assert charge("cloud", "embed", 400, 0)["cost"] == .0004
    monkeypatch.setattr(settings, "AI_PRICES_JSON", '{"broken":{"input":1e400,"output":-1}}')
    assert charge("cloud", "broken", 1, 0)["cost"] is None


def test_legacy_upgrade(tmp_path, monkeypatch):
    engine = create_engine("sqlite:///" + str(tmp_path / "legacy.db"))
    monkeypatch.setattr(db, "engine", engine)
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE ai_runs (id VARCHAR(32), cost FLOAT)"))
        conn.execute(text("INSERT INTO ai_runs VALUES ('kept', 20)"))
    db.ensure_schema()
    db.ensure_schema()
    assert {col["name"] for col in inspect(engine).get_columns("ai_runs")} >= {
        "provider", "cached_tokens", "mode", "pricing"}
    with engine.connect() as conn:
        assert conn.execute(text("SELECT id, cost FROM ai_runs")).one() == ("kept", 20)


def test_metrics_project_history_preserve_price_and_scope(client, request):
    def cleanup():
        with db.SessionLocal() as session:
            session.query(Run).filter(Run.actor.in_(["bill-reader", "bill-other"])).delete()
            session.query(User).filter_by(username="bill-reader").delete()
            session.commit()
    request.addfinalizer(cleanup)

    def row(trace, model, **kw):
        defaults = dict(actor="bill-reader", agent="kasiqa", task="chat", prompt="v1", status="ok",
                        elapsed_ms=10, input_tokens=1000, output_tokens=50, citations=[], created_at=PEAK)
        return Run(trace=trace, model=model, **{**defaults, **kw})

    with db.SessionLocal() as session:
        user = User(username="bill-reader", role="member", password_hash="unused")
        session.add_all([user, row("free", LOCAL),
                         row("history", "deepseek-chat"),
                         row("initial", "deepseek-chat", cost=.1234),
                         row("new", "deepseek-chat", mode="hybrid", task="review",
                             **billing.charge("deepseek", "deepseek-chat", 1000, 50, at=PEAK,
                                              usage=NS(prompt_cache_hit_tokens=500))),
                         row("missing", "unknown", status="error", input_tokens=None, output_tokens=None,
                             **billing.charge("cloud", "unknown", None, None)),
                         row("private", "elsewhere", actor="bill-other", cost=100)])
        session.commit()
        auth = {"Authorization": "Bearer " + create_token(user)}
    reply = client.get("/api/platform/metrics", headers=auth).json()
    summary = reply["summary"]
    assert summary == reply["agents"]["kasiqa"]
    assert summary["calls"] == 5 and summary["errors"] == 1
    assert summary["input"] == 4000 and summary["output"] == 200 and summary["cached_input"] == 500
    assert summary["local_calls"] == 1 and summary["cloud_calls"] == 4
    assert summary["estimated_history"] == 1 and summary["priced"] == 4 and summary["unpriced"] == 1
    assert summary["cost"] == pytest.approx(.1234 + .0024 + .00142)
    assert len(reply["models"]) == 3 and len(reply["scenes"]) == 4
    rows = {r["trace"]: r for r in reply["recent"]}
    assert "private" not in rows and rows["free"]["cost"] == 0 and rows["free"]["provider"] == "local"
    assert rows["history"]["pricing"] == "history_estimate" and rows["initial"]["cost"] == .1234
    assert rows["new"]["mode"] == "hybrid" and rows["new"]["cached_tokens"] == 500
    assert rows["missing"]["cost"] is None
    assert client.get("/api/platform/metrics").json()["summary"]["cost"] >= 100
    with db.SessionLocal() as session:
        # Legacy estimates must never overwrite recorded charges.
        assert session.query(Run).filter_by(trace="history", actor="bill-reader").one().cost is None
