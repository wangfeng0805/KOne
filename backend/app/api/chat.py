import json

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse

from ..agent.loop import run_chat
from ..db import SessionLocal
from ..models import User
from ..schemas import ChatRequest
from ..services.auth import current_user

router = APIRouter(prefix="/api", tags=["chat"])


@router.post("/chat/stream")
def chat_stream(body: ChatRequest, user: User = Depends(current_user)):
    user_name = user.display_name or user.username

    def events():
        db = SessionLocal()
        try:
            for ev in run_chat(
                db, user_name, body.message, body.session_id,
                body.library_id, body.module_id,
                attachment_ids=body.attachment_ids,
                card_action=body.card_action,
            ):
                yield f"data: {json.dumps(ev, ensure_ascii=False, default=str)}\n\n"
            yield 'data: {"type": "done"}\n\n'
        except Exception as e:  # noqa: BLE001
            yield f"data: {json.dumps({'type': 'error', 'message': str(e)}, ensure_ascii=False)}\n\n"
        finally:
            db.close()

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
