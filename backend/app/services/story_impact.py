"""Current review evidence and human rechecks. Never change project or document state."""
from collections import Counter, defaultdict
import hashlib
import json
import re

from fastapi import HTTPException
from sqlalchemy import ForeignKey, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, Session, mapped_column, selectinload, defer

from ..ai_platform.registry import roles
from ..db import Base
from ..domain.cards import card_of
from ..models import DraftReceipt, FeaturePrdRevision, GenerationJob, TestCase, User
from . import collaboration, delivery as rd, delivery_review as reviews, story_evidence as evidence
from .audit import record
from .delivery_analysis import ReviewJob
from .delivery_patrol import now, refresh_decided
from . import delivery_evidence as proof


class Recheck(Base):
    __tablename__ = 'rd_story_rechecks'
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey('rd_projects.id'), index=True)
    story_id: Mapped[int] = mapped_column(ForeignKey('rd_entries.id'), index=True)
    round_id: Mapped[int]
    baseline: Mapped[str] = mapped_column(String(64))
    creator_id: Mapped[int]
    created_at: Mapped[str] = mapped_column(String(19))
    note: Mapped[str] = mapped_column(Text)


class RecheckItem(Base):
    __tablename__ = 'rd_story_recheck_items'
    __table_args__ = (UniqueConstraint('request_id', 'key'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey('rd_story_rechecks.id'), index=True)
    key: Mapped[str] = mapped_column(String(64))
    role: Mapped[str] = mapped_column(String(20))
    owner_id: Mapped[int] = mapped_column(index=True)
    result: Mapped[str] = mapped_column(Text, default='')
    replied_at: Mapped[str] = mapped_column(String(19), default='')


def _hash(*data) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _analysis(db: Session, user: User, review: reviews.ReviewRound, snapshot: dict, rows: list) -> None:
    """Read only the caller's job after the whole round has passed the access check."""
    job = (db.query(GenerationJob).join(ReviewJob, ReviewJob.job_id == GenerationJob.id)
           .filter(ReviewJob.review_id == review.id, ReviewJob.actor_id == user.id,
                   GenerationJob.owner == user.username).first())
    if not job:
        return
    ref = dict(project_id=review.project_id, story_id=review.story_id, round_id=review.round_id)
    if job.state.get('delivery_review') != ref:
        return
    snapshot['analysis_job_ids'] = [job.id]
    try:
        coverage = card_of(job, 'coverage') or {}
        drafts = (card_of(job, 'case_drafts') or {}).get('items') or []
    except (KeyError, TypeError):
        # A legacy job without structured messages must not block the whole story.
        return
    if not drafts and job.state.get('stage') == 'confirm_coverage':
        # Failed generations may have reviewable checkpoint drafts but no final card.
        drafts = job.state.get('generated') or []
    points = Counter(p['id'] for p in coverage.get('items') or []
                     if isinstance(p, dict) and isinstance(p.get('id'), str)
                     and re.fullmatch(r'T[0-9]{1,9}', p['id']))
    accepted = []
    snapshot['analysis_job'] = dict(job_id=job.id, status=job.status,
        worker_id=(job.state.get('delegation') or {}).get('worker_id'),
        point_count=len(points), draft_count=len(drafts), accepted=accepted)
    if not drafts or job.state.get('library_id') != review.library_id:
        return
    # A suggested case, title, or editable requirement number is never a receipt.
    originals = defaultdict(list)
    for draft in drafts:
        if isinstance(draft, dict) and isinstance(draft.get('draft_id'), str) and not draft.get('discarded'):
            originals[draft['draft_id']].append(draft)
    receipts = (db.query(DraftReceipt.draft_id, TestCase.id, TestCase.revision)
                .join(TestCase, TestCase.id == DraftReceipt.case_id)
                .filter(DraftReceipt.job_id == job.id, TestCase.library_id == review.library_id,
                        TestCase.status != 'deleted').order_by(TestCase.id))
    original_points = {}
    for draft_id, case_id, revision in receipts:
        candidates = originals.get(draft_id, [])
        if len(candidates) != 1 or candidates[0].get('accepted_case_id') != case_id:
            continue
        ids = candidates[0].get('point_ids')
        if not isinstance(ids, list) or not ids or not all(isinstance(i, str) and points[i] == 1 for i in ids):
            continue
        source = list(dict.fromkeys(ids))
        accepted.append(dict(case_id=case_id, revision=revision, point_ids=source))
        # Acceptance creates a new case at revision 1. Never infer coverage after edits.
        if revision == 1:
            original_points[case_id] = source
    for criterion in rows:
        run = criterion.get('proof') or {}
        if (criterion['state'] == 'verified' and run.get('execution_id') and run.get('case_revision') == 1
                and run.get('case_id') in original_points):
            run['point_ids'] = original_points[run['case_id']]


def _snapshot(story: dict, row: reviews.ReviewRound | None,
              restricted: bool) -> dict:
    snapshot = dict(prd='', prototype='', design='', status='', design_titles=[],
                    product_review='', technical_review='', analysis_job_ids=[])
    if restricted:
        return snapshot
    material = row.material if row else story
    for field in ('prd', 'prototype', 'design', 'status'):
        snapshot[field] = material.get(field, '')
    if row:
        snapshot['status'] = row.status
        snapshot['design_titles'] = [s['title'] for d in row.documents for s in d.snapshot.get('designs', [])]
        for field in ('product_review', 'technical_review'):
            decision = material.get(field)
            if decision:
                snapshot[field] = ('通过' if decision['passed'] else '退回') + ' · ' + decision.get('note', '')
    return snapshot


def _linked(db: Session, pid: int, sid: int, story: dict) -> tuple[list, list, dict]:
    tasks, bugs = [], []
    rows = db.query(rd.Entry).filter(rd.Entry.project_id == pid, rd.Entry.kind.in_(('tasks', 'bugs')),
                                     rd.Entry.fields['story_id'].as_integer() == sid).order_by(rd.Entry.id)
    for r in rows:
        if r.kind == 'tasks':
            tasks.append(dict(r.fields, id=r.id))
        elif r.fields.get('category') == '迭代' and r.fields['status'] != '已关闭':
            bugs.append(dict(r.fields, id=r.id))
    iteration = db.query(rd.Entry).filter_by(project_id=pid, id=story.get('iteration_id'), kind='iterations').first()
    version = None
    if iteration and iteration.fields.get('version_id'):
        version = db.query(rd.Entry).filter_by(project_id=pid, id=iteration.fields['version_id'],
                                                kind='versions').first()
    return tasks, bugs, dict(version.fields, id=version.id) if version else {}


def _impacts(p: dict, story: dict, tasks: list, version: dict, ui: bool) -> list:
    out = []

    def add(key: str, role: str, owner: int | None, reason: str) -> None:
        membership = p['roles'].get(str(owner), [])
        if role not in membership or '公共账号' in membership or owner == p.get('shared'):
            owner = None
            reason += ' · 请先核对执行人和岗位'
        out.append(dict(key=key, role=role, owner_id=owner, reason=reason))

    add('pm', '产品', p.get('pm'), '核对交付范围、验收条件和客户承诺')
    add('lead', '研发负责人', p.get('lead'), '确认技术方案、拆分与排期影响')
    for t in tasks:
        if t.get('dispatch_mark') or t['type'] == '产品验收':
            continue
        focus = {'UI': '核对画框、交互和页面状态', '测试': '确认补测或回归范围'}.get(t['type'], '核对接口与实现')
        add(f"task:{t['id']}", t['type'], t.get('assignee'),
            f"#{t['id']} {t['title']} · {t['status']} · {focus}")
    if ui and not any(t['type'] == 'UI' for t in tasks):
        add('ui', 'UI', None, '原型或界面需要复核，未关联 UI 任务')
    if not any(t['type'] == '测试' for t in tasks):
        owner = p.get('qa_map', {}).get(story.get('module'))
        add('qa', '测试', owner, '尚未拆分测试任务，请模块测试人员评估回归范围')
    if version:
        add('release', '发版', p.get('release'),
            f"复核版本 {version['title']} 的交付范围与目标日 {version.get('date', '')}")
    return out


def _eligible(db: Session, p: dict, impacts: list, row: reviews.ReviewRound | None) -> None:
    """An invitation must never grant or imply document access."""
    ids = {i['owner_id'] for i in impacts if i['owner_id']}
    users = db.query(User).filter(User.id.in_(ids)).all()
    allowed = {u.id for u in users if not row or row.id in reviews._visible(db, u, p, [row])}
    for item in impacts:
        if item['owner_id'] and item['owner_id'] not in allowed:
            item.update(owner_id=None, reason=item['reason'] + ' · 请先核对执行人的资料权限')
    names = {u.id: u.display_name or u.username for u in users}
    for item in impacts:
        item['owner'] = names.get(item['owner_id'], '暂不可分派')


def _baseline(p: dict, story: dict, row: reviews.ReviewRound | None, versions: list,
              tasks: list, version: dict) -> str:
    # Match the light inbox against immutable IDs and update stamps, never against private excerpts.
    # A task's execution may progress while a recheck is open. Reassignment invalidates the handoff.
    fields = ('title', 'description', 'criteria', 'module', 'ui', 'prd', 'prototype', 'design',
              'iteration_id', 'changes', 'linked_request_ids')
    assignments = [(i['key'], i['owner_id']) for i in _impacts(p, story, tasks, version, False)]
    return _hash({k: story.get(k) for k in fields}, row.id if row else None, row.status if row else None,
                 versions, version.get('id'), version.get('date'), assignments)


def _history(db: Session, user: User, p: dict, sid: int, baseline: str, closed: bool,
             impacts: list) -> list:
    """A new round may have different visibility. Authorize old notes against the original round."""
    batches = (db.query(Recheck).filter_by(project_id=p['id'], story_id=sid)
               .order_by(Recheck.id.desc()).all())
    if not batches:
        return []
    ids = {r.round_id for r in batches if r.round_id}
    if ids:
        rows = reviews._rounds(db, p['id'], access_only=True).filter_by(story_id=sid).filter(
            reviews.ReviewRound.round_id.in_(ids)).all()
        visible = reviews._visible(db, user, p, rows)
        allowed = {r.round_id for r in rows if r.id in visible}
        batches = [r for r in batches if not r.round_id or r.round_id in allowed]
    items = db.query(RecheckItem).filter(RecheckItem.request_id.in_([r.id for r in batches])).order_by(
        RecheckItem.id).all()
    names = collaboration._names(db, {r.creator_id for r in batches} | {i.owner_id for i in items})
    history = {r.id: dict(id=r.id, created_at=r.created_at, creator=names.get(r.creator_id, '原发起人'),
                          note=r.note, stale=closed or r.baseline != baseline, items=[]) for r in batches}
    owners = {i['key']: i['owner_id'] for i in impacts}
    for item in items:
        batch = history[item.request_id]
        active = not batch['stale'] and owners.get(item.key) == item.owner_id
        status = '已复核' if item.replied_at else ('待复核' if active else '已失效')
        batch['items'].append(dict(key=item.key, role=item.role, owner=names.get(item.owner_id, '原执行人'),
                                   status=status, result=item.result, replied_at=item.replied_at,
                                   can_reply=status == '待复核' and item.owner_id == user.id))
    return list(history.values())


def _fresh(expected: str, current: str) -> None:
    if expected != current:
        raise HTTPException(409, '需求、资料或复核记录已更新，请刷新后重新核对')


def _write(db: Session, user: User, report: dict, command: dict, baseline: str) -> None:
    pid, sid = report['project_id'], report['story_id']
    at = now().strftime('%Y-%m-%d %H:%M:%S')
    rd.require_access(not report['restricted'])
    _fresh(command['revision'], report['revision'])
    if 'keys' in command:
        rd.require_access(report['can_request'])
        keys = command['keys']
        offered = {i['key']: i for i in report['impacts'] if i['owner_id']}
        rd.check(len(keys) == len(set(keys)) and set(keys) <= set(offered), '请选择实际可复核的岗位，勿重复选择')
        open_keys = {i['key'] for batch in report['history'] for i in batch['items'] if i['status'] == '待复核'}
        if open_keys.intersection(keys):
            raise HTTPException(409, '所选事项已有待复核请求，请先查看原记录')
        batch = Recheck(project_id=pid, story_id=sid, round_id=report['round_id'] or 0, baseline=baseline,
                        creator_id=user.id, created_at=at, note=command['note'])
        db.add(batch)
        db.flush()
        for key in keys:
            db.add(RecheckItem(request_id=batch.id, key=key, role=offered[key]['role'],
                               owner_id=offered[key]['owner_id']))
        action = '发起需求复核'
    else:
        batch = next((r for r in report['history'] if r['id'] == command['id']), None)
        rd.require_access(batch)
        item = db.query(RecheckItem).filter_by(request_id=batch['id'], key=command['key']).first()
        rd.require_access(item and item.owner_id == user.id)
        if not any(i['key'] == item.key and i['can_reply'] for i in batch['items']):
            raise HTTPException(409, '此项已完成或复核依据已变化')
        item.result, item.replied_at = command['result'], at
        action = '回复需求复核'
    record(db, user.username, action, f'{pid}/{sid}')
    db.flush()


def inspect(db: Session, user: User, project_id: int, story_id: int, *, command: dict | None = None,
            model_revision: str | None = None) -> dict:
    project = collaboration._project(db, project_id, user, lock=command is not None)
    p = project.data()
    story = reviews._story(db, project_id, story_id)
    rid = story.get('review_round_id') or None
    row = None
    if rid:
        row = reviews._rounds(db, project_id).filter_by(story_id=story_id, round_id=rid).first()
    restricted = bool(rid and (not row or row.id not in reviews._visible(db, user, p, [row])))
    snapshot = _snapshot(story, row, restricted)
    docs, texts, versions = [], [], []
    if row and not restricted:
        docs, texts, versions = evidence.compare(db, row, command is not None)
    tasks, bugs, version = _linked(db, project_id, story_id, story)
    ui = bool(story.get('ui') or snapshot['design_titles'] or any(d['design_changes'] for d in docs))
    impacts = _impacts(p, story, tasks, version, ui)
    baseline = _baseline(p, story, row, versions, tasks, version)
    closed = p.get('project_status') == '已关闭' or story['status'] in ('已验收', '已发布')
    if restricted:
        impacts = []
    else:
        _eligible(db, p, impacts, row)
    history = [] if restricted else _history(db, user, p, story_id, baseline, closed, impacts)
    revision = _hash(project_id, story_id, project.revision, baseline,
                     [(h['id'], [i['replied_at'] for i in h['items']]) for h in history])
    can_model = not restricted and bool(texts or snapshot['prd']) and (
        user.role == 'admin' or bool(set(roles(db, user)).intersection(('QA', 'PM'))))
    source = '\n'.join([story['title'], story.get('description', ''), story.get('criteria', ''), snapshot['prd'], *texts])
    if model_revision is not None:
        rd.require_access(can_model)
        _fresh(model_revision, revision)
        return dict(source=source, revision=revision)
    hint = ''
    if restricted:
        hint = '请核对当前评审资料的访问权限'
    elif closed:
        hint = '项目已关闭或需求已验收、发布，当前仅可查看'
    elif user.role != 'admin' and not {'产品', '研发负责人', '项目管理员'}.intersection(p['roles'].get(str(user.id), [])):
        hint = '请由产品、研发负责人、项目管理员或平台管理员发起'
    elif not any(i['owner_id'] for i in impacts):
        hint = '暂无可复核的执行人'
    report = dict(project_id=project_id, story_id=story_id, title=story['title'], status=story['status'],
                  revision=revision, round_id=rid, restricted=restricted, snapshot=snapshot, documents=docs,
                  impacts=impacts, history=history, can_request=not hint, request_hint=hint, can_model=can_model)
    binding = command if command and 'ordinals' in command else None
    rows = proof.attach(db, user, p, story, tasks, report, binding, now().isoformat())
    if binding:
        refresh_decided(db, project)
        return inspect(db, user, project_id, story_id)
    if command:
        _write(db, user, report, command, baseline)
        return inspect(db, user, project_id, story_id)
    findings = evidence.checks(story, snapshot, docs, source, restricted, bugs)
    qa = not restricted and rd.can_qa(db, user)
    criteria, clipped, cases = evidence.criteria(db, story, tasks, bugs, qa)
    if qa and row and row.status == '已通过':
        _analysis(db, user, row, snapshot, rows)
    for i, criterion in enumerate(rows):
        if not qa:
            criterion.pop('proof', None)
        if i >= len(criteria):
            criteria.append(dict(status='未匹配候选', evidence=[]))
        criteria[i].update(criterion)
    evidence.relate_changes(impacts, docs, tasks, cases)
    if clipped:
        findings.append(dict(level='建议', title='验收证据预览有省略',
                             detail='仅前 80 条标准匹配候选，匹配前 2000 条计划用例，每条显示 8 项依据，请在原记录核对。'))
    return dict(report, criteria=criteria, findings=findings)


def model_review(db: Session, user: User, project_id: int, story_id: int, revision: str) -> dict:
    source = inspect(db, user, project_id, story_id, model_revision=revision)['source']
    uid, actor = user.id, user.username
    db.rollback()  # Do not hold a connection during model I/O.
    result = evidence.ai_check(actor, source)
    fresh = db.get(User, uid, populate_existing=True)
    rd.require_access(fresh)
    inspect(db, fresh, project_id, story_id, model_revision=revision)
    return result


def mine(db: Session, user: User) -> dict:
    """Only load the IDs/metadata needed to verify a pending assignment, in batches."""
    waiting = (db.query(RecheckItem.key, RecheckItem.role, Recheck.project_id, Recheck.story_id,
                        Recheck.round_id, Recheck.created_at, Recheck.baseline)
               .join(Recheck, RecheckItem.request_id == Recheck.id)
               .filter(RecheckItem.owner_id == user.id, RecheckItem.replied_at == '')
               .order_by(RecheckItem.id.desc()).all())
    if not waiting:
        return dict(items=[])
    project_ids = {w.project_id for w in waiting}
    projects = {p.id: p.data() for p in db.query(rd.Project).filter(rd.Project.id.in_(project_ids))
                if p.settings['roles'].get(str(user.id)) and p.settings.get('project_status') != '已关闭'}
    story_ids = {w.story_id for w in waiting if w.project_id in projects}
    if not story_ids:
        return dict(items=[])
    e = rd.Entry
    entries = db.query(e).filter(e.project_id.in_(projects))
    stories = {r.id: (r.project_id, r.fields) for r in entries.filter(e.kind == 'stories', e.id.in_(story_ids))
               if r.fields.get('status') not in ('已验收', '已发布')}
    tasks = defaultdict(list)
    for r in entries.filter(e.kind == 'tasks', e.fields['story_id'].as_integer().in_(stories)).order_by(e.id):
        tasks[r.project_id, r.fields['story_id']].append(dict(r.fields, id=r.id))
    sprints = {s.get('iteration_id') for pid, s in stories.values()}
    bindings = {(r.project_id, r.id): r.fields['version_id'] for r in
                entries.filter(e.kind == 'iterations', e.id.in_(sprints)) if r.fields.get('version_id')}
    versions = {(r.project_id, r.id): dict(r.fields, id=r.id) for r in
                entries.filter(e.kind == 'versions', e.id.in_(set(bindings.values())))}
    rr = reviews.ReviewRound
    rounds = {(r.project_id, r.story_id, r.round_id): r for r in db.query(rr)
              .filter(rr.story_id.in_(stories), rr.project_id.in_(projects))
              .options(defer(rr.material), selectinload(rr.documents).defer(reviews.ReviewDocument.snapshot))
              if stories[r.story_id][1].get('review_round_id') == r.round_id}
    allowed = reviews._visible_rounds(db, user, projects, list(rounds.values())) if rounds else {}
    rev = FeaturePrdRevision
    ids = {fid for features in allowed.values() for fid in features}
    latest = dict(db.query(rev.feature_id, func.max(rev.id)).filter(rev.feature_id.in_(ids))
                  .group_by(rev.feature_id).all()) if ids else {}
    active = {}
    for sid, (pid, story) in stories.items():
        rid = story.get('review_round_id') or 0
        row = rounds.get((pid, sid, rid))
        if rid and (not row or row.id not in allowed):
            continue
        stamps = [(d.feature_id, d.revision_id, latest.get(d.feature_id),
                   allowed[row.id][d.feature_id].updated_at.isoformat()) for d in row.documents] if row else []
        version = versions.get((pid, bindings.get((pid, story.get('iteration_id')))), {})
        active[pid, sid, rid] = _baseline(projects[pid], story, row, stamps, tasks[pid, sid], version)
    return dict(items=[dict(project_id=w.project_id, story_id=w.story_id, title=stories[w.story_id][1]['title'],
                            role=w.role, key=w.key, created_at=w.created_at)
                       for w in waiting if active.get((w.project_id, w.story_id, w.round_id)) == w.baseline])
