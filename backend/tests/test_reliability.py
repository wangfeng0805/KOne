"""Offline AC11. Synthetic outcomes are not production or human-review evidence."""

import json
from pathlib import Path
import subprocess
import sys

import pytest

from scripts.evaluate_reliability import evaluate

EXAMPLE = Path(__file__).parent / "fixtures/reliability.json"
SCRIPT = EXAMPLE.parents[2] / "scripts/evaluate_reliability.py"


@pytest.fixture
def sample():
    return json.loads(EXAMPLE.read_text(encoding="utf-8"))


def test_replay_reports_independent_quality_economics_and_transfer_results(sample):
    reply = subprocess.run([sys.executable, SCRIPT, EXAMPLE], text=True, capture_output=True, timeout=12)
    assert reply.returncode == 0, reply.stderr
    report = json.loads(reply.stdout)
    assert report["kind"] == "synthetic" and not report["business_verified"]
    assert not report["human_reviewed"] and not report["library_written"]
    assert report["baseline"]["p0_missed"]["count"] > 0
    assert report["current"]["p0_missed"]["count"] == 0
    assert report["current"]["p0_missed"]["total"] > 0
    assert report["current"]["wrong_reuse"]["total"] > 0 and not report["new"]
    assert report["current"]["automatic"] == 2 and report["current"]["assisted"] == 1
    assert report["current"]["unknown_usage"] == 1 and report["current"]["unpriced"] == 1
    assert report["current"]["review_minutes"] == 12
    assert report["savings"]["net_minutes"] == 30 - 12 - 4 - 2
    assert report["savings"]["cost"] is None
    assert [r["outcome"] for r in report["execution"]] == ["passed", "failed", "blocked"]
    assert all(r["notice"] == "passed" for r in report["execution"])
    assert report["execution"][1]["remaining"] == "failed"
    assert report["execution"][2]["holder"] == "blocked"
    assert not any(
        rule["expectation"] in reply.stdout for rules in sample["labels"].values() for rule in rules.values()
    )


@pytest.mark.parametrize("field", ["version", "authorization", "stage", "library_version"])
def test_changed_conditions_are_not_comparable(sample, field):
    sample["current"]["transfer"]["scope"][field] = "other"
    with pytest.raises(ValueError, match="对照条件"):
        evaluate(sample)


def test_missing_denominators_are_not_zero_risk(sample):
    for rules in sample["labels"].values():
        for rule in rules.values():
            rule["priority"] = "P1"
    for row in sample["current"].values():
        for point in row["snapshot"]["card"]["items"]:
            point["action"] = "新增"
    result = evaluate(sample)
    assert result["outcome"] == "blocked"
    assert result["current"]["p0_missed"]["rate"] is None
    assert result["current"]["wrong_reuse"]["rate"] is None


def test_lower_cost_cannot_offset_missing_proof_or_wrong_reuse(sample):
    for row in sample["current"].values():
        row["usage"]["cost"] = 0
        row["elapsed_seconds"] = 1
        for point in row["snapshot"]["card"]["items"]:
            if point["action"] == "复用":
                point["case_id"] = 999
    sample["current"]["transfer"]["proofs"]["balance"]["assertion"] = False
    result = evaluate(sample)
    assert result["outcome"] == "failed" and result["new"]
    assert result["current"]["wrong_reuse"]["count"] > 0
    assert any(g["rule_id"] == "balance" for g in result["current"]["proof_gaps"])


def test_no_automated_positive_or_missing_checks_prevents_success(sample):
    for row in sample["current"].values():
        row["completion"] = "assisted"
    assert evaluate(sample)["outcome"] == "blocked"
    sample["current"]["transfer"]["proofs"].pop("balance")
    assert evaluate(sample)["current"]["proof_gaps"]


@pytest.mark.parametrize(
    "change",
    [
        dict(notice=False),
        dict(after=dict(card="D", owner="B", remaining=10)),
        dict(after=dict(card="C", owner="A", remaining=10)),
        dict(after=None),
    ],
)
def test_success_requires_same_card_holder_balance_and_notice(sample, change):
    sample["execution"][0].update(change)
    report = evaluate(sample)
    assert report["outcome"] != "passed"
    assert report["execution"][0]["outcome"] in ("failed", "blocked")
    assert report["current"]["p0_missed"]["count"] == 0
