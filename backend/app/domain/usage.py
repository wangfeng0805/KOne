"""Comparable task-level usage distributions for offline and live reporting."""

from collections import defaultdict
import math


def _percentile(values, pct):
    """Nearest rank. Incomplete samples are excluded by the caller."""
    if values:
        return sorted(values)[math.ceil(len(values) * pct / 100) - 1]
    return None


def usage_groups(samples):
    groups = defaultdict(list)
    for row in samples:
        usage = row["usage"]
        if usage["calls"]:
            key = (row["task_type"], row["document_count"], tuple(sorted(usage["models"])))
            groups[key].append(usage)
    output = []
    for (task_type, count, models), rows in sorted(groups.items()):
        known = [r for r in rows if not r["unknown_usage"]]
        tokens = [r["input_tokens"] + r["output_tokens"] for r in known]
        costs = [r["cost"] for r in known if not r["unpriced"] and r["cost"] is not None]
        calls = sum(r["calls"] for r in rows)
        output.append(
            dict(
                task_type=task_type,
                document_count=count,
                models=list(models),
                tasks=len(rows),
                unknown_tasks=len(rows) - len(known),
                unpriced_tasks=sum(bool(r["unpriced"]) for r in rows),
                calls=calls,
                error_rate=sum(r.get("errors", 0) for r in rows) / calls,
                retry_rate=sum(r.get("retries", 0) for r in rows) / calls,
                tokens_max=max(tokens, default=None),
                cost_max=max(costs, default=None),
                tokens_p50=_percentile(tokens, 50),
                tokens_p95=_percentile(tokens, 95),
                cost_p50=_percentile(costs, 50),
                cost_p95=_percentile(costs, 95),
            )
        )
    return output
