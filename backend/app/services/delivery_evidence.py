"""Explicit acceptance evidence. Matching a phrase never creates a binding."""
from collections import defaultdict
import hashlib
import json
import re

from fastapi import HTTPException
from sqlalchemy import ForeignKey, Index, String, Text, func
from sqlalchemy.orm import Mapped, Session, mapped_column

from ..db import Base
from ..models import FeatureSpec, TestCase, TestExecutionLog, TestPlan, TestPlanCase
from . import delivery as rd, delivery_review as reviews, prd_publication
from .audit import record
from .test_plans import _context


class Proof(Base):
    """One append-only observation per criterion. Preserve IDs even after plan removal."""
    __tablename__ = 'rd_acceptance_proofs'
    __table_args__ = (Index('ix_rd_proof_scope', 'story_id', 'ordinal', 'id'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey('rd_projects.id'), index=True)
    story_id: Mapped[int] = mapped_column(ForeignKey('rd_entries.id'))
    round_id: Mapped[int]
    ordinal: Mapped[int]
    criterion: Mapped[str] = mapped_column(Text)
    baseline: Mapped[str] = mapped_column(String(64))
    task_id: Mapped[int]
    plan_id: Mapped[int]
    case_id: Mapped[int]
    case_revision: Mapped[int]
    execution_id: Mapped[int]
    actor_id: Mapped[int]
    recorded_at: Mapped[str] = mapped_column(String(19))
    reference: Mapped[str] = mapped_column(Text)
    result: Mapped[str] = mapped_column(Text)


def _digest(*facts):
    return hashlib.sha256(json.dumps(facts, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def lines(story):
    return [s.strip() for s in re.split(r'[\n；;。]+', story.get('criteria') or '') if s.strip()]


def _publications(db, stories, lock):
    """Ignore unsubmitted drafts. Do not bring document bodies into release assessments."""
    rr, doc = reviews.ReviewRound, reviews.ReviewDocument
    rounds = {s['id']: s['review_round_id'] for s in stories if s.get('review_round_id')}
    result = defaultdict(list)
    if rounds:
        refs = [(sid, fid, rev) for sid, rid, fid, rev in db.query(
            rr.story_id, rr.round_id, doc.feature_id, doc.revision_id).join(doc, doc.review_id == rr.id)
            .filter(rr.story_id.in_(rounds)).order_by(doc.feature_id) if rid == rounds[sid]]
        ids = {fid for _, fid, _ in refs}
        if lock and ids:
            db.query(FeatureSpec.id).filter(FeatureSpec.id.in_(ids)).order_by(FeatureSpec.id).with_for_update(read=True).all()
        latest = prd_publication.published_revisions(db, ids)
        for sid, fid, rev in refs:
            result[sid].append((fid, rev, latest.get(fid)))
    return result


def _executions(db, ids, *, lock, choices):
    """Only the most recent execution of a current plan member can be attached."""
    if not ids:
        return {}
    plans = db.query(TestPlan).filter(TestPlan.id.in_(ids), TestPlan.status.in_(('active','completed'))).order_by(TestPlan.id)
    available = {p.id:p for p in (plans.with_for_update(read=True) if lock else plans)}
    pc, tc, log = TestPlanCase, TestCase, TestExecutionLog
    last = (db.query(func.max(log.id).label('eid')).filter(log.plan_id.in_(available))
            .group_by(log.plan_case_id).subquery())
    rows = (db.query(pc.plan_id, pc.case_id, pc.case_revision, pc.executed_at, pc.executed_by, pc.exec_status,
                     tc.revision, tc.library_id, tc.title, tc.version.label('case_version'),
                     log.version.label('run_version'), log.id, log.case_revision.label('rev'),
                     log.exec_status.label('status'), log.executed_at.label('at'), log.executed_by.label('actor'),
                     log.expectation_snapshot['customer'].as_string().label('customer'),
                     log.expectation_snapshot['project'].as_string().label('project'),
                     log.expectation_snapshot['environment'].as_string().label('environment'))
            .select_from(pc).join(tc, tc.id == pc.case_id).join(log, (log.plan_case_id == pc.id) & (log.plan_id == pc.plan_id)
                                                & (log.case_id == pc.case_id)).join(last, log.id == last.c.eid)
            .filter(pc.plan_id.in_(available), tc.status != 'deleted').order_by(pc.plan_id, pc.case_id))
    if not choices:
        rows = rows.filter(pc.case_id.in_({cid for selected in ids.values() for cid in selected}))
    if lock:
        rows = rows.with_for_update(read=True, of=[pc,tc])
    result = {}
    for r in rows:
        plan = available[r.plan_id]
        try:
            context = _context(plan)
        except ValueError:
            continue
        if (r.exec_status != 'passed' or r.status != 'passed' or r.library_id != plan.library_id
                or r.run_version != (plan.version.strip() or r.case_version.strip() or '未指定版本')
                or r.revision != r.case_revision or r.rev != r.case_revision
                or not r.executed_by or r.executed_by != r.actor or r.at != r.executed_at
                or any(getattr(r, k) != v for k,v in context.items())):
            continue
        result[r.plan_id, r.case_id] = dict(case_id=r.case_id, case_revision=r.rev, execution_id=r.id,
                                           title=r.title, executed_at=r.at.isoformat(), executed_by=r.actor)
    return result


def evaluate(db: Session, stories, tasks, *, lock=False, detail=False):
    """Read all visible stories in batches. The caller decides which fields may leave the service."""
    if not stories:
        return {}
    qa = {t['story_id']: t for t in tasks if t.get('type') == '测试' and t.get('story_id')}
    plans = {s['id']: s.get('plan_id') or qa.get(s['id'],{}).get('tracking_plan_id') or 0 for s in stories}
    # Before a QA task exists there can be no signed evidence. Avoid reading review
    # data for the unscheduled backlog and projects still in product discovery.
    docs = _publications(db, [s for s in stories if s['id'] in qa], lock)
    latest = (db.query(func.max(Proof.id)).filter(Proof.story_id.in_(plans))
              .group_by(Proof.story_id, Proof.ordinal))
    saved, ids = {}, defaultdict(set)
    for proof in db.query(Proof).filter(Proof.id.in_(latest)):
        saved[proof.story_id,proof.ordinal] = proof
        if proof.case_id and proof.plan_id == plans[proof.story_id]:
            ids[proof.plan_id].add(proof.case_id)
    if detail:
        for pid in plans.values():
            if pid:
                ids.setdefault(pid, set())
    runs = _executions(db, ids, lock=lock, choices=detail)
    results = {}
    for story in stories:
        sid = story['id']
        task, pid = qa.get(sid, {}), plans[sid]
        rid = story.get('review_round_id') or 0
        basis = _digest(sid, rid, docs[sid], story.get('criteria'), story.get('changes'), story.get('iteration_id'),
                        task.get('id'), task.get('assignee'), task.get('changes'))
        criteria = lines(story)
        # One explicit gap for a legacy story with no usable criterion. It cannot be marked verified.
        rows, facts = [], []
        counts = dict(total=len(criteria) or 1, verified=0, missing=0, stale=0, manual=0)
        for i, text in enumerate(criteria or [''], 1):
            old = saved.get((sid,i))
            run = None
            state = 'missing'
            if old:
                valid = old.baseline == basis and old.criterion == text and bool(text)
                if old.case_id:
                    run = runs.get((pid, old.case_id))
                    valid = valid and pid == old.plan_id and run and run['execution_id'] == old.execution_id
                elif valid:
                    counts['manual'] += 1
                state = 'verified' if valid else 'stale'
            counts[state] += 1
            facts.append((i, old.id if old else 0, state, run['execution_id'] if run else 0))
            if detail and text:
                row = dict(ordinal=i, text=text, state=state)
                if old and old.round_id == rid:
                    row['proof'] = dict(id=old.id, task_id=old.task_id, plan_id=old.plan_id, case_id=old.case_id,
                                        case_revision=old.case_revision, execution_id=old.execution_id,
                                        actor_id=old.actor_id, recorded_at=old.recorded_at, reference=old.reference,
                                        result=old.result)
                    if run and run['execution_id'] == old.execution_id:
                        row['proof'].update(run)
                rows.append(row)
        results[sid] = dict(counts=counts, stamp=_digest(basis, pid, facts), baseline=basis, rows=rows,
                            choices=[r for (p,_),r in runs.items() if p == pid] if detail else [],
                            plan_id=pid, task=task)
    return results


def annotate(db, data):
    """Enrich private copies, never the shared project ledger or HTTP response."""
    all_rows = [s for group in data.values() for s in group.get('stories', [])]
    tasks = [t for group in data.values() for t in group.get('tasks', [])]
    result = evaluate(db, all_rows, tasks)
    for group in data.values():
        group['stories'] = [dict(s, _evidence=result[s['id']]['counts'], _stamp=result[s['id']]['stamp'])
                            for s in group.get('stories', [])]


def aggregate(stories):
    return {k: sum(s.get('_evidence',{}).get(k,0) for s in stories)
            for k in ('total','verified','manual','stale','missing')}


def token(vid, stories):
    return _digest(vid, sorted((s['id'],s['_stamp']) for s in stories))


def release(c, version, stories):
    scope = evaluate(c.db, stories, c.all('tasks'), lock=True)
    rows = [dict(id=sid,_evidence=item['counts'],_stamp=item['stamp']) for sid,item in scope.items()]
    counts = aggregate(rows)
    expected = token(version['id'], rows)
    rd.check(c.flag('confirm_release', False), '请发版人核对风险后确认登记发布')
    if c.text('evidence_token', limit=64) != expected:
        raise HTTPException(409, '验收依据已变化，请刷新并重新核对发布风险')
    gap = counts['stale'] + counts['missing']
    reason = c.text('exception_reason', False, 500)
    rd.check(not gap or len(reason) >= 5, '验收依据存在缺口，请补证或填写例外理由及补救安排（至少 5 字）')
    rd.check(gap or not reason, '当前验收依据完整，无需例外理由')
    return dict(release_evidence=counts, evidence_token=expected, exception_reason=reason,
                release_gaps=[r['id'] for r in rows if r['_evidence']['missing'] or r['_evidence']['stale']])


def attach(db, user, project, story, tasks, report, command, at):
    """Called with project and review access rechecked under the project lock on writes."""
    qa = rd.can_qa(db, user) and not report['restricted']
    detail = evaluate(db, [story], tasks, lock=bool(command), detail=qa)[story['id']]
    task = detail['task']
    roles = project['roles'].get(str(user.id), [])
    writable = bool(qa and task.get('assignee') == user.id and '测试' in roles and '公共账号' not in roles
                    and project.get('shared') != user.id and project.get('project_status') != '已关闭'
                    and story['status'] in ('测试中','测试完毕','已验收'))
    choices = detail['choices']
    report.update(coverage=detail['counts'], can_bind=writable, plan_id=detail['plan_id'] if qa else 0,
                  executions=choices if writable else [])
    if qa:
        report['evidence_revision'] = _digest(report['revision'], detail['stamp'], [r['execution_id'] for r in choices])
    if not command:
        return detail['rows']
    rd.require_access(writable)
    if command['revision'] != report['evidence_revision']:
        raise HTTPException(409, '需求、执行记录或验收依据已变化，请刷新后核对')
    ordinals = set(command['ordinals'])
    rd.check(len(ordinals) == len(command['ordinals']) and ordinals <= {r['ordinal'] for r in detail['rows']},
             '请选择本需求中不重复的验收标准')
    run = next((r for r in choices if r['execution_id'] == command['execution_id']), None)
    rd.check(not command['execution_id'] or run, '请选择本需求计划中当前修订的最新通过执行')
    rd.check(not any('\x00' in command[k] for k in ('reference','result')), '请检查证据文本')
    if run:
        rd.check(not command['reference'], '计划执行不需人工记录编号')
    else:
        rd.check(command['reference'] and len(command['result']) >= 5, '请填写人工记录编号和实际验证结果（至少 5 字）')
    for i in sorted(ordinals):
        db.add(Proof(project_id=project['id'],story_id=story['id'],round_id=report['round_id'] or 0,
                     ordinal=i,criterion=detail['rows'][i-1]['text'],baseline=detail['baseline'],task_id=task['id'],
                     plan_id=detail['plan_id'] if run else 0,case_id=run['case_id'] if run else 0,
                     case_revision=run['case_revision'] if run else 0,execution_id=command['execution_id'],
                     actor_id=user.id, recorded_at=at,reference=command['reference'],result=command['result']))
    record(db,user.username,'登记验收依据',f"{project['id']}/{story['id']}",f'{len(ordinals)} 项')
    db.flush()
