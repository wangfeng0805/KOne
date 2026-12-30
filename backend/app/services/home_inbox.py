"""Current personal actions, independent of read receipts and today's activity totals."""
from sqlalchemy.orm import Session

from ..models import User
from . import collaboration, delivery, desk_delivery, personal_inbox, qa_inbox, support_inbox


def _delivery(db: Session, user: User) -> list[dict]:
    cards = desk_delivery.inbox(db, user)
    # A flow can track the same task as another flow or the project ledger.
    # Attaching evidence is a separate action on the parent story.
    indexed = {(c["project_id"], c["target_kind"], c["target_id"]): c
               for c in cards if not c.get("evidence")}
    flow = collaboration.Flow
    project = delivery.Project
    active = (db.query(flow.id, flow.target_id, flow.steps, project)
              .join(project, project.id == flow.project_id)
              .filter(flow.live == 1, flow.status == "active").order_by(flow.id.desc()))
    for fid, target, steps, p in active:
        if not collaboration._member(p, user.id) or p.settings.get("project_status") == "已关闭":
            continue
        for step in steps:
            if step["owner_id"] != user.id:
                continue
            identity = (p.id, step["kind"], step["id"])
            card = indexed.get(identity)
            if card is None:
                name = p.product if p.data()["kind"] == "product" else p.title
                card = dict(kind="collaboration", key=f"collaboration:{p.id}:{step['kind']}:{step['id']}",
                            project_id=p.id, target_kind=step["kind"], target_id=step["id"],
                            title=step["title"], summary=f"{name} · 任务协作 · {step['role']}", action="去协作")
                cards.append(card)
                indexed[identity] = card
            if "flow_id" not in card:
                card.update(flow_id=fid, flow_target_id=target)
    return cards


def collect(db: Session, user: User, library_id: int, *, can_qa: bool) -> list[dict]:
    items = personal_inbox.inbox(db, user, library_id)
    items.extend(support_inbox.inbox(db, user))
    if can_qa:
        items.extend(qa_inbox.inbox(db, user, library_id))
    # A failed acceptance check can point back to a plan already in the
    # tester's queue. Keep its existing action and expose all relevant rows.
    plans = {i["target_id"]: i for i in items if i["kind"] == "plan"}
    for card in _delivery(db, user):
        plan = plans.get(card.get("retest_plan_id"))
        if plan and card["retest_library_id"] == library_id:
            plan.update(assignee="", exec_status="", summary=plan["summary"] + " · " + card["summary"])
            if "flow_id" in card:
                plan.update(flow_id=card["flow_id"], flow_target_id=card["flow_target_id"])
        else:
            items.append(card)
    return items
