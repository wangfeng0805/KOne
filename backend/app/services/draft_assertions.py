"""Design evidence only. A matching expected result never proves that a case ran."""

from collections import defaultdict
import re
import unicodedata

from fastapi import HTTPException

from ..ai_platform.data_safety import redact
from ..domain.cards import card_of
from . import matrix, required_coverage


def _normalize(value):
    text = unicodedata.normalize("NFKC", value or "")
    return re.sub(r"\s+", "", text).strip("。;!").replace("展示", "显示").replace("保持不变", "不变")


_COUNT = re.compile(
    r"(?:剩余(?:次数)?|[仅只还]剩)(?:仍|应|仅|只)?(?:为|是|等于|=|变[为成]|[增减降]至)?(\d+)次"
)
_UNCHANGED = re.compile(r"(?:同一张卡|同一卡|该卡)?剩余次数(?:不变|不得减少)")
_CHANGED = re.compile(r"剩余(?:次数)?(?:已|会)?(?:减少|增加|变少|变多|被扣减|发生变化)")
_TRANSFER = re.compile(r"(?:整卡)?转赠(?:成功|完成|操作完成)?后")
_PARTIAL = re.compile(r"部分(?:次数)?转赠|转赠部分次数")
_FAILED = re.compile(r"转赠(?:失败|不成功|被拒绝)")


def _matches(text, steps, precondition):
    """Prefer explicit wording. Never use a title, point ID or an action as the outcome."""
    rule = _normalize(text)
    if not rule:
        return None
    trigger = _TRANSFER.match(rule)
    outcome = rule[trigger.end() :] if trigger else rule
    remaining = _UNCHANGED.fullmatch(outcome)
    before = set(_COUNT.findall(_normalize(precondition)))
    if remaining:
        # A later contradictory read-back invalidates a generic "unchanged" assertion.
        for step in steps:
            result = _normalize(step.get("expected"))
            if _CHANGED.search(result):
                return None
            if before and set(_COUNT.findall(result)) - before:
                return None
            # A failed or partial transfer can also leave the count unchanged,
            # but does not exercise a completed transfer of the whole card.
            if trigger:
                operation = _normalize(step.get("step"))
                if any(
                    _FAILED.search(s) or (rule.startswith("整卡") and _PARTIAL.search(s))
                    for s in (operation, result)
                ):
                    return None
    context = _normalize(precondition)
    for i, step in enumerate(steps):
        context += _normalize(step.get("step"))
        for clause in re.split(r"[。；;！\n]", step.get("expected") or ""):
            actual = _normalize(clause)
            if actual == rule:
                return i
            if trigger and "转赠" not in context:
                continue
            if actual == outcome:
                return i
            if remaining:
                value = _TRANSFER.sub("", actual, count=1) if _TRANSFER.match(actual) else actual
                value = re.sub(r"^(?:同一张卡|同一卡|该卡)", "", value)
                if value == "剩余次数不变":
                    return i
                count = _COUNT.fullmatch(value)
                if count and before == {count[1]}:
                    return i
    return None


def requirements(db, job, scope):
    """Resolve from current authorized sources. Browser and model claims are ignored."""
    result = defaultdict(list)
    if not scope or not scope.get("_required_version"):
        return result
    rules = matrix.required_rules(db, job, scope)
    if rules is None:
        raise HTTPException(409, required_coverage.STALE)
    for rule, point, active in required_coverage.matching_rows(rules, scope["items"]):
        if active and point["action"] in ("新增", "补充"):
            result[point["id"]].append(
                dict(
                    rule_id=rule.id,
                    point_id=point["id"],
                    text=rule.text,
                    part_index=rule.part_index,
                    start=rule.start,
                    end=rule.end,
                    source=redact(scope["parts"][rule.part_index]["title"]),
                    revision=scope.get("_source_version") or scope["_required_version"],
                )
            )
    return result


def _proofs(required, draft, data):
    steps = data.get("steps") or []
    for point_id in dict.fromkeys(draft.get("point_ids") or []):
        for rule in required.get(point_id, []):
            index = _matches(rule["text"], steps, data.get("precondition"))
            yield dict(
                rule,
                draft_id=draft["draft_id"],
                step_index=index,
                covered=index is not None,
                expected=steps[index]["expected"] if index is not None else "",
            )


def annotate(required, draft):
    draft["assertions"] = list(_proofs(required, draft, draft))


def summarize(card):
    rules, covered = {}, set()
    for draft in card["items"]:
        for proof in draft.get("assertions", []):
            key = proof["rule_id"]
            rules[key] = proof
            if not draft.get("discarded") and proof["covered"]:
                covered.add(key)
    missing = [p for k, p in rules.items() if k not in covered]
    card["assertion_coverage"] = dict(total=len(rules), covered=len(covered), missing=missing)
    return missing


def refresh(job):
    if card := card_of(job, "case_drafts"):
        summarize(card)


def validate_acceptance(db, job, original, data):
    required = requirements(db, job, card_of(job, "coverage"))
    proofs = list(_proofs(required, original, data))
    for item in proofs:
        if not item["covered"]:
            raise HTTPException(
                409,
                f"{item['point_id']} 缺少必测断言。请编辑草稿，在对应步骤的预期结果中明确"
                f"「{item['text']}」，再采纳。",
            )
    original["assertions"] = proofs
