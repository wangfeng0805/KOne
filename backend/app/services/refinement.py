"""Reversible recommendations on a completed coverage card. Never submit the job."""
from fastapi import HTTPException

from ..db import SessionLocal
from ..ai_platform import tracing
from ..models import Attachment, GenerationJob
from . import jobs, matrix, matrix_batches
from .audit import record

_EXCLUDE = {"合并", "仅参考", "范围外"}
_CHOICES = ("selected", "action", "exclusion", "case_ids", "evidence_ids", "gap", "confirm_new")


def _editable(job: GenerationJob, revision: int) -> dict:
    card = jobs.card_of(job, "coverage")
    if not card or job.status != "coverage" or card.get("_submitted") or job.state.get("matrix_run"):
        raise HTTPException(409, "任务正在处理或已提交，请重新打开任务")
    if card.get("revision") != revision:
        raise HTTPException(409, "矩阵已更新，请重新打开任务")
    if (not card.get("items") or not card.get("total_parts") or card.get("cursor") != card["total_parts"]
            or card.get("analysis", {}).get("status", "completed") != "completed"):
        raise HTTPException(409, "请先完成全部资料分析，再精简测试点")
    return card


def _different(old: dict, row: dict, keys: tuple[str, ...]) -> bool:
    return any((old.get(k) or "") != (row.get(k) or "") for k in keys)


def mark_edits(card: dict, rows: list[dict]) -> None:
    """Invalidate the report and release any automatic choice the reviewer corrected."""
    saved = {p["id"]: p for p in card["items"]}
    linked = set()
    for row in rows:
        old = saved.get(row["id"], {})
        edited = _different(old, row, matrix.FIELDS)
        if not edited and not _different(old, row, _CHOICES):
            continue
        card["refinement"]["stale"] = True
        card.pop("scenarios", None)
        if "refinement" not in old:
            continue
        note = row["refinement"] = dict(old["refinement"], stale=True)
        linked.update(note.get("merged_ids", []))
        if note.get("duplicate_of"):
            linked.add(note["duplicate_of"])
        corrected = _different(old, row, ("selected", "exclusion", "action"))
        if corrected or edited:
            before = row.pop("_before_refine", None)
            if before is not None and row.get("exclusion") == old.get("exclusion"):
                row.pop("exclusion", None)
            if edited:
                note.pop("manual", None)
            elif corrected:
                note["manual"] = True
    for row in rows:
        if row["id"] in linked and "refinement" in row:
            row["refinement"] = dict(row["refinement"], stale=True)


def _restore(rows: list[dict], manual: set[str]) -> None:
    for row in rows:
        if row.pop("refinement", {}).get("manual"):
            manual.add(row["id"])
        before = row.pop("_before_refine", None)
        if before is not None:
            row.pop("exclusion", None)
            row.pop("selected", None)
            row.update(before)
        if (row.get("confirm_new") or (row["action"] == "复用" and row.get("selected"))
                or (row.get("suggested") and row["suggested"] != row["action"])):
            manual.add(row["id"])


def _apply(rows: list[dict], notes: list[dict], manual: set[str]) -> None:
    for row, note in zip(rows, notes, strict=True):
        row["refinement"] = note
        if row.get("exclusion"):
            row["selected"] = False
            note["decision"] = "已排除"
            continue
        if row["id"] in manual:
            note.pop("duplicate_of", None)
            note.update(manual=True, decision="待确认" if row["action"] == "待确认" else "保留",
                        necessity="待评估" if row["action"] == "待确认" else "人工保留", reason="按人工复核结果保留")
            continue
        decision = note["decision"]
        if decision in _EXCLUDE or decision == "待确认":
            row["_before_refine"] = {k: row[k] for k in ("selected", "exclusion") if k in row}
            row["selected"] = False
            if decision == "待确认" and row.get("action") == "新增" and note.get("kind") in ("业务场景", "接口校验"):
                row["_before_refine"]["action"] = row["action"]
                row["action"] = "待确认"
            if decision in _EXCLUDE:
                label = f"合并至 {note['duplicate_of']}" if decision == "合并" else decision
                row["exclusion"] = f"{label} · {note['reason']}"[:2000].strip()
    if manual:
        for note in notes:
            if note.get("merged_ids"):
                note["merged_ids"] = [k for k in note["merged_ids"] if k not in manual]


def refine(owner: str, job_id: str, revision: int, items: list[dict] | None = None, undo: bool = False) -> dict:
    manual = set()
    with SessionLocal() as db:
        job = jobs.load(db, owner, job_id)
        card = _editable(job, revision)
        rows = card["items"]
        if items is not None:
            # Never rematch edited text here. That can invoke an embedding model.
            reviewed = matrix.review(db, job, card, items, revision, decisions_only=True)
            by_id = {row["id"]: row for row in reviewed}
            for i, old in enumerate(rows):
                updated = by_id[old["id"]]
                if _different(old, updated, _CHOICES):
                    if (old.get("exclusion") and not updated.get("exclusion")
                            or updated["selected"] and not old.get("selected")):
                        manual.add(old["id"])
                    rows[i] = updated
        if not undo:
            from . import point_evaluation
            title = job.title
            confirmed = dict(job.state.get("confirmed") or {}, _task_dates=point_evaluation.task_dates(db, job),
                             _sections=point_evaluation.document_sections(db, job))

    _restore(rows, manual)
    summary = None
    if not undo:
        notes, summary = point_evaluation.evaluate(rows, title, confirmed)
        _apply(rows, notes, manual)
        if manual:
            summary.update(point_evaluation.summarize(notes))

    # A newer review or submission takes precedence, even during a long evaluation.
    with SessionLocal() as db:
        with matrix_batches.edit(job_id):
            job = matrix_batches._locked(db, owner, job_id)
            card = _editable(job, revision)
            if card["items"] != rows or card.get("refinement") != summary or "scenarios" in card:
                card.pop("scenarios", None)
                card.update(items=rows, refinement=summary, revision=revision + 1)
                jobs.save(job)
                tracing.snapshot(db, job, "撤销精简" if undo else "精简测试点",
                                 {"refinement":card.get("refinement"),"points":card["items"]}, kind="action")
                record(db, owner, "撤销精简" if undo else "精简测试点", job_id, f"修订 {card['revision']}")
            db.commit()
        view = matrix.display(db, job, card)
        view.setdefault("refinement", None)
        return view


def _refined(job: GenerationJob, revision: int) -> dict:
    card = _editable(job, revision)
    if (not card.get("refinement") or card["refinement"].get("stale")
            or any(not r.get("refinement") or r["refinement"].get("stale") for r in card["items"])):
        raise HTTPException(409, "请先完成测试点精简或重新评估，再聚合业务场景")
    return card


def scenarios(owner: str, job_id: str, revision: int, undo: bool = False) -> dict:
    """Only persist the grouping. Point decisions and coverage counts stay authoritative."""
    with SessionLocal() as db:
        job = jobs.load(db, owner, job_id)
        card = _refined(job, revision)
        grouped = card.get("scenarios") is not None
        if (grouped and not undo) or (undo and not grouped):
            return matrix.display(db, job, card)
        rows = card["items"]

    if not undo:
        from . import business_scenarios

        expected = {p["id"] for p in rows if not p.get("exclusion")}
        result = business_scenarios.aggregate(rows)
        assigned = [key for group in result["groups"] for key in group["point_ids"]]
        if len(assigned) != len(expected) or set(assigned) != expected:
            raise HTTPException(409, "场景与精简后的测试点不一致，未保存聚合结果")

    return _save_index(owner, job_id, revision, "scenarios", None if undo else result)


def _validate_index(report: dict, members: dict, field: str) -> None:
    """Both indices must be lossless partitions with consistent review decisions."""
    invalid = HTTPException(409, "业务流程、场景与测试点不一致，请重新聚合")
    groups = report.get("groups") if isinstance(report, dict) else None
    if not isinstance(groups, list) or not groups:
        raise invalid
    remaining = members.copy()
    seen = set()
    ready = grouped = protected = 0
    for group in groups:
        if not isinstance(group, dict):
            raise invalid
        key, ids = group.get("id"), group.get(field)
        if not isinstance(key, str) or not key or key in seen or not isinstance(ids, list) or not ids:
            raise invalid
        seen.add(key)
        priorities = []
        for item_id in ids:
            member = remaining.pop(item_id, None) if isinstance(item_id, str) else None
            if (not member or member.get("system") != group.get("system")
                    or member.get("decision") != group.get("decision") or not member.get("priority")):
                raise invalid
            priorities.append(member["priority"])
        if group.get("priority") != min(priorities) or group.get("decision") not in ("保留", "待确认"):
            raise invalid
        ready += group["decision"] == "保留"
        grouped += len(ids) > 1
        if field == "scene_ids":
            kinds = ("业务流程",) if len(ids) > 1 else ("异常", "边界", "独立场景")
            if group.get("kind") not in kinds:
                raise invalid
            protected += group["kind"] in ("异常", "边界")
    counts = dict(original=len(members), total=len(groups), ready=ready, pending=len(groups) - ready,
                  grouped=grouped, singles=len(groups) - grouped)
    if field == "scene_ids":
        counts["protected"] = protected
    if remaining or any(report.get(k) != value for k, value in counts.items()):
        raise invalid


def _scene_index(card: dict) -> dict:
    rows = card["items"]
    points = {r["id"]: r["refinement"] for r in rows if not r.get("exclusion")}
    if len(points) != sum(not r.get("exclusion") for r in rows):
        raise HTTPException(409, "测试点编号重复，请重新核对")
    _validate_index(card["scenarios"], points, "point_ids")
    return {g["id"]: g for g in card["scenarios"]["groups"]}


def flows(owner: str, job_id: str, revision: int, undo: bool = False) -> dict:
    """Read only the stored scenarios and points. Recheck the revision before saving."""
    with SessionLocal() as db:
        job = jobs.load(db, owner, job_id)
        card = _refined(job, revision)
        scenarios_view = card.get("scenarios")
        if not isinstance(scenarios_view, dict) or not scenarios_view:
            raise HTTPException(409, "请先聚合业务场景")
        grouped = "flows" in scenarios_view
        if (grouped and not undo) or (undo and not grouped):
            return matrix.display(db, job, card)

    if not undo:
        from . import business_flows

        scenes = _scene_index(card)
        result = business_flows.aggregate(scenarios_view["groups"], card["items"])
        _validate_index(result, scenes, "scene_ids")

    return _save_index(owner, job_id, revision, "flows", None if undo else result)


def _validate_risk(report: dict, groups: list[dict], scenes: dict) -> None:
    """Check nested counts against saved review decisions, independent of scoring rules."""
    invalid = HTTPException(409, "风险评估与已保存的审核项不一致，请重新评估")
    tiers = ("smoke", "standard", "full")
    if not isinstance(report, dict) or type(report.get("original")) is not int or report["original"] != len(groups):
        raise invalid
    ratings, strategies = report.get("ratings"), report.get("strategies")
    if not isinstance(ratings, dict) or set(ratings) != {g["id"] for g in groups}:
        raise invalid
    if not isinstance(strategies, dict) or set(strategies) != set(tiers):
        raise invalid
    counts = {k: dict(total=0, ready=0, pending=0, point_count=0, ready_points=0) for k in tiers}
    for group in groups:
        rating = ratings[group["id"]]
        if (not isinstance(rating, dict) or rating.get("minimum") not in tiers
                or not isinstance(rating.get("reason"), str) or not rating["reason"].strip()):
            raise invalid
        size = sum(len(scenes[s]["point_ids"]) for s in group["scene_ids"])
        ready = group["decision"] == "保留"
        for key in tiers[tiers.index(rating["minimum"]):]:
            row = counts[key]
            row["total"] += 1
            row["ready" if ready else "pending"] += 1
            row["point_count"] += size
            row["ready_points"] += size if ready else 0
    for key, expected in counts.items():
        row = strategies[key]
        if (not isinstance(row, dict)
                or any(not isinstance(row.get(k), str) or not row[k].strip() for k in ("title", "summary"))
                or any(type(row.get(k)) is not int or row[k] != n for k, n in expected.items())):
            raise invalid


def risk(owner: str, job_id: str, revision: int, undo: bool = False) -> dict:
    """Save all strategies as one report. No strategy is applied to point selections."""
    with SessionLocal() as db:
        job = jobs.load(db, owner, job_id)
        card = _refined(job, revision)
        scenarios_view = card.get("scenarios")
        flow_view = scenarios_view.get("flows") if isinstance(scenarios_view, dict) else None
        if not isinstance(flow_view, dict) or not flow_view:
            raise HTTPException(409, "请先聚合端到端流程")
        assessed = "risk" in flow_view
        if (assessed and not undo) or (undo and not assessed):
            return matrix.display(db, job, card)

    result = None
    if not undo:
        from . import risk_scope

        scenes = _scene_index(card)
        _validate_index(flow_view, scenes, "scene_ids")
        groups = flow_view["groups"]
        result = risk_scope.assess(groups, scenarios_view["groups"], card["items"])
        _validate_risk(result, groups, scenes)

    return _save_index(owner, job_id, revision, "risk", result)


def _validate_impact(report: dict, risk_report: dict, groups: list[dict], scenes: dict) -> None:
    """Recount the preview from whole flows. Smoke and P0 must survive the cut."""
    invalid = HTTPException(409, "变更影响评估与已保存的测试范围不一致，请重新评估")
    if not isinstance(report, dict) or not isinstance(report.get("summary"), str) or not report["summary"].strip():
        raise invalid
    ratings = report.get("ratings")
    if not isinstance(ratings, dict) or ratings.keys() != risk_report["ratings"].keys():
        raise invalid
    counts = dict(baseline=risk_report["strategies"]["standard"]["total"], total=0,
                  ready=0, pending=0, point_count=0, ready_points=0, deferred=0)
    for group in groups:
        key = group["id"]
        minimum = risk_report["ratings"][key]["minimum"]
        rating = ratings[key]
        if (not isinstance(rating, dict) or type(rating.get("included")) is not bool
                or not isinstance(rating.get("reason"), str) or not rating["reason"].strip()):
            raise invalid
        category = rating.get("category")
        if not rating["included"]:
            if minimum == "smoke" or group["priority"] == "P0":
                raise invalid
            if category != ("完整测试" if minimum == "full" else "暂缓"):
                raise invalid
            counts["deferred"] += minimum == "standard"
            continue
        if minimum == "full" or category not in ("核心保障", "直接影响", "关联回归", "谨慎保留"):
            raise invalid
        size = sum(len(scenes[s]["point_ids"]) for s in group["scene_ids"])
        ready = group["decision"] == "保留"
        counts["total"] += 1
        counts["ready" if ready else "pending"] += 1
        counts["point_count"] += size
        counts["ready_points"] += size if ready else 0
    if any(type(report.get(k)) is not int or report[k] != n for k, n in counts.items()):
        raise invalid


def impact(owner: str, job_id: str, revision: int, undo: bool = False) -> dict:
    """Preview change scope against this job's saved evidence and risk baseline."""
    with SessionLocal() as db:
        job = jobs.load(db, owner, job_id)
        card = _refined(job, revision)
        scenarios_view = card.get("scenarios")
        flow_view = scenarios_view.get("flows") if isinstance(scenarios_view, dict) else None
        risk_report = flow_view.get("risk") if isinstance(flow_view, dict) else None
        if not isinstance(risk_report, dict) or not risk_report:
            raise HTTPException(409, "请先评估测试策略")
        assessed = "impact" in risk_report
        if (assessed and not undo) or (undo and not assessed):
            return matrix.display(db, job, card)
        # Never save source texts with a job or use attachments from a different review.
        ids = set(card.get("attachment_ids") or ()) & set(job.state.get("attachment_ids") or ())
        sources = []
        if ids and not undo:
            sources = db.query(Attachment.id, Attachment.source_type, Attachment.extracted_text).filter(
                Attachment.id.in_(ids), Attachment.uploaded_by == owner,
                Attachment.source_type.in_(("zentao_story", "zentao_task")),
            ).all()
        state = dict(job.state, _impact_sources=sources)

    result = None
    if not undo:
        from . import change_impact

        scenes = _scene_index(card)
        _validate_index(flow_view, scenes, "scene_ids")
        groups = flow_view["groups"]
        _validate_risk(risk_report, groups, scenes)
        result = change_impact.assess(groups, scenarios_view["groups"], card["items"], risk_report, state)
        _validate_impact(result, risk_report, groups, scenes)

    return _save_index(owner, job_id, revision, "impact", result)


def _save_index(owner: str, job_id: str, revision: int, key: str, result: dict | None) -> dict:
    with SessionLocal() as db:
        with matrix_batches.edit(job_id):
            job = matrix_batches._locked(db, owner, job_id)
            card = _refined(job, revision)
            if key == "impact":
                target = card["scenarios"]["flows"]["risk"]
                action = "撤销变更影响评估" if result is None else "分析变更影响"
            elif key == "risk":
                target = card["scenarios"]["flows"]
                action = "撤销风险评估" if result is None else "评估测试范围风险"
            elif key == "flows":
                target = card["scenarios"]
                action = "撤销流程聚合" if result is None else "聚合业务流程"
            else:
                target = card
                action = "撤销场景聚合" if result is None else "聚合业务场景"
            if result is None:
                target.pop(key, None)
            else:
                target[key] = result
            card["revision"] = revision + 1
            jobs.save(job)
            tracing.snapshot(db, job, action, {key:result}, kind="action")
            record(db, owner, action, job_id, f"修订 {card['revision']}")
            db.commit()
        return matrix.display(db, job, card)
