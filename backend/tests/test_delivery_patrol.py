"""The same live facts drive dashboards, reminder delivery and reviewer authorization."""
import asyncio
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.main import app
from app.models import User, Library, TestCase, TestPlan, TestPlanCase
from app.services import delivery_patrol as patrol
from app.services.auth import create_token
from app.services.delivery import Entry, Project
from test_delivery_bugs import engine

URL = '/api/delivery'
NOW = datetime(2027, 1, 1, 23, 59)


@pytest.fixture
def team(engine, monkeypatch):
    monkeypatch.setattr(patrol, 'now', lambda: NOW)
    with Session(engine) as db:
        people = {k: User(username=k, role='admin' if k=='admin' else 'member', password_hash='!')
                  for k in ('pm', 'lead', 'release', 'other', 'admin', 'qa')}
        db.add_all(people.values())
        db.flush()
        ids = {k: u.id for k, u in people.items()}
        auth = {k: {'Authorization': 'Bearer '+create_token(u)} for k, u in people.items()}
        settings = dict(roles={str(ids[k]): [role] for k, role in [('pm','产品'),('lead','研发负责人'),
                        ('release','发版'),('qa','测试')]}, lead=ids['lead'], release=ids['release'],
                        pm=ids['pm'], project_status='进行中', plan_end='2026-12-30', modules=['付款'], qa_map={})
        db.add_all([Project(id=1, title='交付 A',product='订单',settings=settings),
                    Project(id=2, title='其他项目',product='订单',settings=dict(settings,
                        roles={str(ids['other']): ['产品']},pm=ids['other'],lead=ids['other'],release=ids['other']))])
        db.flush()
        def add(i, kind, status, pid=1, **fields):
            db.add(Entry(project_id=pid,id=i,kind=kind,fields=dict(title=f'事项 {i}',status=status,**fields)))
        add(1,'versions','计划中',date='2027-01-04')
        add(2,'iterations','进行中',version_id=1,end='2026-12-30')
        add(3,'iterations','进行中',version_id=0,end='2026-12-31')
        add(4,'bugs','待修复',severity='严重',category='线上生产')
        add(5,'bugs','已关闭',severity='致命',category='线上生产')
        add(6,'bugs','待修复',severity='致命',category='非生产')
        add(7,'stories','开发中',iteration_id=2)
        add(8,'tasks','未开始',story_id=7,type='测试',end='2026-12-31')
        add(9,'versions','计划中',date='2027-01-05')
        add(10,'versions','计划中',pid=2,date='2027-01-04')
        db.commit()
    http = TestClient(app)

    def call(who, path='', body=None, status=200):
        args = dict(headers=auth[who])
        url = path if path.startswith('/api/') else URL+path
        r = http.post(url,json=body,**args) if body is not None else http.get(url,**args)
        assert r.status_code==status,r.text
        return r.json()
    yield call, ids
    http.close()


def row(call, who='pm'):
    return call(who,'?project_id=1')['patrol']['projects'][0]


def decide(call, who, item, status=200, **override):
    fields = dict(project_id=1, key=item['key'], token=item['token'], choice='调整排期', note='确认新的交付时间')
    return call(who,'/patrol/decision',dict(fields,**override),status)


def edit(engine, id, **fields):
    with Session(engine) as db:
        e=db.get(Entry,id)
        e.fields=dict(e.fields,**fields)
        db.commit()


def test_personal_scope_gates_and_duplicate_suppression(team, engine):
    call, ids=team
    info=call('lead','?overview=true')['patrol']
    assert [p['id'] for p in info['projects']]==[1] and '其他项目' not in str(info)
    assert len(call('admin','?overview=true')['patrol']['projects'])==2
    call('other','?project_id=1',status=403)
    call('other','/patrol/run',dict(project_id=1),403)
    call('pm','/patrol/run',dict(project_id=0))
    call('pm','/patrol/run',dict(project_id=0))
    lead=row(call,'lead')
    assert lead['metrics']['critical']==2 and lead['metrics']['late_tasks']==1
    assert {x['key'] for x in lead['decisions']}=={'iterations:3','bugs:4'}
    assert {x['key'] for x in row(call,'release')['decisions']}=={'versions:1'}
    assert not row(call,'admin')['decisions'] and not row(call,'qa')['decisions']
    assert len(lead['findings'])==4
    assert row(call)['decisions'][0]['key']=='project:1'
    report=call('lead','/api/platform/work-report')
    assert {x['key'] for x in report['patrol']}=={'iterations:3','bugs:4'}
    assert all(x['project_id']==1 and x['owner']==ids['lead'] for x in report['patrol'])
    assert not call('qa','/api/platform/work-report').get('patrol')
    assert len(lead['versions'])==2
    with Session(engine) as db:
        assert db.get(Project,1).revision==1 and not db.get(patrol.PatrolState,2)


def test_owner_only_stale_and_seven_day_reminder(engine,team,monkeypatch):
    call, ids=team
    item=row(call)['decisions'][0]
    for who in ('admin','qa','other'):
        decide(call,who,item,403)
    decide(call,'pm',item,422,note=' ')
    decide(call,'pm',item,422,choice='直接发布')
    decide(call,'pm',item,409,token='outdated')
    decide(call,'pm',item)
    assert not row(call)['decisions']
    decide(call,'pm',item,409)
    monkeypatch.setattr(patrol,'now',lambda:NOW+timedelta(days=6))
    patrol.run_automatic(engine)
    assert not row(call)['decisions']
    monkeypatch.setattr(patrol,'now',lambda:NOW+timedelta(days=7))
    latest=row(call)
    assert latest['decisions'][0]['token']!=item['token']
    patrol.run_automatic(engine)
    assert row(call)['decisions'][0]['token']==latest['decisions'][0]['token']
    decide(call,'pm',item,409)
    assert latest['history'][0]['note']=='确认新的交付时间'
    assert call('pm','?project_id=1')['project']['revision']==1
    with Session(engine) as db:
        assert db.query(patrol.Decision).count()==1
        assert db.get(patrol.PatrolState,1).last_auto_at and db.get(patrol.PatrolState,2).last_auto_at
        assert db.get(Entry,1).fields['status']=='计划中'


def test_snooze_rollover_change_of_evidence_owner_and_recurrence(engine,team,monkeypatch):
    call, ids=team
    def issue():
        return next(i for i in row(call,'lead')['decisions'] if i['key']=='bugs:4')
    decide(call,'lead',issue(),choice='明天提醒',note='')
    assert not any(t['key']=='bugs:4' for t in row(call,'lead')['decisions'])
    monkeypatch.setattr(patrol,'now',lambda:NOW+timedelta(minutes=1))
    bug=issue()
    decide(call,'lead',bug,choice='优先修复')
    edit(engine,4,severity='致命')
    assert issue()['token']!=bug['token']
    decide(call,'lead',issue(),choice='优先修复')
    edit(engine,4,status='已关闭')
    patrol.run_automatic(engine)
    assert not any(i['key']=='bugs:4' for i in row(call,'lead')['findings'])
    edit(engine,4,status='待修复')
    assert issue()
    decide(call,'pm',row(call)['decisions'][0])
    with Session(engine) as db:
        p=db.get(Project,1)
        p.settings=dict(p.settings,pm=ids['qa'])
        db.commit()
    assert row(call,'qa')['decisions'][0]['key']=='project:1'
    with Session(engine) as db:
        p=db.get(Project,1)
        p.settings=dict(p.settings,project_status='已关闭')
        db.commit()
    assert not row(call,'lead')['findings'] and not row(call,'release')['decisions']


def test_immediate_bound_plan_failure_and_live_recovery(engine,team):
    call,_=team
    edit(engine,1,date='2027-04-30')
    edit(engine,2,status='已完成')
    edit(engine,7,status='已验收',plan_id=876)
    edit(engine,8,status='已完成')
    with Session(engine) as db:
        lib=Library(name='内部测试')
        db.add(lib)
        db.flush()
        plan=TestPlan(id=876,library_id=lib.id,name='机密计划')
        case=TestCase(library_id=lib.id,title='机密用例')
        db.add_all([case,plan])
        db.flush()
        db.add(TestPlanCase(plan_id=876,case_id=case.id,exec_status='failed'))
        db.commit()
    r=row(call,'release')
    assert len(r['decisions'])==1 and '876' not in r['decisions'][0]['reason'] and '机密' not in str(r)
    before=r['decisions'][0]
    decide(call,'release',before,choice='安排专项复测')
    with Session(engine) as db:
        db.query(TestPlanCase).one().exec_status='passed'
        db.commit()
    assert not row(call,'release')['decisions']
    decide(call,'release',before,409,choice='暂缓发布')
    version = next(v for v in row(call)['versions'] if v['id']==1)
    assert version['level']=='受阻'
    assert [i['code'] for i in version['issues']] == ['evidence_missing']  # no criteria in this legacy story

    # A second run may fail before the next scheduled scan. A previous
    # decision must not suppress the need to review the fresh evidence.
    with Session(engine) as db:
        db.query(TestPlanCase).one().exec_status='failed'
        db.get(TestPlan,876).updated_at=NOW+timedelta(minutes=1)
        db.commit()
    again=row(call,'release')['decisions'][0]
    assert again['token']!=before['token']
    decide(call,'release',again,choice='暂缓发布')
    decide(call,'release',before,409,choice='暂缓发布')


def test_near_release_rechecks_preexisting_failure(engine,team,monkeypatch):
    call,_=team
    edit(engine,1,date='2027-01-05')
    edit(engine,7,plan_id=555)
    def pending():
        return [x for x in row(call,'release')['decisions'] if x['key']=='versions:1']
    decide(call,'release',pending()[0],choice='暂缓发布')
    assert not pending()
    monkeypatch.setattr(patrol,'now',lambda:NOW+timedelta(days=1))
    assert pending()


def test_schedule_starts_immediately_and_survives_temporary_failure(monkeypatch):
    events=[]
    def run():
        events.append('scan')
        if len(events)==1:
            raise RuntimeError('temporary failure')
    async def wait(seconds):
        events.append(seconds)
        if len(events)==4:
            raise asyncio.CancelledError
    monkeypatch.setattr(patrol,'run_automatic',run)
    monkeypatch.setattr(patrol.asyncio,'sleep',wait)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(patrol.schedule())
    assert events==['scan',900,'scan',900]
