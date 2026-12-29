from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.db import SessionLocal
from app.models import Operation
from app.models.platform import Feedback, Run, WorkEvent
from app.services.delivery import Entry
from test_core import client
from test_delivery import Project, member

URL='/api/insights/efficiency'
EVAL='/api/insights/evaluate'


def test_scoped_period_quality_and_unknown_cost(client):
    uid,headers=member('efficiency-alice')
    utc=datetime.now(timezone.utc)
    today=utc.astimezone(timezone(timedelta(hours=8))).date()
    with SessionLocal() as db:
        for owner in ('efficiency-alice','someone-else'):
            for d in (0,8):
                for k,v in [('delegated.generated', 4),('delegated.checked',3),('delegated.auto_points',5),
                            ('delegated.pending_points',2)]:
                    db.add(WorkEvent(actor=owner, day=today-timedelta(days=d), kind=k, amount=v))
        for i,cost in enumerate((2.5,None)):
            db.add(Run(actor='efficiency-alice',agent='kasiqa',task='generate',trace='trace-a',prompt='V3',model='local-example',
                       status='ok',elapsed_ms=4,created_at=utc,cost=cost,citations=['restricted data']))
        for i,k in enumerate(('accepted','edited','rejected')):
            db.add(Feedback(actor='efficiency-alice',job_id='trace-a',draft_id=str(i),decision=k,fields=[]))
        db.add(Operation(actor='efficiency-alice',action='归并澄清',target='trace-a',detail='3 项 · 矩阵修订 4'))
        db.commit()
    r=client.get(URL+'?days=7',headers=headers)
    assert r.status_code==200,r.text
    assert 'no-store' in r.headers['cache-control'] and 'restricted data' not in r.text
    d=r.json()
    assert d['scope']=='本人' and d['current']['generated']==4 and d['previous']['generated']==4
    assert d['current']['auto_points']==5 and d['current']['pending_points']==2
    assert d['current']['adopted']==2 and d['current']['decided']==3
    assert d['current']['cost']==2.5 and d['current']['unpriced']==1
    assert d['current']['combined']==3 and d['current']['groups']==1
    assert client.get(URL+'?days=8').status_code==422
    assert client.get(URL).json()['current']['generated']>=16


def test_scoped_cockpit_and_progress(client):
    p=Project(client,'cockpit-planning')
    p.ready()
    _,headers=member('cockpit-outsider')
    url='/api/insights/cockpit'
    result=client.get(url,headers=p.qa_headers)
    assert result.status_code==200,result.text
    one=next(d for d in result.json()['projects'] if d['id']==p.id)
    assert one['metrics']['stories']==1 and one['versions'][0]['level']=='受阻'
    assert one['evidence']['missing']==1
    assert one['versions'][0]['issues'] and 'evidence_token' not in result.text
    assert 'cockpit-planning' not in client.get(url, headers=headers).text
    with SessionLocal() as db:
        when=datetime.now(timezone(timedelta(hours=8))).isoformat()[:19]
        for category in ['非生产','迭代','线上生产']:
            db.add(Entry(kind='bugs',project_id=p.id,fields={'created':when,'category':category,'status':'已关闭','title':'测试计数','story_id':0,'module':'财务'}))
        db.commit()
    report=client.get(URL, headers=p.qa_headers).json()['delivery']
    assert report['iteration']==report['nonproduction']==report['production']==1
    assert report['product_reviews']==2 and report['returns']==1
    assert client.get(URL,headers=headers).json()['delivery']['product_reviews']==0


def test_real_eval_bad_input_reverse_and_history(client):
    _,headers=member('unprivileged-evaluation')
    root=Path(__file__).resolve().parents[2]/'docs/qa/examples'
    def sample(kind):
        return (root/f'refund-{kind}.json').read_text()
    body=dict(name='退款对照',labels=sample('rules'),current=sample('after'),baseline=sample('before'))
    assert client.post(EVAL,headers=headers,json=body).status_code==403
    assert client.post(EVAL,json=dict(body,labels='{"bad":1,"bad":2}')).status_code==422
    assert client.post(EVAL,json=dict(body,current='{')).status_code==422
    solo=client.post(EVAL,json=dict(body, baseline='')).json()
    assert solo['regressed'] is None and solo['baseline'] is None
    r=client.post(EVAL,json=body)
    assert r.status_code==200,r.text
    assert r.json()['resolved'] and not r.json()['regressed']
    r=client.post(EVAL,json=dict(body,baseline=body['current'],current=body['baseline']))
    assert r.json()['new'] and r.json()['regressed']
    assert client.get(EVAL, headers=headers).status_code==403
    history=client.get(EVAL).json()
    assert len(history)>=2 and history[0]['name']=='退款对照'
    assert 'expectation' not in str(history)
    for i in range(31):
        assert client.post(EVAL,json=dict(body,name=f'复评-{i}')).status_code == 200
    records=client.get(EVAL).json()
    assert [r['name'] for r in records] == [f'复评-{i}' for i in range(30,0,-1)]
    assert all('issues' not in r['current'] for r in records)


def test_acceptance_period_and_manual_release(client):
    p = Project(client, 'cockpit-acceptance')
    p.ready()
    dev = p.task('后端')['id']
    test = p.task('测试', p.qa)['id']
    acceptance = p.data()['tasks'][-1]['id']
    p.finish(dev)
    p.finish(test, True)
    assert not client.get(URL, headers=p.qa_headers).json()['delivery']['accepted']
    p.finish(acceptance)
    p.call('iteration_finish', p.it, note='复盘记录')
    for published in (False, True):
        if published:
            p.approve_release('人工核对结果后发版')
        report = client.get(URL, headers=p.qa_headers).json()
        assert report['delivery']['accepted'] == 1 and report['delivery']['hours'] is not None
        assert report['delivery']['cost_per_story'] is None
        assert not report['prior_delivery']['accepted'] and report['prior_delivery']['hours'] is None
