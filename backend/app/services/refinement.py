"""Reversible recommendations on a completed coverage card. Never submit the job."""
from fastapi import HTTPException

from ..db import SessionLocal
from ..models import GenerationJob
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

    with SessionLocal() as db:
        with matrix_batches.edit(job_id):
            job = matrix_batches._locked(db, owner, job_id)
            card = _refined(job, revision)
            if undo:
                card.pop("scenarios", None)
            else:
                card["scenarios"] = result
            card["revision"] = revision + 1
            jobs.save(job)
            record(db, owner, "撤销场景聚合" if undo else "聚合业务场景", job_id, f"修订 {card['revision']}")
            db.commit()
        return matrix.display(db, job, card)
