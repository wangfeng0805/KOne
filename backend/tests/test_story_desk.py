"""Real workspace assistant routes and scoped story projections."""
import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.services.delivery import Project
from app.models import User
from app.services.auth import create_token
from test_desk_delivery import desk, engine


@pytest.fixture
def actor(desk):
    _, db = desk
    client = TestClient(app)
    client.headers['Authorization']='Bearer ' + create_token(db.get(User, 1))
    yield client, db
    client.close()


def test_catalog_and_story_context(actor):
    c, db = actor
    url = '/api/home/stories'
    rows = c.get(url, params={'q':'审批'}).json()
    assert rows['total']==1 and rows['items'][0]['id']==20
    assert [p['id'] for p in rows['teams']]==[1]
    assert c.get(url+'?q=%2320').json()['total']==1
    assert c.get(url+'?q=2').json()['total']==0
    assert c.get(url+'?project_id=2').status_code==403
    assert c.get(url+'/1/22').status_code==404
    assert c.get(url+'/2/22').status_code==403
    r = c.get(url+'/1/20')
    assert r.status_code==200 and 'no-store' in r.headers['cache-control']
    assert all(x not in r.text for x in ['禁止回显原文','1234567','私有','其他人的'])
    data = r.json()
    assert data['roles']==['产品','发版']
    assert data['risk']['level']=='受阻'
    assert data['done']==1 and data['open_bugs']==1
    assert {i['id'] for i in data['links']}=={1,6,10,11,30,31,32,40}
    assert all(i['project_id']==1 for i in data['links'])
    assert data['views']['UI'] and '小张' in data['views']['UI']
    assert c.get(url+'/1/21').json()['risk'] is None
    db.get(Project,1).settings={'roles':{'2':['产品']}}
    db.commit()
    assert c.get(url+'/1/20').status_code==403
    assert not c.get(url).json()['items']


@pytest.mark.parametrize('question,tab', [
    ('查看研发需求 #20 的需求全景','overview'),('这次改版我需要重画哪些页面','changes'),
    ('PRD 改动影响了谁？','changes'),('评审 PRD 变更影响','changes'),
    ('哪些需求需要重新确认设计稿','changes'),('这条需求能验收了吗','criteria'),
    ('我的复核待办','inbox'),('查看变更复核记录','checks')])
def test_story_assistant_routing(actor,question,tab):
    c,_ = actor
    r=c.post('/api/home/assistant',json={'question':question,'context':{
        'intent':'progress','project_id':1,'kind':'stories','id':20}})
    assert r.is_success,r.text
    out=r.json()
    assert (out['intent'],out['action'],out['section'])==('panorama','panorama',tab)
    if '哪些需求' in question:
        assert 'id' not in out['context']
    elif tab!='inbox':
        assert out['context']['id']==20
    assert '禁止回显原文' not in r.text


def test_story_context_never_silently_retargets(actor):
    c,_=actor
    for q in ['禅道需求 #20 的需求全景','研发需求 #22 的变更影响','查需求 #12345 的验收依据']:
        res=c.post('/api/home/assistant',json={'question':q,'context':{
            'intent':'panorama','kind':'stories','id':20,'project_id':1}}).json()
        assert res['intent']=='panorama' and not res['action'] and not res['items']
    res=c.post('/api/home/assistant',json={'question':'继续看验收依据','context':{
            'intent':'panorama','kind':'stories','id':22,'project_id':2}}).json()
    assert not res['action'] and '私有' not in str(res)


def test_title_overrides_followup_even_beyond_first_page(actor):
    from app.services.delivery import Entry
    c, db = actor
    for i in range(30):
        db.add(Entry(id=100+i, project_id=1, kind='stories',
                     fields=dict(title=f'其他需求{i}',status='开发中')))
    db.commit()

    def ask(q):
        r=c.post('/api/home/assistant',json={'question':q,'context':{
            'intent':'panorama','kind':'stories','id':20,'project_id':1}})
        assert r.is_success,r.text
        return r.json()

    assert ask('退款入账能验收了吗？')['context']['id']==21
    assert ask('这条需求的验收依据')['context']['id']==20
    for question in ['对比 #20 和 #21 的验收依据','查「不存在的需求」的验收依据',
                     '改签审批和退款入账的验收依据','用户需求 #20 的需求全景']:
        assert 'id' not in ask(question)['context']
    db.add(Entry(id=130, project_id=1, kind='stories',fields=dict(title='退款入账',status='开发中')))
    db.commit()
    assert 'id' not in ask('退款入账能验收了吗？')['context']
