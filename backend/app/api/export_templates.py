"""Authenticated users manage their own reusable case delivery layouts."""
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from ..db import get_db
from ..models import CaseExportTemplate, User
from ..services.auth import require_qa
from ..services.client_excel import FIELDS, PRESETS, Layout

router = APIRouter(prefix="/api/export-templates", tags=["cases"])
STALE = "模板已被修改，请重新打开客户模板"


def _item(item: CaseExportTemplate) -> dict:
    return dict(id=item.id, revision=item.revision, name=item.name, **item.layout)


def _owned(template_id: int, revision: int = Query(ge=1), db: Session = Depends(get_db),
           user: User = Depends(require_qa)) -> CaseExportTemplate:
    item = db.query(CaseExportTemplate).filter_by(user_id=user.id, id=template_id).first()
    if item is None:
        raise HTTPException(404, "未找到模板")
    if item.revision != revision:
        raise HTTPException(409, STALE)
    return item


def _commit(db: Session) -> None:
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "已有同名模板，请更换名称或选择原模板修改") from exc
    except StaleDataError as exc:
        db.rollback()
        raise HTTPException(409, STALE) from exc


@router.get("")
def catalog(db: Session = Depends(get_db), user: User = Depends(require_qa)) -> dict:
    items = db.query(CaseExportTemplate).filter_by(user_id=user.id).order_by(CaseExportTemplate.name)
    return dict(fields=FIELDS, presets=PRESETS, templates=[_item(item) for item in items])


@router.post("")
def create(layout: Layout, db: Session = Depends(get_db), user: User = Depends(require_qa)) -> dict:
    item = CaseExportTemplate(user_id=user.id, name=layout.name, layout=layout.model_dump(exclude={"name"}))
    db.add(item)
    _commit(db)
    return _item(item)


@router.put("/{template_id}")
def update(layout: Layout, item: CaseExportTemplate = Depends(_owned), db: Session = Depends(get_db)) -> dict:
    item.name, item.layout = layout.name, layout.model_dump(exclude={"name"})
    _commit(db)
    return _item(item)


@router.delete("/{template_id}")
def delete(item: CaseExportTemplate = Depends(_owned), db: Session = Depends(get_db)) -> dict:
    db.delete(item)
    _commit(db)
    return {"deleted": True}
