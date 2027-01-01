"""Native review automation uses the owner's authority, never the approver's."""
import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import sessionmaker

from app.ai_platform import dispatch, gateway, tracing, model_mode, model_settings
from app.api import chat, delegation
from app.models import DraftReceipt, GenerationJob, Profile, TestCase as Case, TraceEvent
from app.services import external_docs, feature_prd, jobs, llm
from test_delivery_bugs import engine, project
from test_delivery_review import materials, ref

URL = '/api/delivery/delegate'
CONTROL = URL + '/automation'
TRACE = '/api/platform/traces'


def enable_coverage_model(monkeypatch):
    def model(client, scene, **kw):
        payload = json.loads(kw['messages'][-1]['content'])
        if scene == 'kasiqa.coverage':
            data = dict(points=[dict(source_id=d['id'], quote=d['text'].splitlines()[0],
                                     point='验证' + d['text'].splitlines()[0], clarify=False)
                                for d in payload['sources']])
            data['points'].append(dict(source_id=1, quote='已退款不可重退', point='验证已退款不可重退'))
        else:
            data = {}
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(data)))])

    monkeypatch.setattr(llm, 'chat_client', lambda: object())
    monkeypatch.setattr(gateway, 'complete', model)


@pytest.fixture
def prep(engine, project, materials, monkeypatch):
    ids, post, snapshot = project
    story, get, client, auth = materials
    session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    for module in (dispatch, chat, delegation, tracing, gateway):
        monkeypatch.setattr(module, 'SessionLocal', session)
    monkeypatch.setattr(model_settings, '_state', model_settings.State(mode='hybrid'))
    turns = []
    monkeypatch.setattr(chat.workers, 'submit', lambda fn, *args: turns.append(lambda: fn(*args)))
    monkeypatch.setattr(llm, 'chat_client', lambda: None)
    monkeypatch.setattr(external_docs, 'ocr_image_bytes', lambda data: '示例金额100元')
    pid = snapshot()['project']['id']
    params = dict(project_id=pid, story_id=story['id'], round_id=1)

    def subscribe(who='qa', enabled=True, mode='hybrid', **extra):
        return client.put(CONTROL, headers={**auth[who], 'x-ai-mode': mode},
                          json=dict(project_id=pid, enabled=enabled, expected_mode=extra.pop("expected_mode", mode), **extra))

    def submit(visual=False):
        item = ref()
        if not visual:
            from app.models import FeatureSpec
            with session() as db:
                f = db.get(FeatureSpec, 1)
                feature_prd.set_body(db, f, '退款后允许查看流水，重复请求不扣款。', 'pm', f.updated_at)
                db.commit()
            doc = get('review-options')['items'][0]
            item = dict(feature_id=1, revision_id=doc['revisions'][0]['id'], expected_updated_at=doc['updated_at'])
        post('pm', 'story_submit', story, prd_revisions=[item])
        post('lead', 'story_review', story, passed=True, note='产品通过')
        post('dev', 'story_design', story, design='退款请求重复提交返回原订单。')
        assert not turns

    return session, params, turns, subscribe, submit


def test_opt_in_is_per_team_and_only_yourself(prep, materials, project):
    session, params, turns, subscribe, submit = prep
    ids, post, _ = project
    story, get, client, auth = materials
    assert not get('', user='qa')['qa_automation']['enabled']
    assert get('', user='pm')['qa_automation'] is None
    assert subscribe('pm').status_code == subscribe('dev').status_code == 403
    assert subscribe(actor_id=ids['qa2']).status_code == subscribe(sources=['database']).status_code == 422
    assert subscribe(enabled='true').status_code == 422
    assert subscribe(expected_mode=None).status_code == 409
    assert subscribe(expected_mode='local').status_code == 409
    assert not get('', user='qa')['qa_automation']['enabled']
    assert subscribe(expected_mode='hybrid').json()['mine']
    assert get('', user='qa')['qa_automation']['mode'] == 'hybrid'
    assert subscribe('qa2').status_code == 409
    assert subscribe('qa2', enabled=False).status_code == 403
    assert subscribe('admin', enabled=False).is_success
    submit()
    post('lead', 'story_tech', story, passed=True, note='通过')
    assert subscribe('qa2').is_success
    assert not turns  # No backfill of existing rounds.
    assert client.get(URL, params=params, headers=auth['qa2']).json()['job_id'] is None


def test_approved_once_under_owner_mode_to_self_review(prep, project, materials, monkeypatch):
    session, params, turns, subscribe, submit = prep
    _, post, _ = project
    story, get, client, auth = materials
    assert subscribe().is_success
    submit()
    post('lead', 'story_tech', story, passed=False, note='退回技术设计')
    assert not turns
    post('dev', 'story_design', story, design='重复提交退款请求返回原订单。')
    post('lead', 'story_tech', story, passed=True, note='通过')
    params['round_id'] = 2
    assert len(turns) == 1
    key = client.get(URL, params=params, headers=auth['qa']).json()['job_id']
    assert key and client.post(URL, json=params, headers=auth['qa']).json()['job_id'] == key
    assert client.get(URL, params=params, headers=auth['qa2']).json()['job_id'] is None
    with session() as db:
        job = db.query(GenerationJob).one()
        assert job.owner == 'qa' and job.state['ai_mode'] == 'hybrid'
        assert job.state['delegation']['auto_dispatch'] and not job.state['delegation']['sources']

    def drafts(*args, **kwargs):
        assert model_mode.current_mode() == 'hybrid'
        assert kwargs['card_action']['_database'] is False
        assert kwargs['card_action']['_review_only'] is True
        points = json.loads(args[2].split('测试点清单：\n')[-1].split('\n')[0])
        yield dict(type='card', card=dict(type='case_drafts', items=[
            dict(title='核实' + p['id'], steps=[dict(step='提交重复退款', expected='返回原订单')],
                 point_ids=[p['id']]) for p in points]))

    enable_coverage_model(monkeypatch)
    monkeypatch.setattr(jobs.loop, 'run_chat', drafts)
    turns.pop()()
    with session() as db:
        job = db.get(GenerationJob, key)
        assert job.status == 'drafts', job.state['messages'][-1]['text']
        review = jobs.card_of(job, 'case_drafts')['self_review']
        count = len(jobs.card_of(job, 'coverage')['items'])
        assert jobs.display_card(db, job, jobs.card_of(job, 'coverage'))['required_coverage']['covered'] == 1
        assert review['checked'] > 0 and count > 0
        assert not db.query(DraftReceipt).count() and not db.query(Case).count()
    assert not turns
    def current(who):
        return client.get('/api/insights/efficiency', headers=auth[who]).json()['current']
    metrics = current('qa')
    assert metrics['dispatched'] == metrics['autonomous'] == 1
    assert metrics['auto_points'] == count and metrics['pending_points'] == 0
    assert metrics['checked'] == review['checked'] and metrics['fixed'] == review['fixed']
    assert metrics['issues'] == len(review['issues'])
    assert metrics['unchecked'] == int(not review['model_available'])
    assert metrics['adopted'] == metrics['decided'] == current('qa2')['dispatched'] == 0


def test_cockpit_missed_only_for_current_approved_owner(prep, materials, project, monkeypatch):
    from test_delivery_review import STORY
    session, params, turns, subscribe, submit = prep
    ids, post, snapshot = project
    story, get, client, auth = materials
    assert subscribe().is_success
    submit()
    def full(*args, **kwargs):
        raise HTTPException(429, '队列已满')
    monkeypatch.setattr(dispatch, 'enqueue', full)
    post('lead', 'story_tech', story, passed=True, note='通过')

    def count(who):
        result = client.get('/api/insights/cockpit', headers=auth[who])
        assert result.is_success and '队列已满' not in result.text
        return next(p['missed'] for p in result.json()['projects'] if p['id'] == params['project_id'])

    assert count('qa') == 1 and not turns
    assert count('qa2') == count('admin') == count('pm') == 0
    assert subscribe(enabled=False).is_success
    assert count('qa') == 1
    with session() as db:
        db.get(Profile, ids['qa']).jobs = ['DEV']
        db.commit()
    assert count('qa') == 0
    with session() as db:
        db.get(Profile, ids['qa']).jobs = ['QA']
        db.commit()
    assert count('qa') == 1
    post('pm', 'story_edit', story, note='需求更新', **dict(STORY, title='新版需求'))
    assert count('qa') == 0 and not get('', user='qa')['qa_automation']['missed']


@pytest.mark.parametrize('reason', ['queue', 'privilege', 'mode'])
def test_failed_automation_never_reverts_approval(prep, materials, project, monkeypatch, reason):
    session, params, turns, subscribe, submit = prep
    ids, post, _ = project
    story, get, client, auth = materials
    assert subscribe().is_success
    submit()
    with monkeypatch.context() as patch:
        if reason == 'queue':
            def full(*a, **k):
                raise HTTPException(429, '排队已满')
            patch.setattr(dispatch, 'enqueue', full)
        elif reason == 'mode':
            patch.setattr(model_settings, '_state', model_settings.State(mode='local'))
        else:
            with session() as db:
                db.get(Profile, ids['qa']).jobs = ['DEV']
                db.commit()
        post('lead', 'story_tech', story, passed=True, note='通过')
    assert get()['items'][0]['status'] == '已通过'
    assert not turns
    with session() as db:
        assert not db.query(GenerationJob).count()
        if reason == 'privilege':
            db.get(Profile, ids['qa']).jobs = ['QA']
            db.commit()
    assert not get('', user='pm')['qa_automation']
    with session() as db:
        from app.models import User
        from app.services import review_dispatch
        team = project[2]()['project']
        teams = [dict(team, id=params['project_id']+1), team]
        assert review_dispatch.missed_counts(db, teams, db.get(User, ids['qa'])) == {params['project_id']: 1}
        assert review_dispatch.missed_counts(db, teams, db.get(User, ids['qa2'])) == {}
    missed = get('', user='qa')['qa_automation']['missed'][0]
    assert missed['story_id'] == params['story_id']
    if reason == 'mode':
        assert '模型模式' in missed['reason']
    assert client.post(URL, json=params, headers=auth['qa']).is_success
    assert not get('', user='qa')['qa_automation']['missed']


def test_automatic_visual_review_and_admin_metadata_only(prep, materials, project, monkeypatch):
    session, params, turns, subscribe, submit = prep
    _, post, _ = project
    story, get, client, auth = materials
    assert subscribe().is_success
    submit(visual=True)
    post('lead', 'story_tech', story, passed=True, note='通过')
    from app.services import resolution
    def fake(stage, items, sources):
        assert not any(d['title'].startswith('Figma') for d in sources.values())
        return {}
    enable_coverage_model(monkeypatch)
    monkeypatch.setattr(resolution, '_proposals', fake)
    turns.pop()()
    with session() as db:
        job = db.query(GenerationJob).one()
        key = job.id
        assert job.status == 'coverage'
        card = jobs.card_of(job, 'coverage')
        visual = next(p for p in card['items'] if p['source'].startswith('Figma'))
        assert visual['id'] in card['pending_ids'] and not visual['selected']
        assert not db.query(DraftReceipt).count()
        with tracing.capture('qa', key):
            tracing.activity('核对资料', {'text':'保密文档1'})
            tracing.warning('内部告警', HTTPException(409, '未经脱敏的消息'))
        for e in db.query(TraceEvent).filter_by(job_id=key):
            assert e.story_id == f"SR-{params['story_id']}"
            assert e.detail['project_id'] == params['project_id']
            assert '保密文档' not in str(e.detail) and '未经脱敏' not in str(e.detail)
    assert client.get(TRACE, headers=auth['qa']).status_code == 403
    admin = auth['admin']
    assert client.get(TRACE, headers=admin, params={'story_id':str(story['id'])}).json()['total'] == 0
    code = 'SR-' + str(story['id'])
    index = client.get(TRACE, headers=admin, params={'story_id':code}).json()
    assert index['total'] == 1 and index['items'][0]['story_id'] == code
    path = TRACE + '/' + key
    from app.models import SupportTicket, TicketJob
    with session() as db:
        ticket = SupportTicket(author_id=project[0]['qa'], content='反馈材料正文')
        db.add(ticket)
        db.flush()
        db.add(TicketJob(ticket_id=ticket.id, job_id=key, story_id=code))
        db.commit()
    result = client.get(path, headers=admin)
    assert result.json()['feedback'] == [] and '反馈材料正文' not in result.text
    assert '退款接口' not in result.text
    assert client.get(path, headers=auth['qa2']).status_code == 403
    events = result.json()['events']
    assert any(e['label'] == '自动委派小卡' for e in events)
    for e in events:
        if not e['has_detail']:
            continue
        detail = client.get(path + '/events/' + e['id'], headers=admin).json()['detail']
        assert detail['round_id'] == 1 and '保密文档' not in str(detail)


def test_subscription_ignores_reviewer_cloud_choice_and_masks_private_metadata(prep, materials, project):
    session, params, turns, subscribe, submit = prep
    ids, post, snapshot = project
    story, get, client, auth = materials
    assert subscribe(mode='cloud').status_code == 403
    assert subscribe().is_success
    submit()
    latest = snapshot()['project']
    body = dict(op='story_tech', project_id=latest['id'], id=story['id'],
                revision=latest['revision'], passed=True, note='通过')
    response = client.post('/api/delivery', json=body, headers={**auth['admin'], 'x-ai-mode':'cloud'})
    assert response.is_success
    assert 'job_id' not in response.text
    assert len(turns) == 1
    with session() as db:
        assert db.query(GenerationJob).one().state['ai_mode'] == 'hybrid'
    assert subscribe(enabled=False).is_success
    turns.pop()()
    assert client.get(URL, params=params, headers=auth['qa']).json()['status'] == 'coverage'  # disable affects future only


def test_internal_review_never_reads_or_adds_private_memories(prep, monkeypatch):
    from types import SimpleNamespace
    from app.services import user_memory
    session, *_ = prep
    def forbidden(*args, **kwargs):
        pytest.fail('评审资料不可混入个人长期记忆')
    monkeypatch.setattr(user_memory, 'recall_for_prompt', forbidden)
    monkeypatch.setattr(user_memory, 'record_from_turn_async', forbidden)
    monkeypatch.setattr(jobs.loop, 'chat_client', lambda: object())
    def answer(*args, **kwargs):
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='仅本轮', tool_calls=[]))])
    monkeypatch.setattr(gateway, 'complete', answer)
    with session() as db:
        events = list(jobs.loop.run_chat(db, 'qa', '这个需求有哪些疑问？', 'isolated-review', 1, None,
                                         card_action=dict(type='question', _review_only=True, _database=False)))
        assert any(e.get('text') == '仅本轮' for e in events)
