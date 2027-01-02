"""Design evidence only. A matching expected result never proves that a case ran."""

from collections import defaultdict
from copy import deepcopy
from datetime import datetime, timezone
import re
import unicodedata

from fastapi import HTTPException

from ..ai_platform.data_safety import redact
from ..domain.cards import card_of
from . import matrix, required_coverage


def _normalize(value):
    if value is not None and not isinstance(value, str):
        raise HTTPException(422, "请以文字填写前置条件、步骤和预期")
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


_MODAL = re.compile(r"(严禁|禁止|不得|不允许|不予|不能|不可|必须|应当|务必|允许|可以)")
_DENY = {"严禁", "禁止", "不得", "不允许", "不予", "不能", "不可"}
_REQUIRE = {"必须", "应当", "务必"}
_UNMATCHED = re.compile(r"(?:没有|未)匹配到")
_UNDO_DENIAL = re.compile(r"(?:无需|无须|不必|不用|不应|取消|解除|不|未)(?:再)?(?:严禁|禁止|不得|不允许|限制|拦截)")
_NEGATED_ACTION = re.compile(
    r"(?:严禁|禁止|不得|不允许|不能|不可|不予|未能|无法|不应|不再|不会|未|不|无需|拒绝)"
    r"(?:自动|车辆|直接|正常|立即|再|进行){0,3}$"
)


def _predicate(value):
    """Keep the complete condition, modality and object. Never score by token overlap."""
    text = _normalize(value)
    match = _MODAL.search(text)
    if not match or match.end() == len(text):
        return None
    prefix = text[:match.start()]
    # In “必须禁止”, the outer obligation strengthens the prohibition.
    if match[0] in _REQUIRE and (inner := _MODAL.match(text, match.end())) and inner[0] in _DENY:
        match = inner
    condition = re.sub(r"(?:^|,)系统$", "", prefix).rstrip(",")
    if prefix.endswith((",", ",系统")) or re.match(r"^(?:当(?!前)|若|如果)", condition):
        condition = re.sub(r"^(?:当(?!前)|若|如果)", "", condition)
        condition = re.sub(r"(?<![超临限实])时$", "", condition)
    condition = _UNMATCHED.sub("匹配不到", condition).replace("输入车牌", "输车牌")
    mode = "deny" if match[0] in _DENY else "require" if match[0] in _REQUIRE else "allow"
    return condition, mode, text[match.end():]


def _denied_but_achieved(actual, outcome):
    """Inspect every stated effect, including the physical consequence of an exit."""
    actions = [re.escape(outcome) + r"(?:已)?成功", r"(?:成功|准予)" + re.escape(outcome)]
    if outcome == "出场":
        actions.extend((r"(?:抬闸|开闸)(?:放行)?", "放行"))
    for effect in re.finditer("|".join(actions), actual):
        if not _NEGATED_ACTION.search(actual[:effect.start()]):
            return True
    return False


def _conflict(predicate, steps, precondition):
    if not predicate:
        return False
    condition, mode, outcome = predicate
    values = [precondition] + [s.get(k) for s in steps for k in ("step", "expected")]
    values.extend(item["expected"] for s in steps for item in s.get("expected_overrides") or [])
    missing = condition.partition("匹配不到")[2]
    for value in values:
        if value is not None and not isinstance(value, str):
            raise HTTPException(422, "请以文字填写前置条件、步骤和预期")
        for clause in re.split(r"[。；;！,，\n]", value or ""):
            actual = _normalize(clause)
            other = _predicate(clause)
            if other and outcome in other[2] and other[1] != mode:
                return True
            if mode == "deny" and ((outcome in actual and _UNDO_DENIAL.search(actual))
                                   or _denied_but_achieved(actual, outcome)):
                return True
            if missing and re.search(r"(?<![未不无])(?:匹配到|存在|已有)" + re.escape(missing),
                                     _UNMATCHED.sub("匹配不到", actual)):
                return True
    return False


def _matches(text, steps, precondition):
    """Prefer explicit wording. Never use a title, point ID or an action as the outcome."""
    rule = _normalize(text)
    if not rule or _conflict(_predicate(rule), steps, precondition):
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
    if not scope or not (scope.get("_source_version") or scope.get("_required_version")):
        return result
    windows = matrix._windows(job, db)
    matrix.check_source(db, job, scope, windows)
    rules = matrix.required_rules(db, job, scope, windows)
    if rules is None:
        raise HTTPException(409, required_coverage.STALE)

    def add(point, rule, origin):
        result[point["id"]].append(dict(
            rule_id=rule.id, point_id=point["id"], text=rule.text, origin=origin,
            part_index=rule.part_index, start=rule.start, end=rule.end,
            source=redact(scope["parts"][rule.part_index]["title"]),
            revision=scope.get("_source_version") or scope["_required_version"],
        ))

    for rule, point, active in required_coverage.matching_rows(rules, scope["items"]):
        if active and point["action"] in ("新增", "补充"):
            add(point, rule, "answer" if windows[rule.part_index][0] < 0 else "requirement")
    if scope.get("_source_version"):
        for point, rule in required_coverage.cited_rules(windows, scope, job.state["confirmed"], result):
            add(point, rule, "citation")
    return result


def _proofs(required, draft, data, *, reviews=None, reviewer=None):
    steps = data.get("steps") or []
    precondition = data.get("precondition")
    for point_id in dict.fromkeys(draft.get("point_ids") or []):
        for rule in required.get(point_id, []):
            index = _matches(rule["text"], steps, precondition)
            proof = dict(rule, draft_id=draft["draft_id"], reviewable=False)
            # A narrow equivalent is a review candidate, not an automatic match.
            predicate = _predicate(rule["text"])
            if (index is None and predicate and not _conflict(predicate, steps, precondition)):
                for i, step in enumerate(steps):
                    if _predicate(step.get("expected")) != predicate:
                        continue
                    proof.update(reviewable=True, candidate_index=i)
                    item = reviews.get(rule["rule_id"]) if isinstance(reviews, dict) else None
                    if not isinstance(item, dict) or not reviewer:
                        break
                    basis = item.get("basis")
                    if (type(item.get("step_index")) is not int or item["step_index"] != i
                            or item.get("revision") != rule["revision"] or item.get("expected") != step["expected"]
                            or not isinstance(basis, str) or not 1 <= len(basis.strip()) <= 500):
                        continue
                    index = i
                    proof["review"] = dict(reviewer=reviewer, basis=redact(basis.strip()),
                                           at=datetime.now(timezone.utc).isoformat())
                    break
            yield dict(proof, step_index=index, covered=index is not None,
                       expected=steps[index]["expected"] if index is not None else "")


def annotate(required, draft):
    # Recompute a checkpoint without losing previously accepted human evidence.
    if draft.get("accepted_case_id"):
        return
    draft["assertions"] = list(_proofs(required, draft, draft))
    draft["assertion_version"] = 2


def display(db, job, card, *, required=None):
    """Reopen pending v1 drafts with current gates without rewriting historical decisions."""
    def legacy(draft):
        return not (draft.get("accepted_case_id") or draft.get("discarded") or draft.get("assertion_version") == 2)

    if not any(legacy(d) for d in card["items"]):
        return card
    scope = card_of(job, "coverage")
    if not scope or not scope.get("_source_version"):
        return card
    if required is None:
        try:
            required = requirements(db, job, scope)
        except HTTPException as exc:
            if exc.status_code != 409:
                raise
            # The stale matrix stays visible but cannot be used for new evidence.
            return card
    view = deepcopy(card)
    for draft in view["items"]:
        if legacy(draft):
            annotate(required, draft)
    summarize(view)
    return view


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


def validate_acceptance(db, job, original, data, *, required=None, reviews=None, reviewer=None):
    if required is None:
        required = requirements(db, job, card_of(job, "coverage"))
    proofs = list(_proofs(required, original, data, reviews=reviews, reviewer=reviewer))
    steps = data.get("steps") or []
    for item in proofs:
        if not item["covered"] and item["reviewable"]:
            raise HTTPException(409, f"{item['point_id']} 预期存在等义改写，请编辑草稿填写核准依据，或使用完整原句。")
        if not item["covered"]:
            raise HTTPException(
                409,
                f"{item['point_id']} 缺少必测断言。请编辑草稿，在对应步骤的预期结果中明确"
                f"「{item['text']}」，再采纳。",
            )
        index = item["step_index"]
        # A customer or environment override must not erase the mandatory result.
        for override in steps[index].get("expected_overrides") or []:
            if override["expected"] == item["expected"]:
                continue
            variant = list(steps)
            variant[index] = dict(steps[index], expected=override["expected"])
            if _matches(item["text"], variant, data.get("precondition")) != index:
                raise HTTPException(409, f"{item['point_id']} 的定制预期与必测条款不符，请逐项核对。")
    original["assertions"] = proofs
