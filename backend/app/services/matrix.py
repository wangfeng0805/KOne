"""Server-owned coverage decisions and revision-pinned product citations."""

from copy import deepcopy
import re

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ..ai_platform import gateway, interrupts
from ..ai_platform.records import Run
from ..domain.cards import card_of, mark_refinement_edits
from ..domain.enums import MATRIX_ACTIONS, MatrixAction
from ..domain.text_rules import (
    POINT_FIELDS as FIELDS,
    SOURCE_BUDGET,
    extract_amounts as _amounts,
    find_rule_conflicts,
    split_lines,
)
from . import credential_guard, job_process, matrix_recovery as recovery, process_sources, product_citations, required_coverage, source_windows
from ..models import Attachment, GenerationJob, Library, Profile, TestCase, User
from . import advice, business_rules, coverage, decision_scope, design_assist, enterprise, regression_suggestions
from .auth import require_qa
from .point_evaluation import _vendors

ACTIONS = MATRIX_ACTIONS
_conflicts = find_rule_conflicts


def context(state):
    args = state.get("confirmed") or {}
    return dict(
        project=state.get("project", ""),
        product=(args.get("hierarchy") or {}).get("product", ""),
        version=(args.get("meta") or {}).get("version", ""),
    )


def source_allowed(job, key):
    """Assignments own their scope. Personal jobs retain historical matching unless opted out."""
    delegation = job.state.get("delegation")
    if delegation is not None:
        return key in delegation.get("sources", [])
    return key != "database" or "no_database" not in (job.state.get("design_sources") or [])


def _scope(job):
    return job.owner, job.state["library_id"]


def _designs(db, job):
    """Only an explicit assignment can authorize independent approved designs."""
    state = job.state
    assignment = state.get("delegation") or {}
    library = state.get("library_id")
    if (not library or state.get("delivery_review") or assignment.get("delivery")
            or assignment.get("employee") != "kasiqa" or "knowledge" not in assignment.get("sources", [])
            or assignment.get("library_id", library) != library):
        return []
    scope = context(state)
    if not scope["product"]:
        return []
    actor = db.query(User).filter_by(username=job.owner).populate_existing().one_or_none()
    if not actor or not db.get(Library, library, populate_existing=True):
        return []
    # The assignment can outlive a role change, including within a long model turn.
    db.get(Profile, actor.id, populate_existing=True)
    try:
        require_qa(actor, db)
        from .knowledge_acl import require_project
        require_project(db, actor, library, scope.get("project"))
    except HTTPException:
        return []
    module = (state["confirmed"].get("hierarchy") or {}).get("module_name") or ""
    return business_rules.resolve(db, library, stage="approved", audience="qa", module=module, **scope)


def _applicable(rule, version, row):
    """A vendor mentioned only in a rule cannot make the point vendor-specific."""
    vendors = _vendors(" ".join((rule.project, rule.module, version.title, version.content, version.source)))
    if not vendors:
        return True
    system = (row.get("refinement") or {}).get("system", "")
    subject = " ".join((row.get("source", ""), row.get("point", ""), system or ""))
    return system != "跨系统通用" and len(vendors) == 1 and _vendors(subject) == vendors


def _suggest(db, job, row):
    if not source_allowed(job, "knowledge") or row.get("dimension") in ("资料缺失", "范围确认"):
        return []
    query = " ".join(row.get(k, "") for k in FIELDS).strip()
    shortlist = (job.state.get("confirmed") or {}).get("shortlist", [])
    hits = enterprise.retrieve(db, *_scope(job), query, **context(job.state), limit=3)
    designs = [(r, v) for r, v in _designs(db, job) if _applicable(r, v, row)]
    approved = business_rules.ranked(designs, query, "approved", 3)
    return list(dict.fromkeys([*shortlist, *(h["id"] for h in approved + hits)]))


def evidence(db, job, ids, strict=True, *, points=()):
    ids = list(dict.fromkeys(ids))
    if not ids:
        return {}
    if not source_allowed(job, "knowledge"):
        if strict:
            raise HTTPException(403, "本次委派未授权使用公司知识库")
        return {}
    documents = [key for key in ids if not key.startswith("br:")]
    available = {
        h["id"]: h
        for n in range(0, len(documents), 200)
        for h in enterprise.resolve(db, *_scope(job), documents[n : n + 200], **context(job.state))
    }
    # A design pin cannot be introduced by the initial question card / shortlist.
    # Never replace an expired ID by a new revision or a matching standard rule.
    if points and len(documents) != len(ids):
        pins = set(ids) - set(documents)
        for rule, version in _designs(db, job):
            item = business_rules.citation(rule, version, "approved")
            key = item["id"]
            if key not in pins:
                continue
            linked = [p for p in points if key in p.get("suggestions", [])]
            if linked and all(_applicable(rule, version, p) for p in linked):
                available[key] = item
    if strict and set(ids) != set(available):
        raise HTTPException(409, "引用的产品规则已更新或不可用，请重新匹配并核对原文")
    return available


def suggested_sources(db, job, points):
    ids = [key for p in points for key in p.get("suggestions", [])]
    return evidence(db, job, ids, strict=False, points=points) if ids else {}


def point_conflicts(point, visible):
    return find_rule_conflicts(point, [visible[k] for k in point.get("suggestions", []) if k in visible])


def new_analysis():
    return dict(status="idle", batches=0, calls=0, input_tokens=0, output_tokens=0,
                unknown_usage=0, partial_history=False, error="")


def count_usage(stats, records):
    for run in records:
        if run.agent != "kasiqa" or run.task != "coverage" or run.status == "blocked":
            continue
        stats["calls"] += 1
        stats["input_tokens"] += run.input_tokens or 0
        stats["output_tokens"] += run.output_tokens or 0
        if run.input_tokens is None or run.output_tokens is None:
            stats["unknown_usage"] += 1


def analysis_of(db, job, card):
    if "analysis" in card:
        return card["analysis"]
    # Before automatic batching, manual extensions did not create Run records.
    # Recover only attributable calls. Never estimate usage from a segment count.
    stats = new_analysis()
    stats["partial_history"] = True
    if card.get("cursor", 0) >= card.get("total_parts", 0):
        stats["status"] = "completed"
    count_usage(stats, db.query(Run).filter_by(actor=job.owner, trace=job.id, agent="kasiqa", task="coverage"))
    return stats


def _retired(row):
    """Keep the matrix IDs stable after revocation without reusing obsolete evidence."""
    return dict(id=row["id"], rule_id=row.get("rule_id"), point="回归建议来源已变化，请重新查询",
                source="引用已失效", dimension="回归建议", selected=False, unclear=True,
                exclusion="依据已失效", action="待确认", candidates=[], suggestions=[], references=[],
                case_ids=[], evidence_ids=[], sources=[], conflicts=[])


def _is_manual(row):
    return bool(row.get("manual") or (
        row.get("source") == "人工补录" and row.get("dimension") == "人工补录" and not row.get("required_id")
    ))


def _validate_attachments(db, owner, raw_ids):
    if not raw_ids:
        return []
    if not isinstance(raw_ids, list) or len(raw_ids) > 20 or not all(isinstance(i, int) and not isinstance(i, bool) and i > 0 for i in raw_ids):
        raise HTTPException(422, "步骤附件格式不正确，单项最多关联 20 个附件")
    ids = list(dict.fromkeys(raw_ids))
    files = db.query(Attachment).filter(Attachment.id.in_(ids), Attachment.uploaded_by == owner).all()
    if len(files) != len(ids):
        raise HTTPException(404, "部分步骤附件不存在或无权访问")
    credential_guard.check_files(files)
    return ids


def display(db, job, card):
    """Hydrate text only after checking access. Never keep passage bodies in job snapshots."""
    view = deepcopy(card)
    if view.get("batch_process"):
        view["batch_process"] = process_sources.replay(db, job, view["batch_process"])
    if "analysis" not in view and view.get("total_parts"):
        view["analysis"] = analysis_of(db, job, card)
    if "parts" in view:
        recovery.present(view, stale_source(db, job, card))
    visible = suggested_sources(db, job, view["items"])
    for key, src in list(visible.items()):
        if media := product_citations.excerpt_media(db, key, src.get("text", "")):
            visible[key] = {**src, **media}
    att_ids = list(dict.fromkeys(
        aid for p in view["items"] for aid in (p.get("attachment_ids") or [])
        if isinstance(aid, int)
    ))
    att_map = {
        a.id: dict(id=a.id, filename=a.filename, mime=a.mime or "", size=a.size or 0)
        for a in (db.query(Attachment).filter(Attachment.id.in_(att_ids), Attachment.uploaded_by == job.owner).all() if att_ids else ())
        if not credential_guard.has_credentials((a.filename, a.caption, a.extracted_text))
    }
    for p in view["items"]:
        p.pop("_before_refine", None)
        if proof := p.pop("_regression", None):
            try:
                regression_suggestions.check(db, job, proof)
            except HTTPException:
                view.pop("scenarios", None)
                if view.get("refinement"):
                    view["refinement"]["stale"] = True
                hidden = _retired(p)
                p.clear()
                p.update(hidden, stale_evidence=True)
                continue
            p["regression"] = True
        p["sources"] = [visible[key] for key in p.get("suggestions", []) if key in visible]
        p["conflicts"] = point_conflicts(p, visible)
        p["stale_evidence"] = any(key not in visible for key in p.get("evidence_ids", []))
        p["attachments"] = [att_map[aid] for aid in (p.get("attachment_ids") or []) if aid in att_map]
        p["attachment_ids"] = [a["id"] for a in p["attachments"]]
        p["stale_case"] = False
        if "revision" not in card and not card.get("_submitted"):
            p.update(stale_case=True, selected=False)
        if p.get("references"):
            pinned = {r["id"]: r["revision"] for r in p["references"]}
            for hit in p.get("candidates", []):
                if hit["id"] in pinned:
                    hit["revision"] = pinned[hit["id"]]
        for ref in p.get("references", []):
            case = db.get(TestCase, ref["id"])
            if (not case or case.status != "active" or case.revision != ref["revision"]
                    or credential_guard.restricted(case)):
                p["stale_case"] = True
    if view.pop("_required_version", None):
        rules = required_rules(db, job, card)
        if rules is None:
            view["required_coverage"] = dict(stale=True, missing=[])
        else:
            view["required_coverage"] = required_coverage.summary(rules, view["items"], view["cursor"])
    for row in view["items"]:
        row.pop("_citation", None)
        row.pop("_table_header", None)
        row.pop("_initial_choice", None)
    return view


def stale_source(db, job, card, windows=None):
    if ref := job.state.get("delivery_review"):
        from .delivery_review import is_current_round
        if not is_current_round(db, **ref):
            return True
    if job.state.get("input_version"):
        from . import task_materials
        try:
            task_materials.check(db, job)
        except HTTPException as exc:
            if exc.status_code == 409:
                return True
            raise
    if not card.get("_source_version"):
        return False
    if windows is None:
        windows = _windows(job, db)
    return recovery.source_version(job, windows) != card["_source_version"]


def check_source(db, job, card, windows=None):
    if stale_source(db, job, card, windows):
        raise HTTPException(409, recovery.STALE)


def blocking_reason(db, job, card):
    if not card:
        return ""
    if stale_source(db, job, card):
        return recovery.STALE
    if reason := required_reason(db, job, card):
        return reason
    if job.state.get("delegation") and card.get("cursor", 0) < card.get("total_parts", 0):
        return "资料分段尚未分析完，请核对剩余资料。"
    if not card.get("parts") and any(p.get("rule_fallback") for p in card.get("items", [])):
        return "部分测试点仅由本地规则提取，请重新分析。"
    return recovery.status(card)["reason"]


def ensure_current(db, job, card):
    if reason := blocking_reason(db, job, card):
        raise HTTPException(409, reason)


def required_rules(db, job, card, windows=None):
    if "_required_version" not in card:
        return {}
    rules = required_coverage.clauses(_windows(job, db) if windows is None else windows, job.state["confirmed"])
    return rules if required_coverage.version(rules) == card["_required_version"] else None


def required_reason(db, job, card):
    rules = required_rules(db, job, card)
    if rules is None:
        return required_coverage.STALE
    return required_coverage.reason(rules, card["items"]) if rules else ""


def _windows(job, db):
    docs = coverage.job_sources(db, job)
    return [w for sid, (name, body) in docs.items() for w in source_windows.split(sid, name, body)]


def part_locations(db, job) -> list[dict]:
    return source_windows.details(source_windows.masked(_windows(job, db)))


def _rule_key(row):
    source = row["source"]
    return source if " · " in source and not source.startswith("风险提示") else (source, row["point"])


def pin_sources(db, job, card, windows=None):
    """Pin before queueing, so a failed first continuation is auditable even for older jobs."""
    if windows is None:
        windows = _windows(job, db)
    check_source(db, job, card, windows)
    if "_source_version" in card:
        return
    if "parts" in card and (len(windows) != len(card["parts"]) or any(
            p.get("title") != w[1] or p.get("range") != (f"{w[2]+1}–{w[3]}" if w[3] else "无正文")
            for p, w in zip(card["parts"], windows))):
        raise HTTPException(409, recovery.STALE)
    if required_rules(db, job, card) is None:
        raise HTTPException(409, required_coverage.STALE)
    card["_source_version"] = recovery.source_version(job, windows)
    independent = required_coverage.pin(card, windows, job.state["confirmed"])
    card["_needs_scope"] = bool(job.state.get("delegation") and not independent)


def _extract(db, job, builder, windows, first, automatic, retry):
    n = first
    state = job.state
    args = (
        db,
        job.owner,
        state["library_id"],
        state["attachment_ids"],
        state["confirmed"],
        state["message"],
    )
    references = design_assist.references(db, job, for_model=True)
    if references:
        job_process.mark("整理辅助设计资料", "已加入本批测试点提取输入。",
                         sources=process_sources.collect(db, job, "context",
                                                         process_sources.knowledge(r["id"] for r in references)))
    options = {"design_references": references} if references else {}
    if state.get("skill_ids"):
        options["skill_ids"] = state["skill_ids"]
    if not source_allowed(job, "database"):
        options["database"] = False
    if automatic:
        options["stop_on_error"] = True

    def report_batch(detail, stop):
        docs = [process_sources.document(job, sid, name, f"字符 {a+1}–{b}")
                for sid, name, a, b, text in windows[first:stop] if text]
        job_process.mark("资料分段", detail, sources=process_sources.collect(db, job, "read", docs))

    if len(windows) <= 1 and not retry:
        report_batch(f"共 {len(windows)} 段，按已确认范围提取。", len(windows))
        return builder(*args, **options), len(windows)
    parts = source_windows.Batch()
    while n < len(windows):
        sid, title, start, stop, body = windows[n]
        lengths = [len(v[1]) for v in parts.values()] + [len(body)]
        if sid in parts or max(lengths) * len(lengths) > SOURCE_BUDGET:
            break
        if (
            parts
            and sum(len(list(split_lines(t))) for _, t in [*parts.values(), (title, body)]) > 24
        ):
            break
        label = f"{title} · 字符 {start + 1}–{stop}" if len(windows) > 1 else title
        parts[sid] = (label, body)
        n += 1
        if retry:
            break
    parts.bind(windows, first, n)
    while True:
        report_batch(f"本批处理第 {first+1}–{n} 段，共 {len(windows)} 段。", n)
        try:
            rows = builder(*args, documents=parts, **options)
            break
        except coverage.ReduceBatch:
            # Only the prefix that fits is counted and checkpointed.
            if len(parts) <= 1:
                raise
            keep = max(1, len(parts) // 2)
            while len(parts) > keep:
                sid, _ = parts.popitem()
                parts.documents.pop(sid, None)
                n -= 1
        except coverage.ExtractionFailed as exc:
            exc.indices = range(first, n)
            raise
    if state.get("delivery_review"):
        from .delivery_analysis import review_visuals
        review_visuals(rows, parts)
    return rows, n


def failed_attempt(card, exc):
    for i in getattr(exc, "indices", []):
        retry = card["analysis"].get("retry_index") is not None
        part = card["parts"][i]
        previous = recovery.outcome_of(part, i, card["cursor"])
        recovery.record_attempt(card, i, "failed", "failed", retry=retry)
        if retry and i < card["cursor"]:
            part.update(outcome=previous, reason="重试时模型调用异常，已保留此前结果，请核对或重试")


def _replace_local(card, index, rows):
    """Reconcile by provenance. A retry cannot re-select an excluded or edited rule."""
    if card.get("refinement"):
        card["refinement"]["stale"] = True
        card.pop("scenarios", None)
    for old in card["items"]:
        if not old.get("rule_fallback") or old.get("_citation", [None])[0] != index:
            continue
        match = next((r for r in rows if r.get("_citation") == old["_citation"]
                      and r["point"] == old["point"]), None)
        if match:
            old.pop("rule_fallback", None)
            old.pop("fallback_reason", None)
            old["source"] = match["source"]
            continue
        if old.get("_initial_choice") != recovery.decisions([old]) or old.get("edits"):
            # A paraphrase of the same quote cannot override the user's existing choice.
            rows[:] = [r for r in rows if r.get("_citation") != old["_citation"]]
            if old.get("selected"):
                card["parts"][index].update(outcome="partial", reason="重试保留了人工修改的结果，请核对原文")
            continue
        old.update(selected=False, exclusion="已按本段模型重试结果重新提取")


def extend(db: Session, job: GenerationJob, card: dict, builder, *, automatic=False):
    stats = card["analysis"] = analysis_of(db, job, card)
    offset = len(gateway.pending_runs())
    windows = _windows(job, db)
    pin_sources(db, job, card, windows)
    cursor = card.get("cursor", 0)
    retry = automatic and stats.get("retry_index") is not None
    first = stats["retry_index"] if retry else cursor
    if automatic and (len(windows) != card["total_parts"] or first >= len(windows)):
        raise HTTPException(409, "资料范围已变化，请重新核对")
    if "parts" not in card:
        card.update(total_parts=len(windows), parts=[
            dict(title=t, range=f"{a + 1}–{b}" if b else "无正文",
                 status="待分析" if b else "资料缺失", outcome="pending" if b else "missing",
                 reason="" if b else recovery.REASONS["missing"])
            for _, t, a, b, _ in windows
        ])
    rows, n = _extract(db, job, builder, windows, first, automatic, retry)
    check_source(db, job, card)
    fallback = next((p.get("fallback_reason", "fallback") for p in rows if p.get("rule_fallback")), "")
    cited = {p["_citation"][0] for p in rows if p.get("_citation")}
    for i in range(first, n):
        sid, _, _, _, body = windows[i]
        part = card["parts"][i]
        if not body:
            outcome, code = "missing", "missing"
        elif fallback:
            outcome, code = "rule_fallback", fallback
        elif sid in cited:
            outcome, code = "model_verified", ""
        else:
            outcome, code = "partial", "partial"
        recovery.record_attempt(card, i, outcome, code, retry=retry)
        part["status"] = "资料缺失" if not body else "已分析" if sid in cited else "未提取测试点"
    if retry and (fallback or not cited):
        # A retry with no valid evidence cannot replace a saved decision.
        rows = []
        if first >= cursor:
            code = fallback or "partial"
            reason = recovery.REASONS[code].split("，")[0] + "，重试未获得有效结果，请重试或继续分析"
            card["parts"][first].update(outcome="failed", reason=reason, status="待分析")
            n = cursor
    card["cursor"] = max(cursor, n)
    part_indices = {windows[i][0]: i for i in range(first, n)}
    for row in rows:
        if citation := row.get("_citation"):
            citation[0] = part_indices[citation[0]]
    if retry and rows:
        _replace_local(card, first, rows)
    previous = len(card["items"])
    seen = {(r["source"], r["point"]) for r in card["items"]}
    rules = {_rule_key(p): p.get("rule_id", "R" + p["id"][1:]) for p in card["items"]}
    for row in rows:
        interrupts.checkpoint()
        row.setdefault("source", "本次需求")
        if (row["source"], row["point"]) in seen:
            continue
        row["id"] = f"T{len(card['items']) + 1:02}"
        row["rule_id"] = rules.setdefault(_rule_key(row), "R" + row["id"][1:])
        row["suggestions"] = _suggest(db, job, row)
        row["evidence_ids"] = []
        row["case_ids"] = [row["case_id"]] if row.get("case_id") else []
        if row.get("rule_fallback"):
            row["_initial_choice"] = recovery.decisions([row])
        card["items"].append(row)

    new_items = len(card["items"]) - previous
    candidates = process_sources.cases(hit for p in rows for hit in p.get("candidates", []))
    if candidates:
        job_process.mark("列出历史用例候选", "请核对适用范围，再决定是否复用。",
                         sources=process_sources.collect(db, job, "match", candidates))
    suggestions = process_sources.knowledge(k for p in card["items"][previous:] for k in p["suggestions"])
    if suggestions:
        job_process.mark("列出知识库候选", "请对照本次需求核对推荐资料。",
                         sources=process_sources.collect(db, job, "match", suggestions))
    cited_docs = []
    for row in card["items"][previous:]:
        if citation := row.get("_citation"):
            index, left, right = citation
            sid, name, start, *_ = windows[index]
            location = f"{row['id']} · 字符 {start + left + 1}–{start + right}"
            cited_docs.append(process_sources.document(job, sid, name, location))
    job_process.mark("汇入覆盖矩阵", f"新增 {new_items} 个测试点，跳过 {len(rows)-new_items} 个已收录项。",
                     sources=process_sources.collect(db, job, "cite", cited_docs))
    count_usage(stats, gateway.pending_runs()[offset:])
    stats["batches"] += 1
    stats["error"] = ""
    if card["cursor"] >= len(windows):
        stats["status"] = "completed"
    elif not automatic:
        stats["status"] = "idle"
    card["analysis"] = stats


def draft_card(db, job, builder):
    card = dict(
        type="coverage",
        analysis=new_analysis(),
        job_id=job.id,
        project=job.state.get("project", ""),
        revision=1,
        items=[],
        attachment_ids=job.state["attachment_ids"],
    )
    extend(db, job, card, builder)
    return card


def validate_text(row, field):
    value = row.get(field) or ""
    if not isinstance(value, str) or len(value) > 2000:
        raise HTTPException(422, "测试点字段必须为 2000 字以内的文字")
    return value.strip()


_text = validate_text


def check_reference(db, job, ref):
    if not source_allowed(job, "database"):
        raise HTTPException(403, "本次委派未授权使用历史用例库")
    case = db.get(TestCase, ref["id"], populate_existing=True)
    if (
        not case
        or case.library_id != job.state["library_id"]
        or case.status != "active"
        or not advice.allowed(case.projects, job.state.get("project", ""))
        or case.revision != ref["revision"]
    ):
        raise HTTPException(409, f"用例 #{ref['id']} 已变更，请重新核对候选")
    credential_guard.check_cases([case])
    return case


def review(db, job, card, rows, revision=None, *, refresh=False, changed_only=False, decisions_only=False):
    check_source(db, job, card)
    submitting = not refresh and not decisions_only
    if (1 if revision is None else revision) != card.get("revision", 1):
        raise HTTPException(409, "矩阵已更新，请重新打开任务")
    if not isinstance(rows, list) or not rows or len(rows) > len(card["items"]) + 40:
        raise HTTPException(422, "请提交完整矩阵，每次最多补录 40 条")
    if refresh and job.state["confirmed"].get("shortlist"):
        # A revoked pin must not prevent the tester from refreshing this task.
        confirmed = job.state["confirmed"]
        confirmed["shortlist"] = list(evidence(db, job, confirmed["shortlist"], strict=False))
    ignored = decision_scope.terms(job.state.get("confirmed") or {})
    requirements = required_rules(db, job, card)
    if requirements is None:
        raise HTTPException(409, required_coverage.STALE)
    saved = {p["id"]: p for p in card["items"]}
    available = {}
    if requirements and refresh:
        missing, inactive = required_coverage.match(requirements, card["items"])
        available = {r.id: r for r in missing if r.id not in inactive and r.part_index < card["cursor"]}
    picks = regression_suggestions.resolve(db, job, card, rows) if refresh else {}
    result = []
    seq = max((int(k[1:]) for k in saved if k.startswith("T") and k[1:].isdigit()), default=len(saved))
    for raw in rows:
        if not isinstance(raw, dict) or not isinstance(raw.get("id"), str):
            raise HTTPException(422, "测试点格式不正确")
        old = saved.pop(raw["id"], None)
        if old and old.get("_regression"):
            try:
                regression_suggestions.check(db, job, old["_regression"])
            except HTTPException:
                if raw.get("selected"):
                    raise
                result.append(_retired(old))
                continue
        if not old:
            if not refresh or not raw["id"].startswith("new-"):
                raise HTTPException(409, "请重新加载当前任务的覆盖矩阵")
            seq += 1
            old = dict(
                id=f"T{seq:02}", rule_id=f"R{seq:02}", source="人工补录", dimension="人工补录", point="",
                manual=not raw.get("required_id") and raw["id"] not in picks,
            )
            if "required_id" in raw:
                if raw.get("split_from") or raw["id"] in picks:
                    raise HTTPException(422, "补录验收条款不能同时作为拆分或回归建议")
                required_coverage.bind(old, raw, available, card.get("parts", []))
            if item := picks.get(raw["id"]):
                old.update(source=item["source"], dimension=item["kind"], unclear=True,
                           requires_clarification=True, _regression=item["_regression"])
                raw = dict(raw, clarification="")
            if raw.get("split_from"):
                parent = next((p for p in card["items"] if p["id"] == raw["split_from"]), None)
                if not parent:
                    raise HTTPException(422, "找不到拆分前的测试点，请先保存矩阵")
                if parent.get("_regression"):
                    regression_suggestions.check(db, job, parent["_regression"])
                    old["_regression"] = parent["_regression"]
                old.update(
                    source=parent["source"],
                    rule_id=parent.get("rule_id", "R" + parent["id"][1:]),
                    split_from=parent["id"],
                    unclear=parent.get("unclear", False),
                )
        if decisions_only:
            raw = {**old, **raw}  # Omitted choices do not revoke existing human decisions.
        fields = {key: validate_text(raw, key) for key in FIELDS}
        changed = any(fields[k] != (old.get(k) or "").strip() for k in FIELDS)
        outdated = False
        if changed and not refresh:
            raise HTTPException(409, "测试点已修改，请重新匹配候选后确认")
        if not fields["point"]:
            raise HTTPException(422, "测试点不能为空")
        row = dict(old, **fields, gap=validate_text(raw, "gap"), exclusion=validate_text(raw, "exclusion"))
        if refresh and (changed or not changed_only):
            if changed:
                row["edits"] = old.get("edits", []) + [
                    {k: old.get(k) for k in (*FIELDS, "action", "case_ids", "gap")}
                ]
                row["requires_clarification"] = old.get(
                    "requires_clarification", old.get("unclear", False)
                ) or fields["point"].endswith(("?", "？"))
                row["unclear"] = row["requires_clarification"] and not fields["clarification"]
            coverage.match_point(db, job.state["library_id"], row, job.state["confirmed"],
                                 database=source_allowed(job, "database"))
            row["suggestions"] = _suggest(db, job, row)
            row["case_ids"] = [row["case_id"]] if row.get("case_id") else []
            if changed:
                row.update(evidence_ids=[], references=[])
        if raw["id"] in picks:
            row.update(action="待确认", selected=False, unclear=True,
                       reason="回归建议，需核对适用范围并确认预期")
        options = {c["id"]: c for c in row.get("candidates", [])}
        choices = raw.get("case_ids", []) if not changed else row["case_ids"]
        if refresh and not changed and isinstance(choices, list):
            revisions = {c["id"]: c["revision"] for c in old.get("candidates", [])}
            outdated = any(
                type(k) != int or k not in options or revisions.get(k) != options[k]["revision"]
                for k in choices
            )
        if not isinstance(choices, list) or any(type(k) != int or k not in options for k in choices):
            if refresh:
                choices = row["case_ids"]
                changed = True
            else:
                raise HTTPException(409, "历史用例不在候选中，请重新匹配")
        action = row["action"] if changed else raw.get("action")
        selected = bool(row.get("selected") if changed else raw.get("selected"))
        if not isinstance(action, str) or action not in ACTIONS:
            raise HTTPException(422, "无效的处理方式")
        keys = [] if changed else raw.get("evidence_ids", [])
        if not isinstance(keys, list) or any(k not in row.get("suggestions", []) for k in keys):
            if refresh:
                keys = []
                outdated = True
            else:
                raise HTTPException(409, "请仅引用当前测试点推荐的产品规则")
        # A machine clarification depends on its exact rule and point revision.
        if old.get("auto_rule_id") and old["auto_rule_id"] not in keys:
            row.pop("auto_rule_id", None)
            if fields["clarification"] == old.get("clarification"):
                if selected and not refresh and not row["exclusion"]:
                    raise HTTPException(409, f"{row['id']} 请保留小卡引用的规则，或自行澄清后重新匹配")
                fields["clarification"] = ""
                row.update(clarification="", unclear=True, requires_clarification=True,
                           action="待确认", reason="自动澄清的依据已变化，请重新核对")
                action, selected = "待确认", False
        if outdated:
            selected = False
            row["reason"] = "历史用例或产品原文已变化，请核对后重新勾选"
        if row["exclusion"]:
            selected = False
        if selected and submitting and decision_scope.excluded(fields["point"], ignored):
            raise HTTPException(422, f"{row['id']} 涉及本次需求已忽略的范围，请取消勾选或修改测试点后重新匹配")
        # Explicit acceptance applies only to unchanged new drafts. Keep the
        # original uncertainty so it cannot waive conflicts or authorize reuse.
        unresolved = bool(row.get("unclear") and not fields["clarification"])
        row["confirm_new"] = (
            selected and action == MatrixAction.CREATE and unresolved and not changed
            and raw.get("confirm_new") is True
        )
        if selected and (action == MatrixAction.PENDING or (unresolved and not row["confirm_new"])):
            raise HTTPException(422, f"{row['id']} 请先填写澄清结果或保留待确认")
        refs = []
        if action in (MatrixAction.REUSE, MatrixAction.SUPPLEMENT):
            for key in dict.fromkeys(choices):
                candidate = options[key]
                if selected and candidate["action"] == MatrixAction.CREATE:
                    raise HTTPException(422, "业务范围不匹配的用例仅供参考")
                ref = {k: candidate[k] for k in ("id", "title", "revision")}
                if selected:
                    check_reference(db, job, ref)
                refs.append(ref)
        if selected and action == MatrixAction.REUSE and not refs:
            raise HTTPException(422, "复用需要关联历史用例")
        if selected:
            rules = evidence(db, job, keys, points=[row])
            if submitting and not fields["clarification"] and find_rule_conflicts(row, rules.values()):
                raise HTTPException(
                    422, f"{row['id']} 引用规则与需求或其他依据可能冲突，请填写澄清结果并重新匹配"
                )
        att_ids = _validate_attachments(db, job.owner, raw.get("attachment_ids")) if "attachment_ids" in raw else list(old.get("attachment_ids") or [])
        row.update(
            action=action,
            selected=selected,
            case_ids=list(dict.fromkeys(choices)),
            references=refs,
            case_id=refs[0]["id"] if refs else None,
            case_title=refs[0]["title"] if refs else "",
            evidence_ids=list(dict.fromkeys(keys)),
            attachment_ids=att_ids,
        )
        result.append(row)
    if any(decisions_only or not _is_manual(p) for p in saved.values()):
        raise HTTPException(422, "请保留全部原测试点，排除时请说明理由")
    if submitting and not any(p["selected"] for p in result):
        raise HTTPException(422, "请先选择要生成或复用的测试点")
    if submitting and requirements and (reason := required_coverage.reason(requirements, result)):
        raise HTTPException(409, reason)
    if card.get("refinement"):
        mark_refinement_edits(card, result)
    return result


def attach_context(db, job, batch):
    """Resolve the selected subset again just before calling the model."""
    evidence(db, job, job.state.get("decision_rules", []))
    available = evidence(db, job, [key for p in batch for key in p.get("evidence_ids", [])], points=batch)
    enriched = []
    for p in batch:
        regression_suggestions.check(db, job, p.get("_regression"))
        item = dict(p, evidence=[available[k] for k in p.get("evidence_ids", [])])
        item.pop("_regression", None)
        item["references"] = []
        for ref in p.get("references", []):
            case = check_reference(db, job, ref)
            item["references"].append(dict(ref, precondition=case.precondition, steps=case.steps))
        enriched.append(item)
    return enriched


def validate_acceptance(db, job, draft, data):
    evidence(db, job, job.state.get("decision_rules", []))
    card = card_of(job, "coverage")
    if not card:
        return
    project = job.state.get("project", "")
    points = [p for p in card["items"] if p["id"] in draft["point_ids"]]
    ids = [i for p in points for i in p.get("evidence_ids", [])]
    if project and data["projects"] != [project]:
        raise HTTPException(409, "请保留本轮生成任务的项目范围")
    if ids or any(p.get("_regression") for p in points):
        for key in ("version", "product"):
            if context(job.state)[key] and context(job.state)[key] != data.get(key):
                raise HTTPException(409, "引用规则的产品或版本已变化，请重新分析")
        if any(key.startswith("br:") for key in ids):
            module = (job.state["confirmed"].get("hierarchy") or {}).get("module_name") or ""
            if (data.get("library_id") != job.state["library_id"] or (data.get("module_name") or "") != module
                    or (data.get("version") or "") != context(job.state)["version"]
                    or data.get("projects", []) != ([project] if project else [])):
                raise HTTPException(409, "引用设计规则的适用范围已变化，请重新分析")
        evidence(db, job, ids, points=points)
    for p in points:
        regression_suggestions.check(db, job, p.get("_regression"))
        for ref in p.get("references", []):
            check_reference(db, job, ref)


def elaborate_point(db, job, revision, payload):
    """Use the configured model gateway to draft structured detail fields for one test point."""
    import json
    from ..config import settings
    from . import llm

    card = card_of(job, "coverage")
    if not card or card.get("_submitted"):
        raise HTTPException(409, "当前覆盖矩阵已提交或不可编辑")
    if revision != card.get("revision", 1):
        raise HTTPException(409, "矩阵已更新，请重新打开任务")
    check_source(db, job, card)
    row = next((p for p in card.get("items", []) if p.get("id") == payload["point_id"]), None)
    if not row and not payload["point_id"].startswith("new-"):
        raise HTTPException(404, "找不到该测试点，请先保存矩阵")
    point_text = validate_text(payload, "point")
    if not point_text:
        raise HTTPException(422, "请先填写测试点描述，再使用 AI 自动细化")
    credential_guard.check_source(tuple(payload.get(k, "") for k in FIELDS))

    client = llm.chat_client()
    if not client:
        raise HTTPException(503, "当前未配置可用的对话模型，暂无法使用 AI 自动细化")

    confirmed = job.state.get("confirmed") or {}
    hierarchy = confirmed.get("hierarchy") or {}
    rule_ids = list(dict.fromkeys(
        (row.get("evidence_ids") or []) + (row.get("suggestions") or [])
    ))[:5] if row else []
    rules = list(evidence(db, job, rule_ids, strict=False, points=[row]).values()) if rule_ids else []
    allow_cloud = all(r.get("allow_cloud", True) for r in rules)

    context_data = {
        "story_title": job.title,
        "product": hierarchy.get("product") or "",
        "module": hierarchy.get("module_name") or "",
        "version": hierarchy.get("version") or "",
        "point": point_text,
        "source": (row or {}).get("source") or "人工补录",
        "dimension": (row or {}).get("dimension") or "",
        "existing": {k: (payload.get(k) or "").strip() for k in FIELDS if k != "point" and (payload.get(k) or "").strip()},
        "product_rules": [
            {"title": r.get("title", ""), "text": (r.get("text") or "")[:800]}
            for r in rules
        ],
    }
    instruction = (
        "你是资深测试工程师。请基于给定的需求标题、测试点描述、已有字段和关联产品规则，"
        "生成该测试点的结构化细化内容，帮助测试人员减少手工录入。"
        "严格输出 JSON 对象，包含字段："
        "business_object（简洁业务对象，20字内）、"
        "precondition（清晰可执行的前置条件，含账号权限/配置/测试数据）、"
        "steps（2-5条数组，每条含 step 与 expected，均为具体可观察的中文描述）、"
        "clarification（仅当原测试点存在待确认或规则依据时给出简要说明，否则输出空字符串）。"
        "禁止编造未提及的接口密钥或凭据。"
    )
    request = dict(
        model=settings.CHAT_MODEL,
        temperature=0.2,
        max_tokens=1600,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": instruction},
            {"role": "user", "content": json.dumps(context_data, ensure_ascii=False)},
        ],
    )
    with gateway.track(job.owner, job.id):
        try:
            response = gateway.complete(
                client, "kasiqa.coverage", allow_cloud=allow_cloud, **request
            )
            parsed = json.loads(response.choices[0].message.content or "{}")
            if not isinstance(parsed, dict):
                raise ValueError("Invalid JSON object")
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(503, f"AI 自动细化暂时不可用，请稍后重试（{type(exc).__name__}）") from None

    raw_steps = parsed.get("steps") if isinstance(parsed.get("steps"), list) else []
    steps = []
    for item in raw_steps[:12]:
        if not isinstance(item, dict):
            continue
        st = str(item.get("step") or "").strip()
        ex = str(item.get("expected") or "").strip()
        if st or ex:
            steps.append({"step": st[:400], "expected": ex[:400]})
    multi = len(steps) > 1
    operation = "\n".join(
        f"{i + 1}. {s['step']}" if multi else s["step"]
        for i, s in enumerate(steps) if s["step"]
    )
    expected = "\n".join(
        f"{i + 1}. {s['expected']}" if multi else s["expected"]
        for i, s in enumerate(steps) if s["expected"]
    )
    if not operation and isinstance(parsed.get("operation"), str):
        operation = parsed["operation"].strip()[:2000]
    if not expected and isinstance(parsed.get("expected"), str):
        expected = parsed["expected"].strip()[:2000]
    return {
        "business_object": str(parsed.get("business_object") or "").strip()[:200],
        "precondition": str(parsed.get("precondition") or "").strip()[:1500],
        "operation": operation[:2000],
        "expected": expected[:2000],
        "clarification": str(parsed.get("clarification") or "").strip()[:1000],
        "steps": steps,
    }
