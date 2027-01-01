"""HTTP regressions on isolated accounts and real test executions. No external services."""
from sqlalchemy.orm import Session

from app.models import Library, Profile, TestCase, TestPlan, TestPlanCase
from app.services import test_plans as plans
from app.services.delivery import Entry
from app.services.delivery_evidence import Proof
from test_delivery_bugs import engine, project, tested_sr
from test_story_impact import call
from test_delivery_delegate import handoff
from test_delivery_review import materials
from test_delivery_review_privacy import assigned


def _risk(snapshot):
    return snapshot()['patrol']['projects'][0]['versions'][0]


def _run(engine, status='passed'):
    with Session(engine, autoflush=False, expire_on_commit=False) as db:
        plans.record_execution(db, actor='qa2', plan_id=81, case_id=833, exec_status=status,
                               actual_result='连续下单只生成一笔')
        db.commit()


def _seed(engine, project, tested_sr):
    ids, post, snapshot = project
    story, dev, qa, acceptance = tested_sr
    with Session(engine) as db:
        db.add(Library(id=1, name='隔离库'))
        db.add(Profile(user_id=ids['pm'], jobs=['PM']))
        db.add(Profile(user_id=ids['qa2'], jobs=['QA']))
        db.flush()
        db.add(TestPlan(id=81, library_id=1, name='内部计划', environment='UAT'))
        db.add(TestCase(id=833, library_id=1, title='单笔', revision=1))
        db.flush()
        db.add(TestPlanCase(plan_id=81, case_id=833, case_revision=1, exec_status='passed'))
        entry = db.get(Entry, story['id'])
        entry.fields = dict(entry.fields, criteria='单笔。金额一致')
        db.commit()
    post('qa2', 'task_track_plan', qa, plan_id=81)


def _finish(project, tested_sr):
    _, post, snapshot = project
    _, _, qa, accept = tested_sr
    post('qa2', 'task_finish', qa, result='核对完成')
    post('pm', 'task_log', accept, hours=1, remaining=0, note='验收')
    post('pm', 'task_finish', accept, result='已验收')
    post('pm', 'iteration_finish', snapshot()['iterations'][0], note='已复盘')


def test_evidence_real_execution_and_manual_release(project, tested_sr, call, engine):
    _seed(engine, project, tested_sr)
    ids, post, snapshot = project
    view = call('qa2')
    assert view['can_bind'] and not view['executions']
    assert view['coverage']['missing'] == 2 and view['criteria'][0]['status'] == '候选证据'
    _run(engine)
    view = call('qa2')
    run = view['executions'][0]
    payload = dict(revision=view['evidence_revision'], ordinals=[1], execution_id=run['execution_id'])
    for actor in ('qa', 'dev', 'pm', 'admin', 'release'):
        call(actor, 'evidence', 403, **payload)
    for change in (dict(ordinals=[1,1]), dict(ordinals=[3]), dict(execution_id=934)):
        call('qa2', 'evidence', 422, **dict(payload, **change))
    _run(engine)
    call('qa2', 'evidence', 409, **payload)
    fresh = call('qa2')
    payload['revision'] = fresh['evidence_revision']
    call('qa2', 'evidence', 422, **payload)
    payload['execution_id'] = fresh['executions'][0]['execution_id']
    saved = call('qa2','evidence', **payload)
    call('qa2','evidence',409, **payload)
    assert saved['criteria'][0]['proof']['case_revision']==1
    assert saved['criteria'][0]['proof']['plan_id']==81
    assert saved['coverage'] == dict(verified=1, missing=1, stale=0, total=2, manual=0)
    manual = dict(revision=saved['evidence_revision'], ordinals=[2], execution_id=0,
                  reference='QA-private-77', result='金额一致逐条核对')
    call('qa2', 'evidence', 422, **dict(manual, reference=' '))
    call('qa2', 'evidence', 422, **dict(manual, result=' '))
    done = call('qa2', 'evidence', **manual)
    assert done['coverage'] == dict(verified=2, missing=0, stale=0, total=2, manual=1)
    assert 'QA-private-77' not in str(call('pm')) and 'proof' not in call('pm')['criteria'][0]
    assert 'QA-private-77' not in str(snapshot()) and '833' not in str(call('pm')['criteria'])
    _finish(project, tested_sr)
    version = snapshot()['versions'][0]
    risk = _risk(snapshot)
    assert risk['evidence'] == done['coverage'] and risk['level'] != '受阻'
    args = dict(note='已核对发布清单', confirm_release=True, evidence_token=risk['evidence_token'])
    post('release','version_release',version,denied=True,**dict(args,confirm_release=False))
    post('admin','version_release',version,denied=True,**args)
    with Session(engine) as db:
        db.get(TestCase,833).revision += 1
        db.commit()
    stale = _risk(snapshot)
    assert stale['evidence']['stale'] == 1 and stale['level'] == '受阻'
    assert any(i['code']=='evidence_stale' for i in stale['issues'])
    assert snapshot()['patrol']['projects'][0]['findings']
    post('release','version_release',version,denied=True,**args,exception_reason='已知风险进入观察期')
    _run(engine)
    fresh = call('qa2')
    assert fresh['coverage']['stale'] == 1
    final = call('qa2','evidence',revision=fresh['evidence_revision'],ordinals=[1],
                 execution_id=fresh['executions'][0]['execution_id'])
    assert final['criteria'][0]['proof']['case_revision']==2
    post('release','version_release',version,denied=True,**args)
    args.update(evidence_token=_risk(snapshot)['evidence_token'])
    result = post('release','version_release',version,**args)
    assert result['status']=='已发布' and result['release_evidence']['verified']==2
    assert not call('qa2')['can_bind']
    call('qa2','evidence',403, **manual)
    with Session(engine) as db:
        assert db.query(Proof).count()==3


def test_evidence_rework_invalidates_and_exception_never_bypasses_failed_plan(project, tested_sr, engine, call):
    _seed(engine, project, tested_sr)
    _, post, snapshot = project
    _, dev, qa, accept = tested_sr
    _run(engine)
    view = call('qa2')
    call('qa2','evidence',revision=view['evidence_revision'],ordinals=[1,2],
         execution_id=view['executions'][0]['execution_id'])
    post('qa2','task_finish',qa,result='已验证')
    post('pm','task_return',accept,task_id=dev['id'],note='重复提交状态有问题')
    assert _risk(snapshot)['evidence']['stale']==2
    post('dev','task_log',dev,hours=1,remaining=0,note='重新开发')
    post('dev','task_finish',dev,result='已完成')
    post('qa2','task_log',qa,hours=1,remaining=0,note='复核')
    _finish(project,tested_sr)
    version = snapshot()['versions'][0]
    _run(engine,'failed')
    args = dict(note='已核对', confirm_release=True, exception_reason='旧版凭据不全，按记录复核')
    post('release','version_release',version,denied=True,evidence_token=_risk(snapshot)['evidence_token'],**args)
    _run(engine)
    args.update(evidence_token=_risk(snapshot)['evidence_token'])
    post('release','version_release',version,denied=True,**dict(args,exception_reason=' '))
    result = post('release','version_release',version,**args)
    assert result['release_evidence']['stale']==2 and result['release_gaps']==[tested_sr[0]['id']]
    assert snapshot()['versions'][0]['exception_reason']==args['exception_reason']


def test_acceptance_trace_is_personal_and_revision_specific(assigned, handoff, materials, project, call, monkeypatch):
    from app.models import GenerationJob
    from app.services import jobs, cases

    key, _ = assigned
    session, ref, _ = handoff
    story, _, client, auth = materials
    ids, _, _ = project
    sid = story['id']
    before = call('qa', sid=sid)
    assert before['snapshot']['analysis_job_ids'] == [key]
    assert before['snapshot']['analysis_job']['point_count'] > 0
    assert before['snapshot']['analysis_job']['accepted'] == []
    assert key not in str(call('qa2', sid=sid)) and key not in str(call('admin', sid=sid))
    with session() as db:
        job = db.get(GenerationJob, key)
        point = jobs.card_of(job, 'coverage')['items'][0]
        # A historical candidate is not an acceptance receipt. Include it in the
        # reviewed snapshot so the draft does not silently change the matrix.
        point['candidates'] = [dict(id=9999, title='历史候选', revision=1, action='新增')]
        point['case_ids'] = [9999]
        jobs.save(job)
        db.commit()
    path = '/api/jobs/' + key
    detail = client.get(path, headers=auth['qa']).json()
    scope, = [c for m in detail['messages'] for c in m['cards'] if c['type'] == 'coverage']
    action = dict(action='ack', revision=scope['revision'], items=scope['items'], basis='已核对本轮冻结资料')
    checked = client.post(path + '/matrix/recovery', json=action, headers=auth['qa'])
    assert checked.is_success, checked.text
    assert checked.json()['recovery']['verified'] == scope['total_parts']
    with session() as db:
        job = db.get(GenerationJob, key)
        jobs.append(job, '', [dict(type='case_drafts', items=[
            dict(draft_id='accepted1', title='原稿标题', point_ids=[point['id']],
                 steps=[dict(step='提交', expected='成功')])])])
        job.status = 'drafts'
        jobs.save(job)
        db.commit()
    draft = call('qa', sid=sid)
    assert draft['snapshot']['analysis_job']['accepted'] == []
    assert '原稿标题' not in str(draft)
    monkeypatch.setattr(cases, 'sync_index', lambda *a, **kw: None)
    result = client.post('/api/drafts/accept', headers=auth['qa'],
                         json=dict(job_id=key, drafts=[dict(draft_id='accepted1')]))
    assert result.status_code == 200, result.text
    cid, = result.json()['created']
    after = call('qa', sid=sid)
    assert after['revision'] == before['revision']
    assert after['snapshot']['analysis_job']['accepted'] == [
        dict(case_id=cid, revision=1, point_ids=[point['id']])]
    with session() as db:
        entry = db.get(Entry, sid)
        entry.fields = dict(entry.fields, status='测试中')
        db.add(Entry(id=901, project_id=ref['project_id'], kind='tasks',
                     fields=dict(title='测试', type='测试', assignee=ids['qa'], status='进行中',
                                 story_id=sid, tracking_plan_id=81)))
        db.add(TestPlan(id=81, library_id=1, name='内部计划', environment='UAT'))
        db.flush()
        db.add(TestPlanCase(plan_id=81, case_id=cid, case_revision=1))
        db.commit()
        plans.record_execution(db, actor='qa', plan_id=81, case_id=cid, exec_status='passed',
                               actual_result='重复退款被拒绝')
        db.commit()
    view = call('qa', sid=sid)
    bound = call('qa', 'evidence', sid=sid, revision=view['evidence_revision'],
                 ordinals=[1], execution_id=view['executions'][0]['execution_id'])
    assert bound['criteria'][0]['proof']['point_ids'] == [point['id']]
    assert 'point_ids' not in str(call('qa2', sid=sid)['criteria'][0].get('proof'))
    with session() as db:
        db.get(TestCase, cid).revision = 2
        db.commit()
    stale = call('qa', sid=sid)
    assert stale['criteria'][0]['state'] == 'stale'
    assert 'point_ids' not in stale['criteria'][0]['proof']
    assert stale['snapshot']['analysis_job']['accepted'][0]['revision'] == 2
    with session() as db:
        plans.record_execution(db, actor='qa', plan_id=81, case_id=cid, exec_status='passed',
                               actual_result='修订后重新测试通过')
    current = call('qa', sid=sid)
    rebound = call('qa', 'evidence', sid=sid, revision=current['evidence_revision'],
                   ordinals=[1], execution_id=current['executions'][0]['execution_id'])
    assert rebound['criteria'][0]['state'] == 'verified'
    assert 'point_ids' not in rebound['criteria'][0]['proof']
    with session() as db:
        db.get(TestCase, cid).status = 'deleted'
        db.commit()
    assert not call('qa', sid=sid)['snapshot']['analysis_job']['accepted']
    with session() as db:
        job = db.get(GenerationJob, key)
        job.state = dict(job.state, messages=[dict(text='旧格式记录')])
        db.commit()
    legacy = call('qa', sid=sid)['snapshot']
    assert legacy['analysis_job_ids'] == [key] and 'analysis_job' not in legacy
    with session() as db:
        db.get(Profile, ids['qa']).jobs = ['DEV']
        db.commit()
    assert key not in str(call('qa', sid=sid))
