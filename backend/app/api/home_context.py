"""Owner/library-scoped work history. A reference never confers access to its source."""

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import JSON, ForeignKey, String, Text, UniqueConstraint, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, defer, mapped_column
from sqlalchemy.orm.exc import StaleDataError

from ..ai_platform import data_safety, registry, interactive
from ..db import Base, SessionLocal, get_db
from ..models import GenerationJob, Library, User
from ..models.platform import HomeItem
from ..services import context_suggestions
from ..services import context_policy, delivery_review, desk_delivery, execution_assets, workspace_assistant
from ..services.auth import current_user
from ..services import work_skills
from ..ai_platform.model_mode import current_mode

router = APIRouter(prefix="/api/home/contexts", tags=["home"])
NOT_FOUND = "任务或项目不存在，或当前账号已无权访问"
STALE = "记录已更新，请刷新后重试"
RECENT_DAYS = 365


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def clean(text):
    # Keep the same masking as other assistants, including locally entered project notes.
    return data_safety.redact(
        re.sub(
            r"(?i)(?:bearer\s+|(?:password|token|secret|api[_-]?key|密码|密钥)\s*[:=：]\s*)\S+|figd_[\w-]+",
            "[已隐藏]",
            text,
        )
    )


class HomeFolder(Base):
    __tablename__ = "home_folders"
    __table_args__ = (UniqueConstraint("owner_id", "library_id", "name"), {"sqlite_autoincrement": True})
    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    library_id: Mapped[int] = mapped_column(ForeignKey("libraries.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(60))
    project_id: Mapped[int] = mapped_column(default=0)
    knowledge: Mapped[str] = mapped_column(Text, default="")
    knowledge_updated: Mapped[datetime] = mapped_column(default=now)
    revision: Mapped[int] = mapped_column(default=1)
    __mapper_args__ = {"version_id_col": revision}


class HomeTask(Base):
    __tablename__ = "home_tasks"
    __table_args__ = (
        UniqueConstraint("owner_id", "library_id", "external_key"),
        {"sqlite_autoincrement": True},
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    library_id: Mapped[int] = mapped_column(ForeignKey("libraries.id", ondelete="CASCADE"))
    folder_id: Mapped[int | None] = mapped_column(ForeignKey("home_folders.id"), index=True)
    external_key: Mapped[str | None] = mapped_column(String(64))
    source_key: Mapped[str] = mapped_column(String(64), default="")
    title: Mapped[str] = mapped_column(String(100), default="")
    version: Mapped[str] = mapped_column(String(64), default="")
    pinned: Mapped[bool] = mapped_column(default=False)
    updated: Mapped[datetime] = mapped_column(default=now, index=True)
    project_ids: Mapped[list] = mapped_column(JSON, default=list)
    intents: Mapped[list] = mapped_column(JSON, default=list)
    # Don't load any of the conversation bodies on a sidebar refresh.
    turns: Mapped[list] = mapped_column(JSON, default=list, deferred=True, deferred_group="body")
    reference_links: Mapped[list] = mapped_column(
        JSON, default=list, server_default="[]", deferred=True, deferred_group="body"
    )
    context: Mapped[dict] = mapped_column(JSON, default=dict, deferred=True, deferred_group="body")
    draft: Mapped[str] = mapped_column(Text, default="", deferred=True, deferred_group="body")
    method: Mapped[str] = mapped_column(Text, default="", deferred=True, deferred_group="body")
    progress: Mapped[str] = mapped_column(Text, default="", deferred=True, deferred_group="body")
    next_step: Mapped[str] = mapped_column(Text, default="", deferred=True, deferred_group="body")
    pruned: Mapped[bool] = mapped_column(default=False)
    revision: Mapped[int] = mapped_column(default=1)
    __mapper_args__ = {"version_id_col": revision}


def prune_history():
    """Expire private bodies, never delete business jobs, project records or approved assets."""
    try:
        with SessionLocal() as db:
            cutoff = now() - timedelta(days=context_policy.get_policy(db)["history_days"])
            db.query(HomeTask).filter(~HomeTask.pruned, HomeTask.updated < cutoff).update(
                dict(
                    pruned=True,
                    turns=[],
                    reference_links=[],
                    context={},
                    draft="",
                    method="",
                    progress="",
                    next_step="",
                    revision=HomeTask.revision + 1,
                ),
                synchronize_session=False,
            )
            # Clear the legacy private summary too. Empty content permanently marks an expired
            # item, even if an administrator later lengthens the window.
            db.query(HomeItem).filter(
                HomeItem.kind.in_(("document", "product", "import")),
                HomeItem.updated < cutoff,
                HomeItem.text != "",
            ).update(dict(text=""), synchronize_session=False)
            db.commit()
    except Exception:
        logging.getLogger(__name__).exception("任务历史清理失败，将于下次重试")


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class Ref(Input):
    key: str = Field("", max_length=64)
    revision: int = Field(0, ge=0)
    folder_id: int = Field(0, ge=0)


class Revision(Input):
    revision: int = Field(ge=0)


class FolderCreate(Input):
    name: str = Field(min_length=1, max_length=60)
    project_id: int = Field(0, ge=0)
    knowledge: str = Field("", max_length=2000)


class FolderUpdate(Revision):
    name: str = Field(min_length=1, max_length=60)
    knowledge: str = Field(max_length=2000)


class Edit(Revision):
    title: str = Field("", min_length=1, max_length=100)
    folder_id: int = Field(0, ge=0)
    pinned: bool = False
    version: str = Field("", max_length=64)
    method: str = Field("", max_length=1500)
    progress: str = Field("", max_length=1500)
    next_step: str = Field("", max_length=800)


class Fork(Revision):
    title: str = Field(min_length=1, max_length=100)
    folder_id: int = Field(0, ge=0)
    version: str = Field("", max_length=64)
    method: str = Field("", max_length=1500)
    draft: str = Field(min_length=1, max_length=2000)


def check_revision(row, revision):
    if revision != (row.revision if row else 0):
        raise HTTPException(409, STALE)


def save(db):
    try:
        db.commit()
    except (IntegrityError, StaleDataError):
        db.rollback()
        raise HTTPException(409, "项目名称已存在或记录已变更，请刷新后重试") from None


class Workspace:
    clean = staticmethod(clean)

    def __init__(self, db, user, library_id):
        if not db.get(Library, library_id):
            raise HTTPException(404, NOT_FOUND)
        self.db, self.user, self.library = db, user, library_id
        self.scope = dict(owner_id=user.id, library_id=library_id)
        self.policy = context_policy.get_policy(db)
        self.allowed = set(
            workspace_assistant.available(user, registry.roles(db, user), registry.visible(db, user))
        )
        self.projects = {
            p["id"]: desk_delivery._team_name(p)
            for p in desk_delivery.projects(db, user)
            if not p.get("library_id") or p["library_id"] == library_id
        }
        self.folders = {
            r.id: r
            for r in db.query(HomeFolder).filter_by(**self.scope)
            if not r.project_id or r.project_id in self.projects
        }
        self.tasks = db.query(HomeTask).filter_by(**self.scope)

    def folder(self, fid):
        if fid and fid not in self.folders:
            raise HTTPException(404, NOT_FOUND)
        return self.folders.get(fid)

    def show_folder(self, f):
        fresh = context_policy.within_days(f.knowledge_updated, self.policy["knowledge_days"])
        return dict(
            id=f.id,
            name=f.name,
            project_id=f.project_id,
            knowledge=f.knowledge,
            knowledge_active=fresh,
            revision=f.revision,
        )

    def _sources(self, key):
        # Keep the test session in its original store. Only project non-sensitive metadata.
        kinds = []
        if "product" in self.allowed:
            kinds.append("product")
        if "test" in self.allowed:
            kinds.extend(["import", "job"])
        if kinds:
            kinds.append("document")
        items = (
            self.db.query(HomeItem)
            .options(defer(HomeItem.text))
            .filter_by(owner=self.user.id)
            .filter(HomeItem.kind.in_(kinds))
        )
        if key and key.startswith("item:"):
            items = items.filter(HomeItem.id == int(key[5:]))
        if not key or key.startswith("item:"):
            for i, expired in items.add_columns(HomeItem.text == "").filter(
                HomeItem.library_id == self.library, HomeItem.kind != "job"
            ):
                yield f"item:{i.id}", (i.kind, clean(i.title), i.updated, i.pinned, None if expired else i.id)
        if "test" in self.allowed and (not key or key.startswith("job:")):
            pins = {r.shortcut for r in items.filter_by(kind="job")}
            job = GenerationJob
            query = self.db.query(
                job.id,
                job.title,
                job.updated_at,
                job.state["library_id"].as_integer(),
                job.state["delegation"]["worker_id"].as_string(),
            ).filter(job.owner == self.user.username)
            if key:
                query = query.filter(job.id == key[4:])
            for jid, title, stamp, lib, worker in delivery_review.visible_jobs(self.db, self.user, query):
                if (lib or 1) == self.library:
                    yield "job:" + jid, ("job", clean(title), stamp, "job:" + jid in pins, worker)

    def can_read(self, row):
        return (
            (not row.folder_id or row.folder_id in self.folders)
            and self.allowed.issuperset(row.intents)
            and self.projects.keys() >= set(row.project_ids)
        )

    def entries(self, key="", *, recent: bool | None = None):
        """The recent list and its expired complement share the same visibility checks."""
        as_of = now()
        tasks = self.tasks
        if recent:
            # Never skip an external wrapper. It can restrict a newer source's visibility.
            cutoff = as_of - timedelta(days=RECENT_DAYS)
            tasks = tasks.filter(
                HomeTask.external_key.is_not(None) | (~HomeTask.pruned & (HomeTask.updated >= cutoff))
            )
        if key:
            if re.fullmatch(r"(task|item):[1-9]\d{0,17}", key):
                tasks = (
                    tasks.filter(HomeTask.id == int(key[5:]), HomeTask.external_key.is_(None))
                    if key.startswith("task:")
                    else tasks.filter_by(external_key=key)
                )
            elif re.fullmatch(r"job:[\w-]{1,32}", key):
                tasks = tasks.filter_by(external_key=key)
            else:
                raise HTTPException(404, NOT_FOUND)
        sources = dict(self._sources(key))
        records = {t.external_key or f"task:{t.id}": t for t in tasks}
        for k in records.keys() | sources.keys():
            row = records.get(k)
            if row and not self.can_read(row):
                continue
            if k in sources:
                kind, title, stamp, pinned, ref = sources[k]
                if row and row.updated > stamp:
                    stamp = row.updated
            elif row and not row.external_key:
                kind, title, stamp, pinned, ref = "chat", row.title, row.updated, row.pinned, None
            else:
                continue
            stage = context_policy.stage(stamp, self.policy, now=as_of)
            if k.startswith("item:") and ref is None:
                stage = "archived"
                ref = int(k[5:])
            if row and row.pruned and not row.external_key:
                stage = "archived"
            if recent is not None:
                in_window = stage != "archived" and context_policy.within_days(stamp, RECENT_DAYS, now=as_of)
                if in_window != recent:
                    continue
            info = dict(
                key=k,
                kind=kind,
                title=row.title if row and row.title else title,
                pinned=pinned,
                updated=stamp.isoformat() + "Z",
                archived=stage == "archived",
                version=row.version if row else "",
                folder_id=(row.folder_id or 0) if row else 0,
                revision=row.revision if row else 0,
                source_key=row.source_key if row else "",
                stage=stage,
            )
            yield info, row, ref

    def get(self, key):
        result = next(self.entries(key), None)
        if not result:
            raise HTTPException(404, NOT_FOUND)
        return result

    def reusable_tasks(self, folder_id, exclude, wanted):
        # Fetch only the method or initial question, never answers or execution state.
        eligible, products = {}, {}
        entries = self.entries(next(iter(wanted))) if len(wanted) == 1 else self.entries()
        for info, row, ref in entries:
            key = info["key"]
            if key in exclude or (wanted and key not in wanted) or info["archived"]:
                continue
            if folder_id and folder_id != info["folder_id"]:
                continue
            if row and not row.pruned and context_policy.within_days(row.updated, self.policy["history_days"]):
                eligible[row.id] = info
            if info["kind"] == "product":
                # The product shortcut stores the user's original question, not the answer.
                products[ref] = info
        task = HomeTask
        fields = self.tasks.with_entities(
            task.id,
            task.method,
            task.draft,
            task.turns[0]["role"].as_string(),
            task.turns[0]["text"].as_string(),
        ).filter(task.id.in_(eligible))
        for tid, method, draft, role, first in fields if eligible else ():
            question = draft or (first if role == "user" else "")
            info = eligible[tid]
            if method.strip() or question:
                yield info, method.strip() or question
                if info["kind"] == "product":
                    products.pop(int(info["key"][5:]), None)
        if products:
            questions = self.db.query(HomeItem.id, HomeItem.text).filter(
                HomeItem.id.in_(products),
                HomeItem.owner == self.user.id,
                HomeItem.library_id == self.library,
                HomeItem.kind == "product",
            )
            for item_id, question in questions:
                if question:
                    yield products[item_id], question

    def approved_assets(self, folder, version):
        a, b, r = (
            execution_assets.ExecutionAsset,
            execution_assets.ec.ExecutionBatch,
            execution_assets.ec.ExecutionRun,
        )
        query = execution_assets._owned(self.db, self.user).filter(
            a.status == "approved", a.reviewed_at.is_not(None), b.library_id == self.library
        )
        if folder:
            name = self.projects.get(folder.project_id, folder.name)
            query = query.filter((b.project == name) | (r.product == name))
        if version:
            query = query.filter(func.lower(r.version) == version.lower())
        days = self.policy["experience_days"]
        if days:
            query = query.filter(a.reviewed_at >= now() - timedelta(days=days))
        return query

    def experiences(self, info):
        if "test" not in self.allowed or not info["folder_id"]:
            return []
        a = execution_assets.ExecutionAsset
        query = self.approved_assets(self.folder(info["folder_id"]), info["version"])
        rows = query.order_by(a.reviewed_at.desc()).limit(20).all()
        return [
            dict(id=x["id"], kind=x["kind"], title=x["case_title"], version=x["version"])
            for x in execution_assets._list(self.db, rows)
            if not x["stale"]
        ][:5]

    def detail(self, key):
        info, row, ref = self.get(key)
        detail = dict(
            **info,
            turns=[],
            context={},
            method="",
            progress="",
            next_step="",
            draft="",
            worker=None,
            experiences=[],
            references=[],
            unavailable=0,
        )
        if info["archived"]:
            return detail
        if row and not row.pruned and context_policy.within_days(row.updated, self.policy["history_days"]):
            detail.update(context_suggestions.resolve(self, row))
            for field in ("method", "progress", "next_step", "draft", "context", "turns"):
                detail[field] = getattr(row, field)
        if info["kind"] == "job":
            detail["worker"] = ref
        elif info["kind"] != "chat":
            item = self.db.get(HomeItem, ref)
            if item.kind == "product":
                detail["draft"] = clean(item.text)
            else:
                detail["turns"] = [
                    dict(role="user", text=clean(item.title)),
                    dict(role="assistant", label="历史摘要", text=clean(item.text)),
                ]
        if detail["turns"]:
            last = detail["turns"][-1]
            detail["skill_ids"] = last.get("skill_ids", [])
            detail["skill_mode"] = last.get("skill_mode", "auto")
        detail["experiences"] = self.experiences(info)
        return detail

    def writable(self, key, revision):
        info, row, ref = self.get(key)
        check_revision(row, revision)
        if not row:
            row = HomeTask(**self.scope, external_key=key, updated=datetime.fromisoformat(info["updated"][:-1]))
            self.db.add(row)
        elif (
            row.external_key
            and not info["archived"]
            and (row.pruned or not context_policy.within_days(row.updated, self.policy["history_days"]))
        ):
            # A new event on the business source can reactivate it, never its expired notes.
            row.draft = row.progress = row.method = row.next_step = ""
            row.reference_links = []
            row.pruned = False
        return info, row, ref


def workspace(
    response: Response,
    library_id: int = Query(gt=0, lt=2**31),
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    response.headers["Cache-Control"] = "private, no-store"
    return Workspace(db, user, library_id)


@router.get("")
def catalog(
    q: str = Query("", max_length=160),
    folder_id: int = Query(0, ge=0),
    scope: Literal["active", "history", "all", "pinned", "recent"] = "active",
    page: int = Query(1, ge=1),
    page_size: int = Query(30, ge=1, le=100),
    after: str = Query("", max_length=64),
    w: Workspace = Depends(workspace),
):
    w.folder(folder_id)
    query = q.strip().casefold()

    def matches(info):
        if folder_id and info["folder_id"] != folder_id:
            return False
        if query not in (info["title"] + " " + info["version"]).casefold():
            return False
        if scope == "pinned":
            return info["pinned"]
        if scope == "history":
            return info["stage"] != "active"
        return scope in ("all", "recent") or info["stage"] == "active"

    if after and scope != "recent":
        raise HTTPException(422, "仅最近列表支持续载")
    entries = w.entries(recent=True) if scope == "recent" else w.entries()
    items = [info for info, _, _ in entries if matches(info)]
    # The Z suffix would put exact seconds ahead of later fractions in descending order.
    items.sort(key=lambda i: (i["pinned"], i["updated"].removesuffix("Z"), i["key"]), reverse=True)
    start = (page - 1) * page_size
    if after:
        start = next((n for n, item in enumerate(items, 1) if item["key"] == after), None)
        if start is None:
            raise HTTPException(409, STALE)
    return dict(
        items=items[start : start + page_size],
        has_more=start + page_size < len(items),
        total=len(items),
        policy=w.policy,
        folders=[w.show_folder(f) for f in w.folders.values()],
        projects=[dict(id=k, name=v) for k, v in w.projects.items()],
    )


@router.post("/folders")
def create_folder(body: FolderCreate, w: Workspace = Depends(workspace)):
    if body.project_id and body.project_id not in w.projects:
        raise HTTPException(404, NOT_FOUND)
    folder = HomeFolder(
        **w.scope, project_id=body.project_id, name=clean(body.name)[:60], knowledge=clean(body.knowledge)
    )
    w.db.add(folder)
    save(w.db)
    return w.show_folder(folder)


@router.put("/folders/{fid}")
def update_folder(fid: int, body: FolderUpdate, w: Workspace = Depends(workspace)):
    folder = w.folder(fid)
    if not folder:
        raise HTTPException(404, NOT_FOUND)
    check_revision(folder, body.revision)
    folder.name = clean(body.name)[:60]
    if body.knowledge != folder.knowledge:
        folder.knowledge, folder.knowledge_updated = clean(body.knowledge), now()
    save(w.db)
    return w.show_folder(folder)


@router.delete("/folders/{fid}")
def delete_folder(
    fid: int, revision: int = Query(ge=0), detach_expired: bool = False, w: Workspace = Depends(workspace)
):
    folder = w.folder(fid)
    if not folder:
        raise HTTPException(404, NOT_FOUND)
    check_revision(folder, revision)
    members = {tid for (tid,) in w.db.query(HomeTask.id).filter_by(folder_id=fid).with_for_update()}
    if members:
        expired = {}
        if detach_expired:
            expired = {row.id: row for _, row, _ in w.entries(recent=False) if row and row.folder_id == fid}
        # Missing sources, revoked access or recent members all block the entire operation.
        if members != expired.keys():
            raise HTTPException(409, "请先将任务移出该项目")
        for row in expired.values():
            row.folder_id = None
    w.db.delete(folder)
    save(w.db)
    return {"deleted": True}


class SuggestionRequest(Input):
    goal: str = Field("", max_length=4000)
    folder_id: int = Field(0, ge=0)
    version: str = Field("", max_length=64)
    key: str = Field("", max_length=64)
    exclude_key: str = Field("", max_length=64)


class Selection(Input):
    id: str = Field(min_length=1, max_length=64)
    stamp: str = Field(pattern="^[a-f0-9]{64}$")


class ReuseRequest(SuggestionRequest):
    goal: str = Field(min_length=1, max_length=4000)
    confirmed: bool
    selected: list[Selection] = Field(max_length=6)
    revision: int = Field(0, ge=0)


def draft_target(w, body):
    w.folder(body.folder_id)
    if not body.key:
        return None
    info, row, _ = w.get(body.key)
    if (
        info["kind"] != "chat"
        or info["archived"]
        or not row.draft
        or row.turns
        or info["folder_id"] != body.folder_id
        or info["version"] != body.version
    ):
        raise HTTPException(409, STALE)
    return row


def recommendations(w, body, row):
    return context_suggestions.candidates(
        w,
        body.goal,
        body.folder_id,
        context_suggestions.target_version(body.goal, body.version),
        {body.key, body.exclude_key, row.source_key if row else ""},
    )


@router.post("/suggestions")
def suggestions(body: SuggestionRequest, w: Workspace = Depends(workspace)):
    # Read-only POST keeps draft questions out of the URL and access logs.
    row = draft_target(w, body)
    result = {"items": recommendations(w, body, row)}
    if row:
        result.update(context_suggestions.resolve(w, row), revision=row.revision)
    return result


@router.post("/reuse")
def reuse(body: ReuseRequest, w: Workspace = Depends(workspace)):
    if not body.confirmed or len({x.id for x in body.selected}) != len(body.selected):
        raise HTTPException(422, "请核对所选参考并确认复用")
    row = draft_target(w, body)
    check_revision(row, body.revision)
    if not body.selected and not (row and row.reference_links):
        raise HTTPException(422, "请至少选择一条参考")
    if body.selected:
        items = recommendations(w, body, row)
        if row:
            items.extend(context_suggestions.resolve(w, row)["references"])
        allowed = {(item["id"], item["stamp"]) for item in items}
        if any((x.id, x.stamp) not in allowed for x in body.selected):
            raise HTTPException(409, "推荐内容或权限已变更，请重新查看推荐")
    if not row:
        row = HomeTask(
            **w.scope,
            folder_id=body.folder_id or None,
            title=clean(body.goal)[:100],
            version=clean(context_suggestions.target_version(body.goal, body.version))[:64],
        )
        w.db.add(row)
    row.draft = clean(body.goal)[:4000]
    row.reference_links = [x.model_dump() for x in body.selected]
    row.updated = now()
    save(w.db)
    return w.detail(f"task:{row.id}")


@router.get("/{key}")
def detail(key: str, w: Workspace = Depends(workspace)):
    return w.detail(key)


@router.put("/{key}")
def edit(key: str, body: Edit, w: Workspace = Depends(workspace)):
    info, row, ref = w.writable(key, body.revision)
    changes = body.model_dump(exclude_unset=True, exclude={"revision"})
    if info["archived"] and changes.keys() - {"pinned", "folder_id"}:
        raise HTTPException(409, "已归档，请以此新建")
    if "folder_id" in changes:
        w.folder(body.folder_id)
        row.folder_id = changes.pop("folder_id") or None
    if "pinned" in changes and info["kind"] != "chat":
        pin = changes.pop("pinned")
        if info["kind"] == "job":
            marker = w.db.query(HomeItem).filter_by(owner=w.user.id, shortcut=key).first()
            if pin and not marker:
                w.db.add(
                    HomeItem(
                        owner=w.user.id,
                        library_id=w.library,
                        kind="job",
                        title=key[4:],
                        text="",
                        target="auto",
                        shortcut=key,
                        pinned=True,
                    )
                )
            elif not pin and marker:
                w.db.delete(marker)
        else:
            item = w.db.get(HomeItem, ref)
            item.pinned = pin
        row.pinned = pin
    for field, value in changes.items():
        if isinstance(value, str):
            value = clean(value)
            if field in ("title", "version"):
                value = value[: 100 if field == "title" else 64]
        setattr(row, field, value)
    if changes.keys() & {"method", "progress", "next_step"}:
        row.updated = now()
        if info["kind"] in ("product", "document", "import"):
            w.db.get(HomeItem, ref).updated = row.updated
    save(w.db)
    return w.detail(key)


@router.post("/{key}/attach")
def attach(key: str, body: Ref, w: Workspace = Depends(workspace)):
    """Bind a newly created source after the original tool has completed its own checks."""
    info, existing, _ = w.get(key)
    if info["kind"] == "chat" or info["archived"] or existing:
        raise HTTPException(409, STALE)
    w.folder(body.folder_id)
    if body.key:
        draft, row, _ = w.get(body.key)
        check_revision(row, body.revision)
        if (
            draft["kind"] != "chat"
            or draft["archived"]
            or draft["folder_id"] != body.folder_id
            or not row.draft
            or row.turns
        ):
            raise HTTPException(409, STALE)
        # Convert the unsent draft into a reference, preserving its method and version once.
        row.draft = ""
        row.pinned = False
    else:
        row = HomeTask(**w.scope, folder_id=body.folder_id or None)
        w.db.add(row)
    row.external_key = key
    row.updated = datetime.fromisoformat(info["updated"][:-1])
    save(w.db)
    return w.detail(key)


@router.post("/{key}/resume")
def resume(key: str, body: Revision, w: Workspace = Depends(workspace)):
    info, row, ref = w.writable(key, body.revision)
    if info["archived"]:
        raise HTTPException(409, "已超过完整历史保留期，请以此新建")
    row.updated = now()
    if info["kind"] in ("product", "document", "import"):
        w.db.get(HomeItem, ref).updated = row.updated
    save(w.db)
    return w.detail(key)


@router.post("/{key}/fork")
def fork(key: str, body: Fork, w: Workspace = Depends(workspace)):
    _, parent, _ = w.get(key)
    check_revision(parent, body.revision)
    w.folder(body.folder_id)
    # Allowlist only. Never clone tool calls, outcomes, attachments, test identifiers or approvals.
    child = HomeTask(
        **w.scope,
        title=clean(body.title)[:100],
        version=clean(body.version)[:64],
        source_key=key,
        folder_id=body.folder_id or None,
        method=clean(body.method),
        draft=clean(body.draft),
    )
    w.db.add(child)
    save(w.db)
    return w.detail(f"task:{child.id}")


@router.delete("/{key}")
def remove(key: str, revision: int = Query(ge=0), w: Workspace = Depends(workspace)):
    info, row, ref = w.get(key)
    check_revision(row, revision)
    if info["kind"] == "job":
        raise HTTPException(409, "测试任务请在测试工作台管理")
    if info["kind"] != "chat":
        w.db.delete(w.db.get(HomeItem, ref))
    if row:
        w.db.delete(row)
    save(w.db)
    return {"deleted": True}


def respond(db, user, body):
    """Persist only plain display text and a typed follow-up scope, never executable result cards."""
    w = Workspace(db, user, body.library_id)
    ref = body.history
    folder = w.folder(ref.folder_id)
    if ref.key:
        info, row, _ = w.get(ref.key)
        check_revision(row, ref.revision)
        if info["archived"] or info["kind"] != "chat" or info["folder_id"] != ref.folder_id:
            raise HTTPException(409, STALE)
    else:
        row = HomeTask(
            **w.scope,
            folder_id=ref.folder_id or None,
            title=clean(body.question)[:100],
            turns=[],
            intents=[],
            project_ids=[],
        )
    project_id = folder.project_id if folder else 0
    discussion = work_skills.recent(row.turns, current_mode()) if body.skill_ids else []
    data = workspace_assistant.respond(db, user, body, project_id=project_id,
                                       project_ids=w.projects.keys(), discussion=discussion)
    interactive.check()
    if data.get("mode") not in ("data", "local", "analysis", "outline"):
        return data
    scope = type(body.context).model_validate(data.get("context", {})).model_dump(exclude_defaults=True)
    projects = {i.get("project_id") for i in data.get("items", [])}
    projects.add(scope.get("project_id"))
    projects = {pid for pid in projects if pid}
    if not projects.issubset(w.projects) or (project_id and projects - {project_id}):
        raise HTTPException(409, "查询范围与当前项目或用例库不符，请切换项目后新建任务")
    row.project_ids = sorted(set(row.project_ids) | projects | ({project_id} if project_id else set()))
    # Method-only discussions use personal input, not a new business permission.
    if data.get("intent") and data["intent"] != "methods":
        row.intents = sorted(set(row.intents) | {data["intent"]})
    # Store a snapshot for humans. Follow-up answers always run through current business permissions.
    lines = [data["answer"]]
    # PRD and panorama cards can have finer access rules than the user's role.
    # Re-fetch those from the live source instead of retaining their private metadata.
    if data.get("intent") in workspace_assistant.DELIVERY:
        for item in data.get("items", []):
            lines.append(" · ".join(str(item[k]) for k in ("title", "detail") if item.get(k)))
    reply = dict(role="assistant", label=data["label"], text=clean("\n".join(lines)))
    if body.skill_ids or body.skill_mode != "auto":
        reply.update(skill_ids=body.skill_ids, skill_mode=body.skill_mode,
                     skill_versions=[m["version"] for m in data.get("methods", {}).get("items", [])])
    if data.get("intent") == "methods":
        reply["discussion_mode"] = current_mode()
    row.turns = row.turns + [dict(role="user", text=clean(body.question)), reply]
    row.context, row.updated, row.draft = scope, now(), ""
    db.add(row)
    save(db)
    data["thread"] = dict(
        key=f"task:{row.id}",
        revision=row.revision,
        folder_id=row.folder_id or 0,
        title=row.title,
        version=row.version,
        source_key=row.source_key,
        **context_suggestions.resolve(w, row),
        method=row.method,
        progress=row.progress,
        next_step=row.next_step,
    )
    return data
