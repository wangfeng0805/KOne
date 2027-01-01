"""Check explicit acceptance clauses independently of the model's list of points."""
from collections import defaultdict
from dataclasses import dataclass, replace
from hashlib import sha256
from itertools import groupby
import re

from fastapi import HTTPException

from ..ai_platform.data_safety import redact_batch
from ..domain.enums import MatrixAction
from ..domain.text_rules import OCR_MARK, SENTENCE_SPLIT_RE
from . import decision_scope


_HEADER = re.compile(r"^\s*(?:#{1,6}\s*)?验收(?:标准|条件|要求)\s*(?:[：:]\s*|$)")
_SECTION = re.compile(r"^\s*#{1,6}\s+")
_BULLET = re.compile(r"^(?:[-*•]\s+|\d+[、)）]\s*|\d+\.\s+)")
STALE = "验收资料已变化，请重新读取资料并核对范围"


@dataclass(frozen=True)
class Clause:
    id: str
    part_index: int
    text: str
    start: int
    end: int


def _lines(body):
    """Yield the offset and text of lines under an acceptance heading."""
    pos = 0
    active = False
    for line in OCR_MARK.split(body, maxsplit=1)[0].splitlines(keepends=True):
        offset = pos
        pos += len(line)
        if heading := _HEADER.match(line):
            active = True
            offset += heading.end()
            line = line[heading.end():]
        elif _SECTION.match(line):
            active = False
        if active:
            yield offset, line


def quote_start(body, quote):
    """Prefer the acceptance heading over an identical sentence in the description."""
    first = body.index(quote)
    if "验收" in body and body.find(quote, first + 1) >= 0:
        for offset, line in _lines(body):
            if quote in line:
                return offset + line.index(quote)
    return first


def clauses(windows, confirmed):
    """Read only explicit sections in task sources. Never promote OCR or arbitrary prose."""
    ignored = decision_scope.terms(confirmed)
    result = {}
    for sid, parts in groupby(enumerate(windows), key=lambda x: x[1][0]):
        parts = list(parts)
        title = parts[0][1][1]
        if sid <= 0 or title.startswith("Figma《"):
            continue
        body = "".join(w[4] for _, w in parts)
        if "验收" not in body:
            continue
        # Parse the intact document so a long section survives window boundaries.
        part = 0
        for offset, line in _lines(body):
            for sentence in SENTENCE_SPLIT_RE.split(line):
                text = _BULLET.sub("", sentence.strip()).strip()
                start = offset + sentence.find(text)
                offset += len(sentence) + 1
                if not text or text in ("（空）", "(空)") or decision_scope.excluded(text, ignored):
                    continue
                while part + 1 < len(parts) and start >= parts[part][1][3]:
                    part += 1
                index, window = parts[part]
                # IDs are independent of suggestion order, scoped to this source and occurrence.
                key = sha256(f"{sid}\0{title}\0{start}\0{text}".encode()).hexdigest()[:24]
                result[key] = Clause(key, index, text, start - window[2], start - window[2] + len(text))
    # Use exactly the same masked representation for display and human repair.
    if result:
        masked = redact_batch([r.text for r in result.values()])
        return {r.id: replace(r, text=text) for r, text in zip(result.values(), masked)}
    return result


def pin(card, windows, confirmed):
    rules = clauses(windows, confirmed)
    if rules:
        card["_required_version"] = version(rules)


def version(rules):
    return sha256("".join(f"{rule.id}:{rule.part_index};" for rule in rules.values()).encode()).hexdigest()


def _asserts(row, rule):
    # A quote containing two rules does not prove that the point tests both.
    point = row["point"].rstrip("。；！")
    if row.get("rule_fallback"):
        point = _BULLET.sub("", _HEADER.sub("", point)).removesuffix("（检查边界内、临界值及越界行为）")
    normalized = re.sub(r"^(?:验证|核对|检查|核实|确认)\s*[：:]?\s*", "", point)
    expected = (row.get("expected") or "").rstrip("。；！")
    if rule.text not in (normalized, point):
        return False
    # The model may extract just the outcome following an explicit condition.
    # Do not allow arbitrary suffixes that could drop a negation or threshold.
    return (not expected or expected == rule.text or
            (rule.text.endswith(expected) and rule.text[:-len(expected)].rstrip().endswith(
                ("后", "时", "，", ",", "：", ":"))))


def matching_rows(rules, rows):
    """Use the same source interval, meaning and active selection for both review gates."""
    by_part = defaultdict(list)
    for rule in rules.values():
        by_part[rule.part_index].append(rule)
    for row in rows:
        if not (cite := row.get("_citation")):
            continue
        index, start, end = cite
        for rule in by_part[index]:
            if not (start <= rule.start and rule.end <= end and _asserts(row, rule)):
                continue
            active = (row.get("selected") and not row.get("exclusion") and row.get("action") != MatrixAction.PENDING
                      and not row.get("stale_evidence") and not row.get("stale_case") and not row.get("unclear"))
            yield rule, row, active


def match(rules, rows):
    """Return unresolved clauses and the IDs of matching but unselected points."""
    covered, inactive = set(), {}
    for rule, row, active in matching_rows(rules, rows):
        if active:
            covered.add(rule.id)
        else:
            inactive[rule.id] = row["id"]
    return [rule for rule in rules.values() if rule.id not in covered], inactive


def summary(rules, rows, cursor):
    gaps, inactive = match(rules, rows)
    missing = []
    for rule in gaps:
        entry = dict(id=rule.id, part_index=rule.part_index, text=rule.text)
        if rule.part_index >= cursor:
            entry["blocked"] = "请先继续分析包含此条要求的资料段"
        elif rule.id in inactive:
            entry["point_id"] = inactive[rule.id]
        elif len(rule.text) > 2000:
            entry["blocked"] = "单条验收要求超过 2000 字，请拆成独立条款后重新读取资料"
        missing.append(entry)
    return dict(total=len(rules), covered=len(rules) - len(gaps), missing=missing)


def reason(rules, rows):
    gaps, _ = match(rules, rows)
    if not gaps:
        return ""
    return (f"必测要求已覆盖 {len(rules)-len(gaps)}/{len(rules)}，第 {gaps[0].part_index+1} 段仍有缺项。"
            "请查看原文，补录后保存并重新匹配。")


def bind(old, raw, available, parts):
    """The browser sends an ID, never a trusted location, source or coverage count."""
    key = raw["required_id"]
    rule = available.pop(key, None) if isinstance(key, str) else None
    if not rule or raw.get("point") != rule.text or raw.get("expected") != rule.text:
        raise HTTPException(409, "补录内容与原验收条款不符或已补录，请重新核对")
    part = parts[rule.part_index]
    old.update(source=f"{part['title']} · 字符 {part['range']} · 人工补录",
               _citation=[rule.part_index, rule.start, rule.end])
