"""Manual delegation of a Story, with no real ZenTao or model traffic."""
from uuid import uuid4

import pytest

from test_core import client
from test_jobs import turn
from app.api import chat
from app.agent import loop
from app.config import settings
from app.db import SessionLocal
from app.models import User, DraftReceipt
from app.services import coverage, jobs, required_coverage
from app.services.auth import create_token
from app.ai_platform.records import Profile
from app.services.zentao import ZentaoClient, ZentaoError

URL = '/api/zentao/delegate'


@pytest.fixture
def queue(monkeypatch):
    pending = []
    monkeypatch.setattr(settings, 'ZENTAO_BASE_URL', 'https://test.chandao.net/')
    monkeypatch.setattr(settings, 'ZENTAO_ACCOUNT', 'fixture')
    monkeypatch.setattr(settings, 'ZENTAO_PASSWORD', 'fixture')
    monkeypatch.setattr(ZentaoClient, 'login', lambda self: None)
    monkeypatch.setattr(ZentaoClient, 'get_story', lambda self, sid, eid: self._story_out(
        dict(id=sid, title='查看场次', spec='展示可用场次', verify='展示可用场次'), '场次管理', '', []))
    monkeypatch.setattr(chat.workers, 'submit', lambda fn, *args: pending.append(lambda: fn(*args)))
    def extract(db, user, library_id, ids, confirmed, message, **kw):
        docs = kw.get('documents') or coverage.collect_sources(db, user, ids, confirmed, message)
        rows = []
        for sid, (title, body) in docs.items():
            if not body:
                continue
            quotes = [text for text in ('展示可用场次', '查看场地') if text in body]
            for quote in quotes or [body.splitlines()[0]]:
                start = required_coverage.quote_start(body, quote)
                point = '核对已选答案' + body.rsplit('：', 1)[-1] if title.startswith('确认卡') else quote
                rows.append(dict(point=point, source=title, dimension='功能', action='新增', selected=True,
                                 _citation=[sid, start, start + len(quote)]))
        return rows
    monkeypatch.setattr(jobs, 'build_coverage', extract)
    def fake(*args, **kwargs):
        if kwargs['card_action']['type']=='confirm_generation':
            yield dict(type='card', card=dict(type='case_drafts',items=[
                dict(title='检查场次',steps=[dict(step='查询',expected='显示可用场次')],point_ids=['T01','T02'])]))
    monkeypatch.setattr(loop, 'run_chat', fake)
    return pending


def assign(client, **kwargs):
    params = dict(url='4482', request_id=uuid4().hex, library_id=1, sources=[], include_tasks=True, note='检查查询')
    params.update(kwargs)
    response = client.post(URL, json=params)
    assert response.status_code == 202, response.text
    return response.json()['job_id']


def detail(client, key):
    return client.get('/api/jobs/'+key).json()


def report(client):
    return client.get('/api/platform/work-report').json()['delegated']


def test_independent_requests_pause_at_review(client,queue):
    before = report(client)
    old = client.get('/api/insights/efficiency').json()['current']
    key = uuid4().hex
    first = assign(client, request_id=key)
    assert assign(client, request_id=key)==first
    assert client.post(URL,json=dict(url='777', request_id=key)).status_code==409
    second = assign(client)
    assert first != second and len(queue)==2
    assert {first,second} <= {j["id"] for j in client.get("/api/jobs").json() if j["delegated"]}
    assert {first,second} <= {j['id'] for j in report(client)['running']}
    assert client.get('/api/jobs/'+first+'/deletion').status_code==409
    queue.pop()()
    assert detail(client,first)['status']=='reading'
    queue.pop()()
    for jid in [first, second]:
        data = detail(client,jid)
        assert data['status']=='drafts', data
        assert data['delegation']['employee']=='kasiqa'
        assert [c['type'] for m in data['messages'] for c in m['cards'] if c['type']!='references']==[
            'zentao_story','decision_card','coverage','case_drafts']
        with SessionLocal() as db:
            assert not db.query(DraftReceipt).filter_by(job_id=jid).count()
    after = report(client)
    current = client.get('/api/insights/efficiency').json()['current']
    assert current['autonomous']==old['autonomous']+2
    assert current['auto_points']==old['auto_points']+2
    for field in ('reviews','analyses','generated'):
        assert after[field]==before[field]+2


def test_read_retry_and_permissions(client,queue,monkeypatch):
    with SessionLocal() as db:
        other=User(username='only_p_delegated',password_hash='unused')
        db.add(other)
        db.flush()
        db.add(Profile(user_id=other.id,jobs=['PM']))
        db.commit()
        auth={'Authorization':'Bearer '+create_token(other)}
    assert client.post(URL,json=dict(request_id=uuid4().hex,url='4482'),headers=auth).status_code==403
    for attrs in [dict(sources=['code']),dict(url='BUG-2'),dict(library_id=999999),dict(owner='other')]:
        assert client.post(URL,json=dict({'url':'4482','request_id':uuid4().hex},**attrs)).status_code in (400,404,422)
    assert not queue
    key=assign(client)
    with monkeypatch.context() as mock:
        def fail(*a):
            raise ZentaoError('unavailable')
        mock.setattr(ZentaoClient,'get_story',fail)
        queue.pop()()
    row=next(t for t in report(client)['tasks'] if t['id']==key)
    assert row['retry_read'] and row['reason']
    url=URL+'/'+key+'/retry'
    assert client.post(url,headers=auth).status_code==403
    assert client.post(url).status_code==202
    assert client.post(url).status_code==409
    queue.pop()()
    assert detail(client,key)['status']=='drafts'


def test_approval_then_continue(client,queue,monkeypatch):
    old = client.get('/api/insights/efficiency').json()['current']
    original=loop.run_chat
    def ask(*args,**kw):
        if kw['card_action']['type']=='analyze':
            assert not kw['card_action']['_database']
            yield dict(type='card',card=dict(type='decision_card',hierarchy={'product':'场次'},meta={},
                     questions=[dict(id='q',question='包含失效场次吗？',options=['是','否'])]))
        else:
            yield from original(*args,**kw)
    monkeypatch.setattr(loop,'run_chat',ask)
    key=assign(client)
    queue.pop()()
    assert detail(client,key)['status']=='decision'
    monkeypatch.setattr(chat.workers,'submit',lambda fn,*args:fn(*args))
    _,cards=turn(client,job_id=key,card_action=dict(type='confirm_generation',
        answers=[dict(id='q',question='包含失效场次吗？',answer='否')]))
    assert detail(client,key)['status']=='drafts'
    assert any(c['type']=='case_drafts' for c in cards)
    assert any(c['type']=='coverage' and c['_submitted'] for c in cards)
    current = client.get('/api/insights/efficiency').json()['current']
    assert current['assisted']==old['assisted']+1
    assert current['pending_questions']==old['pending_questions']+1


@pytest.mark.parametrize('change',[dict(unclear=True),dict(action='复用',selected=False),dict(action='待确认')])
def test_ambiguous_points_do_not_auto_confirm(client,queue,monkeypatch,change):
    original=jobs.build_coverage
    monkeypatch.setattr(jobs,'build_coverage',lambda *a,**kw:[dict(original(*a, **kw)[0],**change)])
    key=assign(client)
    queue.pop()()
    assert detail(client,key)['status']=='coverage'
    assert any(t['id']==key for t in report(client)['tasks'])


def test_task_consent_and_attachment_pause(client,queue,monkeypatch):
    reads=[]
    monkeypatch.setattr(ZentaoClient,'get_story',lambda self,sid,eid:self._story_out(
        dict(id=sid,title='查看场次',spec='展示可用场次',files=[dict(id=45,title='说明.pdf',size=123)]),
        '场次','',[dict(id=88,name='前端')]))
    def read(self,tid):
        reads.append(tid)
        return dict(id=tid,name='前端',desc='显示数据')
    monkeypatch.setattr(ZentaoClient,'get_task',read)
    for include in [False,True]:
        key=assign(client,include_tasks=include)
        queue.pop()()
        assert detail(client,key)['status']=='tasks'
        assert reads==([88] if include else [])
        assert next(t for t in report(client)['tasks'] if t['id']==key)['reason']


@pytest.mark.parametrize("result", [dict(id=89, story=4482), dict(id=88, story={"id": 999})])
def test_unrelated_task_is_not_used(client, queue, monkeypatch, result):
    monkeypatch.setattr(ZentaoClient, 'get_story', lambda self, sid, eid: self._story_out(
        dict(id=sid, title='查看场次', spec='展示可用场次'), '场次', '', [dict(id=88, name='研发')]))
    monkeypatch.setattr(ZentaoClient, 'get_task', lambda self, tid: dict(result, desc="无关资料"))
    key = assign(client)
    queue.pop()()
    data = detail(client, key)
    assert data["status"] == "tasks"
    story = next(c for m in data["messages"] for c in m["cards"] if c["type"] == "zentao_story")
    assert story["taskSources"][0]["status"] == "failed"
    assert story["taskSources"][0]["attachment_id"] is None
    assert "无关资料" not in str(data)


def test_delegated_story_reads_the_rest_of_the_source(client, queue, monkeypatch):
    monkeypatch.setattr(ZentaoClient, 'get_story', lambda self, sid, eid: self._story_out(
        dict(id=sid, title='查看场次', spec='展示可用场次。' * 30, verify='展示可用场次'), '场次', '', []))
    key = assign(client)
    queue.pop()()
    data = detail(client, key)
    card = next(c for m in data["messages"] for c in m["cards"] if c["type"] == "coverage")
    assert card["cursor"] == card["total_parts"] == 2
    assert data["status"] == "drafts"


def test_auto_review_validation_can_be_resolved_by_person(client, queue, monkeypatch):
    from app.services import matrix
    from fastapi import HTTPException
    def validate(*args, **kwargs):
        raise HTTPException(409, "依据已变更，请重新匹配")
    key = assign(client)
    with monkeypatch.context() as patch:
        patch.setattr(matrix, "review", validate)
        queue.pop()()
    data = detail(client, key)
    assert data["status"] == "coverage"
    assert "重新匹配" in data["delegation"]["reason"]
    card = next(c for m in data["messages"] for c in m["cards"] if c["type"] == "coverage")
    assert not card.get("_submitted")
    monkeypatch.setattr(chat.workers, 'submit', lambda fn, *args: fn(*args))
    turn(client, job_id=key, card_action=dict(type='confirm_coverage', items=card["items"]))
    assert detail(client, key)["status"] == "drafts"


def test_delegation_enforces_current_owner_and_role(client, queue, monkeypatch):
    with SessionLocal() as db:
        other = User(username="another_delegator", password_hash="unused")
        db.add(other)
        db.flush()
        db.add(Profile(user_id=other.id, jobs=["QA", "PM"]))
        db.commit()
        headers = {"Authorization": "Bearer " + create_token(other)}
    key = assign(client)
    assert client.get("/api/jobs/" + key, headers=headers).status_code == 404
    assert client.post(URL + "/" + key + "/retry", headers=headers).status_code == 404
    assert key not in client.get("/api/platform/work-report", headers=headers).text
    result = client.post(URL, json={"request_id": uuid4().hex, "url": "4482"}, headers=headers)
    assert result.status_code == 202
    other_key = result.json()["job_id"]
    with SessionLocal() as db:
        db.get(Profile, other.id).jobs = ["PM"]
        db.commit()
    def forbidden(*args):
        pytest.fail("must not read after QA role is removed")
    monkeypatch.setattr(ZentaoClient, "get_story", forbidden)
    queue.pop()()
    assert client.get("/api/jobs/" + other_key, headers=headers).status_code == 403
    assert other_key not in client.get("/api/platform/work-report").text
    with SessionLocal() as db:
        assert jobs.load(db, other.username, other_key).status == "failed"
