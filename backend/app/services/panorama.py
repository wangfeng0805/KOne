"""Permission-first union of the delivery ledger and a single QA library."""
import re
import unicodedata

from fastapi import HTTPException
from sqlalchemy import ForeignKey, String, UniqueConstraint
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, mapped_column

from ..db import Base
from ..models import Library
from . import delivery as rd, desk_delivery as desk, panorama_external as external, panorama_local as local
from .audit import record


class PanoramaLink(Base):
    """Only explicit, shared, same-type links. Never store private analysis IDs here."""
    __tablename__ = 'home_panorama_links'
    __table_args__ = (UniqueConstraint('library_id','external_key'),)
    library_id: Mapped[int] = mapped_column(ForeignKey('libraries.id', ondelete='CASCADE'), primary_key=True)
    entry_id: Mapped[int] = mapped_column(ForeignKey('rd_entries.id', ondelete='CASCADE'), primary_key=True)
    external_key: Mapped[str] = mapped_column(String(600))


def _qa(db, user, library_id):
    return bool(library_id and rd.can_qa(db,user) and db.get(Library,library_id))


def teams_for(db, user):
    """Follow the same nonempty-role requirement as the review reader."""
    return [p for p in desk.projects(db, user) if user.role=='admin' or p['roles'].get(str(user.id))]


def _within(p, library_id):
    return p['library_id'] in (0,library_id)


def _manager(user, p, library_id):
    roles = p['roles'].get(str(user.id), [])
    return (_within(p, library_id) and user.id != p.get('shared') and '公共账号' not in roles
            and (user.role=='admin' or bool({'产品','项目管理员'}.intersection(roles))))


def _local(db, user, key, lock=False):
    match = re.fullmatch(r'(stories|requests):([1-9][0-9]{0,9}):([1-9][0-9]{0,9})',key)
    if not match or max(int(match[2]), int(match[3])) >= 2**31:
        raise HTTPException(404,'需求不存在或无权查看。')
    pid, eid = int(match[2]), int(match[3])
    team = db.query(rd.Project).filter_by(id=pid)
    entry = db.query(rd.Entry).filter_by(project_id=pid, id=eid, kind=match[1])
    if lock:
        team, entry = team.with_for_update(), entry.with_for_update()
    project = team.first()
    rd.require_access(project and (user.role=='admin' or project.settings['roles'].get(str(user.id))))
    row = entry.first()
    if not row:
        raise HTTPException(404,'该需求不在当前团队中。')
    return project.data(), row


def _eligible(row, kind):
    return bool(row and row['shared'] and row['kind']==kind and row['key'].startswith('req:'))


def _status(row):
    return ' · '.join(dict.fromkeys(filter(None,[row.get('story_status'),row.get('stage')])))


def _item(rec, other):
    """Public allowlist. Never pass through a source object or private relation metadata."""
    other = other or {}
    updated = other['updated_at'].isoformat() if other else ''
    state = _status(other)
    progress = ''
    if other.get('task_count'):
        progress = f"任务 {other['done_count']}/{other['task_count']}"
    if other.get('released'):
        progress = '已发布'
    if rec:
        result = {k:rec[k] for k in ('key','id','kind','project_id','project','product','title','status')}
        updated = max(updated,rec['updated'].replace(' ','T'))
        modules = rec['fields'].get('module') or ''
        versions = list(rec['releases'].values())
        if versions:
            progress = '、'.join(f"{v['title']} {v['status']}" for v in versions)
        elif other.get('released'):
            progress = '禅道已发布'
        local_docs = rec['documents']
        cases = len(set(rec['cases']).union(other.get('_case_ids',[])))
        docs = len(local_docs) + other.get('doc_count',0) - len(set(local_docs).intersection(other.get('_doc_urls',[])))
        jobs = len(rec['jobs']) + other.get('job_count',0)
        source = 'linked' if other else 'local'
    else:
        result = {k:other[k] for k in ('key','kind','project','product')}
        result.update(id=0, project_id=0, title=other['title'] or ('需求 #'+other['external'] if
                      other['external'] else '未命名分析'), status=state or other.get('analysis') or '')
        modules = ''
        source = 'zentao' if other['external'] else 'ai'
        jobs, cases, docs = (other[k+'_count'] for k in ('job','case','doc'))
    flags = {flag:bool((rec or {}).get(flag) or other.get(flag))
             for flag in ('mine','pending','active','released')}
    return dict(result, **flags, source=source, updated=updated, external=other.get('external',''),
                external_title=other.get('title',''), external_status=state, detail=modules,
                external_released=other.get('released',False), local_released=bool(rec and rec['released']),
                release=progress, job_count=jobs, case_count=cases, doc_count=docs)


def _page(items, q, offset, source='all'):
    text = unicodedata.normalize('NFKC',q).strip().casefold()
    if text:
        ref = re.fullmatch(r'(?:(ur|sr)[- _]*)?#?\s*([0-9]+)',text)
        def matches(r):
            code = r['external'].casefold()
            if ref:
                kind, n = ref.groups()
                if kind and kind != r['kind'].casefold():
                    return False
                local_match = source != 'zentao' and r['id'] and str(r['id']) == n
                tracker_match = source != 'local' and (code == n or re.fullmatch(r'(?:ur|sr)[- _]*'+n,code))
                return local_match or tracker_match
            return (source!='local' and code == text) or any(text in unicodedata.normalize('NFKC',r[k]).casefold()
                                       for k in ('title','external_title'))
        items = [r for r in items if matches(r)]
    items.sort(key=lambda r:(r['updated'],r['id'],r['key']),reverse=True)
    return dict(total=len(items),items=items[offset:offset+30])


def catalog(db,user,library_id,project_id=0,q='',offset=0,quick='all',source='all',kind='all'):
    teams = {p['id']:p for p in teams_for(db,user)}
    if project_id:
        rd.require_access(project_id in teams)
    scope = {project_id:teams[project_id]} if project_id else teams
    can_qa = _qa(db,user,library_id)
    # With a local/team filter we need the QA pool only when there is a join to resolve.
    records = {} if source=='ai' else local.rows(db,user,scope,library_id,can_qa)
    links = []
    if can_qa and records:
        links = (db.query(PanoramaLink).filter_by(library_id=library_id)
                 .filter(PanoramaLink.entry_id.in_(records)).all())
    need_pool = links or (not project_id and source not in ('local','linked'))
    pool = external.rows(db,user,library_id) if can_qa and need_pool else {}
    joined = {}
    for link in links:
        rec = records[link.entry_id]
        if (_within(scope[rec['project_id']],library_id) and
                _eligible(pool.get(link.external_key),rec['kind'])):
            joined[rec['id']] = pool.pop(link.external_key)
    items = [_item(rec, joined.get(eid)) for eid,rec in records.items()]
    if not project_id and source not in ('local','linked'):
        items.extend(_item(None,row) for row in pool.values())
    matches = [r for r in items if (quick=='all' or r[quick]) and (kind=='all' or r['kind']==kind)
               and (source in ('all',r['source']) or r['source']=='linked' and source in ('local','zentao'))]
    return dict(_page(matches,q,offset,source),can_qa=can_qa,
                teams=[dict(id=pid,name=desk._team_name(p)) for pid,p in teams.items()])


def detail(db,user,library_id,key):
    can_qa = _qa(db,user,library_id)
    other = rec = link = None
    children, can_link = [], False
    if key.startswith(('req:','job:')):
        if can_qa:
            other = external.rows(db,user,library_id,key).get(key)
        if not other:
            raise HTTPException(404,'需求不存在或无权查看。')
        # A shared source never proves access to the linked team.
        team_ids = [p['id'] for p in teams_for(db,user) if _within(p,library_id)]
        linked = (db.query(rd.Entry).join(PanoramaLink,PanoramaLink.entry_id==rd.Entry.id)
                  .filter(PanoramaLink.library_id==library_id, PanoramaLink.external_key==key,
                          rd.Entry.project_id.in_(team_ids)).first())
        if linked and _eligible(other,'SR' if linked.kind=='stories' else 'UR'):
            key = f'{linked.kind}:{linked.project_id}:{linked.id}'
    if not other or key.startswith(('requests:','stories:')):
        p, entry = _local(db,user,key)
        records = local.rows(db,user,{p['id']:p},library_id,can_qa,entry.id)
        rec = records[entry.id]
        if can_qa and _within(p,library_id):
            can_link = _manager(user,p,library_id)
            link = db.get(PanoramaLink,(library_id,entry.id))
            if link and not other:
                candidate = external.rows(db,user,library_id,link.external_key).get(link.external_key)
                if _eligible(candidate,rec['kind']):
                    other = candidate
        children = [_item(records[eid],None) for eid in sorted(rec['children'])]
    row = _item(rec,other)
    other, rec = other or {}, rec or {}
    cases = {case['id']:case for case in other.get('cases',[])}
    cases.update(rec.get('cases',{}))
    docs = rec.get('documents',{})
    documents = list(docs.values()) + [d for d in other.get('documents',[]) if not d['url'] or d['url'] not in docs]
    jobs = rec.get('jobs',[]) + other.get('jobs',[])
    fields = rec.get('fields',{})
    description = fields.get('description','') if rec else other.get('description','')
    acceptance = (fields.get('criteria') or fields.get('expected','')) if rec else other.get('acceptance','')
    return dict(item=row, can_qa=can_qa,can_link=can_link,children=children,
                link_key=link.external_key if link and (other or can_link) else '',
                stale_link=bool(link and can_link and not other),
                external_title=other.get('title',''),story_url=other.get('story_url',''),
                description=description, acceptance=acceptance,
                external_description=other.get('description','') if description!=other.get('description') else '',
                external_acceptance=other.get('acceptance','') if acceptance!=other.get('acceptance') else '',
                documents=documents,cases=list(cases.values()),jobs=jobs,tasks=other.get('tasks',[]),
                releases=list(rec.get('releases',{}).values()))


def candidates(db,user,library_id,key,q,offset):
    p,entry = _local(db,user,key)
    rd.require_access(_manager(user,p,library_id) and _qa(db,user,library_id))
    kind = 'SR' if entry.kind=='stories' else 'UR'
    pool = external.rows(db,user,library_id)
    return _page([_item(None,row) for row in pool.values() if _eligible(row,kind)],q,offset)


def change(db,user,body):
    lid = body.library_id
    p,entry = _local(db,user,body.key,lock=True)
    rd.require_access(_manager(user,p,lid) and _qa(db,user,lid))
    prior = db.get(PanoramaLink,(lid,entry.id))
    conflict = HTTPException(409,'关联已变更或目标已被关联，请刷新后重新选择。')
    if body.action=='unlink':
        if not prior or prior.external_key != body.external_key:
            raise conflict
        db.delete(prior)
    else:
        if prior:
            raise conflict
        row = external.rows(db,user,lid,body.external_key).get(body.external_key)
        rd.check(_eligible(row,'SR' if entry.kind=='stories' else 'UR'),'请选择当前库中可见的同类共享需求。')
        db.add(PanoramaLink(library_id=lid,entry_id=entry.id,external_key=body.external_key))
    record(db,user.username,'关联需求' if body.action=='link' else '解除需求关联',body.key,
           f'库 #{lid} · {body.external_key}')
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise conflict from None
    return dict(ok=True)
