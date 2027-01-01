"""Automatic steps for a delegated test design. No case acceptance here."""
from fastapi import HTTPException

from ..domain.cards import card_of
from ..domain.enums import JobStatus
from ..models import User
from . import matrix, resolution
from .auth import require_qa


def check_access(db, job):
    actor = db.query(User).filter_by(username=job.owner).populate_existing().first()
    if not actor:
        raise HTTPException(403, "委派账号已不可用")
    require_qa(actor, db)
    if ref := job.state.get("delivery_review"):
        from .delivery_review import authorize_review
        authorize_review(db, actor, **ref)


def next_action(db, job, card, *, verify_access=None):
    """Only advance unambiguous work. Run the normal card validators on every transition."""
    if job.status == JobStatus.DECISION:
        if card.get("materials", {}).get("blocked"):
            return None, "资料未读全，请按缺失范围补齐同版原文并重新读取。"
        if card.get("input_warning"):
            return None, card["input_warning"]
        if card.get("questions") or (job.state.get("attachment_ids") and db is not None):
            card.setdefault("questions", [])
            answers = resolution.questions(db, job, card)
            if card["pending_ids"]:
                return None, f"请确认剩余 {len(card['pending_ids'])} 个业务问题，小卡将继续分析测试范围。"
        else:
            answers = []
        story = card_of(job, "zentao_story")["story"]
        product = card["hierarchy"].get("product")
        if (len(card.get("candidate_paths", [])) > 1
                or (card.get("show_hierarchy") and not product)
                or (story.get("product") and product and product != story["product"])):
            return None, "请确认需求归属和测试范围。"
        return dict(type="confirm_generation", hierarchy=card["hierarchy"], meta=card["meta"],
                    selected_scopes=card.get("scope_options", []), answers=answers), ""

    if matrix.stale_source(db, job, card):
        return None, matrix.recovery.STALE
    if card.get("cursor", 0) < card.get("total_parts", 0):
        return None, card.get("analysis", {}).get("error") or "资料分段尚未分析完，请核对剩余资料。"
    if card.get("_source_version") and (reason := matrix.recovery.status(card)["reason"]):
        return None, reason
    points = card["items"]
    if not points:
        return None, "尚无可用测试点，请核对测试范围。"
    resolution.points(db, job, card, check_access=verify_access)
    if card.get("parts") and not card.get("_source_version"):
        return None, "历史资料缺少核对记录，请对照原文核对测试范围。"
    if reason := matrix.blocking_reason(db, job, card):
        return None, reason
    if card["pending_ids"]:
        return None, f"请核对剩余 {len(card['pending_ids'])} 个测试点的规则依据和用例处理方式。"
    return dict(type="confirm_coverage", items=points, revision=card["revision"]), ""
