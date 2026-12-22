"""任务卡片与覆盖矩阵精简状态的无状态纯读写工具。"""
from .text_rules import POINT_FIELDS

REFINEMENT_CHOICE_FIELDS = ("selected", "action", "exclusion", "case_ids", "evidence_ids", "gap", "confirm_new")


def card_of(job, kind: str) -> dict | None:
    """从任务消息历史中查找最近一张指定类型的交互卡片。"""
    for msg in reversed(job.state.get("messages", [])):
        for card in msg["cards"]:
            if card["type"] == kind:
                return card
    return None


def _different(old: dict, row: dict, keys: tuple[str, ...]) -> bool:
    return any((old.get(k) or "") != (row.get(k) or "") for k in keys)


def mark_refinement_edits(card: dict, rows: list[dict]) -> None:
    """人工编辑覆盖矩阵后标记已有精简报告失效，并保留人工复核覆盖记录。"""
    saved = {p["id"]: p for p in card["items"]}
    linked = set()
    for row in rows:
        old = saved.get(row["id"], {})
        edited = _different(old, row, POINT_FIELDS)
        if not edited and not _different(old, row, REFINEMENT_CHOICE_FIELDS):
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
