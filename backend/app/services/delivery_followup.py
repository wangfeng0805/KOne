"""Track the last real decision on each patrol target. Never mutate the release gates."""
from datetime import date, datetime

from fastapi import HTTPException
from sqlalchemy import ForeignKey, JSON, String
from sqlalchemy.orm import Mapped, Session, mapped_column

from ..db import Base
from ..models import User
from . import delivery as rd
from .audit import record


class FollowUp(Base):
    __tablename__ = 'rd_patrol_followups'
    project_id: Mapped[int] = mapped_column(ForeignKey('rd_projects.id', ondelete='CASCADE'), primary_key=True)
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    decision_id: Mapped[int] = mapped_column(ForeignKey('rd_patrol_decisions.id'), unique=True)
    fingerprint: Mapped[str] = mapped_column(String(64))
    flow_id: Mapped[int | None] = mapped_column(ForeignKey('rd_collaborations.id', ondelete='SET NULL'))
    baseline: Mapped[dict] = mapped_column(JSON)
    history: Mapped[list] = mapped_column(JSON)
    revision: Mapped[int] = mapped_column(default=1)
    __mapper_args__ = {"version_id_col": revision}


class Evidence:
    """Index once per team. Only expose counts and statuses, never QA identifiers or text."""

    def __init__(self, project: dict, data: dict, result: dict, today: date):
        self.today = today.isoformat()
        self.project = project
        self.targets = {f'{k}:{r["id"]}': r for k in ('iterations','versions','bugs') for r in data.get(k, [])}
        self.targets[f'project:{project["id"]}'] = project
        self.versions = {v['id']: v for v in result['versions']}
        versions = {it['id']: it.get('version_id') for it in data.get('iterations', [])}
        self.bindings = {s['id']: [versions.get(s.get('iteration_id')), s.get('plan_id')]
                         for s in data.get('stories', [])}
        self.findings = {v['key']: v for v in result['findings']}

    def facts(self, key: str) -> dict:
        target = self.targets.get(key, {})
        version = self.versions.get(target.get('id')) if key.startswith('versions:') else None
        if version:
            failed = {str(sid): self.bindings[sid] for issue in version['issues'] if issue['code'] == 'plan_failed'
                      for sid in issue['ids']}
            return dict(date=version['date'], done=version['done'], accepted=version['accepted'],
                        failed_plans=failed,
                        blockers={i['code']:len(i['ids']) for i in version['issues'] if i['bad']})
        return dict(status=target.get('status') or target.get('project_status'),
                    end=target.get('end') or target.get('plan_end'), reopens=target.get('reopens',0))

    def assess(self, follow: FollowUp) -> tuple[str, str]:
        key, base = follow.key, follow.baseline
        target = self.targets.get(key)
        if not target:
            return '待核实', '原事项已移除，请核对处理记录。'
        if self.project.get('project_status') == '已关闭':
            return '停止跟进', '项目已关闭，历史决策保留。'
        stats = self.facts(key)
        status = stats.get('status')
        if key.startswith('bugs:'):
            if status == '已关闭':
                if target.get('resolution'):
                    return '已转单', '原 Bug 已转单，后续处理请核对关联事项。'
                return '风险已解除', '生产 Bug 已关闭。'
            if status == '待修复' and stats['reopens'] > base['reopens']:
                return '风险再次出现', f"验证未通过，已重开 {stats['reopens']} 次，请修复后复验。"
            if status in ('待项目验证','待产品验证','待发版','待线上验证'):
                return '已验证', f'测试已通过，当前{status}。线上验证完成后才能关闭。'
            if status == '待测试' or (target.get('fixer') and status == '待分流'):
                return '已执行', f'修复已提交，当前{status}。'
            return '已决策', f'生产 Bug 当前{status}，尚未确认修复。'
        if key.startswith('versions:'):
            if status == '已发布':
                if target.get('exception_reason'):
                    return '已例外发布', '发版人已记录例外理由，发布时验收依据仍有缺口。'
                return '风险已解除', '已由发版人登记发布。'
            if 'blockers' not in stats:
                return '待核实', '版本不在计划内，请核对原记录。'
            checks = stats['blockers']
            # Moving a failed plan out of this version does not prove a successful retest.
            if any(self.bindings.get(int(sid)) != binding for sid, binding in base.get('failed_plans', {}).items()):
                return '待核实', '原复测范围已变更，请核对移出事项和原计划，不能视为复测通过。'
            if not checks:
                return '风险已解除', '当前发布阻断项已清零，仍须由发版人核对发布窗口并登记。'
            details = '、'.join(f"{i['title']} {len(i['ids'])} 项"
                                for i in self.versions[target['id']]['issues'] if i['bad'])
            if base.get('date') != stats['date']:
                details = f"目标日已调整至 {stats['date']}，仍有阻断项。{details}"
            prev = base.get('blockers', {})
            if prev.get('plan_failed') and not checks.get('plan_failed'):
                return '已验证', '当前范围内的正式计划复核已无阻断。' + details
            progressed = stats['done'] > base['done'] or stats['accepted'] > base['accepted']
            if progressed or any(checks.get(code,0)<n for code,n in prev.items()):
                return '已执行', '当前范围的阻断项有减少或任务有进展。' + details
            return '已决策', details
        if status == '已完成':
            return '风险已解除', '迭代已完成。'
        end = stats.get('end')
        if not end:
            return '待核实', '缺少计划结束日，请核对排期。'
        if end >= self.today:
            return '已执行', f'计划结束日调整至 {end}，暂未逾期，仍须确认交付。'
        return '已决策', f'计划结束日 {end}，当前{status}，仍逾期。'

    def stage(self, follow: FollowUp) -> tuple[str,str]:
        stage, text = self.assess(follow)
        previous = follow.history[-1]['stage'] if follow.history else ''
        if stage not in ('风险已解除','待核实','停止跟进','已转单','已例外发布') and previous in ('风险已解除','风险再次出现'):
            if previous == '风险已解除' or follow.key.startswith('versions:'):
                return '风险再次出现', text
        return stage, text


def _append(row: FollowUp, stage: str, evidence: str, at: datetime) -> None:
    event = dict(stage=stage, evidence=evidence, decision_id=row.decision_id)
    last = row.history[-1] if row.history else {}
    if any(last.get(k) != v for k,v in event.items()):
        row.history = [*row.history[-31:], dict(event, at=at.isoformat())]


def begin(db: Session, project: dict, data: dict, result: dict, item: dict, aid: int, at: datetime) -> None:
    key = item['key']
    row = db.get(FollowUp, (project['id'], key))
    if not row:
        row = FollowUp(project_id=project['id'], key=key, history=[])
        db.add(row)
    row.decision_id = aid
    row.fingerprint = item['fingerprint']
    # Persist exactly the same evidence a scheduler would compute. A first scan
    # between preview and confirmation must not change revision for wording alone.
    snapshot = Evidence(project,data,result,at.date())
    row.baseline = snapshot.facts(key)
    stage, evidence = snapshot.assess(row)
    if stage != '已决策':
        _append(row,'已决策',item['reason'],at)
    _append(row,stage,evidence,at)


def reconcile(db: Session, project: dict, data: dict, result: dict, at: datetime,
              uid: int, persist: bool) -> list[dict]:
    from .collaboration import Flow
    from .delivery_patrol import Decision
    query = (db.query(FollowUp,Decision,Flow)
             .join(Decision, FollowUp.decision_id == Decision.id)
             .outerjoin(Flow, (FollowUp.flow_id == Flow.id) & (Flow.project_id == FollowUp.project_id))
             .filter(FollowUp.project_id == project['id'])
             .order_by(FollowUp.decision_id.desc()))
    rows = query.all()
    if not rows:
        return []
    evidence = Evidence(project,data,result,at.date())
    out = []
    for row, action, flow in rows:
        stage, reason = evidence.stage(row)
        if persist:
            _append(row,stage,reason,at)
        if not uid:
            continue
        key = row.key
        kind, target = key.split(':')
        item = evidence.findings.get(key)
        eligible = (kind != 'project' and item and item['owner'] == uid == action.actor
                    and item['status'] == '已决策' and item['fingerprint'] == row.fingerprint)
        out.append(dict(key=key,kind=kind,target_id=int(target),decision_id=action.id,
                        title=action.title,choice=action.choice,actor=action.actor,
                        stage=stage,evidence=reason,history=row.history,
                        flow_id=flow.id if flow else 0,flow_status=flow.status if flow else '',
                        steps=[{k:s[k] for k in ('id','role','title','owner_id','due')} for s in flow.steps] if flow else [],
                        issues=flow.issues if flow and flow.live else [],
                        can_link=bool(eligible and not (flow and flow.live))))
    return out


def collaboration_for(db: Session, user: User, project_id: int, decision_id: int,
                      token: str | None = None) -> dict:
    """Derive the target from the authorized decision. Reject stale previews, including stop/restart."""
    from . import collaboration as collab, delivery_patrol as patrol
    commit = token is not None
    p = collab._project(db, project_id, user, lock=commit)
    rd.require_access(collab._member(p,user.id) and collab._manager(p,user))
    team = p.data()
    at = patrol.now()
    data, counts, states = patrol._read(db,[team],lock=commit)
    result = patrol._evaluate(team,data[p.id],counts,states.get(p.id),at)
    action = db.query(patrol.Decision).filter_by(project_id=p.id,id=decision_id).first()
    if not action:
        raise HTTPException(409,'决策已变更，请刷新后核对')
    rd.require_access(action.actor==user.id)
    row = db.query(FollowUp).filter_by(project_id=p.id,decision_id=decision_id).first()
    item = next((f for f in result['findings'] if row and f['key']==row.key),None)
    if not item or item['kind']=='project' or item['status']!='已决策' or item['fingerprint']!=row.fingerprint:
        raise HTTPException(409,'风险或责任人已变化，请重新核对巡检结果')
    rd.require_access(item['owner']==user.id)
    args = (db,user,p.id,item['kind'],item['target_id'])
    flow = collab.preview(*args)
    if flow['id'] and flow['id']==row.flow_id:
        raise HTTPException(409,'该决策已关联协作，请刷新后查看')
    if flow['id']:
        # A bound plan may have changed before the collaboration scheduler caught up.
        fresh = collab.rules.plan(db,p,item['kind'],item['target_id'])
        if db.get(collab.Flow,flow['id']).steps != fresh['steps']:
            raise HTTPException(409,'协作步骤待更新，请在下一轮自动核对后重新预览')
    signature = patrol._evidence(decision_id,row.revision,p.revision,item['fingerprint'],
                                 flow['id'],flow['version'],flow['steps'],flow['issues'])
    if not commit:
        return dict(token=signature,flow=flow)
    if token != signature:
        raise HTTPException(409,'协作或执行人已变化，请重新预览')
    if not flow['id']:
        flow = collab.preview(*args,revision=p.revision)
    row.flow_id = flow['id']
    _append(row,*Evidence(team,data[p.id],result,at.date()).stage(row),at)
    record(db,user.username,'关联巡检协作',decision_id,f"{p.id}/{row.key}/{flow['id']}")
    return dict(id=flow['id'])
