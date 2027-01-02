"""Per-account home shortcuts. Never persist uploaded files, retrieved evidence or model credentials."""
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..ai_platform import registry
from ..db import get_db
from ..models import GenerationJob, Library, User
from ..models.platform import HomeItem
from ..services import delivery_review
from ..services.auth import current_user
from .home_context import HomeTask, Workspace

router = APIRouter(prefix="/api/home/items", tags=["home"])
SHORTCUTS = {"skill", "prompt"}
GLOBAL_KINDS = SHORTCUTS | {"job"}
LibraryId = Annotated[int, Query(ge=1, le=2147483647)]


class Item(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    kind: Literal["skill", "prompt", "product", "import", "document"]
    library_id: int = Field(default=1, ge=1, le=2147483647, strict=True)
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
    return user, kinds


def visible_jobs(db, user):
    owned = db.query(GenerationJob.id).filter(GenerationJob.owner == user.username)
    return delivery_review.visible_jobs(db, user, owned)


def records(db, allowed, library_id=1):
    user, kinds = allowed
    workspace = Workspace(db, user, library_id)
    cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=workspace.policy["history_days"])
    # Legacy item requests and direct URLs must enforce the same project checks as the sidebar.
    linked = workspace.tasks.filter(HomeTask.external_key.like("item:%"))
    denied = [int(t.external_key[5:]) for t in linked if not workspace.can_read(t)]
    history = (HomeItem.kind.notin_(GLOBAL_KINDS) & (HomeItem.library_id == library_id)
               & (HomeItem.updated >= cutoff) & (HomeItem.text != "") & HomeItem.id.notin_(denied))
    visible = HomeItem.kind.in_(SHORTCUTS) | history
    if "job" in kinds:
        # The marker's title is the job identifier, never the content of a test job.
        visible |= (HomeItem.kind == "job") & HomeItem.title.in_(visible_jobs(db, user).statement)
    return db.query(HomeItem).filter(HomeItem.owner == user.id, HomeItem.kind.in_(kinds), visible)


def find(db, allowed, item_id, library_id):
    item = records(db, allowed, library_id).filter_by(id=item_id).first()
    if item is None:
        raise HTTPException(404, "记录不存在或当前不可见")
    return item


def show(item, detail=True):
    return dict(id=item.id, library_id=item.library_id, title=item.title, pinned=item.pinned, kind=item.kind, target=item.target,
                text=item.text if detail or item.kind in SHORTCUTS else "",
                updated=item.updated.isoformat(timespec="seconds")+"Z")


@router.get("")
def items(
    library_id: LibraryId = 1,
    shortcut: Literal["prompt", "skill"] | None = None,
    allowed=Depends(access),
    db: Session = Depends(get_db),
):
    if shortcut:
        # Personal shortcuts are global to the account. Opening a panel needs no task history.
        if not db.get(Library, library_id):
            raise HTTPException(404, "所属用例库不存在")
        user, kinds = allowed
        rows = db.query(HomeItem).filter_by(owner=user.id, kind=shortcut).filter(HomeItem.kind.in_(kinds))
        return [show(r) for r in rows.order_by(HomeItem.updated.desc(), HomeItem.id.desc())]
    q = records(db, allowed, library_id).order_by(HomeItem.updated.desc(), HomeItem.id.desc())
    shortcuts = q.filter(HomeItem.kind.in_(SHORTCUTS) | HomeItem.pinned).all()
    recent = q.filter(HomeItem.kind.notin_(SHORTCUTS), ~HomeItem.pinned).limit(100).all()
    return [show(r, False) for r in shortcuts + recent]


@router.get("/{item_id}")
def get_item(item_id: int, library_id: LibraryId = 1, allowed=Depends(access), db: Session = Depends(get_db)):
    return show(find(db, allowed, item_id, library_id))


def write(db, allowed, row, body):
    if body.kind not in allowed[1]:
        raise HTTPException(403, "此记录需要相应的产品或测试权限")
    if body.kind in SHORTCUTS:
        if len(body.text) > 1600:
            raise HTTPException(422, "常用提问和技能指令最多 1600 字")
        row.shortcut = body.kind + ":" + body.title.lower()
    else:
        if not db.get(Library, body.library_id):
            raise HTTPException(404, "所属用例库不存在")
        row.library_id = body.library_id
    row.updated = datetime.now(timezone.utc).replace(tzinfo=None)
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
    return write(db, allowed, HomeItem(owner=allowed[0].id), body)


@router.put("/{item_id}")
def update(item_id: int, body: Item, allowed=Depends(access), db: Session = Depends(get_db)):
    row = find(db, allowed, item_id, body.library_id)
    if row.kind not in SHORTCUTS or body.kind != row.kind:
        raise HTTPException(422, "只能修改同一类型的个人快捷项")
    return write(db, allowed, row, body)


@router.delete("/{item_id}")
def delete(item_id: int, library_id: LibraryId = 1, allowed=Depends(access), db: Session = Depends(get_db)):
    row = find(db, allowed, item_id, library_id)
    if row.kind not in GLOBAL_KINDS:
        # SQLite may reuse the last deleted integer id. Remove its context in the same transaction.
        db.query(HomeTask).filter_by(owner_id=row.owner, external_key=f"item:{row.id}").delete()
    db.delete(row)
    db.commit()
    return {"deleted": True}

class Pin(BaseModel):
    pin: bool


@router.put("/{item_id}/pin")
def set_pin(item_id: int, body: Pin, library_id: LibraryId = 1, allowed=Depends(access), db: Session = Depends(get_db)):
    item = find(db, allowed, item_id, library_id)
    if item.kind not in {"document", "product", "import"}:
        raise HTTPException(422, "仅首页记录可在此置顶")
    item.pinned = body.pin
    db.commit()
    return show(item, False)


@router.put("/jobs/{job_id}/pin")
def pin_job(job_id: str, body: Pin, allowed=Depends(access), db: Session = Depends(get_db),
            user: User = Depends(current_user)):
    # Never copy test content. Resolve the title afresh from the owner's visible tasks.
    if "job" not in allowed[1] or not visible_jobs(db, user).filter(GenerationJob.id == job_id).first():
        raise HTTPException(404, "测试对话不存在")
    shortcut = "job:" + job_id
    markers = db.query(HomeItem).filter_by(owner=user.id, kind="job", shortcut=shortcut)
    row = markers.first()
    if body.pin and row is None:
        db.add(HomeItem(owner=user.id, kind="job", target="auto", title=job_id, text="",
                        shortcut=shortcut, pinned=True))
    elif not body.pin and row is not None:
        db.delete(row)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        if not markers.first():
            raise
    return {"pinned": body.pin}
