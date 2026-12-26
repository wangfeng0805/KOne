"""Per-account home shortcuts. Never persist uploaded files, retrieved evidence or model credentials."""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..ai_platform import registry
from ..db import get_db
from ..models import GenerationJob, User
from ..models.platform import HomeItem
from ..services.auth import current_user

router = APIRouter(prefix="/api/home/items", tags=["home"])
SHORTCUTS = {"skill", "prompt"}


class Item(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    kind: Literal["skill", "prompt", "product", "import", "document"]
    title: str = Field(min_length=1, max_length=100, pattern=r"^[^\x00\r\n]+$")
    target: Literal["auto", "prd", "design", "cases"] = "auto"
    text: str = Field(min_length=1, max_length=12000, pattern=r"^[^\x00]+$")


def access(response: Response, db: Session = Depends(get_db), user: User = Depends(current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    enabled = {k for k, v in registry.visible(db, user).items() if not v["planned"]}
    if not enabled.intersection({"product", "kasiqa"}):
        raise HTTPException(403, "当前账号没有可用的对话角色")
    kinds = SHORTCUTS | {"document"}
    if "product" in enabled:
        kinds.add("product")
    if "kasiqa" in enabled:
        kinds.update({"import", "job"})
    return user.id, kinds


def records(db, allowed):
    owner, kinds = allowed
    return db.query(HomeItem).filter(HomeItem.owner == owner, HomeItem.kind.in_(kinds))


def find(db, allowed, item_id):
    item = records(db, allowed).filter_by(id=item_id).first()
    if item is None:
        raise HTTPException(404, "记录不存在或当前不可见")
    return item


def show(item, detail=True):
    return dict(id=item.id, title=item.title, pinned=item.pinned, kind=item.kind, target=item.target,
                text=item.text if detail or item.kind in SHORTCUTS else "",
                updated=item.updated.isoformat(timespec="seconds")+"Z")


@router.get("")
def items(allowed=Depends(access), db: Session = Depends(get_db)):
    q = records(db, allowed).order_by(HomeItem.updated.desc(), HomeItem.id.desc())
    shortcuts = q.filter(HomeItem.kind.in_(SHORTCUTS) | HomeItem.pinned).all()
    recent = q.filter(HomeItem.kind.notin_(SHORTCUTS), ~HomeItem.pinned).limit(100).all()
    return [show(r, False) for r in shortcuts + recent]


@router.get("/{item_id}")
def get_item(item_id: int, allowed=Depends(access), db: Session = Depends(get_db)):
    return show(find(db, allowed, item_id))


def write(db, allowed, row, body):
    if body.kind not in allowed[1]:
        raise HTTPException(403, "此记录需要相应的产品或测试权限")
    if body.kind in SHORTCUTS:
        if len(body.text) > 1600:
            raise HTTPException(422, "常用提问和技能指令最多 1600 字")
        row.shortcut = body.kind + ":" + body.title.lower()
    row.kind, row.title, row.target, row.text = body.kind, body.title, body.target, body.text
    db.add(row)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "已有同名技能或提问，请修改名称或编辑原记录")
    return show(row)


@router.post("")
def create(body: Item, allowed=Depends(access), db: Session = Depends(get_db)):
    return write(db, allowed, HomeItem(owner=allowed[0]), body)


@router.put("/{item_id}")
def update(item_id: int, body: Item, allowed=Depends(access), db: Session = Depends(get_db)):
    row = find(db, allowed, item_id)
    if row.kind not in SHORTCUTS or body.kind != row.kind:
        raise HTTPException(422, "只能修改同一类型的个人快捷项")
    return write(db, allowed, row, body)


@router.delete("/{item_id}")
def delete(item_id: int, allowed=Depends(access), db: Session = Depends(get_db)):
    db.delete(find(db, allowed, item_id))
    db.commit()
    return {"deleted": True}

class Pin(BaseModel):
    pin: bool


@router.put("/{item_id}/pin")
def set_pin(item_id: int, body: Pin, allowed=Depends(access), db: Session = Depends(get_db)):
    item = find(db, allowed, item_id)
    if item.kind not in {"document", "product", "import"}:
        raise HTTPException(422, "仅首页记录可在此置顶")
    item.pinned = body.pin
    db.commit()
    return show(item, False)


@router.put("/jobs/{job_id}/pin")
def pin_job(job_id: str, body: Pin, allowed=Depends(access), db: Session = Depends(get_db),
            user: User = Depends(current_user)):
    # Never copy test content. Resolve the title afresh from the owner's visible tasks.
    if "job" not in allowed[1] or not db.query(GenerationJob.id).filter_by(id=job_id, owner=user.username).first():
        raise HTTPException(404, "测试对话不存在")
    shortcut = "job:" + job_id
    row = records(db, allowed).filter_by(shortcut=shortcut).first()
    if body.pin and row is None:
        db.add(HomeItem(owner=user.id, kind="job", target="auto", title=job_id, text="",
                        shortcut=shortcut, pinned=True))
    elif not body.pin and row is not None:
        db.delete(row)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        if not records(db, allowed).filter_by(shortcut=shortcut).first():
            raise
    return {"pinned": body.pin}
