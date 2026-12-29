"""V2.4 risk evidence, scoped handoffs and recurrence on isolated team ledgers."""
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.main import app
from app.models import User
from app.services import delivery_patrol as patrol
from app.services.auth import create_token
from app.services.delivery import Project
from test_delivery_bugs import engine, project, FACTS
from test_delivery_patrol import team, row, decide, edit


def risk(call, key):
    return next(x for x in row(call)["followups"] if x["key"] == key)


def verify_acceptance(engine, call, ids):
    # A resolved plan/task alone is no longer enough to close the release risk.
    from app.models import Profile
    edit(engine, 7, criteria='人工确认到款')
    edit(engine, 8, assignee=ids['qa'])
    with Session(engine) as db:
        db.merge(Profile(user_id=ids['qa'], jobs=['QA']))
        db.commit()
    path = '/api/story-impact/1/7'
    view = call('qa',path)
    assert view['coverage']['missing']==1
    call('qa',path+'/evidence',dict(ordinals=[1], execution_id=0, revision=view['evidence_revision'],
                                    reference='UAT-103', result='核对流水已到账'))


def test_link_existing_flow_once_and_reject_scope_or_stale_preview(team, engine):
    call, ids = team
    item = row(call, 'release')['decisions'][0]
    assert not call('pm', '/api/home/collaboration')['flows']
    answer = decide(call, 'release', item, choice='安排专项复测')
    req = dict(project_id=1, decision_id=answer['id'])
    assert risk(call, 'versions:1')['stage'] == '已决策'
    pre = call('release', '/patrol/preview', req)
    assert pre['flow']['can_start'] and pre['flow']['steps'][0]['owner_id'] == ids['lead']
    assert not call('pm', '/api/home/collaboration')['flows']
    for who in ('admin', 'pm', 'other'):
        call(who, '/patrol/preview', req, 403)
        call(who, '/patrol/link', dict(req, token=pre['token']), 403)
    call('other', '/patrol/preview', dict(req, project_id=2), 409)
    flow = call('pm', '/api/home/collaboration/start', dict(
        project_id=1, kind='versions', target_id=1, revision=1))
    call('release', '/patrol/link', dict(req, token=pre['token']), 409)
    updated = call('release', '/patrol/preview', req)
    assert updated['flow']['id'] == flow['id']
    payload = dict(req, token=updated['token'])
    call('release', '/patrol/link', payload)
    call('release', '/patrol/link', payload, 409)
    assert len(call('lead', '/api/home/collaboration')['notices']) == 1
    follow = risk(call, 'versions:1')
    assert follow['flow_id'] == flow['id'] and follow['stage'] == '已决策'
    edit(engine, 1, date='2027-06-01')  # outside 3-day window does not clear release gates
    patrol.run_automatic(engine)
    assert risk(call, 'versions:1')['stage'] != '风险已解除'
    edit(engine, 2, status='已完成')
    edit(engine, 7, status='已验收')
    edit(engine, 8, status='已完成')
    assert '缺少验收依据' in risk(call, 'versions:1')['evidence']
    verify_acceptance(engine, call, ids)
    patrol.run_automatic(engine)
    assert risk(call, 'versions:1')['stage'] == '风险已解除'
    edit(engine, 7, status='测试中')
    patrol.run_automatic(engine)
    assert risk(call, 'versions:1')['stage'] == '风险再次出现'
    assert call('release','?project_id=1')['versions'][0]['status'] == '计划中'


def test_follow_snooze_skipped_wrong_owner_and_iteration_not_lost(team, engine):
    call, ids = team
    decide(call, 'pm', row(call)['decisions'][0], choice='明天提醒', note='')
    assert not row(call)['followups']
    item = next(i for i in row(call,'lead')['decisions'] if i['key']=='iterations:3')
    req = dict(project_id=1, decision_id=decide(call, 'lead', item)['id'])
    pre = call('lead','/patrol/preview',req)
    assert pre['flow']['steps'][0]['owner_id']==ids['pm']
    edit(engine, 3, end='2026-12-25')
    call('lead','/patrol/link',dict(req, token=pre['token']),409)
    assert not call('pm', '/api/home/collaboration')['flows']
    req['decision_id'] = decide(call,'lead',next(i for i in row(call,'lead')['decisions'] if i['key']==item['key']))['id']
    pre = call('lead','/patrol/preview',req)
    call('lead','/patrol/link',dict(req, token=pre['token']))
    assert call('pm','/api/home/collaboration')['flows'][0]['kind'] == 'iterations'
    edit(engine, 3, status='已完成')
    patrol.run_automatic(engine)
    assert risk(call, 'iterations:3')['stage'] == '风险已解除'


def test_missing_assignee_and_project_adjustment_are_not_automatic_approval(team, engine):
    call, ids = team
    bug = next(i for i in row(call,'lead')['decisions'] if i['key']=='bugs:4')
    req = dict(project_id=1, decision_id=decide(call, 'lead', bug, choice='优先修复')['id'])
    pre = call('lead','/patrol/preview',req)
    assert not pre['flow']['can_start'] and pre['flow']['issues']
    call('lead','/patrol/link',dict(req,token=pre['token']),409)
    decide(call,'pm',row(call)['decisions'][0])
    with Session(engine) as db:
        p=db.get(Project,1)
        p.settings=dict(p.settings,plan_end='2027-03-01')
        db.commit()
    patrol.run_automatic(engine)
    revised = risk(call,'project:1')
    assert '调整' in revised['evidence'] and revised['stage'] != '风险已解除'


def test_real_production_defect_requires_online_confirmation_after_retest(project, engine):
    ids, post, snapshot = project
    bug = post('pm','bug_create',**dict(FACTS, source='产品', severity='致命'))
    bug = post('lead','bug_assign',bug,fixer=ids['dev'])
    def check():
        return snapshot()['patrol']['projects'][0]['followups'][0]
    with Session(engine) as db:
        headers = {'Authorization':'Bearer '+create_token(db.get(User,ids['lead']))}
    api=TestClient(app)
    def submit(path, **body):
        response=api.post('/api/delivery/patrol/'+path,headers=headers,json=dict(project_id=1,**body))
        assert response.is_success,response.text
        return response.json()
    item=next(f for f in api.get('/api/delivery?project_id=1',headers=headers).json()['patrol']['projects'][0]['decisions'] if f['kind']=='bugs')
    aid=submit('decision',key=item['key'],token=item['token'],choice='优先修复',note='核对线上结果')['id']
    pre=submit('preview',decision_id=aid)
    submit('link',decision_id=aid,token=pre['token'])
    assert check()['flow_id'] and check()['stage']=='已决策'
    bug=post('dev','bug_fix',bug,note='防止重复提交',release_required=False)
    assert check()['stage']=='已执行' and check()['steps'][0]['owner_id']==ids['qa']
    bug=post('qa','bug_verify',bug)
    assert check()['stage']=='已验证'
    bug=post('pm','bug_verify',bug,passed=False,note='仍可复现',evidence='订单明细')
    assert check()['stage']=='风险再次出现'
    bug=post('dev','bug_fix',bug,note='增加防重',release_required=False)
    bug=post('qa','bug_verify',bug)
    bug=post('pm','bug_verify',bug)
    assert check()['stage']=='已验证'
    bug=post('pm','bug_verify',bug)
    final=check()
    assert final['stage']=='风险已解除' and final['flow_status']=='completed'
    assert {'已决策','已执行','已验证','风险已解除','风险再次出现'} <= {event['stage'] for event in final['history']}
    api.close()


def test_formal_plan_retest_is_verified_only_in_the_original_scope(team, engine):
    from app.models import Library, TestCase, TestPlan, TestPlanCase
    call, ids = team
    edit(engine,7,status='已验收',plan_id=876123)
    edit(engine,8,status='已完成',assignee=ids['qa'])
    with Session(engine) as db:
        from app.models import Profile
        db.add(Profile(user_id=ids['qa'], jobs=['QA']))
        lib=Library(name='回归库')
        db.add(lib)
        db.flush()
        plan=TestPlan(id=876123,library_id=lib.id,name='受限回归计划')
        case=TestCase(library_id=lib.id,title='受限用例')
        db.add_all([plan,case])
        db.flush()
        db.add(TestPlanCase(plan_id=plan.id,case_id=case.id,exec_status='failed'))
        db.commit()
    item=row(call,'release')['decisions'][0]
    req=dict(project_id=1,decision_id=decide(call,'release',item,choice='安排专项复测')['id'])
    preview=call('release','/patrol/preview',req)
    assert preview['flow']['steps'][0]['owner_id']==ids['qa']
    assert '876123' not in str(preview['flow']) and '受限' not in str(preview)
    call('release','/patrol/link',dict(req,token=preview['token']))
    # Moving the failed requirement out of this version isn't a passing test execution.
    edit(engine,7,iteration_id=3)
    patrol.run_automatic(engine)
    assert risk(call,'versions:1')['stage'] not in ('风险已解除','已验证')
    edit(engine,7,iteration_id=2)
    with Session(engine) as db:
        db.query(TestPlanCase).one().exec_status='passed'
        db.commit()
    patrol.run_automatic(engine)
    checked=risk(call,'versions:1')
    assert checked['stage']=='已验证' and '迭代未完成' in checked['evidence']
    assert '876123' not in str(checked) and '受限' not in str(checked)
    edit(engine,2,status='已完成')
    verify_acceptance(engine, call, ids)
    patrol.run_automatic(engine)
    assert risk(call,'versions:1')['stage']=='风险已解除'
    with Session(engine) as db:
        db.query(TestPlanCase).one().exec_status='failed'
        db.commit()
    patrol.run_automatic(engine)
    assert risk(call,'versions:1')['stage']=='风险再次出现'
    assert row(call,'release')['decisions'][0]['key']=='versions:1'


def test_role_transfer_blocks_replay_and_shows_new_owner(team, engine):
    call,ids=team
    req=dict(project_id=1,decision_id=decide(call,'release',row(call,'release')['decisions'][0],choice='调整范围')['id'])
    preview=call('release','/patrol/preview',req)
    with Session(engine) as db:
        p=db.get(Project,1)
        p.settings=dict(p.settings,roles={**p.settings['roles'],str(ids['pm']):['产品','发版']},release=ids['pm'])
        db.commit()
    call('release','/patrol/link',dict(req,token=preview['token']),409)
    assert not call('pm','/api/home/collaboration')['flows']
    assert any(d['key']=='versions:1' for d in row(call,'pm')['decisions'])


def test_unchanged_background_scan_never_invalidates_consent(team, engine):
    call, ids = team
    answer = decide(call, 'release', row(call, 'release')['decisions'][0], choice='暂缓发布')
    req = dict(project_id=1, decision_id=answer['id'])
    pre = call('release', '/patrol/preview', req)
    patrol.run_automatic(engine)
    patrol.run_automatic(engine)
    call('release', '/patrol/link', dict(req, token=pre['token']))
    assert risk(call, 'versions:1')['flow_id']
