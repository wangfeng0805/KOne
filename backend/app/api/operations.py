from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import or_
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import BatchChange, Operation, User
from ..ai_platform.credentials import redact_credentials
from ..services import undo as undo_service
from pydantic import BaseModel, Field
from ..services.auth import require_qa

router = APIRouter(prefix="/api", tags=["operations"])


def visible(db, user):
    rows = db.query(Operation)
    if user.role != "admin":
        rows = rows.filter(Operation.actor == user.username)
    return rows


@router.get("/operations")
def operations(q: str = Query("", max_length=128), page: int = Query(1, ge=1),
               db: Session = Depends(get_db), user: User = Depends(require_qa)):
    rows = visible(db, user).outerjoin(BatchChange, BatchChange.operation_id == Operation.id)
    if q.strip():
        rows = rows.filter(or_(*(col.icontains(q.strip(), autoescape=True) for col in
                                 (Operation.actor, Operation.action, Operation.target, Operation.detail,
                                  BatchChange.search_text))))
    page_rows = rows.add_columns(BatchChange.operation_id, BatchChange.undo_id, BatchChange.legacy_key).order_by(
        Operation.created_at.desc(), Operation.id.desc()).offset((page-1)*20).limit(20)
    result = []
    for o,batch,undo,key in page_rows:
        if (key or '').startswith('alias:'):
            _,source,cid = key.split(':')
            source_batch = db.get(BatchChange,int(source))
            undo = next(i.get('undone_by') for i in source_batch.changes if i['id']==int(cid))
        result.append(dict(id=o.id, created_at=o.created_at, actor=o.actor, action=o.action,
                           target=o.target, detail=o.detail, batch=bool(batch), undone=bool(undo)))
    return {"total": rows.count(), "items":redact_credentials(result)}


def get_batch(db, user, operation_id, lock=False):
    q = db.query(BatchChange).filter(BatchChange.operation_id == operation_id,
                                     BatchChange.operation_id.in_(visible(db,user).with_entities(Operation.id)))
    batch = (q.with_for_update() if lock else q).first()
    if not batch:
        raise HTTPException(404, "找不到该批次")
    if (batch.legacy_key or '').startswith('alias:'):
        _,source,cid = batch.legacy_key.split(':')
        return get_batch(db,user,int(source),lock), int(cid)
    return batch


@router.get("/operations/{operation_id}/changes")
def changes(operation_id: int, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    batch = get_batch(db, user, operation_id)
    if isinstance(batch,tuple):
        source, cid = batch
        return [i for i in undo_service.preview(db,source) if i['id']==cid]
    return undo_service.preview(db, batch)


class UndoSelection(BaseModel):
    ids: list[int] = Field(min_length=1)
    revisions: dict[int,int] = Field(default_factory=dict)


@router.post("/operations/{operation_id}/undo")
def undo(operation_id: int, body: UndoSelection | None = None,
         db: Session = Depends(get_db), user: User = Depends(require_qa)):
    batch = get_batch(db, user, operation_id, lock=True)
    if isinstance(batch,tuple):
        batch,cid = batch
        if body and body.ids != [cid]:
            raise HTTPException(422, "仅可回退本条用例")
        body = body or UndoSelection(ids=[cid])
    return undo_service.apply(db, user, batch, body)
