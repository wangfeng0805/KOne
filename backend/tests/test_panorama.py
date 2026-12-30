"""Unified home view. All requests hit an isolated database through the real API."""
import pytest

from app.models import Library, Operation, TestCase, TestPlan, TestPlanCase, User
from app.models.platform import Profile, UserRequirement
from app.services.auth import create_token
from app.services.delivery import Entry, Project
from app.services.delivery_review import ReviewRound
from test_story_desk import actor, desk, engine

URL = '/api/home/panorama'
KEY = 'stories:1:20'
LINK = dict(library_id=1, key=KEY, external_key='req:20', action='link')


@pytest.fixture
def records(actor):
    c, db = actor
    db.add_all([Library(id=1, name='当前'), Library(id=2, name='其他'),
                Profile(user_id=1, jobs=['QA']), Profile(user_id=2, jobs=['QA'])])
    db.flush()
    for lid, code, kind, title in [(1, '20', 'SR', '改签审批'), (1, '23', 'UR', '禅道来源'),
                                    (2, '20', 'SR', '跨库需求')]:
        db.add(UserRequirement(library_id=lid, external=code, kind=kind, title=title,
                               description='原始描述', url='', status='active'))
    db.commit()
    return c, db


def listing(c, **params):
    r = c.get(URL, params={'library_id':1, **params})
    assert r.status_code == 200, r.text
    assert 'no-store' in r.headers['cache-control']
    assert all(x not in r.text for x in ('私有需求', '禁止回显原文', '跨库需求', '原始描述'))
    return r.json()


def detail(c, key=KEY):
    r = c.get(URL+'/detail', params=dict(key=key, library_id=1))
    assert r.status_code == 200, r.text
    return r.json()


def test_defaults_filters_and_paging(records):
    c, db = records
    assert listing(c)['total'] == 7
    assert listing(c, project_id=1)['total'] == 5
    assert listing(c, source='zentao')['total'] == 2
    assert listing(c, kind='UR')['total'] == 4
    assert listing(c, quick='released')['total'] == 1
    assert listing(c, quick='pending', q='#12')['total'] == 1
    assert listing(c, quick='mine', q='SR-20')['total'] == 1
    assert listing(c, quick='active', q='改签审批')['total'] == 2
    assert listing(c, q='＃２０')['total'] == 2
    assert listing(c, q='2')['total'] == 0
    assert listing(c, q='UR-20')['total'] == 0
    assert listing(c, source='linked')['total'] == 0
    assert c.get(URL+'?project_id=2').status_code == 403
    assert c.get(URL+'?quick=bad').status_code == 422
    db.add_all([Entry(id=300+i, project_id=1, kind='requests', fields=dict(title='需求', status='待评估'))
                for i in range(31)])
    db.commit()
    first, more = listing(c), listing(c, offset=30)
    assert len(first['items']) == 30 and len(more['items']) == 8
    assert len({r['key'] for r in first['items']+more['items']}) == 38


def test_confirm_only_same_kind_link_and_revoke(records):
    c, db = records
    url = URL+'/link'
    options = c.get(URL+'/candidates', params=dict(key=KEY, library_id=1)).json()
    assert [i['key'] for i in options['items']] == ['req:20']
    assert c.post(url, json=dict(LINK, external_key='req:23')).status_code == 422
    assert c.post(url, json=LINK).is_success
    assert listing(c)['total'] == 6
    for source in ['local','zentao','linked','all']:
        found = listing(c, source=source, q='20')
        assert found['total'] == 1 and found['items'][0]['source'] == 'linked'
    for key in ['req:20', KEY]:
        d = detail(c, key)
        assert d['link_key']=='req:20' and d['item']['key']==KEY and d['can_link']
    assert c.post(url,json=dict(LINK,key='stories:1:21')).status_code == 409
    assert c.post(url,json=dict(LINK,action='unlink',external_key='req:23')).status_code == 409
    assert c.post(url,json=dict(LINK,action='unlink')).is_success
    assert listing(c, q='20')['total']==2
    assert db.query(Operation).count()==2


def test_permissions_rechecked_on_each_side(records):
    c,db = records
    assert c.post(URL+'/link', json=LINK).is_success
    peer = {'Authorization':'Bearer '+create_token(db.get(User,2))}
    assert c.post(URL+'/link',json=dict(LINK,action='unlink'),headers=peer).status_code==403
    assert c.get(URL+'/candidates',params=dict(library_id=1,key=KEY),headers=peer).status_code==403
    assert c.get(URL+'/detail?key=stories:2:22&library_id=1').status_code==403
    assert c.get(URL+'/detail?key=stories:1:22&library_id=1').status_code==404
    assert c.get(URL+'/detail?key=stories:1:20&library_id=2').json()['link_key']==''
    p=db.get(Project,1)
    team=p.settings
    p.settings=dict(team,roles={'2':['产品']})
    db.commit()
    assert listing(c)['total']==2
    visible=detail(c,'req:20')
    assert not visible['link_key'] and visible['item']['source']=='zentao'
    assert c.post(URL+'/link',json=dict(LINK,action='unlink')).status_code==403
    p.settings=team
    db.delete(db.get(Profile,1))
    db.commit()
    assert listing(c)['total']==5 and not listing(c)['can_qa']
    d=detail(c)
    assert not d['can_link'] and not d['link_key'] and not d['jobs'] and not d['cases']
    assert c.get(URL+'/detail?key=req:20&library_id=1').status_code in (403,404)
    assert c.post(URL+'/link',json=LINK).status_code==403


def test_release_and_materials_scoped_to_current_library(records):
    c,db=records
    entry=db.get(Entry,20)
    entry.fields=dict(entry.fields, plan_id=7, prd='https://example.org/prd',design='联调设计')
    db.add(TestPlan(id=7, library_id=1, name='票务计划'))
    for i, lid, status in [(100,1,'active'),(101,1,'deprecated'),(102,2,'active')]:
        db.add(TestCase(id=i, title='用例',library_id=lid,status=status,requirement_ids='20',
                        prd_doc='https://example.org/prd'))
        db.flush()
        db.add(TestPlanCase(plan_id=7,case_id=i))
    db.commit()
    assert c.post(URL+'/link',json=LINK).is_success
    d=detail(c)
    assert [r['id'] for r in d['cases']]==[100]
    assert {r['kind'] for r in d['documents']}=={'PRD','设计文档'}
    row=listing(c, source='linked')['items'][0]
    assert row['doc_count']==len(d['documents'])==2 and row['case_count']==1
    assert d['releases']==[dict(title='V1.0', status='计划中',date='2027-01-07')]
    parent=detail(c,'requests:1:11')
    assert {r['id'] for r in parent['children']}=={20,21}
    assert len(parent['releases'])==2 and not parent['item']['released']
    assert detail(c,'requests:1:10')['children'][0]['id']==20
    db.add(ReviewRound(project_id=1,story_id=20,library_id=1,round_id=1,status='已通过',
                       material={'design':'受限资料'}))
    entry.fields=dict(entry.fields, review_round_id=1,design='受限资料')
    db.commit()
    assert '受限资料' not in str(detail(c))


def test_chat_explicit_source_and_ambiguous_number(records):
    c,_=records
    def ask(question):
        r=c.post('/api/home/assistant', json=dict(question=question, library_id=1))
        assert r.is_success,r.text
        return r.json()
    assert ask('查看全部需求全景')['total']==7
    assert ask('查看禅道需求 #20 需求全景')['panorama_query']['source']=='zentao'
    assert ask('查看用户需求 #23 需求全景')['panorama_query']['kind']=='UR'
    data=ask('查看需求 #20 的需求全景')
    assert data['total']==2 and not data['items'] and not data['context'].get('id')


def test_active_qa_plan_and_replacement(records):
    c, db = records
    story, task = db.get(Entry,20), db.get(Entry,32)
    story.fields = dict(story.fields,plan_id=0)
    task.fields = dict(task.fields, tracking_plan_id=71)
    for n in [71,72]:
        db.add(TestPlan(id=n, library_id=1, name=f'回归 {n}'))
        db.add(TestCase(id=n, title='用例',library_id=1))
        db.flush()
        db.add(TestPlanCase(plan_id=n,case_id=n))
    db.commit()
    assert [t['id'] for t in detail(c)['cases']]==[71]
    story.fields = dict(story.fields,plan_id=72)
    db.commit()
    assert [t['id'] for t in detail(c)['cases']]==[72]


def test_distinct_id_search_and_expired_relation(records):
    c, db = records
    link = dict(LINK,key='stories:1:21')
    assert c.post(URL+'/link',json=link).is_success
    assert listing(c,q='20')['total']==2
    assert listing(c,q='21')['total']==1
    assert listing(c,q='#21',source='zentao')['total']==0
    assert listing(c,q='#20',source='local')['total']==1
    assert listing(c,q='改签审批',source='linked')['total']==1
    db.delete(db.get(UserRequirement,(1,'20')))
    db.commit()
    assert not listing(c,source='linked')['total']
    d=detail(c,link['key'])
    assert d['stale_link'] and not d['external_title']
    assert c.post(URL+'/link',json=dict(link,action='unlink')).is_success
    assert not detail(c,link['key'])['link_key']


def test_no_link_for_shared_or_other_library(records):
    c,db=records
    p=db.get(Project,1)
    p.settings=dict(p.settings, library_id=2)
    db.commit()
    assert not detail(c)['can_link']
    assert c.post(URL+'/link',json=LINK).status_code==403
    p.settings=dict(p.settings,library_id=1,shared=1)
    db.commit()
    assert not detail(c)['can_link']
    assert c.post(URL+'/link',json=LINK).status_code==403


def test_no_membership_for_empty_roles(records):
    c, db = records
    p = db.get(Project,1)
    p.settings = dict(p.settings, roles={'1':[]})
    db.commit()
    assert listing(c)['teams']==[]
    assert not listing(c,source='local')['items']
    assert c.get(URL+'/detail',params={'key':KEY,'library_id':1}).status_code==403


def test_local_only_without_links_skips_scanning_private_conversations(records,monkeypatch):
    from app.services import panorama_external

    def unexpected(*args):
        pytest.fail('A local-only query without saved links should not read any QA conversation')

    c, _ = records
    monkeypatch.setattr(panorama_external,'rows',unexpected)
    assert listing(c,source='local')['total']==5
    assert listing(c,project_id=1)['total']==5
    assert listing(c,source='linked')['total']==0


def test_duplicate_link_race_is_rejected_without_overwriting(records):
    c, db = records
    assert c.post(URL+'/link',json=LINK).is_success
    assert c.post(URL+'/link',json=LINK).status_code==409
    assert db.query(Operation).count()==1
    assert listing(c, source='linked')['total']==1


def test_different_release_and_acceptance_facts_keep_their_sources(records):
    c, db = records
    local = db.get(Entry,20)
    local.fields = dict(local.fields,description='本地说明', criteria='尚需兼容旧版')
    remote = db.get(UserRequirement,(1,'20'))
    remote.stage = 'released'
    remote.acceptance = '验收通过'
    db.commit()
    assert c.post(URL+'/link', json=LINK).is_success
    d = detail(c)
    assert d['description']=='本地说明' and d['external_description']=='原始描述'
    assert d['acceptance']=='尚需兼容旧版' and d['external_acceptance']=='验收通过'
    row = listing(c,quick='released', source='linked')['items'][0]
    assert row['status']=='开发中' and row['release']=='V1.0 计划中' and row['external_released']
