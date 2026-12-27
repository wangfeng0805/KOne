"""Opt-in delivery coordination. The project ledger remains the single source of truth."""
import asyncio
import logging
from collections import defaultdict

from fastapi import HTTPException
from sqlalchemy import ForeignKey, JSON, String, Text, UniqueConstraint, func, update
from sqlalchemy.orm import Mapped, Session, mapped_column

from ..db import Base, engine
from ..models import User
from . import collaboration_rules as rules, delivery as rd
from .audit import record
from .delivery_patrol import now

MANAGERS = {"项目管理员", "研发负责人", "产品", "发版"}
INTERVAL = 15 * 60


class Flow(Base):
    __tablename__ = "rd_collaborations"
    # Closing a run frees its slot, without erasing any prior run.
    __table_args__ = (UniqueConstraint("project_id", "kind", "target_id", "live"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("rd_projects.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(16))
    target_id: Mapped[int]
    title: Mapped[str] = mapped_column(Text)
    owner_id: Mapped[int]
    live: Mapped[int | None] = mapped_column(index=True)
    status: Mapped[str] = mapped_column(String(16))
    steps: Mapped[list] = mapped_column(JSON)
    issues: Mapped[list] = mapped_column(JSON)
    version: Mapped[int] = mapped_column(default=1)
    __mapper_args__ = {"version_id_col": version}


class Event(Base):
    """One immutable timeline entry per event. A recipient gives it an inbox receipt."""
    __tablename__ = "rd_collaboration_events"
    __table_args__ = (UniqueConstraint("reminder"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    flow_id: Mapped[int] = mapped_column(ForeignKey("rd_collaborations.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[str] = mapped_column(String(19))
    summary: Mapped[str] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text)
    recipient: Mapped[int] = mapped_column(default=0, index=True)
    read: Mapped[bool] = mapped_column(default=False)
    reminder: Mapped[str | None] = mapped_column(String(150))


def _member(p, uid):
    return bool(p.settings["roles"].get(str(uid)))


def _manager(p, user):
    return user.role == "admin" or bool(MANAGERS.intersection(p.settings["roles"].get(str(user.id), ())))


def _project(db, pid, user, lock=False):
    # Same lock order as delivery.command: team, then its tracking records.
    if lock and db.get_bind().dialect.name == "sqlite":
        db.execute(update(rd.Project).where(rd.Project.id == pid).values(revision=rd.Project.revision))
    q = db.query(rd.Project).filter_by(id=pid)
    p = (q.with_for_update() if lock else q).first()
    rd.require_access(p and (user.role == "admin" or _member(p, user.id)))
    return p


def _names(db, ids):
    return {r.id:r.display_name or r.username for r in db.query(
        User.id, User.display_name, User.username).filter(User.id.in_(ids))} if ids else {}


def _event(db, flow, at, summary, recipient=0, reminder=None, *, message=""):
    subject = {"stories":"研发需求", "versions":"版本", "bugs":"线上 Bug", "iterations":"迭代"}[flow.kind]
    db.add(Event(flow_id=flow.id, created_at=at.strftime("%Y-%m-%d %H:%M:%S"),
                 summary=summary, text=f"{subject} #{flow.target_id} {flow.title} · {message or summary}" if recipient else "",
                 recipient=recipient, reminder=reminder))


def _assign(db, flow, at, old):
    prior = {(s["key"], s["owner_id"]) for s in old}
    added = [s for s in flow.steps if (s["key"], s["owner_id"]) not in prior]
    names = _names(db, {s["owner_id"] for s in added})
    for s in added:
        uid = s["owner_id"]
        summary = f'交给{names[uid]}（{s["role"]}）处理 {s["title"]}'
        _event(db, flow, at, summary, uid, message=f'请处理「{s["title"]}」，可在我的待办查看当前进度。')


def _sent(db, pid, at):
    return {key for key, in db.query(Event.reminder).filter(
        Event.reminder.startswith(f"{pid}/{at.date().isoformat()}/"))}


def _remind(db, flow, at, sent, actor=None):
    """Share one daily slot per assignment across the worker and manual reminders."""
    day = at.date().isoformat()
    if actor is None and at.hour < 9:
        return 0
    due = [s for s in flow.steps if actor or (s["due"] and s["due"] <= day)]
    if not due:
        return 0
    count = 0
    for s in due:
        key = f'{flow.project_id}/{day}/{s["owner_id"]}/{s["key"]}'
        if key in sent:
            continue
        sent.add(key)
        sender = (actor.display_name or actor.username) if actor else "小卡自动"
        deadline = (("已逾期" if s["due"] < day else "截止") + " " + s["due"]) if s["due"] else "未排期"
        _event(db, flow, at, f'{sender}催办 · {s["role"]} · {s["title"]}',
               s["owner_id"], key, message=f'{sender}催办，请及时处理「{s["title"]}」（{deadline}）。')
        count += 1
    return count


def _sync(db, p, flow, data, at):
    if not data or p.settings.get("project_status") == "已关闭":
        flow.live, flow.status, flow.steps = None, "stopped", []
        _event(db, flow, at, "目标已移除或项目已关闭，停止协作")
        return
    old = flow.steps
    flow.title, flow.steps, flow.issues = data["title"], data["steps"], data["issues"]
    if data["complete"]:
        flow.live, flow.status = None, "completed"
        uid = flow.owner_id
        creator = db.get(User, uid)
        _event(db, flow, at, "协作已完成", uid if creator and (_member(p, uid) or creator.role=="admin") else 0)
        return
    if old and not flow.steps:
        _event(db, flow, at, "当前无可交接事项，请核对阻塞原因")
    _assign(db, flow, at, old)


def sync_project(db, p, automatic=False):
    """Run inside the source command transaction or under the scheduled team lock."""
    flows = db.query(Flow).filter_by(project_id=p.id, live=1).order_by(Flow.id).with_for_update().all()
    if not flows:
        return
    db.flush()
    at = now()
    plans = rules.plan_many(db, p, [(f.kind,f.target_id) for f in flows])
    sent = _sent(db,p.id,at) if automatic and at.hour >= 9 else set()
    for flow in flows:
        _sync(db, p, flow, plans.get((flow.kind,flow.target_id)), at)
        if automatic and flow.live:
            _remind(db, flow, at, sent)


def _view(p, f, user, names, history):
    active = f.status == "active"
    can_manage = _manager(p, user)
    steps = [dict(s, owner=names.get(s["owner_id"],"原执行人"),
                  ops=s["ops"] if active and s["owner_id"] == user.id else []) for s in f.steps]
    return dict(id=f.id or 0, version=f.version or 0, project_id=p.id, revision=p.revision,
                project=p.product if p.data()["kind"] == "product" else p.title,
                kind=f.kind, target_id=f.target_id, title=f.title, status=f.status,
                owner_id=f.owner_id, owner=names.get(f.owner_id, "原发起人"), issues=f.issues,
                can_start=bool(f.status == "preview" and can_manage and steps),
                can_manage=active and can_manage, steps=steps,
                mine=active and any(s["owner_id"] == user.id for s in steps), history=history)


def _render(db, teams, flows, user):
    ids = {f.owner_id for f in flows} | {s["owner_id"] for f in flows for s in f.steps}
    names = _names(db, ids)
    history = defaultdict(list)
    notices = []
    visible = [f.id for f in flows if f.id]
    if visible:
        # Select team summaries without ever projecting a colleague's private message.
        ranked = db.query(Event.flow_id, Event.summary, Event.created_at, Event.id,
            func.row_number().over(partition_by=Event.flow_id, order_by=Event.id.desc()).label("pos")
        ).filter(Event.flow_id.in_(visible)).subquery()
        for e in db.query(ranked).filter(ranked.c.pos <= 40).order_by(ranked.c.id.desc()):
            history[e.flow_id].append(dict(text=e.summary, created_at=e.created_at))
        own = db.query(Event).filter(Event.recipient == user.id, Event.flow_id.in_(visible))
        recent = own.order_by(Event.id.desc()).limit(100).all()
        if recent:
            recent.extend(own.filter(Event.read.is_(False), Event.id < recent[-1].id).order_by(Event.id.desc()))
        notices = [dict(text=e.text, created_at=e.created_at, id=e.id, flow_id=e.flow_id, read=e.read)
                   for e in recent]
    return dict(flows=[_view(teams[f.project_id], f, user, names, history[f.id]) for f in flows],
                notices=notices, unread=sum(not n["read"] for n in notices))


def inbox(db, user, brief=False):
    teams = {p.id:p for p in db.query(rd.Project) if user.role == "admin" or _member(p,user.id)}
    scoped = db.query(Flow).filter(Flow.project_id.in_(teams))
    if brief:
        active = scoped.filter_by(live=1).with_entities(
            Flow.id, Flow.project_id, Flow.kind, Flow.target_id, Flow.status)
        unread = db.query(Event.id).join(Flow, Event.flow_id == Flow.id).filter(
            Flow.project_id.in_(teams), Event.read.is_(False), Event.recipient == user.id).count()
        return dict(flows=[r._asdict() for r in active], unread=unread, notices=[])
    flows = scoped.order_by(Flow.live.is_(None), Flow.id.desc()).all()
    return _render(db,teams,flows,user)


def read(db, user, ids):
    events = db.query(Event).filter(Event.recipient == user.id, Event.id.in_(ids)).all()
    rd.require_access(len(events) == len(set(ids)))
    for pid, in db.query(Flow.project_id).filter(Flow.id.in_({e.flow_id for e in events})).distinct():
        _project(db,pid,user)
    for e in events:
        e.read = True
    return {"ok":True}


def _single(db, p, flow, user):
    db.flush()
    return _render(db, {p.id:p}, [flow], user)["flows"][0]


def preview(db, user, project_id, kind, target_id, revision=None):
    start = revision is not None
    p = _project(db, project_id, user, lock=start)
    if start:
        rd.require_access(_manager(p, user))
        if revision != p.revision:
            raise HTTPException(409, "项目有更新，请刷新预览后重新确认")
    flow = db.query(Flow).filter_by(project_id=p.id, kind=kind, target_id=target_id, live=1).first()
    if flow:
        return _single(db,p,flow,user)
    data = rules.plan(db, p, kind, target_id)
    flow = Flow(project_id=p.id, kind=kind, target_id=target_id, title=data["title"],
                owner_id=user.id, status="preview", steps=data["steps"], issues=data["issues"])
    if data["complete"]:
        flow.issues = ["该事项已完成，无需启动协作。"]
    if not start:
        return _single(db,p,flow,user)
    if not flow.steps:
        raise HTTPException(409,"当前没有可交接事项，请核对目标、任务和执行人")
    flow.live, flow.status = 1, "active"
    db.add(flow)
    db.flush()
    at = now()
    _event(db, flow, at, (user.display_name or user.username) + "启动协作")
    _assign(db, flow, at, [])
    record(db,user.username,"启动任务协作",flow.id,f"{kind}/{target_id}")
    return _single(db,p,flow,user)


def act(db, user, fid, body):
    pid = db.query(Flow.project_id).filter_by(id=fid).scalar()
    if pid is None:
        raise HTTPException(404, "找不到这条协作")
    p = _project(db, pid, user, lock=True)
    f = db.query(Flow).filter_by(id=fid).with_for_update().one()
    if not f.live or f.version != body.version or p.revision != body.revision:
        raise HTTPException(409, "协作或项目状态已更新，请刷新后核对")
    at = now()
    actor = user.display_name or user.username
    if body.op in ("stop", "remind"):
        rd.require_access(_manager(p,user))
    if body.op == "stop":
        # Expire any start requests still held by another tab before freeing the slot.
        p.revision += 1
        f.live, f.status, f.steps = None, "stopped", []
        _event(db,f,at,actor + "停止协作，已登记的进度保留")
    else:
        fresh = rules.plan(db,p,f.kind,f.target_id)
        if fresh["complete"] or fresh["steps"] != f.steps:
            raise HTTPException(409,"执行条件已变更，请稍后刷新再核对")
        if body.op == "remind":
            if not _remind(db,f,at,_sent(db,p.id,at),user):
                raise HTTPException(409,"当前没有可催办的步骤，或今日已经催办")
            f.version += 1
        else:
            step = next((s for s in fresh["steps"] if s["key"] == body.key), None)
            rd.require_access(step and step["kind"]=="tasks" and step["owner_id"] == user.id)
            rd.check(body.op in step["ops"], "请先核对当前进度、关联测试计划和缺陷状态")
            payload = body.model_dump(exclude={"key","version"})
            payload.update(id=step["id"],project_id=p.id)
            # Use the same ledger commands, gates and rollups as the original task page.
            ctx = rd.Context(db,user,payload,p)
            p.revision += 1
            rd.apply_entry(ctx)
            record(db,user.username,"研发管理",f"{p.id}/{step['id']}",body.op)
            label = f"登记 {body.hours} 小时，剩余 {body.remaining} 小时" if body.op=="task_log" else "提交任务结果"
            _event(db,f,at,f"{actor}{label} · {step['title']}")
            from . import delivery_patrol
            delivery_patrol.refresh_decided(db,p)
            sync_project(db,p)
    record(db,user.username,"任务协作",fid,body.op)
    return _single(db,p,f,user)


def run_automatic(bind=engine):
    """Recover on startup. Isolate failures and release the team lock before moving on."""
    with Session(bind) as session:
        pids = [pid for pid, in session.query(Flow.project_id).filter_by(live=1).distinct()]
    for pid in pids:
        try:
            with Session(bind,autoflush=False) as db, db.begin():
                p = db.query(rd.Project).filter_by(id=pid).with_for_update().first()
                if p:
                    sync_project(db,p,automatic=True)
        except Exception:
            logging.getLogger(__name__).exception("任务协作核对失败，项目 %s 将在下一轮重试",pid)


async def schedule():
    while True:
        try:
            await asyncio.to_thread(run_automatic)
        except Exception:
            logging.getLogger(__name__).exception("未能读取协作列表，将在下一轮重试")
        await asyncio.sleep(INTERVAL)
