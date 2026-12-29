"""Drive the real queue with deterministic worker completions and no remote calls."""
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from test_core import add_tester, client
from test_fair_dispatch import limits
from test_delegate import assign, detail, queue, report, URL
from app.api import chat
from app.db import SessionLocal
from app.models import User
from app.services.auth import create_token
from app.services.zentao import ZentaoClient
from app.agent import loop


def test_fifo_release_and_owner_selection(client, queue, limits):
    limits(borrowing_enabled=False)
    before = report(client)
    submitted = [assign(client) for _ in range(7)]
    assert len(queue) == 5
    pool = report(client)
    assert len(pool['workers']) == 5
    assert len({detail(client, j)['worker_id'] for j in submitted[:5]}) == 5
    assert [j['id'] for j in pool['queued']] == submitted[5:]
    assert client.get('/api/jobs/'+submitted[5]+'/deletion').status_code == 409
    selected = detail(client, submitted[2])['worker_id']
    queue.pop(2)()
    assert detail(client, submitted[2])['status'] == 'drafts'
    assert detail(client, submitted[5])['worker_id'] == selected
    assert detail(client, submitted[6])['status'] == 'queued'
    while queue:
        queue.pop(0)()
    after = report(client)
    assert after['assigned'] == before['assigned'] + 7
    assert after['generated'] == before['generated'] + 7
    assert not after['running'] and not after['queued']
    assert sum(w['assigned'] for w in after['workers']) == after['assigned']
    assert [r['worker_name'] for r in client.get('/api/jobs').json() if r['id'] in submitted].count('') == 0


def test_pinned_busy_skipped_rename_and_conflict(client, queue):
    workers = report(client)['workers']
    pinned = workers[0]['id']
    token = uuid4().hex
    first = assign(client, worker_id=pinned, request_id=token)
    wait = assign(client, worker_id=pinned)
    other = assign(client)
    assert len(queue) == 2
    assert detail(client, other)['worker_id'] != pinned
    assert assign(client, worker_id=pinned, request_id=token) == first
    assert client.post(URL, json=dict(url='4482', request_id=token, sources=[], include_tasks=True,
                       note='检查查询', worker_id=workers[1]['id'])).status_code == 409
    assert detail(client, wait)['status'] == 'queued'
    assert detail(client, wait)['worker_id'] == pinned
    queue.pop(0)()
    assert detail(client, wait)['status'] == 'reading'
    while queue:
        queue.pop()()
    assert client.patch('/api/platform/workers/'+pinned, json={'name':'场次专员'}).is_success
    assert detail(client, first)['worker_name'] == '场次专员'
    assert detail(client, wait)['delegation']['worker_id'] == pinned
    assert client.patch('/api/platform/workers/'+pinned, json={'name':workers[0]['name']}).is_success


def test_wait_for_human_then_resume_on_original_employee(client, queue, monkeypatch):
    original = loop.run_chat
    def ask(*args, **kw):
        if kw['card_action']['type'] == 'analyze':
            yield dict(type='card',card=dict(type='decision_card',hierarchy={'product':'场次'},meta={},
                  questions=[dict(id='q',question='包含失效场次吗？',options=['是','否'])]))
        else:
            yield from original(*args,**kw)
    monkeypatch.setattr(loop,'run_chat',ask)
    jid = assign(client)
    queue.pop()()
    old = detail(client, jid)
    assert old['status'] == 'decision'
    second = assign(client, worker_id=old['worker_id'])
    assert detail(client, second)['status'] == 'reading'
    response = client.post('/api/chat/stream', json=dict(job_id=jid,card_action=dict(type='confirm_generation',
                   answers=[dict(id='q',question='包含失效场次吗？',answer='否')])))
    assert '排队' in response.text
    assert detail(client, jid)['status'] == 'queued'
    assert len(queue) == 1
    queue.pop()()
    assert len(queue) == 1
    queue.pop()()
    assert detail(client, jid)['worker_id'] == old['worker_id']
    assert detail(client, jid)['status'] == 'drafts'


def test_cross_account_rejected_and_queue_restart(client, queue):
    first = assign(client)
    wid = detail(client, first)['worker_id']
    with SessionLocal() as db:
        foreign = User(username='queue_other',password_hash='unused')
        add_tester(db, foreign)
        db.commit()
        auth = {'Authorization':'Bearer '+create_token(foreign)}
    assert client.post(URL, json=dict(url='4482', request_id=uuid4().hex,worker_id=wid),
                       headers=auth).status_code in (404,422)
    waiting = assign(client, worker_id=wid)
    queue.clear()  # simulate an interrupted read
    with SessionLocal() as db:
        chat.recover_interrupted(db)
    from app.ai_platform import dispatch
    dispatch.pump()
    assert detail(client, first)['status'] == 'failed'
    assert detail(client, waiting)['status'] == 'reading'
    assert len(queue) == 1
    assert client.post(URL+'/'+first+'/retry').status_code == 202
    assert detail(client, first)['status'] == 'queued'
    queue.pop()()
    queue.pop()()
    assert detail(client, first)['worker_id'] == wid
    assert detail(client, first)['status'] == 'drafts'


def test_parallel_identical_request_and_distinct_work(client, queue, limits):
    limits(borrowing_enabled=False)
    key = uuid4().hex
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda _: assign(client, request_id=key), range(6)))
        assert len(set(results)) == 1
        assert len(queue) == 1
        list(pool.map(lambda _: assign(client), range(7)))
    snapshot = report(client)
    assert len(queue) == len(snapshot['running']) == 5 and len(snapshot['queued']) == 3
    assert len({row['worker_id'] for row in snapshot['running']}) == 5
    while queue:
        queue.pop(0)()


def test_executor_rejection_releases_slot(client,queue,monkeypatch):
    def reject(*args):
        raise RuntimeError("shutdown")
    with monkeypatch.context() as patch:
        patch.setattr(chat.workers, 'submit', reject)
        jid = assign(client)
    row = detail(client, jid)
    assert row['status'] == 'failed'
    assign(client, worker_id=row['worker_id'])
    assert len(queue) == 1
    queue.pop()()


def test_deleted_job_cannot_be_recreated_by_http_retry(client,queue):
    key = uuid4().hex
    jid = assign(client,request_id=key)
    queue.pop()()
    path = '/api/jobs/' + jid
    preview = client.get(path + '/deletion').json()
    assert client.request('DELETE', path, json={'version':preview['version']}).is_success
    res = client.post(URL, json=dict(url='4482',request_id=key, note='检查查询',include_tasks=True))
    assert res.status_code == 409
    assert not queue


def test_queued_matrix_can_pause_and_survive_rejected_executor(client, monkeypatch):
    from test_matrix_batches import seed, payload
    from app.services import jobs
    url, card = seed(client, monkeypatch)
    wid = report(client)['workers'][0]['id']
    jid = url.split('/')[3]
    with SessionLocal() as db:
        job = jobs.load(db, 'admin', jid)
        job.state['delegation'] = dict(employee='kasiqa',worker_id=wid, note='',sources=[])
        jobs.save(job)
        db.commit()
    waiting = []
    monkeypatch.setattr(chat.workers, 'submit', lambda fn,*args: waiting.append(lambda:fn(*args)))
    monkeypatch.setattr(ZentaoClient,'login',lambda self:None)
    monkeypatch.setattr(ZentaoClient,'get_story',lambda *a: (_ for _ in ()).throw(ValueError()))
    from app.config import settings
    monkeypatch.setattr(settings,'ZENTAO_BASE_URL','https://test.chandao.net/')
    assign(client,worker_id=wid)
    data = client.post(url,json=payload(card)).json()
    assert data.get("queued") and client.get(url).json()["queued"]
    assert detail(client,jid)["status"] == 'queued'
    paused = client.post(url + '/pause',json=dict(run_id=data['analysis']['run_id'])).json()
    assert paused['analysis']['status'] == 'paused'
    assert len(waiting) == 1
    waiting.pop()()
    assert not waiting
    def reject(*args):
        raise RuntimeError("shutdown")
    monkeypatch.setattr(chat.workers,'submit',reject)
    assert client.post(url,json=payload(paused)).status_code == 202
    assert client.get(url).json()['analysis']['status'] in ('failed','paused')
    assert detail(client,jid)['status'] == 'coverage'


def test_idle_order_and_reader_isolation(client,queue,monkeypatch):
    from app.services import yuque_agent
    from app.config import settings
    from app.ai_platform.workforce import Worker
    from datetime import datetime, timedelta
    roster = report(client)['workers']
    with SessionLocal() as db:
        for i, item in enumerate(roster):
            db.get(Worker,item['id']).last_idle_at = datetime(2026,1,1)-timedelta(minutes=i)
        db.commit()
    # Concurrency is a server-wide resource, independent of the roster size.
    monkeypatch.setattr(settings,'AI_WORKER_CONCURRENCY',1)
    seen = []
    original = ZentaoClient.get_story
    def read(self, *args):
        seen.append(yuque_agent.reader_id())
        return original(self, *args)
    monkeypatch.setattr(ZentaoClient,'get_story',read)
    def submit(origin):
        job = client.post(URL,json={'url':'4482','request_id':uuid4().hex},
                          headers={'X-Kasiqa-Reader':origin}).json()
        return job['job_id']
    first,second = submit('tab-one'),submit('tab-two')
    assert len(queue)==1
    assert detail(client,first)['worker_id']==roster[-1]['id']
    assert detail(client,second)['status']=='queued'
    queue.pop()()
    assert detail(client,second)['worker_id']==roster[-2]['id']
    queue.pop()()
    assert seen==['tab-one','tab-two'] and not yuque_agent.reader_id()
    assert 'tab-two' not in str(detail(client,second))


def test_another_role_can_dispatch_without_using_qa_workers(client, queue, monkeypatch, limits):
    limits(borrowing_enabled=False)
    from app.ai_platform import workforce, dispatch
    from app.services import jobs
    from app.models import GenerationJob
    role = 'product'
    called = []
    def run(ticket, events):
        with SessionLocal() as db:
            job = db.get(GenerationJob,ticket.job_id)
            called.append((ticket.role,job.state['delegation']['worker_id']))
            job.status = 'completed'
            db.commit()
    monkeypatch.setitem(workforce.DEFAULTS, role, ('产品助理',1))
    monkeypatch.setitem(dispatch._handlers,role,run)
    with SessionLocal() as db:
        worker, = workforce.list_workers(db,'admin',role)
        for n in range(2):
            job = jobs.create(db,'admin',f'产品问题 {n}','analysis',[])
            job.state.update(delegation={'employee':role})
            dispatch.enqueue(db,job)
        db.commit()
    dispatch.pump()
    assert len(queue)==1
    assert not any(j['title'].startswith('产品问题') for j in report(client)['running'])
    queue.pop()()
    queue.pop()()
    assert called == [(role,worker['id'])]*2
