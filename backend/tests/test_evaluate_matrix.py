"""离线评测只接收固定标注和脱敏矩阵，不依赖业务库或在线模型。"""
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

from test_coverage_matrix import matrix as coverage_db


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "backend/scripts/evaluate_matrix.py"
EXAMPLES = ROOT / "docs/qa/examples"
LABEL = dict(expectation="退款金额不得高于实付", priority="P0", allowed_case_ids=[11])


def point(key, **fields):
    return dict({"id": key, "point": "脱敏正文不应进入日志", "selected": True, "action": "新增"}, **fields)


def sample(items, links, **fields):
    return {"card": dict(type="coverage", items=items, **fields), "rule_by_point": links}


def run(tmp_path, labels, current, baseline=None):
    paths = []
    for name, data in (("labels", labels), ("current", current), ("baseline", baseline)):
        if data is not None:
            path = tmp_path / (name + ".json")
            path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
            if name == "baseline":
                paths.append("--baseline")
            paths.append(path)
    return subprocess.run([sys.executable, SCRIPT, *paths], capture_output=True, text=True, timeout=10)


def test_production_card_uses_fixed_rules_not_matrix_sequence(coverage_db, tmp_path):
    from app.services import matrix

    coverage, db = coverage_db
    job = SimpleNamespace(id="upload", owner="qa", state=dict(
        library_id=1, attachment_ids=[1], confirmed={}, message="", delegation={"sources": ["database"]}))
    card = matrix.draft_card(db, job, coverage.build_coverage)
    reused = next(p for p in card["items"] if p["action"] == "复用")
    limit = next(p for p in card["items"] if p["dimension"] == "边界值")
    labels = {"upload": {
        "ACL": dict(LABEL, expectation="仅管理员可上传", allowed_case_ids=[42]),
        "SIZE": dict(LABEL, expectation="图片上限 10 MB", priority="P1", allowed_case_ids=[]),
    }}
    links = {p["id"]: None for p in card["items"]}
    links.update({reused["id"]: "ACL", limit["id"]: "SIZE"})
    current = {"upload": {"card": card, "rule_by_point": links}}
    result = run(tmp_path, labels, current)
    assert result.returncode == 1, result.stderr
    report = json.loads(result.stdout)["current"]
    assert report["missed"] == {"count": 1, "total": 2, "rate": 0.5}
    assert report["p0_missed"]["rate"] == 1
    assert report["wrong_reuse"] == {"count": 0, "total": 1, "rate": 0}
    assert report["issues"][0]["rule_id"] == "ACL"
    assert report["issues"][0]["points"] == {reused["id"]: "unselected"}
    assert "管理员" not in result.stdout
    reused["selected"] = True
    assert run(tmp_path, labels, current).returncode == 0


def test_misses_use_the_label_denominator_and_report_blockers(tmp_path):
    labels = {"refund": {k: dict(LABEL, priority="P1") for k in "ABCDE"}}
    items = [point("T1", exclusion="范围外"), point("T2", action="待确认", selected=False),
             point("T3", stale_evidence=True), point("T4", selected=False), point("T5", action="补充")]
    result = run(tmp_path, labels, {"refund": sample(items, dict(zip(["T1", "T2", "T3", "T4", "T5"], "ABCDD")))})
    assert result.returncode == 1, result.stderr
    report = json.loads(result.stdout)["current"]
    assert report["missed"] == {"count": 4, "total": 5, "rate": 0.8}
    assert report["p0_missed"]["rate"] is None
    assert report["wrong_reuse"]["rate"] is None
    assert {issue["rule_id"]: issue["points"] for issue in report["issues"]} == {
        "A": {"T1": "excluded"}, "B": {"T2": "pending"}, "C": {"T3": "stale"}, "E": {},
    }
    assert "脱敏正文" not in result.stdout


def test_wrong_reuse_is_checked_per_proposal_even_if_another_point_covers_the_rule(tmp_path):
    items = [point("T1", action="复用", case_ids=[11, 12]), point("T2", action="复用"),
             point("T3", action="复用", case_id=11, stale_case=True, selected=False),
             point("T4", action="复用", case_id=11)]
    result = run(tmp_path, {"A": {"R": LABEL}}, {"A": sample(items, {p["id"]: "R" for p in items})})
    assert result.returncode == 1, result.stderr
    report = json.loads(result.stdout)["current"]
    assert report["wrong_reuse"] == {"count": 3, "total": 4, "rate": 0.75}
    assert report["missed"]["count"] == 0
    assert {i["point_id"]: i["reason"] for i in report["issues"]} == {
        "T1": "unexpected_case", "T2": "missing_case", "T3": "stale_case",
    }


def test_equal_rates_cannot_hide_new_failures_across_samples(tmp_path):
    labels = {k: {"R": LABEL} for k in ("a", "b")}
    ok, empty = sample([point("T1")], {"T1": "R"}), sample([], {})
    result = run(tmp_path, labels, {"a": empty, "b": ok}, {"b": empty, "a": ok})
    assert result.returncode == 1, result.stderr
    report = json.loads(result.stdout)
    assert report["delta"] == {"missed": 0, "p0_missed": 0, "wrong_reuse": None}
    assert [i["sample_id"] for i in report["new"]] == ["a"]
    assert [i["sample_id"] for i in report["resolved"]] == ["b"]


def test_reordering_preserves_wrong_reuse_but_rate_increase_fails(tmp_path):
    labels = {"a": {"R": LABEL}}
    bad = point("T1", action="复用", case_id=22)
    ok = point("T2", action="复用", case_id=11)
    before = {"a": sample([bad, ok], {"T1": "R", "T2": "R"})}
    after = {"a": sample([dict(bad, id="T3"), point("T4")], {"T3": "R", "T4": "R"})}
    result = run(tmp_path, labels, after, before)
    assert result.returncode == 1, result.stderr
    report = json.loads(result.stdout)
    assert report["delta"]["wrong_reuse"] == 0.5 and report["new"] == report["resolved"] == []


@pytest.mark.parametrize("invalid", [
    {}, {"A": sample([point("T1")], {})}, {"A": sample([], {"T1": "R"})},
    {"A": sample([point("T1")], {"T1": "UNKNOWN"})},
    {"A": sample([point("T1", action="复用")], {"T1": None})},
    {"A": sample([point("T1"), point("T1")], {"T1": "R"})},
    {"A": sample([point("T1", selected="false")], {"T1": "R"})},
    {"A": sample([point("T1", action="脱敏正文")], {"T1": "R"})},
    {"A": sample([], {}, analysis={"status": "paused"})},
    {"A": sample([], {}, cursor=1, total_parts=2)}, '{"A":{}, "A":{}}', '{"脱敏正文":',
])
def test_incomplete_or_ambiguous_input_is_not_scored(tmp_path, invalid):
    result = run(tmp_path, {"A": {"R": LABEL}}, invalid)
    assert result.returncode == 2 and not result.stdout
    assert "current" in result.stderr and "脱敏正文" not in result.stderr and "Traceback" not in result.stderr


def test_documented_examples_run_in_both_directions():
    command = [sys.executable, SCRIPT, EXAMPLES / "refund-rules.json"]
    before, after = (EXAMPLES / f"refund-{name}.json" for name in ("before", "after"))
    improved = subprocess.run([*command, after, "--baseline", before], capture_output=True, text=True)
    assert improved.returncode == 0, improved.stderr
    report = json.loads(improved.stdout)
    assert report["current"]["missed"]["count"] == 0 and len(report["resolved"]) == 3
    regressed = subprocess.run([*command, before, "--baseline", after], capture_output=True, text=True)
    assert regressed.returncode == 1
    assert json.loads(regressed.stdout)["new"] == report["resolved"]


@pytest.mark.parametrize("labels", [
    {}, {"A": {}}, {"A": {"R": dict(LABEL, allowed_case_ids=[True])}},
    {"A": {"R": dict(LABEL, priority="P00")}}, '{"A":{"R":{}, "R":{}}}',
])
def test_empty_or_invalid_labels_are_not_a_perfect_run(tmp_path, labels):
    result = run(tmp_path, labels, {"A": sample([], {})})
    assert result.returncode == 2 and "labels" in result.stderr and not result.stdout


def test_mismatched_baseline_is_rejected(tmp_path):
    result = run(tmp_path, {"A": {"R": LABEL}}, {"A": sample([], {})}, {"B": sample([], {})})
    assert result.returncode == 2 and "baseline" in result.stderr and not result.stdout


def test_same_number_of_reuse_errors_for_different_cases_is_a_regression(tmp_path):
    def output(case_id):
        return {"a": sample([point("T1", action="复用", case_ids=[11, case_id])], {"T1": "R"})}

    result = run(tmp_path, {"a": {"R": LABEL}}, output(22), output(33))
    assert result.returncode == 1
    report = json.loads(result.stdout)
    assert report["new"][0]["case_ids"] == [22]
    assert report["resolved"][0]["case_ids"] == [33]


@pytest.mark.parametrize(("before", "after", "new", "resolved"), [
    ([[22, 33]], [[22]], [], [[33]]),
    ([[22, 33]], [[22, 44]], [[44]], [[33]]),
    ([[22], [33]], [[22, 33], [22]], [[22]], []),
    ([[22, 33], [22]], [[22], [33]], [], [[22]]),
])
def test_unexpected_cases_compare_individual_occurrences_per_rule(tmp_path, before, after, new, resolved):
    def output(groups):
        items = [point(f"T{i}", action="复用", case_ids=ids) for i, ids in enumerate(groups)]
        return {"a": sample(items, {item["id"]: "R" for item in items})}

    result = run(tmp_path, {"a": {"R": LABEL}}, output(after), output(before))
    report = json.loads(result.stdout)
    assert report["delta"] == {"missed": 0, "p0_missed": 0, "wrong_reuse": 0}
    assert report["baseline"]["wrong_reuse"]["count"] == len(before)
    assert report["current"]["wrong_reuse"]["count"] == len(after)
    assert [issue["case_ids"] for issue in report["new"]] == new
    assert [issue["case_ids"] for issue in report["resolved"]] == resolved
    assert result.returncode == int(bool(new))


@pytest.mark.parametrize("progress", [
    dict(parts=[{"status": "待分析"}]),
    dict(cursor=1, total_parts=1),
    dict(analysis={"status": "completed"}),
    dict(parts=None),
    dict(cursor=1, total_parts=1, analysis={"status": "completed"}),
    dict(cursor=1, total_parts=1, analysis={"status": "completed"}, parts=[]),
    dict(cursor=1, total_parts=1, analysis={"status": "completed"}, parts=[{"status": "待分析"}]),
    dict(cursor=1, total_parts=1, analysis={"status": "completed"}, parts=[{"status": "资料缺失"}]),
    dict(cursor=1, total_parts=1, analysis={"status": "completed"}, parts=[{}]),
])
def test_partial_batch_metadata_never_scores_as_complete(tmp_path, progress):
    current = {"A": sample([point("T1")], {"T1": "R"}, **progress)}
    result = run(tmp_path, {"A": {"R": LABEL}}, current)
    assert result.returncode == 2 and "current" in result.stderr and not result.stdout


def test_finished_part_without_points_still_counts_as_a_miss(tmp_path):
    current = {"A": sample([], {}, cursor=1, total_parts=1, analysis={"status": "completed"},
                            parts=[{"status": "未提取测试点"}])}
    result = run(tmp_path, {"A": {"R": LABEL}}, current)
    assert result.returncode == 1
    assert json.loads(result.stdout)["current"]["missed"]["rate"] == 1
