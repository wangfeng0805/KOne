"""按固定人工标注离线核对 coverage 卡。仅输出指标和脱敏编号，见 docs/qa/eval-set-guide.md。"""
import argparse
from collections import Counter, defaultdict
from collections.abc import Iterator
import json
from pathlib import Path
import sys
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StrictBool, TypeAdapter, ValidationError

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.domain import MatrixAction


Key = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$")]
CaseId = Annotated[int, Field(strict=True, gt=0)]
METRICS = ("missed", "p0_missed", "wrong_reuse")


class Rule(BaseModel, extra="forbid"):
    expectation: str = Field(pattern=r"\S")
    priority: Literal["P0", "P1", "P2", "P3"]
    allowed_case_ids: list[CaseId]


class Point(BaseModel):
    id: Key
    point: str = Field(pattern=r"\S")
    selected: StrictBool
    action: MatrixAction
    exclusion: str = ""
    stale_case: StrictBool = False
    stale_evidence: StrictBool = False
    case_id: CaseId | None = None
    case_ids: list[CaseId] = Field(default_factory=list)

    def reuse_error(self, rule: Rule) -> dict | None:
        cases = set(self.case_ids)
        if self.case_id is not None:
            cases.add(self.case_id)
        if self.stale_case:
            return dict(reason="stale_case", case_ids=sorted(cases))
        if not cases:
            return dict(reason="missing_case", case_ids=[])
        if unexpected := cases.difference(rule.allowed_case_ids):
            return dict(reason="unexpected_case", case_ids=sorted(unexpected))
        return None

    def blocker(self) -> str | None:
        if self.exclusion:
            return "excluded"
        if self.stale_evidence or self.stale_case:
            return "stale"
        if self.action == MatrixAction.PENDING:
            return "pending"
        if not self.selected:
            return "unselected"
        return None


class Card(BaseModel):
    type: Literal["coverage"]
    items: list[Point]
    cursor: int | None = Field(default=None, strict=True, ge=0)
    total_parts: int | None = Field(default=None, strict=True, ge=0)
    analysis: dict | None = None
    parts: list[dict] | None = None

    def complete(self) -> bool:
        if self.model_fields_set.isdisjoint({"cursor", "total_parts", "analysis", "parts"}):
            return True  # Handwritten examples have no batch metadata.
        return (
            self.analysis is not None and self.analysis.get("status") == "completed"
            and self.parts is not None and len(self.parts) == self.total_parts == self.cursor
            and all(part.get("status") in ("已分析", "未提取测试点") for part in self.parts)
        )


class Snapshot(BaseModel, extra="forbid"):
    card: Card
    rule_by_point: dict[Key, Key | None]


Labels = dict[Key, dict[Key, Rule]]


def unique_keys(pairs: list[tuple]) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("JSON 键重复，请检查样本、规则或测试点编号")
    return result


def read(path: Path, schema: TypeAdapter) -> dict:
    try:
        return parse(path.read_text(encoding="utf-8-sig"),schema)
    except (OSError, UnicodeError) as exc:
        raise ValueError("无法读取 UTF-8 JSON 文件") from exc


def parse(text: str, schema: TypeAdapter) -> dict:
    try:
        data = json.loads(text.lstrip("\ufeff"),object_pairs_hook=unique_keys)
        return schema.validate_python(data)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("无法读取 UTF-8 JSON 文件") from exc
    except ValidationError as exc:
        # Do not print the model input, card text, or a validation message containing values.
        first = exc.errors(include_input=False)[0]
        field = first["loc"][-1] if first["loc"] else ""
        fields = set().union(*(m.model_fields for m in (Rule, Snapshot, Card, Point)))
        name = field if field in fields else "编号或结构"
        raise ValueError(f"{name} 不符合格式要求（{first['type']}）") from exc


def ratio(count: int, total: int) -> dict:
    return dict(count=count, total=total, rate=count / total if total else None)


def score(labels: Labels, path: Path) -> dict:
    return compare(labels,read(path, TypeAdapter(dict[Key, Snapshot])))


def compare(labels: Labels, snapshots: dict) -> dict:
    if snapshots.keys() != labels.keys():
        raise ValueError("样本编号必须与标注集完全一致")
    issues = []
    missed = p0_missed = total = p0 = wrong = proposed = 0
    for sample_id, rules in labels.items():
        card, links = snapshots[sample_id].card, snapshots[sample_id].rule_by_point
        if not card.complete():
            raise ValueError(f"{sample_id} 矩阵进度信息不完整或资料尚未分析完成")
        if len(links) != len(card.items) or set(links) != {p.id for p in card.items}:
            raise ValueError(f"{sample_id} 测试点编号必须唯一且逐一标注")
        covered = set()
        blockers = defaultdict(dict)
        for point in card.items:
            # The service assigns R01, R02... in extraction order, not across runs.
            rule_id = links[point.id]
            reuse = point.action == MatrixAction.REUSE
            if rule_id is None and not reuse:
                continue
            if rule_id not in rules:
                raise ValueError(f"{sample_id}/{point.id} 规则未知或复用建议未标注")
            reason = point.blocker()
            if reuse:
                proposed += 1
                error = point.reuse_error(rules[rule_id])
                if error:
                    wrong += 1
                    issues.append(dict(kind="wrong_reuse", sample_id=sample_id, rule_id=rule_id,
                                       point_id=point.id, **error))
                    reason = "wrong_reuse"
            if reason:
                blockers[rule_id][point.id] = reason
            else:
                covered.add(rule_id)

        for rule_id, rule in rules.items():
            total += 1
            p0 += rule.priority == "P0"
            if rule_id not in covered:
                missed += 1
                p0_missed += rule.priority == "P0"
                issues.append(dict(kind="missed", sample_id=sample_id, rule_id=rule_id,
                                   priority=rule.priority, points=blockers[rule_id]))
    return dict(missed=ratio(missed, total), p0_missed=ratio(p0_missed, p0),
                wrong_reuse=ratio(wrong, proposed), issues=issues)


def comparison_issues(report: dict) -> Iterator[tuple[tuple, dict]]:
    """Keep proposal-level scores, but compare each unexpected case independently."""
    for issue in report["issues"]:
        key = (issue["sample_id"], issue["rule_id"], issue["kind"], issue.get("reason"))
        if issue.get("reason") == "unexpected_case":
            for case_id in issue["case_ids"]:
                yield (*key, case_id), dict(issue, case_ids=[case_id])
        else:
            yield (*key, tuple(issue.get("case_ids", []))), issue


def added(current: dict, baseline: dict) -> list[dict]:
    """Compare failures with multiplicity, ignoring run-local point numbers."""
    prior = Counter(key for key, _ in comparison_issues(baseline))
    changes = []
    for key, issue in comparison_issues(current):
        if prior[key]:
            prior[key] -= 1
        else:
            changes.append(issue)
    return changes


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("labels", type=Path, help="固定的必测规则 JSON")
    parser.add_argument("current", type=Path, help="当前矩阵和测试点标注 JSON")
    parser.add_argument("--baseline", type=Path, help="对照矩阵和测试点标注 JSON")
    args = parser.parse_args()
    source = "labels"
    try:
        labels = read(args.labels, TypeAdapter(Labels))
        if not labels or not all(labels.values()):
            raise ValueError("标注集和每个样本的必测规则均不能为空")
        source = "current"
        current = score(labels, args.current)
        report = {"current": current}
        failed = bool(current["issues"])
        if args.baseline:
            source = "baseline"
            baseline = score(labels, args.baseline)
            delta = {}
            for name in METRICS:
                before, after = baseline[name]["rate"], current[name]["rate"]
                delta[name] = None if before is None or after is None else after - before
            new = added(current, baseline)
            report.update(baseline=baseline, delta=delta, new=new, resolved=added(baseline, current))
            failed = bool(new) or any(d is not None and d > 0 for d in delta.values())
    except ValueError as exc:
        parser.error(f"{source} 输入错误，{exc}")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
