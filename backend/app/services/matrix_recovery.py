"""Recovery records belong to the server's matrix snapshot, never to browser rows."""

from datetime import datetime, timezone
from hashlib import sha256
import json

from fastapi import HTTPException

from ..ai_platform.data_safety import redact
from ..domain.text_rules import POINT_FIELDS

REASONS = {
    "context_limit": "单段超出模型容量，已保留本地规则结果，请核对或缩小范围",
    "no_model": "无可用模型，已使用本地规则",
    "model_error": "模型调用异常，已使用本地规则",
    "empty": "模型返回空候选，已使用本地规则",
    "filtered": "候选全部被过滤，已使用本地规则",
    "fallback": "仅由本地规则提取",
    "partial": "本段缺少有效引文，请对照原文核对",
    "missing": "原文不可用，请补齐资料后重新分析",
    "failed": "本批模型调用异常，未推进进度，请重试",
    "unknown": "历史分段缺少核对记录，请对照原文核对",
}
STALE = "资料版本或确认范围已变化，请重新读取资料并核对范围"
ARCHIVED = "已提交的历史分段缺少资料版本，请重新分析后继续。"


def digest(value):
    return sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def source_version(job, windows):
    state = job.state
    confirmed = state.get("confirmed") or {}
    scope = {k: confirmed.get(k) for k in ("selected_scopes", "ignored_questions", "ignored_scopes")}
    return digest([job.id, state.get("delivery_review"), state.get("attachment_ids"), scope, windows])


def decisions(rows):
    # Ignore display-only fields, refresh timestamps and browser-provided provenance.
    return digest(
        sorted(
            (
                row["id"],
                [(row.get(k) or "").strip() for k in (*POINT_FIELDS, "action", "exclusion", "gap")],
                bool(row.get("selected")),
                bool(row.get("confirm_new")),
                row.get("case_ids") or [],
                row.get("evidence_ids") or [],
            )
            for row in rows
        )
    )


def decision_version(rows):
    # Use server-side candidate revisions, even before references are materialized at submission.
    pins = sorted(
        (p["id"], c["id"], c["revision"])
        for p in rows
        for c in p.get("candidates", [])
        if c["id"] in p.get("case_ids", [])
    )
    return digest([decisions(rows), pins])


def outcome_of(part, index, cursor):
    if part.get("status") == "资料缺失":
        return "missing"
    if index >= cursor:
        return "failed" if part.get("outcome") == "failed" else "pending"
    outcome = part.get("outcome")
    return (
        outcome
        if outcome in ("rule_fallback", "partial", "model_verified", "failed", "missing")
        else "unknown"
    )


def record_attempt(card, index, outcome, code="", *, retry=False):
    part = card["parts"][index]
    attempt = dict(
        index=index,
        outcome=outcome,
        code=code,
        revision=card["revision"],
        batch=card["analysis"]["batches"] + 1,
        retry=retry,
        at=datetime.now(timezone.utc).isoformat(),
        source=card["_source_version"],
    )
    part.setdefault("_attempts", []).append(attempt)
    part.update(outcome=outcome, reason=REASONS.get(code, ""))


def status(card, stale=False):
    parts = card.get("parts", [])
    cursor = card.get("cursor", len(parts))
    checks = card.get("_checks") or []
    latest = checks[-1] if checks else {}
    valid = (
        latest
        and not stale
        and latest["source"] == card.get("_source_version")
        and latest["decisions"] == decision_version(card["items"])
        and latest["attempts"] == sum(len(p.get("_attempts", [])) for p in parts)
    )
    verified = set(latest["indices"]) if valid else set()
    scope = bool(card.get("_needs_scope") and not valid)
    outcomes = [outcome_of(p, i, cursor) for i, p in enumerate(parts)]
    pending = [
        i
        for i, value in enumerate(outcomes)
        if value in ("rule_fallback", "partial", "unknown") and i not in verified
    ]
    failed = [i for i, value in enumerate(outcomes) if value == "failed"]
    missing = "missing" in outcomes
    reason = ""
    if not card.get("_source_version") and card.get("_submitted") and parts:
        reason = ARCHIVED
        stale = True
    elif stale:
        reason = STALE
    elif missing:
        reason = REASONS["missing"]
    elif failed:
        reason = parts[failed[0]].get("reason") or REASONS["failed"]
    elif pending:
        reason = f"有 {len(pending)} 段仅由本地规则提取或尚未核实，请核对已有结果或缩小批次重试。"
    elif scope:
        reason = "必测范围待核对，缺少独立验收清单，请对照原文确认范围。"
    return dict(
        model=outcomes.count("model_verified"),
        fallback=sum(outcomes[i] == "rule_fallback" for i in pending),
        verified=len(verified),
        unprocessed=max(0, len(parts) - cursor),
        stale=stale,
        pending=pending,
        retryable=[] if stale else sorted(pending + failed[:1]),
        can_ack=bool((pending or scope) and not (stale or missing or failed)),
        scope_pending=scope,
        scope_verified=bool(valid and latest.get("scope")),
        reason=reason,
    )


def acknowledge(card, owner, basis):
    if not basis.strip() or len(basis) > 500:
        raise HTTPException(422, "请填写 1–500 字的核对依据")
    current = status(card)
    if not current["can_ack"]:
        raise HTTPException(409, current["reason"] or "当前没有需要人工核对的资料")
    card.setdefault("_checks", []).append(
        dict(
            reviewer=owner,
            at=datetime.now(timezone.utc).isoformat(),
            basis=redact(basis.strip()),
            source=card["_source_version"],
            revision=card["revision"],
            indices=current["pending"],
            scope=current["scope_pending"],
            decisions=decision_version(card["items"]),
            attempts=sum(len(p.get("_attempts", [])) for p in card["parts"]),
        )
    )


def present(view, stale):
    info = view["recovery"] = status(view, stale)
    checks = view.pop("_checks", [])
    verified = set(checks[-1]["indices"]) if info["verified"] else set()
    for i, part in enumerate(view.get("parts", [])):
        part.pop("_attempts", None)
        if i in verified:
            part.update(outcome="human_verified", reason="已按原文人工核对")
        else:
            code = outcome_of(part, i, view.get("cursor", len(view["parts"])))
            part.update(outcome=code, reason=part.get("reason") or REASONS.get(code, ""))
    view.pop("_needs_scope", None)
    if view.pop("_source_version", None):
        view["feedback_revision"] = view["revision"]
