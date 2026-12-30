"""Version-scoped execution board and immutable, human-signed test reports."""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from hashlib import sha256
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy import ForeignKey, JSON, String, Text, UniqueConstraint, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, defer, mapped_column
from sqlalchemy.orm.exc import StaleDataError

from ..ai_platform import gateway
from ..ai_platform.data_safety import redact
from ..db import Base, get_db
from ..models import TestCase, TestPlan, TestPlanCase, User
from . import expectations, llm
from .audit import record
from .auth import check_transfer, require_qa
from .execution_center import ExecutionBatch as Batch, ExecutionRun as Run
from .pilot_defects import PilotDefect

router = APIRouter(prefix="/api/execution", tags=["测试看板与报告"])
_SCOPE = ("owner_id", "library_id", "plan_id", "execution_key", "version", "customer", "project", "environment")


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class ExecutionReport(Base):
    __tablename__ = "execution_reports"
    __table_args__ = (UniqueConstraint("scope_key", "revision"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    library_id: Mapped[int] = mapped_column(index=True)
    batch_id: Mapped[int]
    scope_key: Mapped[str] = mapped_column(String(64))
    revision: Mapped[int]
    name: Mapped[str] = mapped_column(String(256))
    version: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(12), default="draft")
    snapshot: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(default=_now)
    signed_at: Mapped[datetime | None]
    signed_by: Mapped[str] = mapped_column(String(64), default="")
    residual_risk: Mapped[str] = mapped_column(Text, default="")
    decision: Mapped[str] = mapped_column(String(16), default="")
    lock_version: Mapped[int] = mapped_column(nullable=False)
    __mapper_args__ = {"version_id_col": lock_version}


class Generate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    batch_id: int = Field(ge=1)
    fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")


class Sign(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    confirmed: StrictBool
    revision: int = Field(ge=1)
    residual_risk: str = Field(min_length=1, max_length=2000)
    decision: Literal["release", "conditional", "hold"]


def _hash(data):
    return sha256(json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _scope(batch):
    return {key: getattr(batch, key) for key in _SCOPE}


def _batch(db, user, batch_id):
    b = db.query(Batch).filter_by(owner_id=user.id, id=batch_id).one_or_none()
    if not b:
        raise HTTPException(404, "未找到该批次")
    if not b.plan_id:
        raise HTTPException(409, "离线演练没有关联计划，请选择计划内的执行批次")
    return b


def _attempt(run, defect, retries):
    # Only include fields that can be reviewed. Never snapshot session tokens,
    # defect drafts, external document links or original case attachments.
    return dict(id=run.id, batch_id=run.batch_id, case_revision=run.case_revision,
                state=run.state, outcome=run.outcome, mode=run.mode, parent_id=run.parent_id,
                case_title=run.case_title, version=run.version, precondition=run.precondition,
                actual=run.actual, evidence=run.evidence, timeline=run.timeline,
                steps=[dict(step=s.get("step", ""), expected=s.get("expected", "")) for s in run.steps],
                retests=retries, defect=dict(bug_id=defect.bug_id, bug_status=defect.bug_status,
                                             fix_version=defect.fix_version, status=defect.status) if defect else None)


def _case_row(case, pc, runs, scope, defects, retries):
    """Prefer the newest confirmed verification of this exact revision and membership.

    Later blocked, skipped, simulated or unfinished attempts cannot erase an
    observed failure. They are retained in full with their own review state.
    """
    latest = runs[-1] if runs else None
    valid = [r for r in runs if case and r.case_revision == case.revision
             and r.baseline.get("pc_id") == pc.id and r.baseline.get("added") == pc.added_at.isoformat()]
    verified = [r for r in valid if r.verified and r.evidence]
    completed = [r for r in valid if r.state == "done"]
    chosen = (verified or completed or valid or [None])[-1]
    notes = []
    if case is None or case.status in ("deleted", "deprecated") or not expectations.applicable(case, **scope):
        result = "excluded"
        notes.append("已移出计划或不适用本次范围")
        chosen = None
    elif not chosen:
        result = "unexecuted"
        notes.append("用例修订或计划引用已变化，需重新验证" if latest else "未加入执行批次")
    elif chosen.state != "done":
        result = "review" if chosen.state == "review" else "unexecuted"
        notes.append("等待人工复核" if result == "review" else "尚未完成核验")
    elif chosen.mode == "simulation":
        result = "simulation"
        notes.append("模拟不计入实际覆盖")
    elif chosen.outcome in ("passed", "failed") and not chosen.evidence:
        result = "blocked"
        notes.append("缺少核验证据")
    else:
        result = chosen.outcome
    pending = bool(valid and chosen and valid[-1].id != chosen.id and valid[-1].mode != "simulation")
    if pending:
        notes.append("后续核验未取得新结论，保留原结果")
    if result == "failed":
        notes.append("本版本失败待处理")
    if result in ("blocked", "skipped"):
        notes.append("请补齐验证条件" if result == "blocked" else "已跳过，请确认风险")
    return dict(case_id=case.id if case else latest.case_id,
                case_title=case.title if case else latest.case_title,
                case_revision=case.revision if case else latest.case_revision,
                priority=case.priority if case else latest.priority,
                product=case.product if case else latest.product,
                module_name=case.module_name if case else latest.module_name,
                result=result, note="；".join(notes), pending=pending, run_id=chosen.id if chosen else None,
                attempts=[_attempt(r, defects.get(r.id), retries[r.id]) for r in runs])


def _metrics(rows):
    counts = Counter(r["result"] for r in rows)
    total = len(rows) - counts["excluded"]
    verified = counts["passed"] + counts["failed"]
    done = total - counts["unexecuted"] - counts["review"]
    pending = sum(r["pending"] for r in rows)
    active_bugs = {a["defect"]["bug_id"] for r in rows if r["result"] != "excluded" for a in r["attempts"]
                   if a["defect"] and a["defect"]["bug_status"] == "active"}
    gaps = sum(r["result"] not in ("passed", "excluded") and r["priority"] == 1 for r in rows)
    metrics = dict(total=total, done=done, verified=verified, simulated=counts["simulation"],
                   passed=counts["passed"], failed=counts["failed"], skipped=counts["skipped"],
                   blocked=counts["blocked"], review=counts["review"], unexecuted=counts["unexecuted"],
                   excluded=counts["excluded"], pending=pending, active_bugs=len(active_bugs), p1_gaps=gaps,
                   progress=round(done * 100 / max(total, 1), 1), coverage=round(verified * 100 / max(total, 1), 1))
    risks = []
    if not total:
        risks.append("当前范围没有适用用例，无法评估发布风险。")
    if counts["failed"]:
        risks.append(f"本版本有 {counts['failed']} 条验证失败，修复后请在对应版本复测。")
    if gaps:
        risks.append(f"{gaps} 条 P1 用例尚未验证通过，优先核对核心流程。")
    if total > verified:
        risks.append(f"尚有 {total-verified} 条缺少确认的实际验证结果，其中阻塞 {counts['blocked']} 条、"
                     f"跳过 {counts['skipped']} 条、仅模拟 {counts['simulation']} 条、待复核 {counts['review']} 条。")
    if pending:
        risks.append(f"{pending} 条已有结论的用例仍有后续核验待处理。")
    if active_bugs:
        risks.append(f"{len(active_bugs)} 个关联缺陷记录为激活状态，请在证据中心刷新禅道状态。")
    decision = "hold" if not total or counts["failed"] or gaps or active_bugs else "conditional" if risks else "release"
    return metrics, risks, decision


def _board(db, batch, lock=False):
    plan = db.get(TestPlan, batch.plan_id, with_for_update=lock)
    if not plan or plan.library_id != batch.library_id or plan.execution_key != batch.execution_key:
        raise HTTPException(409, "原计划已移除，可查看已保存的报告")
    scope = dict(customer=batch.customer, project=batch.project, environment=batch.environment)
    if (plan.customer, plan.project) != (batch.customer, batch.project):
        raise HTTPException(409, "原计划的客户或项目已变化，请使用新范围建立批次")
    batches = db.query(Batch).filter_by(**_scope(batch)).order_by(Batch.id).all()
    grouped, defects, retries = defaultdict(list), {}, defaultdict(list)
    runs = (db.query(Run, PilotDefect).join(Batch, Batch.id == Run.batch_id)
            .outerjoin(PilotDefect, PilotDefect.run_id == Run.id)
            .filter(*(getattr(Batch, k) == v for k, v in _scope(batch).items())).order_by(Run.batch_id, Run.id))
    for run, defect in runs:
        grouped[run.case_id].append(run)
        if defect:
            defects[run.id] = defect
    for r in (db.query(Run.id, Run.parent_id, Run.version, Run.mode, Run.state, Run.outcome)
              .join(Batch).filter(Batch.owner_id == batch.owner_id, Batch.library_id == batch.library_id,
                                  Batch.plan_id == batch.plan_id, Batch.execution_key == batch.execution_key,
                                  Run.parent_id.isnot(None)).order_by(Run.id)):
        retries[r.parent_id].append(dict(id=r.id, version=r.version, mode=r.mode, state=r.state, outcome=r.outcome))
    members = (db.query(TestPlanCase, TestCase).join(TestCase, TestCase.id == TestPlanCase.case_id)
               .filter(TestPlanCase.plan_id == plan.id, TestCase.library_id == plan.library_id)
               .order_by(TestCase.priority, TestPlanCase.id))
    rows = [_case_row(case, pc, grouped.pop(case.id, []), scope, defects, retries) for pc, case in members]
    rows.extend(_case_row(None, None, history, scope, defects, retries) for history in grouped.values())
    metrics, risks, decision = _metrics(rows)
    data = dict(plan_id=plan.id, plan_name=plan.name, **scope, version=batch.version, rows=rows,
                batches=[dict(id=b.id, name=b.name) for b in batches], metrics=metrics, risks=risks, decision=decision)
    data["fingerprint"] = _hash(data)
    return data


def _summary(data):
    """Ask only a local model, with counts rather than business text or evidence."""
    try:
        client = llm.scene_client(llm.chat_client(), "kasiqa.analyze")
        if client is None:
            return ""
        answer = gateway.complete(client, "kasiqa.analyze", allow_cloud=False, temperature=0, max_tokens=320,
            messages=[{"role":"system","content":"你是测试负责人。用中文简述本次核验事实和补测顺序，最多180字。"
                       "不得给出放行结论，不得把模拟、跳过、阻塞计为实测，不推断原因或未提供的业务细节。"},
                      {"role":"user","content":json.dumps([data["metrics"], data["risks"]], ensure_ascii=False)}])
        return redact(answer.choices[0].message.content.strip())[:400]
    except Exception:
        # The rule-based assessment and signed facts remain available offline.
        return ""


def get_report(db, user, report_id, lock=False):
    q = db.query(ExecutionReport).filter_by(owner_id=user.id, id=report_id)
    report = (q.with_for_update() if lock else q).one_or_none()
    if not report:
        raise HTTPException(404, "测试报告不存在")
    return report


def _public(report, detail=True):
    result = dict(id=report.id, name=report.name, library_id=report.library_id, batch_id=report.batch_id,
                  version=report.version, revision=report.revision, status=report.status,
                  decision=report.decision, signed_by=report.signed_by, residual_risk=report.residual_risk,
                  signed_at=report.signed_at.isoformat() + "Z" if report.signed_at else None,
                  created_at=report.created_at.isoformat() + "Z")
    if detail:
        result["snapshot"] = report.snapshot
    return result


def _save(db, user, report, action):
    try:
        db.flush()
        record(db, user.username, action, f"测试报告 #{report.id} · R{report.revision}", report.version)
        db.commit()
    except (IntegrityError, StaleDataError):
        db.rollback()
        raise HTTPException(409, "报告已更新，请刷新后核对") from None
    return _public(report)


@router.get("/scopes")
def scopes(library_id: int = Query(ge=1), db: Session = Depends(get_db), user: User = Depends(require_qa)):
    rows = (db.query(Batch).filter_by(library_id=library_id, owner_id=user.id)
            .join(TestPlan, TestPlan.id == Batch.plan_id)
            .filter(Batch.execution_key == TestPlan.execution_key).order_by(Batch.id.desc()))
    return {"items":[dict(id=b.id, name=b.name, plan_id=b.plan_id, customer=b.customer, project=b.project,
                          environment=b.environment, version=b.version) for b in rows]}


@router.get("/batches/{batch_id}/board")
def board(batch_id: int, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    return _board(db, _batch(db, user, batch_id))


@router.post("/reports")
def generate(body: Generate, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    batch = _batch(db, user, body.batch_id)
    data = _board(db, batch)
    if data["fingerprint"] != body.fingerprint or not data["metrics"]["total"]:
        raise HTTPException(409, "看板已变化或无适用用例，请刷新后再生成")
    data["summary"] = _summary(data)
    key = _hash(_scope(batch))
    last = db.query(func.max(ExecutionReport.revision)).filter_by(scope_key=key).scalar() or 0
    report = ExecutionReport(owner_id=user.id, library_id=batch.library_id, batch_id=batch.id,
                             name=data["plan_name"], version=batch.version, revision=last+1,
                             scope_key=key, snapshot=data)
    db.add(report)
    return _save(db, user, report, "生成测试报告")


@router.get("/reports")
def list_reports(library_id: int = Query(ge=1), db: Session = Depends(get_db), user: User = Depends(require_qa)):
    rows = (db.query(ExecutionReport).options(defer(ExecutionReport.snapshot))
            .filter_by(owner_id=user.id, library_id=library_id).order_by(ExecutionReport.id.desc()))
    return {"items":[_public(r, detail=False) for r in rows]}


@router.get("/reports/{report_id}")
def detail(report_id: int, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    return _public(get_report(db, user, report_id))


@router.post("/reports/{report_id}/sign")
def sign(report_id: int, body: Sign, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    report = get_report(db, user, report_id, lock=True)
    if not body.confirmed:
        raise HTTPException(422, "请明确确认已核对报告")
    if report.status != "draft" or report.revision != body.revision:
        raise HTTPException(409, "报告已签核或版本变化，请刷新")
    board_now = _board(db, _batch(db, user, report.batch_id), lock=True)
    if board_now["fingerprint"] != report.snapshot["fingerprint"]:
        raise HTTPException(409, "执行或用例已更新，请从测试看板重新生成报告")
    if body.decision == "release" and board_now["decision"] != "release":
        raise HTTPException(409, "存在待处理风险，不能直接建议发布")
    report.status, report.decision, report.residual_risk = "signed", body.decision, redact(body.residual_risk)
    report.signed_by, report.signed_at = user.username, _now()
    return _save(db, user, report, "签核测试报告")


def package(db, user, report):
    from .execution_report_export import build_package
    if report.owner_id != user.id or report.status != "signed":
        raise HTTPException(409, "签核后才能导出报告")
    check_transfer(db, user, "export")
    check_transfer(db, user, "download")
    return build_package(db, user, report)


@router.get("/reports/{report_id}/package")
def download(report_id: int, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    report = get_report(db, user, report_id)
    data = package(db, user, report)
    record(db, user.username, "下载测试报告和证据", f"测试报告 #{report.id} · R{report.revision}", report.version)
    db.commit()
    return Response(data, media_type="application/zip", headers={
        "Content-Disposition":f'attachment; filename="KOne-report-{report.id}-r{report.revision}.zip"',
        "Cache-Control":"private, no-store", "X-Content-Type-Options":"nosniff"})
