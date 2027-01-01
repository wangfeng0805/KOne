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

    if card.get("cursor", 0) < card.get("total_parts", 0):
        return None, "资料分段尚未分析完，请核对剩余资料。"
    points = card["items"]
    if not points:
        return None, "尚无可用测试点，请核对测试范围。"
    resolution.points(db, job, card, check_access=verify_access)
    if any(part["status"] != "已分析" for part in card.get("parts", [])):
        return None, "部分资料无法提取测试点，请核对测试范围。"
    # Old review snapshots predate the explicit fallback marker.
    if any(p.get("rule_fallback") or (job.state.get("delivery_review") and "_citation" not in p
                                     and " · 片段 " in p.get("source", "")) for p in points):
        return None, "部分测试点仅由本地规则提取，请核对本轮资料和范围，确认后再生成用例草稿。"
    if reason := matrix.required_reason(db, job, card):
        return None, reason
    if card["pending_ids"]:
        return None, f"请核对剩余 {len(card['pending_ids'])} 个测试点的规则依据和用例处理方式。"
    return dict(type="confirm_coverage", items=points, revision=card["revision"]), ""
