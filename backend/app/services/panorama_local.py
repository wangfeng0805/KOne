"""Read local delivery records in batches, reusing the review and QA visibility rules."""
from collections import defaultdict

from sqlalchemy.orm import defer, selectinload

from ..models import DraftReceipt, FeaturePrdRevision, GenerationJob, TestCase, TestPlan, TestPlanCase
from . import delivery as rd, delivery_review as review, desk_delivery as desk, panorama_external as external
from .delivery_analysis import ReviewJob


def _documents(item, material):
    for key, kind, title in [('prd','PRD','需求文档'), ('design','设计文档','技术设计'),
                             ('prototype','设计文档','原型')]:
        text = (material.get(key) or '').strip()
        if not text:
            continue
        url = external._url(text)
        if '://' in text and not url and not any(c.isspace() for c in text):
            continue
        item['documents'][url or key] = dict(kind=kind, title=title, url=url, text='' if url else text)


def _reviews(db, user, teams, records, library_id, can_qa, detail_id):
    """Only authorized frozen revisions, never the editor's latest working copy."""
    ids = [sid for sid, rec in records.items() if rec['fields'].get('review_round_id')]
    if not ids:
        return
    rr, doc = review.ReviewRound, review.ReviewDocument
    rounds = (db.query(rr).filter(rr.story_id.in_(ids), rr.project_id.in_(teams))
              .options(defer(rr.material), selectinload(rr.documents).defer(doc.snapshot)).all())
    rounds = [r for r in rounds if records[r.story_id]['project_id'] == r.project_id
              and (not library_id or r.library_id == library_id)]
    allowed = review._visible_rounds(db, user, teams, rounds)
    current = {r.id:r.story_id for r in rounds if r.id in allowed and
               records[r.story_id]['fields']['review_round_id'] == r.round_id}
    if current:
        for rid, material in db.query(rr.id, rr.material).filter(rr.id.in_(current)):
            _documents(records[current[rid]], material)
        bodies = {}
        if detail_id in current.values():
            rev = FeaturePrdRevision
            bodies = {(fid, revision):text for fid, revision, text in
                      db.query(rev.feature_id, rev.id, rev.current_prd)
                      .join(doc, (doc.revision_id==rev.id) & (doc.feature_id==rev.feature_id))
                      .filter(doc.review_id.in_([rid for rid, sid in current.items() if sid == detail_id]))}
        for rid, fid, revision, name, designs in db.query(
            doc.review_id, doc.feature_id, doc.revision_id, doc.snapshot['name'].as_string(),
            doc.snapshot['designs']).filter(doc.review_id.in_(current)):
            docs = records[current[rid]]['documents']
            docs[fid] = dict(kind='PRD', title=f'{name} · 修订 {revision}', url='',
                             text=bodies.get((fid, revision), ''))
            for i, design in enumerate(designs or []):
                title = design.get('title') or design.get('name') or f'{name} · 设计稿 {i+1}'
                url = external._url(design.get('source_url')) or external._url(design.get('url'))
                docs[url or (fid,i)] = dict(kind='设计文档', title=title, url=url)

    # A job is private even when its approved source and the project are shared.
    if not can_qa or not allowed:
        return
    visible = {r.id:r for r in rounds if r.id in allowed and r.status=='已通过'}
    j = GenerationJob
    for rid, jid, status, updated, ref in (db.query(ReviewJob.review_id, j.id, j.status, j.updated_at,
                                                       j.state['delivery_review'])
            .join(j, ReviewJob.job_id==j.id)
            .filter(ReviewJob.actor_id==user.id, ReviewJob.review_id.in_(visible),
                    j.owner==user.username, j.state['library_id'].as_integer()==library_id)
            .order_by(j.updated_at.desc(), j.id.desc())):
        reviewed = visible[rid]
        if ref != dict(project_id=reviewed.project_id, story_id=reviewed.story_id, round_id=reviewed.round_id):
            continue
        records[reviewed.story_id]['jobs'].append(dict(id=jid,status=status,updated_at=updated))


def _cases(db, records, library_id):
    plans = defaultdict(list)
    jobs = {}
    for item in records.values():
        if pid := item['fields'].get('plan_id') or item.get('tracking_plan_id'):
            plans[pid].append(item)
        for job in item['jobs']:
            jobs[job['id']] = item
    tc, pc = TestCase, TestPlanCase
    visible = (tc.library_id==library_id, tc.status.notin_(['deleted','deprecated']))
    if plans:
        rows = (db.query(pc.plan_id, tc.id, tc.title, tc.revision)
                .join(tc, tc.id==pc.case_id).join(TestPlan, TestPlan.id==pc.plan_id)
                .filter(*visible, pc.plan_id.in_(plans), TestPlan.library_id==library_id,
                        TestPlan.status.in_(['active','completed'])))
        for pid, cid, title, rev in rows:
            for item in plans[pid]:
                item['cases'][cid] = dict(id=cid,title=title,revision=rev)
    if jobs:
        rows = (db.query(DraftReceipt.job_id, tc.id, tc.title, tc.revision)
                .join(tc,tc.id==DraftReceipt.case_id).filter(*visible,DraftReceipt.job_id.in_(jobs)))
        for jid, cid, title, rev in rows:
            jobs[jid]['cases'][cid] = dict(id=cid,title=title,revision=rev)


def rows(db, user, teams, library_id, can_qa, detail_id=0):
    if not teams:
        return {}
    by_team = defaultdict(lambda: defaultdict(dict))
    entry = rd.Entry
    kinds = ('requests','stories','iterations','versions','tasks','bugs')
    for row in db.query(entry).filter(entry.project_id.in_(teams),entry.kind.in_(kinds)):
        by_team[row.project_id][row.kind][row.id] = row.fields

    records = {}
    for pid, data in by_team.items():
        p = teams[pid]
        for key, kind in [('requests','UR'),('stories','SR')]:
            for eid, fields in data[key].items():
                status = fields.get('status','')
                own = fields.get('assignee') == user.id
                mine = own or user.id in (fields.get('creator'),fields.get('reporter'))
                final = status in ('已发布','已拒绝','已关闭','已取消','已拆分')
                item = dict(id=eid, project_id=pid, project=desk._team_name(p), product=p['product'],
                            key=f'{key}:{pid}:{eid}', kind=kind, fields=fields, status=status,
                            title=fields.get('title') or '未命名需求', updated=fields.get('updated') or '',
                            children=[], releases={}, documents={}, jobs=[], cases={},
                            mine=mine, pending=own and not final, released=status=='已发布',
                            active=not final and status not in ('草稿','待认领','待评估','待讨论'))
                records[eid] = item
                if kind=='UR':
                    continue
                if not fields.get('review_round_id'):
                    _documents(item, fields)
                parents = {fields.get('request_id'), *(fields.get('linked_request_ids') or [])}
                for parent in parents:
                    if parent in data['requests']:
                        records[parent]['children'].append(eid)
                sprint = data['iterations'].get(fields.get('iteration_id'), {})
                vid = sprint.get('version_id')
                if version := data['versions'].get(vid):
                    item['releases'][vid] = dict(title=version['title'], status=version['status'],
                                                 date=(version.get('done_at') or version.get('date') or '')[:10])
                    if version['status']=='已发布':
                        item.update(released=True, active=False, pending=False)
        for key in ('tasks','bugs'):
            for work in data[key].values():
                sid = work.get('story_id')
                if sid not in data['stories']:
                    continue
                if key=='tasks' and work.get('type')=='测试':
                    records[sid]['tracking_plan_id'] = work.get('tracking_plan_id')
                if work.get('assignee')==user.id:
                    records[sid]['mine'] = True
                    if work.get('status') not in ('已完成','已取消','已关闭'):
                        records[sid]['pending'] = True

    _reviews(db, user, teams, records, library_id, can_qa, detail_id)
    if can_qa:
        _cases(db, {sid:r for sid,r in records.items()
                    if teams[r['project_id']]['library_id'] in (0,library_id)}, library_id)
    for rec in records.values():
        if rec['jobs']:
            statuses = {j['status'] for j in rec['jobs']}
            rec['mine'] = True
            rec['active'] |= not statuses.isdisjoint(external.RUNNING)
            rec['pending'] |= not statuses.isdisjoint(external.PENDING)
            rec['updated'] = max(rec['updated'], rec['jobs'][0]['updated_at'].isoformat())
    for rec in records.values():
        if rec['children']:
            children = [records[sid] for sid in sorted(rec['children'])]
            for child in children:
                rec['releases'].update(child['releases'])
            rec['released'] = all(c['released'] for c in children)
            rec['active'] = any(c['active'] for c in children)
    return records
