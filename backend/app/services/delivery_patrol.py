"""KASI ONE 小卡巡检。只读研发数据，单独保存巡检状态和人工决策。"""
import asyncio
import hashlib
import json
import logging
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import ForeignKey, JSON, String, Text
from sqlalchemy.orm import Mapped, Session, mapped_column

from ..db import Base, engine
from ..models import TestPlan
from . import delivery as rd, delivery_followup as followup, delivery_evidence
from .audit import record
from .delivery_products import OPEN_PROJECT_STATES
from .delivery_risk import assess
from .test_plans import plan_case_counts

INTERVAL = 15 * 60
KINDS = ("versions", "iterations", "stories", "tasks", "bugs")
OPTIONS = {
    "project": ["调整排期", "协调资源", "维持计划"],
    "iterations": ["调整排期", "调整范围", "协调资源"],
    "versions": ["暂缓发布", "调整范围", "安排专项复测"],
    "bugs": ["优先修复", "评估回滚", "安排专项排查"],
}


class PatrolState(Base):
    """Bounded latest inspection, independent of the project's business revision."""
    __tablename__ = "rd_patrol_state"
    project_id: Mapped[int] = mapped_column(ForeignKey("rd_projects.id", ondelete="CASCADE"), primary_key=True)
    checked_at: Mapped[str] = mapped_column(String(19))
    last_auto_at: Mapped[str] = mapped_column(String(19), default="")
    findings: Mapped[list] = mapped_column(JSON)
    reminders: Mapped[dict] = mapped_column(JSON)
    revision: Mapped[int] = mapped_column(default=1)
    __mapper_args__ = {"version_id_col": revision}


class Decision(Base):
    __tablename__ = "rd_patrol_decisions"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("rd_projects.id", ondelete="CASCADE"), index=True)
    actor: Mapped[int]
    action_at: Mapped[str] = mapped_column(String(19))
    title: Mapped[str] = mapped_column(String(300))
    reason: Mapped[str] = mapped_column(Text)
    choice: Mapped[str] = mapped_column(String(32))
    note: Mapped[str] = mapped_column(Text)
    remind_on: Mapped[str] = mapped_column(String(10))


def now():
    return datetime.now(timezone(timedelta(hours=8))).replace(tzinfo=None, microsecond=0)


def _evidence(*facts):
    # Stable for unchanged evidence, even when a new scan runs or a day passes.
    encoded = json.dumps(facts, ensure_ascii=False, sort_keys=True).encode()
    return hashlib.sha256(encoded).hexdigest()


def _findings(project, data, versions, today, counts):
    if project.get("project_status") == "已关闭":
        return []
    out = []

    def add(kind, row, who, title, reason, advice, facts):
        owner = project[who]
        key = f"{kind}:{row['id']}"
        out.append(dict(key=key, target_id=row["id"], kind=kind, owner=owner, title=title, reason=reason,
                        advice=advice, choices=OPTIONS[kind], fingerprint=_evidence(project["id"], key, owner, facts)))

    for b in data.get("bugs", []):
        if (b.get("category") == "线上生产" and b["status"] != "已关闭"
                and b.get("severity") in ("致命", "严重")):
            add("bugs", b, "lead", f"生产缺陷处置 · {b['title']}",
                f"线上生产 Bug #{b['id']} · {b['severity']} · {b['status']}",
                "核对影响范围和修复进度，决定是否启动紧急修复或评估回滚。",
                [b["severity"], b["status"], b.get("reopens", 0), b.get("impact")])

    # Keep plan identities and revisions private. Include them in the evidence
    # so a fresh failed retest reaches the owner even between two scans.
    bound = {s["id"]: s.get("plan_id") for s in data.get("stories", [])}
    urgent = set()
    for v in versions:
        blockers = [x for x in v["issues"] if x["bad"]]
        failed = [bound[sid] for x in blockers if x["code"] == "plan_failed" for sid in x["ids"]]
        invalid = bool(failed) or any(x["code"] == "evidence_stale" for x in blockers)
        if not blockers or (v["days"] > 3 and not invalid):
            continue
        if v["days"] <= 3:
            urgent.add(v["id"])
        summary = "、".join(f"{x['title']}（{len(x['ids'])}）" for x in blockers)
        add("versions", v, "release", f"发布安排 · {v['title']}", f"目标 {v['date']} · {summary}",
            "核对原计划，安排复测后再决定发布窗口。" if invalid else "核对阻断项，决定是否调整范围或暂缓发布。",
            [v["date"], v["days"] <= 3, v["days"] < 0, [(x["code"], x["ids"]) for x in blockers],
             [(pid, counts.get(pid)) for pid in failed], v.get("evidence_token")])

    end = project.get("plan_end")
    if project.get("project_status") in OPEN_PROJECT_STATES and end and end < today:
        add("project", project, "pm", f"交付延期 · {project['title']}",
            f"计划结束日 {end}，项目仍为{project['project_status']}。",
            "确认客户承诺是否受影响，决定是否调整排期或协调资源。", [end, project["project_status"]])
    for it in data.get("iterations", []):
        if (it["status"] != "已完成" and it.get("end") and it["end"] < today
                and it.get("version_id") not in urgent):
            add("iterations", it, "lead", f"迭代延期 · {it['title']}",
                f"计划完成日 {it['end']}，迭代仍为{it['status']}。",
                "核对未完成任务和剩余工时，决定是否调整范围或人手。",
                [it["end"], it["status"], it.get("version_id"), it.get("promised")])
    return out


def _plan_counts(db, ids, lock):
    if not ids:
        return {}
    query = db.query(TestPlan.id, TestPlan.updated_at).filter(
        TestPlan.id.in_(ids), TestPlan.status.in_(("active", "completed"))).order_by(TestPlan.id)
    if lock:
        query = query.with_for_update(read=True)
    revisions = {pid: stamp.isoformat() for pid, stamp in query}
    counts = plan_case_counts(db, list(revisions))
    for pid, metrics in counts.items():
        metrics["as_of"] = revisions[pid]
    return counts


def _read(db, projects, current=None, lock=False):
    """Batch all visible teams. No plan titles, execution data or joins by product name."""
    ids = [p["id"] for p in projects]
    if not ids:
        return {}, {}, {}
    data, pids = defaultdict(lambda: defaultdict(list)), set()
    if current is not None:
        data[ids[0]] = dict(current)
    else:
        rows = db.query(rd.Entry.project_id, rd.Entry.kind, rd.Entry.id, rd.Entry.fields).filter(
            rd.Entry.project_id.in_(ids), rd.Entry.kind.in_(KINDS)).order_by(rd.Entry.id)
        for pid, kind, eid, fields in rows:
            data[pid][kind].append(dict(fields, id=eid))
    for group in data.values():
        for kind, key in (("stories", "plan_id"), ("tasks", "tracking_plan_id")):
            pids.update(r[key] for r in group.get(kind, []) if r.get(key))
    delivery_evidence.annotate(db, data)
    states = db.query(PatrolState).filter(PatrolState.project_id.in_(ids)).order_by(PatrolState.project_id)
    if lock:
        states = states.with_for_update()
    return data, _plan_counts(db, pids, lock), {s.project_id: s for s in states}


def _evaluate(project, records, counts, state, at):
    result = assess(project, records, counts, at.date())
    today = at.date().isoformat()
    findings = _findings(project, records, result["versions"], today, counts)
    reminders = state.reminders if state else {}
    for item in findings:
        previous = reminders.get(item["key"], {})
        if previous.get("fingerprint") == item["fingerprint"] and previous["until"] > today:
            item.update(status=previous["status"], remind_on=previous["until"])
        else:
            item.update(status="待决策", token=_evidence(item["fingerprint"], previous.get("id")))
    return dict(result, id=project["id"], findings=findings)


def _save(db, result, state, at, automatic=False):
    if not state:
        state = PatrolState(project_id=result["id"], reminders={})
        db.add(state)
    state.checked_at = at.isoformat()
    if automatic:
        state.last_auto_at = state.checked_at
    # Retire a suppression on recovery or changed evidence, even before its deadline.
    # Retain only the last action id for retired reminders. Dropping it would
    # allow replaying a stale first decision after a reminder expires.
    active = {r["key"] for r in result["findings"] if r["status"] != "待决策"}
    state.reminders = {key: value if key in active else {"id": value["id"]}
                       for key, value in state.reminders.items()}
    state.findings = [{k: item[k] for k in ("key", "owner", "title", "reason", "status")}
                      for item in result["findings"]]
    return state


def inspect(db, projects, uid, *, current=None, persist=False, automatic=False):
    at = now()
    data, counts, states = _read(db, projects, current, lock=persist)
    results, times = [], []
    tracked = set()
    if persist and projects:
        tracked = {pid for pid, in db.query(followup.FollowUp.project_id).filter(
            followup.FollowUp.project_id.in_([p['id'] for p in projects])).distinct()}
    for p in projects:
        pid = p["id"]
        state = states.get(pid)
        result = _evaluate(p, data[pid], counts, state, at)
        if persist:
            state = _save(db, result, state, at, automatic)
        if current is not None or pid in tracked:
            progress = followup.reconcile(db,p,data[pid],result,at,uid if current is not None else 0,persist)
            if current is not None:
                result['followups'] = progress
        last_auto = state.last_auto_at if state else ""
        if last_auto:
            times.append(last_auto)
        result["decisions"] = []
        for item in result["findings"]:
            item.pop("fingerprint")
            if item["owner"] == uid and item["status"] == "待决策":
                result["decisions"].append(item)
            else:
                item.pop("token", None)
        if current is None:
            result.pop("findings")
        results.append(result)
    if current is not None:
        history = db.query(Decision).filter_by(project_id=projects[0]["id"]).order_by(Decision.id.desc()).limit(50)
        results[0]["history"] = [dict(id=x.id, actor=x.actor, action_at=x.action_at, title=x.title, reason=x.reason,
                                      choice=x.choice, note=x.note, remind_on=x.remind_on) for x in history]
    return dict(checked_at=at.isoformat(), last_auto_at=min(times, default=""), projects=results)


def inbox(db, user):
    projects = [p.data() for p in db.query(rd.Project).order_by(rd.Project.id)
                if str(user.id) in p.settings["roles"] and user.id in
                (p.settings.get("pm"), p.settings.get("lead"), p.settings.get("release"))]
    inspected = inspect(db, projects, user.id)
    return [dict(project_id=p["id"], project_name=p["product"] if p["kind"]=="product" else p["title"],
                 **{k: item[k] for k in ("key", "title", "reason", "owner", "kind", "target_id", "advice")})
            for p, result in zip(projects, inspected["projects"]) for item in result["decisions"]]


def decide(db, project, user, body):
    p = project.data()
    rd.require_access(str(user.id) in p["roles"])
    at = now()
    data, counts, states = _read(db, [p], lock=True)
    result = _evaluate(p, data[p["id"]], counts, states.get(p["id"]), at)
    item = next((f for f in result["findings"] if f["key"] == body.key), None)
    if item:
        rd.require_access(item["owner"] == user.id)
    if not item or item.get("token") != body.token:
        raise HTTPException(409, "巡检结果已变化或已处理，请刷新后重新核对")
    defer = body.choice == "明天提醒"
    rd.check(defer or body.choice in item["choices"], "请选择可用的决策方案")
    rd.check(defer or body.note.strip(), "请填写决策说明")
    rd.check("\x00" not in body.note, "请检查决策说明")
    until = (at.date()+timedelta(days=1 if defer else 7)).isoformat()
    action = Decision(project_id=p["id"], actor=user.id, title=item["title"], reason=item["reason"],
                      choice=body.choice, note=body.note.strip(), action_at=at.isoformat(), remind_on=until)
    db.add(action)
    db.flush()
    item.update(status="已暂缓" if defer else "已决策")
    if not defer:
        followup.begin(db,p,data[p["id"]],result,item,action.id,at)
    state = _save(db, result, states.get(p["id"]), at)
    state.reminders = {**state.reminders, body.key:dict(id=action.id, fingerprint=item["fingerprint"],
                                                      until=until, status=item["status"])}
    record(db, user.username, "研发巡检决策", f"{p['id']}/{body.key}", body.choice)
    return dict(id=action.id, remind_on=until)


def refresh_decided(db, project):
    """Retire old reminders in the same transaction as a change to the source records."""
    state = db.get(PatrolState, project.id)
    if state and (any(r.get("until") for r in state.reminders.values()) or
                  db.query(followup.FollowUp.key).filter_by(project_id=project.id).first()):
        db.flush()
        inspect(db, [project.data()], 0, persist=True)


def run_automatic(bind=engine):
    with Session(bind) as db:
        projects = [p.data() for p in db.query(rd.Project).order_by(rd.Project.id).with_for_update()]
        inspect(db, projects, 0, persist=True, automatic=True)
        db.commit()


async def schedule():
    while True:
        try:
            await asyncio.to_thread(run_automatic)
        except Exception:
            logging.getLogger(__name__).exception("研发巡检未完成，将在下个周期重试")
        await asyncio.sleep(INTERVAL)
