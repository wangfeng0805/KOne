"""Real HTTP actors, per-test local delivery data. No external models or actual work records."""
from datetime import timedelta
from types import SimpleNamespace as NS

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.ai_platform import gateway
from app.main import app
from app.models import FeatureSpec, Library, Profile, TestCase, TestPlan, TestPlanCase, User
from app.services import feature_prd, llm
from app.services.auth import create_token
from app.services.delivery import Entry, Project
from test_delivery_bugs import engine, project, tested_sr
from test_delivery_review import materials, ref

PATH = '/api/story-impact'


@pytest.fixture
def call(project, engine):
    with Session(engine) as db:
        users = {u.username: {"Authorization": "Bearer " + create_token(u)} for u in db.query(User)}
        pid = db.query(Project).one().id
    client = TestClient(app)

    def request(who='pm', action='', code=200, sid=None, **body):
        headers = users[who] if who else {}
        if action == 'mine':
            res = client.get(PATH + '/mine', headers=headers)
        else:
            sid = sid or project[2]()['stories'][0]['id']
            url = f'{PATH}/{pid}/{sid}'
            if action:
                res = client.post(url + '/' + action, json=body, headers=headers)
            else:
                res = client.get(url, headers=headers)
        assert res.status_code == code, res.text
        if code == 200:
            assert 'no-store' in res.headers['cache-control']
        return res.json()
    yield request
    client.close()


def edit(engine, body):
    with Session(engine) as db:
        f = db.get(FeatureSpec, 1)
        f.updated_at += timedelta(days=1)
        feature_prd.set_body(db, f, body, 'pm', f.updated_at)
        db.commit()


def test_locked_versus_current_prd_permissions_and_freshness(call, engine, materials, project):
    ids, post, snapshot = project
    story, history, _, _ = materials
    post('pm', 'story_submit', story, prd_revisions=[ref()], prd='保密补充')
    post('lead', 'story_review', story, passed=True, note='通过')
    post('dev', 'story_design', story, design='内部方案')
    post('lead', 'story_tech', story, passed=True, note='通过')
    before = call()
    assert not before['documents'][0]['changed']
    assert before['snapshot']['design_titles'] and before['snapshot']['design'] == '内部方案'
    edit(engine, '新增规则：最多1次，异常待定')
    data = call()
    doc = data['documents'][0]
    assert doc['changed'] and doc['revision_id'] == 1 and doc['current_revision_id'] == 5
    assert '旧版规则' in str(doc['removed']) and '新增规则' in str(doc['added'])
    assert '待定' in str(data['findings'])
    assert any(x['role'] == 'UI' and not x['owner_id'] for x in data['impacts'])
    assert data['criteria'][0]['status'] == '缺少证据'
    assert data['can_request'] and data['can_model']
    call(None, code=401)
    call('pm', sid=story['request_id'], code=404)
    for who in ('pm2', 'peer'):
        limited = call(who)
        assert limited['restricted'] and not limited['can_model'] and not limited['can_request']
        for secret in ('保密', '新增规则', '内部方案', '原始设计', '旧版规则'):
            assert secret not in str(limited)
        call(who, 'review', 403, revision=data['revision'])
    key = next(i['key'] for i in data['impacts'] if i['owner_id'] == ids['lead'])
    call('pm', 'request', 409, revision=before['revision'], note='复核', keys=[key])
    submitted = call('pm', 'request', revision=data['revision'], note='保密交接', keys=[key])
    assert submitted['history'][0]['items'][0]['owner'] == 'lead'
    assert '保密交接' not in str(call('peer'))
    assert call('lead', 'mine')['items']
    with Session(engine) as db:
        db.get(Profile, ids['lead']).jobs = ['DEV']
        db.commit()
    assert not call('lead', 'mine')['items'] and '保密交接' not in str(call('lead'))
    edit(engine, '另一版内容')
    assert call()['history'][0]['stale']
    assert history()['items'][0]['documents'][0]['revision_id'] == 1


def test_request_replay_unassigned_and_replies(call, tested_sr, project, engine):
    ids, post, snapshot = project
    state = snapshot()
    info = call()
    by_role = {i['role']: i for i in info['impacts']}
    keys = [by_role['测试']['key'], by_role['后端']['key']]
    assert by_role['测试']['owner_id'] == ids['qa2']
    assert not call('dev')['can_request']
    form = dict(keys=keys, note='按新规则重新核对', revision=info['revision'])
    call('dev', 'request', 403, **form)
    call('pm', 'request', 422, **dict(form, note='  '))
    call('pm', 'request', 422, **dict(form, keys=['fake']))
    call('pm', 'request', 422, **dict(form, keys=keys * 2))
    call('pm', 'request', 422, **form, owner_id=ids['dev'])
    updated = call('pm', 'request', **form)
    row = updated['history'][0]
    call('pm', 'request', 409, **form)
    call('pm', 'request', 409, **dict(form, revision=updated['revision']))
    assert len(call('dev', 'mine')['items']) == 1
    assert not call('qa', 'mine')['items']
    response = dict(id=row['id'], revision=updated['revision'], result='已复核', key=keys[0])
    call('dev', 'reply', 403, **response)
    call('admin', 'reply', 403, **response)
    reply = call('qa2', 'reply', **response)
    assert '已复核' in str(reply['history']) and not call('qa2', 'mine')['items']
    call('qa2', 'reply', 409, **response)
    call('qa2', 'reply', 409, **dict(response, revision=reply['revision']))
    with Session(engine) as db:
        p = db.query(Project).one()
        roles = {k:v for k,v in p.settings['roles'].items() if k != str(ids['dev'])}
        p.settings = dict(p.settings, roles=roles)
        db.commit()
    assert not call('dev', 'mine')['items']
    call('dev', code=403)
    assert state['stories'] == snapshot()['stories']


def test_criteria_evidence_not_equal_to_plan_pass(call, tested_sr, project, engine):
    ids, post, snapshot = project
    story, _, qa, _ = tested_sr
    with Session(engine) as db:
        db.add(Library(id=1, name='库'))
        db.add(Profile(user_id=ids['pm'], jobs=['PM']))
        db.add(Profile(user_id=ids['qa2'], jobs=['QA']))
        db.add(TestPlan(id=31, library_id=1, name='订单测试'))
        db.add(TestCase(id=4321, library_id=1, title='重复点击只创建单笔订单'))
        db.flush()
        db.add(TestPlanCase(case_id=4321, plan_id=31, exec_status='passed', case_revision=1))
        sr = db.get(Entry, story['id'])
        sr.fields = dict(sr.fields, criteria='重复点击只创建单笔订单。\n异常退款五分钟内到账')
        db.commit()
    post('qa2', 'task_track_plan', qa, plan_id=31)
    assert '#4321' not in str(call('pm'))
    c = call('qa2')['criteria']
    assert len(c) == 2 and '4321' in str(c[0]['evidence']) and '通过' in str(c[0]['evidence'])
    assert '4321' not in str(c[1]['evidence']) and c[1]['status'] == '缺少证据'
    assert all(i['status'] != '已通过' for i in c)


def test_ai_review_is_opt_in_constrained_and_current(call, materials, project, engine, monkeypatch):
    story, *_ = materials
    project[1]('pm', 'story_submit', story, prd_revisions=[ref()], prd='Client Secret = fixture-secret-321\ncontact=billing@example.test')
    captured = []
    def complete(client, key, **params):
        captured.append((key, params))
        return NS(choices=[NS(message=NS(content='{"findings":[{"title":"退款时限","detail":"请明确退款时限","level":"建议","quote":"旧版规则"}]}'))])
    monkeypatch.setattr(gateway, 'complete', complete)
    monkeypatch.setattr(llm, 'chat_client', lambda: object())
    current = call()
    assert not captured
    result = call('pm', 'review', revision=current['revision'])
    assert '退款时限' in str(result)
    assert len(captured) == 1 and captured[0][0] == 'product.review'
    assert 'fixture-secret-321' not in str(captured) and 'billing@example.test' not in str(captured)
    assert '旧版规则' in str(captured) and 'privatefile' not in str(captured) and '/api/' not in str(captured)
    edit(engine, '已更新')
    call('pm','review',409,revision=current['revision'])
    assert len(captured) == 1
    monkeypatch.setattr(gateway, 'complete', lambda *a, **kw: None)
    call('pm', 'review', 502, revision=call()['revision'])


def test_pending_inbox_hides_stale_and_never_reloads_private_text(call, materials, engine, project, monkeypatch):
    from app.services import story_evidence
    story, *_ = materials
    project[1]('pm', 'story_submit', story, prd_revisions=[ref()])
    data = call('pm', 'request', revision=call()['revision'], note='核对新版', keys=['lead'])
    with monkeypatch.context() as light:
        light.setattr(story_evidence, 'compare', lambda *args: pytest.fail('Inbox loaded PRD text'))
        light.setattr(story_evidence, 'criteria', lambda *args: pytest.fail('Inbox queried cases'))
        assert call('lead', 'mine')['items'][0]['title'] == story['title']
        edit(engine, '新版本')
        assert not call('lead', 'mine')['items']
    stale = call('lead')
    assert stale['history'][0]['stale']
    call('lead', 'reply', 409, id=data['history'][0]['id'], key='lead', result='旧结果',
         revision=stale['revision'])
    next_run = call('pm', 'request', revision=call()['revision'], note='核对最新版本', keys=['lead'])
    assert len(next_run['history']) == 2 and len(call('lead', 'mine')['items']) == 1


def test_model_must_quote_source_and_cannot_return_revoked_material(call, materials, project, engine, monkeypatch):
    ids, post, _ = project
    story, *_ = materials
    post('pm', 'story_submit', story, prd_revisions=[ref()])
    rev = call()['revision']
    monkeypatch.setattr(llm, 'chat_client', lambda: object())

    def complete(*a, **kw):
        return NS(choices=[NS(message=NS(content='{"findings":[{"title":"退款时限","detail":"时限","quote":"无此原文"}]}'))])

    monkeypatch.setattr(gateway, 'complete', complete)
    call('pm', 'review', 502, revision=rev)

    def revoke(*a, **kw):
        with Session(engine) as db:
            db.get(Profile, ids['pm']).jobs = ['DEV']
            db.commit()
        out = complete()
        out.choices[0].message.content = out.choices[0].message.content.replace('无此原文', '旧版规则')
        return out

    monkeypatch.setattr(gateway, 'complete', revoke)
    call('pm', 'review', 403, revision=rev)


def test_delta_matches_real_affected_tasks_and_cases_only_for_qa(call, project, engine, materials):
    story, *_ = materials
    ids, post, snapshot = project
    post('pm', 'story_submit', story, prd_revisions=[ref()])
    pid = snapshot()['project']['id']
    with Session(engine) as db:
        db.add(TestPlan(id=41, library_id=1, name='验收测试'))
        db.add(TestCase(id=4322, library_id=1, title='不可重复退款'))
        db.add(TestCase(id=4323, library_id=1, title='短信取消订阅'))
        db.flush()
        db.add_all([TestPlanCase(case_id=i, plan_id=41, exec_status='unexecuted') for i in (4322,4323)])
        for kind,who,title in [('后端','dev','【后端】退款接口'),('测试','qa','【测试】验证退款')]:
            db.add(Entry(project_id=pid, kind='tasks', fields=dict(
                story_id=story['id'], type=kind, title=title, status='未开始', assignee=ids[who],
                tracking_plan_id=41 if kind == '测试' else 0)))
        db.commit()
    edit(engine, '退款接口不可重复退款')
    visible = call('qa')['impacts']
    dev = next(i for i in visible if i['role']=='后端')
    assert '退款接口不可重复退款' in dev['reason']
    assert '#4322' in str(visible) and '#4323' not in str(visible)
    assert '#4322' not in str(call('pm')['impacts'])


def test_parallel_requests_write_once_without_changing_ledger(call, project, tested_sr, engine):
    from concurrent.futures import ThreadPoolExecutor
    from app.services.story_impact import RecheckItem
    ids, post, snapshot = project
    story = tested_sr[0]
    original = snapshot()['project']
    url = f"{PATH}/{original['id']}/{story['id']}/request"
    with Session(engine) as db:
        headers = {'Authorization': 'Bearer ' + create_token(db.get(User, ids['pm']))}
    data = dict(revision=call()['revision'], keys=['lead'], note='复核接口')

    def submit():
        client = TestClient(app)
        try:
            return client.post(url, json=data, headers=headers).status_code
        finally:
            client.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        reqs = [pool.submit(submit) for _ in range(2)]
        assert sorted(f.result(timeout=10) for f in reqs) == [200, 409]
    with Session(engine) as db:
        assert db.query(RecheckItem).count() == 1
    assert original['revision'] == snapshot()['project']['revision']


def test_identical_stories_must_not_share_preview(call, engine, project, tested_sr):
    ids, post, snapshot = project
    story = tested_sr[0]
    with Session(engine) as db:
        p = db.query(Project).one()
        source = db.get(Entry, story['id'])
        duplicate = Entry(project_id=p.id, kind='stories', fields=source.fields)
        db.add(duplicate)
        db.flush()
        second = duplicate.id
        for t in db.query(Entry).filter_by(kind='tasks'):
            db.delete(t)
        db.commit()
    first = call(sid=story['id'])
    assert first['revision'] != call(sid=second)['revision']
    call('pm', 'request', 409, sid=second, revision=first['revision'], keys=['lead'], note='检查')
