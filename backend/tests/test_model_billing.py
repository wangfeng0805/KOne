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
