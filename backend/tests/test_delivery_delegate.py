"""A reviewed handoff uses the real dispatch queue with isolated fixtures and no network."""
import pytest
from sqlalchemy.orm import sessionmaker

from app.ai_platform import dispatch
from app.api import chat, delegation
from app.models import GenerationJob, FeaturePrdRevision, FeatureSpec, DraftReceipt
from app.services import external_docs, feature_prd, jobs, llm, self_review
from app.services.delivery import Project
from test_delivery_bugs import engine, project
from test_delivery_review import materials, ref

URL = '/api/delivery/delegate'


def mock_review_drafts(monkeypatch, point_ids):
    def drafts(*args, **kwargs):
        action = kwargs['card_action']
        assert action['_review_only'] and not action['_database']
        yield dict(type='card', card=dict(type='case_drafts', items=[
            dict(title='重复提交订单只扣款一次', requirement_ids='#99999',
                 steps=[dict(step='重复提交相同订单号', expected='返回原订单'),
                        dict(step='再次退款', expected='已退款不可重退')],
                 point_ids=point_ids)]))

    monkeypatch.setattr(jobs.loop, 'run_chat', drafts)
    monkeypatch.setattr(self_review, '_ask', lambda payload: None)


@pytest.fixture
def handoff(engine, project, materials, monkeypatch):
    ids, post, snapshot = project
    story, get, client, auth = materials
    session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    for module in (dispatch, chat, delegation):
        monkeypatch.setattr(module, 'SessionLocal', session)
    queue = []
    monkeypatch.setattr(chat.workers, 'submit', lambda fn, *args: queue.append(lambda: fn(*args)))
    monkeypatch.setattr(llm, 'chat_client', lambda: None)
    monkeypatch.setattr(external_docs, 'ocr_image_bytes', lambda data: '订单确认按钮显示订单金额')
    params = dict(project_id=snapshot()['project']['id'], story_id=story['id'], round_id=1)
    post('pm', 'story_submit', story, prd_revisions=[ref()], prototype='https://example.test')
    assert client.post(URL, json=params, headers=auth['qa']).status_code in (409, 422)
    post('lead', 'story_review', story, passed=True, note='通过')
    post('dev', 'story_design', story, design='相同订单号只扣款一次，重复提交返回原订单')
    assert client.post(URL, json=params, headers=auth['qa']).status_code in (409, 422)
    post('lead', 'story_tech', story, passed=True, note='通过')
    return session, params, queue


def test_delegate_once_to_matrix(handoff, materials):
    session, params, queue = handoff
    story, get, client, auth = materials
    qa = auth['qa']
    assert client.get(URL, params=params, headers=qa).json()['job_id'] is None
    first = client.post(URL, json=params, headers=qa)
    assert first.status_code == 202, first.text
    receipt = first.json()
    key = receipt['job_id']
    assert receipt['worker_name'] and receipt['worker_id']
    assert client.post(URL, json=params, headers=qa).json()['job_id'] == key
    assert len(queue) == 1
    with session() as db:
        feat = db.get(FeatureSpec, 1)
        feature_prd.set_body(db, feat, '更新后规则不可用', 'pm', feat.updated_at)
        db.commit()
    queue.pop()()
    result = client.get(URL, params=params, headers=qa).json()
    assert result['job_id'] == key and result['status'] == 'coverage'
    assert client.get(URL, params=params, headers=auth['qa2']).json()['job_id'] is None
    path = '/api/jobs/' + key
    assert client.get(path, headers=auth['qa2']).status_code == 404
    detail = client.get(path, headers=qa).json()
    assert detail['delegation']['delivery'] and detail['delegation']['sources'] == []
    process = [row for m in detail['messages'] for row in m.get('process', [])]
    sources = [s for row in process for s in row.get('sources', [])]
    assert any(s['kind'] == 'prd' and s['revision'] == 1 and s['usage'] == 'read' for s in sources)
    assert any(s['kind'] == 'story' and s['usage'] == 'cite' for s in sources)
    assert not any(s['kind'] in ('case', 'knowledge', 'rule') for s in sources)
    assert '旧版规则1' not in str(process) and '_pins' not in str(process)
    link = next(s['reader'] for s in sources if s['kind'] == 'prd' and s['usage'] == 'read')
    result = client.get(link, headers=qa)
    assert '旧版规则1' in result.json()['body_text'] and '更新后规则' not in result.text
    assert client.get(link, headers=auth['qa2']).status_code == 404
    card, = [c for m in detail['messages'] for c in m['cards'] if c['type'] == 'coverage']
    assert card['cursor'] == card['total_parts'] and card['cursor'] >= 4
    for phrase in ('旧版规则1', '订单确认按钮', '相同订单号', '技术设计', 'Figma', '研发需求'):
        assert phrase in str(card['items']), phrase
    assert '更新后规则' not in str(detail)
    with session() as db:
        assert not db.query(DraftReceipt).count()
        assert not db.get(GenerationJob, key).state.get('generated')


@pytest.mark.parametrize('stale', [False, True])
def test_review_fallback_needs_current_frozen_sources(handoff, materials, monkeypatch, stale):
    session, params, queue = handoff
    _, _, client, auth = materials
    qa = auth['qa']
    key = client.post(URL, json=params, headers=qa).json()['job_id']
    queue.pop()()
    path = '/api/jobs/' + key
    detail = client.get(path, headers=qa).json()
    assert detail['status'] == 'coverage'
    scope, = [c for m in detail['messages'] for c in m['cards'] if c['type'] == 'coverage']
    assert scope['recovery']['fallback'] == scope['total_parts'] > 0
    monkeypatch.setattr(chat.workers, 'submit', lambda fn, *args: fn(*args))

    def submit(card):
        payload = dict(type='confirm_coverage', revision=card['revision'], items=card['items'])
        return client.post('/api/chat/stream', headers=qa, json=dict(job_id=key, card_action=payload))

    assert submit(scope).status_code == 409
    action = dict(action='ack', revision=scope['revision'], items=scope['items'], basis='核对已冻结的本轮评审资料')
    assert client.post(path + '/matrix/recovery', json=action, headers=auth['qa2']).status_code == 404
    response = client.post(path + '/matrix/recovery', json=action, headers=qa)
    assert response.is_success, response.text
    checked = response.json()
    assert checked['recovery']['verified'] == checked['total_parts']
    visual = next(p for p in checked['items'] if p['source'].startswith('Figma'))
    assert visual['action'] == '待确认' and not visual['selected']
    assert not queue
    with session() as db:
        assert db.get(GenerationJob, key).status == 'coverage'
        assert not db.query(DraftReceipt).count()
        if stale:
            # Simulate corruption of the pinned revision without changing its ID or length.
            revision = db.get(FeaturePrdRevision, 1)
            revision.current_prd = revision.current_prd.replace('旧版规则1', '改版规则1')
        else:
            # Editing the live PRD does not invalidate this round's unchanged revision.
            feat = db.get(FeatureSpec, 1)
            feature_prd.set_body(db, feat, '另一个版本', 'pm', feat.updated_at)
        db.commit()
    if stale:
        assert submit(checked).status_code == 409
        assert not queue
        after = client.get(path, headers=qa).json()
        assert after['status'] == 'coverage'
        saved, = [c for m in after['messages'] for c in m['cards'] if c['type'] == 'coverage']
        assert saved['recovery']['stale'] and not saved['recovery']['verified']
        return

    mock_review_drafts(monkeypatch, [p['id'] for p in checked['items'] if p['selected']])
    assert submit(checked).is_success
    with session() as db:
        job = db.get(GenerationJob, key)
        assert job.status == 'drafts', job.state['messages'][-1]['text']
        assert not db.query(DraftReceipt).count()


def test_concurrent_delegation_and_next_round(handoff, materials, project):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from test_delivery_intake import STORY
    from app.services.delivery_analysis import ReviewJob

    session, params, queue = handoff
    story, get, client, auth = materials
    _, post, _ = project
    qa = auth['qa']
    barrier = Barrier(2)

    def assign():
        barrier.wait(timeout=10)
        reply = client.post(URL, json=params, headers=qa)
        assert reply.status_code == 202, reply.text
        return reply.json()['job_id']

    with ThreadPoolExecutor(2) as pool:
        tasks = [pool.submit(assign) for _ in range(2)]
        old, same = [f.result(timeout=15) for f in tasks]
    assert same == old and len(queue) == 1
    with session() as db:
        assert db.query(ReviewJob).count() == db.query(GenerationJob).count() == 1
    queue.pop()()
    other = client.post(URL, json=params, headers=auth['qa2']).json()['job_id']
    assert other != old
    queue.pop()()
    post('pm', 'story_edit', story, note='版本更新', **dict(STORY, title='退款二次评审'))
    assert client.post(URL, json=params, headers=qa).status_code == 409
    assert client.get(URL, params=params, headers=qa).json()['job_id'] == old
    post('pm', 'story_submit', story, prd_revisions=[ref()])
    post('lead', 'story_review', story, passed=True, note='再次通过')
    post('dev', 'story_design', story, design='二次技术设计')
    post('lead', 'story_tech', story, passed=True, note='通过')
    new = client.post(URL, json=dict(params, round_id=2), headers=qa).json()['job_id']
    assert new != old and len(queue) == 1
    queue.pop()()
    assert '二次技术设计' in client.get('/api/jobs/'+new, headers=qa).text
    assert '二次技术设计' not in client.get('/api/jobs/'+old, headers=qa).text
    # Historical results remain readable but a superseded approval is no longer actionable.
    old_url = f"/api/jobs/{old}/matrix"
    card = client.get(old_url + "/analysis", headers=qa).json()
    assert card["recovery"]["stale"]
    action = dict(items=card["items"], revision=card["revision"], action="ack", basis="旧轮次依据")
    assert client.post(old_url + "/recovery", headers=qa, json=action).status_code == 409


def test_only_review_ids_are_accepted_and_access_is_rechecked(handoff, materials, project):
    session, params, queue = handoff
    ids, _, _ = project
    _, _, client, auth = materials
    for wrong in (dict(sources=['database']), dict(worker_id='fake'), dict(design='伪造'),
                  dict(project_id=True), dict(story_id=0), dict(round_id='1')):
        response = client.post(URL, json={**params, **wrong}, headers=auth['qa'])
        assert response.status_code == 422, response.text
    for who in ('pm', 'peer'):
        assert client.post(URL, json=params, headers=auth[who]).status_code == 403
        assert client.get(URL, params=params, headers=auth[who]).status_code == 403
    assert not queue
    key = client.post(URL, json=params, headers=auth['qa']).json()['job_id']
    with session() as db:
        proj = db.get(Project, params['project_id'])
        roles = dict(proj.settings['roles'])
        roles.pop(str(ids['qa']))
        proj.settings = dict(proj.settings, roles=roles)
        db.commit()
    queue.pop()()
    with session() as db:
        job = db.get(GenerationJob, key)
        assert job.status == 'failed'
        assert not job.state.get('delivery_ocr')
    assert client.get('/api/jobs/'+key, headers=auth['qa']).status_code == 403
    assert client.get(URL, params=params, headers=auth['qa']).status_code == 403


@pytest.mark.parametrize('text', ['', '示例余额为一百元'])
def test_design_evidence_needs_confirmation(handoff, materials, monkeypatch, text):
    from app.services import resolution
    session, params, queue = handoff
    _, _, client, auth = materials
    monkeypatch.setattr(external_docs, 'ocr_image_bytes', lambda data: text)
    key = client.post(URL, json=params, headers=auth['qa']).json()['job_id']
    queue.pop()()
    with session() as db:
        job = jobs.load(db, 'qa', key)
        assert job.status == 'coverage'
        card = jobs.card_of(job, 'coverage')
        visual = [p for p in card['items'] if p['source'].startswith('Figma')]
        assert visual and all(p['action'] == '待确认' and not p['selected'] for p in visual)
        assert all('版本 A' in p['source'] for p in visual)
        monkeypatch.setattr(external_docs, 'ocr_image_bytes', lambda data: pytest.fail('repeated OCR'))
        sources = resolution.load_documents(db, job)
        assert '相同订单号' in str(sources) and '旧版规则1' in str(sources)
        assert not text or text in str(sources)


def test_retry_without_zentao(handoff, materials, monkeypatch):
    from app.schemas import ChatRequest

    session, params, queue = handoff
    _, _, client, auth = materials
    qa = auth['qa']
    with monkeypatch.context() as patch:
        def fail(*args, **kwargs):
            raise RuntimeError('模型调用中断')
        patch.setattr(jobs, 'build_coverage', fail)
        key = client.post(URL, json=params, headers=qa).json()['job_id']
        queue.pop()()
    assert client.get(URL, params=params, headers=qa).json()['status'] == 'failed'
    assert client.post(f'/api/zentao/delegate/{key}/retry', headers=qa).status_code == 409
    with session() as db:
        assert jobs.prepare(db, 'qa', ChatRequest(job_id=key, card_action={'type':'retry'}))[0] == key
    dispatch.pump()
    queue.pop()()
    assert client.get(URL, params=params, headers=qa).json()['status'] == 'coverage'


def test_model_evidence_and_explicit_draft(handoff, materials, project, monkeypatch):
    import json
    from types import SimpleNamespace
    from app.ai_platform import gateway
    from app.schemas import ChatRequest

    session, params, queue = handoff
    ids, _, _ = project
    _, _, client, auth = materials
    received = []
    monkeypatch.setattr(llm, 'chat_client', lambda: object())

    def extract(client, task, **kwargs):
        assert task == 'kasiqa.coverage'
        docs = json.loads(kwargs['messages'][-1]['content'])['sources']
        received.extend(docs)
        rows = [dict(source_id=d['id'], quote=d['text'].splitlines()[0],
                     point='核实' + d['text'].splitlines()[0], clarify=False)
                for d in docs if d['text']]
        rows.append(dict(source_id=1, quote='伪造引文', point='不应保留'))
        rows.append(dict(source_id=1, quote='已退款不可重退', point='验证已退款不可重退'))
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
            content=json.dumps(dict(points=rows))))])

    monkeypatch.setattr(gateway, 'complete', extract)
    key = client.post(URL, json=params, headers=auth['qa']).json()['job_id']
    queue.pop()()
    assert len(received) == 4
    assert '相同订单号' in str(received) and '旧版规则1' in str(received)
    assert '/api/enterprise' not in str(received)
    with session() as db:
        job = jobs.load(db, 'qa', key)
        assert job.status == 'coverage'
        card = jobs.card_of(job, 'coverage')
        assert '不应保留' not in str(card)
        assert job.state['confirmed']['hierarchy']['module_name'] == '下单'
        selected = next(p for p in card['items'] if p['source'].startswith('技术设计'))
        criterion = next(p for p in card['items'] if p['point'] == '验证已退款不可重退')
        point_ids = [selected['id'], criterion['id']]
        items = [dict(p, selected=p['id'] in point_ids) for p in card['items']]
        jobs.prepare(db, 'qa', ChatRequest(job_id=key, card_action=dict(
            type='confirm_coverage', revision=card['revision'], items=items)))

    mock_review_drafts(monkeypatch, point_ids)
    dispatch.pump()
    queue.pop()()
    with session() as db:
        job = jobs.load(db, 'qa', key)
        assert job.status == 'drafts'
        draft, = jobs.card_of(job, 'case_drafts')['items']
        assert draft['requirement_ids'] == f"SR-{params['story_id']}"
        assert '修订 1' in draft['prd_doc'] and '技术设计' in draft['design_doc']
        assert not db.query(DraftReceipt).count()
        # A QA account can lose access to this review after generation.
        proj = db.get(Project, params['project_id'])
        roles = dict(proj.settings['roles'])
        roles.pop(str(ids['qa']))
        proj.settings = dict(proj.settings, roles=roles)
        db.commit()
    assert client.post(f'/api/jobs/{key}/review-ack', json={}, headers=auth['qa']).status_code == 403
    body = dict(job_id=key, drafts=[draft])
    assert client.post('/api/drafts/accept', json=body, headers=auth['qa']).status_code == 403
    with session() as db:
        assert not db.query(DraftReceipt).count()
