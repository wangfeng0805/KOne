"""AC11 只读合成样本回放，分别核对设计、模拟执行和成本。无需连接数据库或模型。

在仓库根目录执行
    .venv/bin/python backend/scripts/evaluate_reliability.py backend/tests/fixtures/reliability.json

单个 UTF-8 JSON 中 labels 使用 evaluate_matrix 的标注格式。baseline 与 current 逐样本
提供相同 scope、各自的 snapshot、proofs、completion、审核工时和调用汇总。proofs 表示
样例预置的引文和草稿核对记录，脚本不推断自然语言语义。execution 依次模拟正确回读、
错误扣减及缺失回读。只输出指标和脱敏编号。退出 0 表示合成回放符合预期，1 表示退化
或缺少证据，2 表示文件格式错误或不适合比较。任何结果均不授权入库、发布或真实转赠。
"""

import argparse
import json
from pathlib import Path
import sys
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StrictBool, TypeAdapter

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.domain.usage import usage_groups
from scripts import evaluate_matrix as scoring

Number = Annotated[float, Field(ge=0, strict=True, allow_inf_nan=False)]
Count = Annotated[int, Field(ge=0, strict=True)]
Key = scoring.Key


class Scope(BaseModel, extra="forbid"):
    version: Key
    library_version: Key
    authorization: Key
    stage: Key
    task_type: Literal["personal", "zentao", "delivery"]
    document_count: scoring.CaseId


class Usage(BaseModel):
    models: list[Annotated[str, Field(pattern=r"^[A-Za-z0-9_.:-]{1,96}$")]] = Field(min_length=1)
    calls: Count
    unknown_usage: Count
    unpriced: Count
    input_tokens: Count
    output_tokens: Count
    cost: Number | None


class Proof(BaseModel, extra="forbid"):
    citation: StrictBool
    assertion: StrictBool


class Sample(BaseModel, extra="forbid"):
    scope: Scope
    completion: Literal["automatic", "assisted"]
    snapshot: scoring.Snapshot
    proofs: dict[Key, Proof]
    elapsed_seconds: Number
    review_minutes: Number
    usage: Usage


class Card(BaseModel, extra="forbid"):
    card: Key
    owner: Key
    remaining: Count


class Transfer(BaseModel, extra="forbid"):
    before: Card
    after: Card | None
    notice: StrictBool | None


class Bundle(BaseModel, extra="forbid"):
    kind: Literal["synthetic"]
    labels: scoring.Labels
    baseline: dict[Key, Sample]
    current: dict[Key, Sample]
    labelling_minutes: Number
    maintenance_minutes: Number
    execution: list[Transfer] = Field(min_length=3, max_length=3)


def _read_back(row):
    before, after = row.before, row.after
    if (before.card, before.owner, before.remaining) != ("C", "A", 10):
        raise ValueError("整卡样本须以 A 持有同一卡 C、剩余 10 次为前提")

    def state(observed):
        return "blocked" if observed is None else "passed" if observed else "failed"

    checks = dict(
        same_card=state(after and after.card == before.card),
        holder=state(after and after.owner == "B"),
        remaining=state(after and after.remaining == before.remaining),
        notice=state(row.notice),
    )
    verdict = next((s for s in ("failed", "blocked") if s in checks.values()), "passed")
    return dict(checks, outcome=verdict)


def _score(labels, rows):
    scores = scoring.compare(labels, {k: r.snapshot for k, r in rows.items()})
    gaps, tasks, automated = [], {}, set()
    for key, row in rows.items():
        if row.proofs.keys() - labels[key].keys():
            raise ValueError("核对记录引用了未知规则")
        if row.usage.unknown_usage + row.usage.unpriced > row.usage.calls:
            raise ValueError("未知或未计价的调用数大于总调用数")
        for rid, rule in labels[key].items():
            proof = row.proofs.get(rid)
            if not proof or not proof.citation or not proof.assertion:
                gaps.append(
                    dict(
                        sample_id=key,
                        rule_id=rid,
                        priority=rule.priority,
                        citation=bool(proof and proof.citation),
                        assertion=bool(proof and proof.assertion),
                    )
                )
        if row.completion == "automatic":
            automated.add(row.scope.task_type)
        tasks[key] = dict(
            task_type=row.scope.task_type,
            document_count=row.scope.document_count,
            elapsed_seconds=row.elapsed_seconds,
            review_minutes=row.review_minutes,
            completion=row.completion,
            usage=row.usage.model_dump(),
        )
    automatic = sum(r.completion == "automatic" for r in rows.values())
    prices = [r.usage.cost for r in rows.values() if r.usage.cost is not None]
    return dict(
        scores,
        proof_gaps=gaps,
        tasks=tasks,
        automatic=automatic,
        assisted=len(rows) - automatic,
        automated_paths=sorted(automated),
        groups=usage_groups(tasks.values()),
        unknown_usage=sum(r.usage.unknown_usage for r in rows.values()),
        unpriced=sum(r.usage.unpriced for r in rows.values()),
        priced_cost=round(sum(prices), 8) if prices else None,
        elapsed_seconds=sum(r.elapsed_seconds for r in rows.values()),
        review_minutes=sum(r.review_minutes for r in rows.values()),
    )


def evaluate(data):
    run = Bundle.model_validate(data)
    keys = run.labels.keys()
    if (
        keys != run.baseline.keys()
        or keys != run.current.keys()
        or any(run.baseline[k].scope != run.current[k].scope for k in keys)
    ):
        raise ValueError("对照条件不一致，请核对样本、原文与用例库版本、授权、任务类型和审核阶段")
    if not all(run.labels.values()):
        raise ValueError("单组样本的标注不能为空")
    base, current = (_score(run.labels, rows) for rows in (run.baseline, run.current))
    delta = {}
    for metric in scoring.METRICS:
        old, new = base[metric]["rate"], current[metric]["rate"]
        delta[metric] = new - old if old is not None and new is not None else None
    regression = scoring.added(current, base)
    execution = [_read_back(row) for row in run.execution]
    reasons = []
    if not {"mail-4482", "parking-1225", "transfer"}.issubset(keys):
        reasons.append("missing_scenarios")
    if None in delta.values():
        reasons.append("empty_denominator")
    if not {"zentao", "delivery"}.issubset(current["automated_paths"]):
        reasons.append("missing_automatic_path")
    blocked = bool(reasons)
    if regression or any(v is not None and v > 0 for v in delta.values()):
        reasons.append("design_regressed")
    if current["p0_missed"]["count"]:
        reasons.append("p0_missed")
    if current["proof_gaps"]:
        reasons.append("missing_proof")
    if (
        [r["outcome"] for r in execution] != ["passed", "failed", "blocked"]
        or any(r["notice"] != "passed" for r in execution)
        or execution[1]["holder"] != "passed"
        or execution[1]["same_card"] != "passed"
        or not run.execution[1].after
        or run.execution[1].after.remaining != 8
        or run.execution[2].after is not None
    ):
        reasons.append("readback_mismatch")
    priced = all(
        row.usage.cost is not None
        and row.usage.calls
        and not row.usage.unknown_usage
        and not row.usage.unpriced
        for rows in (run.baseline, run.current)
        for row in rows.values()
    )
    savings = dict(
        elapsed_seconds=base["elapsed_seconds"] - current["elapsed_seconds"],
        review_minutes=base["review_minutes"] - current["review_minutes"],
        labelling_minutes=run.labelling_minutes,
        maintenance_minutes=run.maintenance_minutes,
        cost=round(base["priced_cost"] - current["priced_cost"], 8) if priced and keys else None,
    )
    savings["net_minutes"] = savings["review_minutes"] - run.labelling_minutes - run.maintenance_minutes
    return dict(
        kind=run.kind,
        business_verified=False,
        human_reviewed=False,
        library_written=False,
        baseline=base,
        current=current,
        delta=delta,
        new=regression,
        resolved=scoring.added(base, current),
        savings=savings,
        execution=execution,
        reasons=reasons,
        outcome="blocked" if blocked else "failed" if reasons else "passed",
    )


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("bundle", type=Path, help="脱敏合成评测包 JSON")
    try:
        report = evaluate(scoring.read(parser.parse_args().bundle, TypeAdapter(Bundle)))
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    return int(report["outcome"] != "passed")


if __name__ == "__main__":
    sys.exit(main())
