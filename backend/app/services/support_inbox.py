"""Personal administrator follow-ups, separate from the shared feedback queue."""
from sqlalchemy.orm import Session

from ..models import SupportTicket, User


def inbox(db: Session, user: User) -> list[dict]:
    if user.role != "admin" or not user.id:
        return []
    # A new submission is also 'processing'. Only the last administrator who
    # actually handled it has a personal action. Keep private content in detail.
    ids = (db.query(SupportTicket.id)
           .filter_by(handler_id=user.id, status="processing")
           .order_by(SupportTicket.id.desc()))
    return [
        dict(key=f"support:{tid}", kind="support", target_id=tid, title=f"意见反馈 #{tid}",
             summary="意见管理 · 我接手的反馈仍在处理中", action="继续处理")
        for tid, in ids
    ]
