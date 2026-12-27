"""Preflight via HTTP with real revision selection, indexing and access checks in an isolated DB."""
import json
from contextlib import nullcontext
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy.orm import Session

from app.ai_platform import gateway, spaces
from app.models import ArchiveDocument, EnterpriseSource, FeatureSpec, Profile, User
from app.services import enterprise as ek, llm
from app.services.delivery_review import ReviewRound
from test_delivery_bugs import engine, project
from test_delivery_review import materials, ref
from test_prd_publication import another, approve, edit, submit


@pytest.fixture
def model(monkeypatch):
    monkeypatch.setattr(ek, '_model', lambda: '')
    state = SimpleNamespace(calls=[], change=None, findings=[])
    monkeypatch.setattr(llm, 'chat_client', lambda: object())
    monkeypatch.setattr(gateway, 'track', lambda actor: nullcontext())

    def complete(client, scene, **kwargs):
        assert scene == 'product.review'
        state.calls.append(json.loads(kwargs['messages'][1]['content']))
        if state.change:
            state.change()
        message = SimpleNamespace(content=json.dumps(dict(findings=state.findings)))
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])
    monkeypatch.setattr(gateway, 'complete', complete)
    return state


def rule(db, title='退款标准', text='只支持七天退款', **scope):
    fields = dict(library_id=1, space_id=spaces.bind(db, 1).id, folder='产品', source='yuque',
                  url='https://www.yuque.com/test/' + title, product='商品系统', module='下单',
                  project='', version='', status='pending', allow_ai=True, allow_product=True)
    source = EnterpriseSource(**dict(fields, **scope))
    ek.promote_text(db, source, title, text, 'admin')
    db.flush()
    return source


def check_story(materials, project, actor='pm', **fields):
    story, _, client, auth = materials
    p = project[2]()['project']
    payload = dict(op='story_submit', project_id=p['id'], id=story['id'], revision=p['revision'],
                   confirmed=True, prd_revisions=[ref()])
    return client.post('/api/delivery/review-precheck', headers=auth[actor], json=dict(payload, **fields))


def check_editor(materials, actor='pm', feature=1, **fields):
    _, _, client, auth = materials
    body = dict(library_id=1, expected_updated_at=ref()['expected_updated_at'], confirmed=True)
    return client.post(f'/api/enterprise/features/{feature}/precheck', headers=auth[actor], json=dict(body, **fields))


def test_pinned_revision_against_current_publication_not_newer_draft_or_superseded_rule(engine, project, materials, model):
    _, post, snapshot = project
    first, get, *_ = materials
    submit(post, first, ref())
    approve(post, first)
    second = another(post)
    submit(post, second, edit(engine, '只支持七天退款'))
    approve(post, second)
    third = another(post)
    pinned = edit(engine, '支持十四天退款')
    draft = edit(engine, '支持三十天退款')
    pinned['expected_updated_at'] = draft['expected_updated_at']
    with Session(engine) as db:
        db.get(FeatureSpec, 1).version = 'v2'
        db.commit()
    original = snapshot()['project']['revision']
    model.findings = [dict(category='规则冲突', level='高', title='退款期限不同', detail='退款期限延长',
                           suggestion='说明变更生效日期', document=1, quote='支持十四天退款',
                           rule=1, rule_quote='只支持七天退款')]
    params = dict(id=third['id'], prd_revisions=[pinned], prd='确认退款行为')
    response = check_story(materials, project, 'admin', **params)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result['mode'] == 'ai' and result['rule_count'] == 1
    assert 'no-store' in response.headers['cache-control']
    assert result['findings'][0]['rule']['version'] == 'v1'
    assert result['findings'][0]['rule']['revision'] == 2
    text = str(model.calls[0])
    assert all(word in text for word in ['已退款不可重退', '确认退款行为', '支持十四天退款', '只支持七天退款'])
    assert all(word not in text for word in ['旧版规则', '三十天', '本轮临时意见'])
    assert snapshot()['project']['revision'] == original
    assert not get(story_id=third['id'])['items']
    # The signature cannot be transferred to an edited form or a different actor.
    for actor, selected, supplement in [('admin', draft, params['prd']), ('pm', pinned, params['prd']),
                                        ('admin', pinned, '新补充')]:
        post(actor, 'story_submit', third, prd_revisions=[selected], prd=supplement,
             precheck_token=result['token'], denied=True)
    submitted = post('admin', 'story_submit', third, prd_revisions=[pinned], prd=params['prd'],
                     precheck_token=result['token'])
    assert submitted['status'] == '待产品评审' and len(model.calls) == 1
    with Session(engine) as db:
        assert db.query(EnterpriseSource).one().revision == 2
        assert db.get(FeatureSpec, 1).current_prd == '支持三十天退款'


def test_editor_current_authorized_corpus_only(engine, materials, model):
    saved = edit(engine, '退款规则调整，支持十四天退款')
    with Session(engine) as db:
        rule(db)
        for i, extra in enumerate([dict(allow_product=False), dict(allow_ai=False), dict(library_id=2),
                                   dict(space_id='elsewhere'), dict(module='发票'), dict(product='其他产品'),
                                   dict(project='私有'), dict(version='v0'), dict(knowledge_type='技术设计')]):
            rule(db, f'隐藏规则{i}', f'退款隐藏{i}', **extra)
        ek.revoke(db, rule(db, '撤回', '退款曾经允许'), 'admin')
        for status in ['unverified', 'partial_deprecated', 'deprecated']:
            src = rule(db, status, '退款归档' + status)
            db.add(ArchiveDocument(library_id=1, source_key=status, title=status, status=status,
                                   promoted_source_id=src.id, imported_at=datetime.now(timezone.utc)))
        db.commit()
    res = check_editor(materials, expected_updated_at=saved['expected_updated_at'])
    assert res.status_code == 200, res.text
    assert res.json()['mode'] == 'ai' and res.json()['rule_count'] == 1
    assert [r['text'] for r in model.calls[0]['rules']] == ['只支持七天退款']
    with Session(engine) as db:
        assert not db.query(ReviewRound).count()
        assert db.get(FeatureSpec, 1).current_prd == '退款规则调整，支持十四天退款'


def test_precheck_permission_confirmation_and_invalid_version(materials, project, model):
    for extra in [dict(confirmed=False), dict(confirmed=1), dict(prd_revisions=[ref(), ref()]),
                  dict(prd_revisions=[ref(2, 2)]), dict(prd_revisions=[ref(3, 3)]), dict(prd_revisions=[ref(1, 2)]),
                  dict(prd_revisions=[ref(4, 4)], library_id=2), dict(revision=0), dict(actor='dev'),
                  dict(project_id=123456), dict(prototype='bad'), dict(op='story_edit')]:
        res = check_story(materials, project, **extra)
        assert res.status_code in (403, 409, 422), (extra, res.text)
    for extra in [dict(actor='peer'), dict(feature=2), dict(feature=4, library_id=2), dict(confirmed=False),
                  dict(current_prd='伪造'), dict(expected_updated_at='2023-01-01')]:
        res = check_editor(materials, **extra)
        assert res.status_code in (403, 409, 422), (extra, res.text)
    assert not model.calls


@pytest.mark.parametrize('during', ['grant', 'role', 'prd', 'source'])
def test_recheck_access_after_inference(engine, project, materials, model, during):
    ids, _, snapshot = project
    saved = edit(engine, '退款规则为十四天')
    with Session(engine) as db:
        rule(db)
        db.commit()

    def change():
        with Session(engine) as db:
            if during == 'grant':
                db.query(EnterpriseSource).one().allow_product = False
            if during == 'source':
                ek.promote_text(db, db.query(EnterpriseSource).one(), '退款规则', '改为十天退款', 'admin')
            if during == 'role':
                db.get(Profile, ids['pm']).jobs = ['DEV']
            if during == 'prd':
                db.get(FeatureSpec, 1).current_prd = '不同的正文'
            db.commit()
    model.change = change
    res = check_editor(materials, expected_updated_at=saved['expected_updated_at'])
    assert model.calls[0]['rules']
    assert res.status_code in (403, 409) and 'findings' not in res.text
    assert snapshot()['stories'][0]['status'] == '草稿'


def test_recheck_rule_before_submit_and_manual_path(engine, project, materials, model):
    story, *_ = materials
    _, post, snapshot = project
    with Session(engine) as db:
        rule(db)
        db.commit()
    res = check_story(materials, project)
    assert res.status_code == 200 and res.json()['rule_count']
    with Session(engine) as db:
        ek.revoke(db, db.query(EnterpriseSource).one(), 'admin')
        db.commit()
    post('pm', 'story_submit', story, prd_revisions=[ref()], precheck_token=res.json()['token'], denied=True)
    assert snapshot()['stories'][0]['status'] == '草稿'
    assert post('pm', 'story_submit', story, prd_revisions=[ref()])['status'] == '待产品评审'


def test_link_only_precheck_does_not_fetch_or_publish(project, materials, model):
    story, *_ = materials
    link = 'https://example.test/private'
    res = check_story(materials, project, prd=link, prd_revisions=[])
    assert res.status_code == 200
    assert '已退款不可重退' in str(model.calls) and 'example.test' not in str(model.calls)
    assert not res.json()['rule_count'] and '外链' in str(res.json()['warnings'])
    project[1]('pm', 'story_submit', story, prd=link, precheck_token=res.json()['token'])
    assert check_story(materials, project).status_code == 422


def test_rules_ignore_withdrawn_manual_publication(engine, project, materials, model):
    from app.services import feature_specs
    with Session(engine) as db:
        feature_specs.promote_feature(db, library_id=1, feature_id=1, actor='admin', folder='产品',
                                      allow_product=True, team_confirmed=True)
        db.commit()
    assert check_editor(materials, 'admin', 2).json()['rule_count'] == 1
    with Session(engine) as db:
        feature_specs.update_feature(db, library_id=1, feature_id=1, actor='admin', status='draft')
        db.commit()
    assert check_editor(materials, 'admin', 2).json()['rule_count'] == 0


def test_approved_baseline_when_draft_renamed_and_no_shared_terms(engine, project, materials, model):
    story, *_ = materials
    post = project[1]
    submit(post, story, edit(engine, '仅支持七天内退票'))
    approve(post, story)
    draft = edit(engine, '申请退款的期限延长至 14 日。')
    with Session(engine) as db:
        feat = db.get(FeatureSpec, 1)
        feat.name, feat.version = '调整售后窗口', 'v2'
        db.commit()
    assert check_editor(materials, 'admin', expected_updated_at=draft['expected_updated_at']).status_code == 200
    assert [r['text'] for r in model.calls[0]['rules']] == ['仅支持七天内退票']
    # A publication alone does not grant the product assistant permission.
    assert check_editor(materials, 'pm', expected_updated_at=draft['expected_updated_at']).json()['rule_count'] == 0


def test_exact_citations_revalidated_before_model(engine, materials, model, monkeypatch):
    saved = edit(engine, '申请退款需核对规则')
    with Session(engine) as db:
        rule(db, allow_product=False)
        db.commit()
    ranked = ek.ranked_passages

    def changed(db, scope, query, limit):
        # A cached candidate from a different view must never be accepted as live evidence.
        return ranked(db, [EnterpriseSource.allow_ai.is_(True)], query, limit)
    monkeypatch.setattr(ek, 'ranked_passages', changed)
    res = check_editor(materials, expected_updated_at=saved['expected_updated_at'])
    assert res.status_code == 409 and not model.calls


def test_aware_timestamp_and_sqlite_roundtrip(engine, project, materials, model):
    from app.services import prd_precheck
    with Session(engine, expire_on_commit=False) as db:
        feat = db.get(FeatureSpec, 1)
        feat.updated_at = datetime.now(timezone.utc)
        db.commit()
        assert prd_precheck.editor(db, db.get(User, project[0]['pm']), 1, 1, feat.updated_at)['mode'] == 'ai'


def test_multiple_documents_disclose_partial_coverage(engine, materials, project, model):
    with Session(engine) as db:
        db.get(FeatureSpec, 2).module_name = '发票'
        rule(db, knowledge_type='售后业务规则')
        db.commit()
    res = check_story(materials, project, 'admin', prd_revisions=[ref(), ref(2, 2)])
    assert res.status_code == 200, res.text
    assert res.json()['rule_count'] == 1 and '部分' in str(res.json()['warnings'])
    assert model.calls[0]['rules'][0]['documents'] == [1, 3]


def test_long_template_does_not_hide_subject_from_retrieval(engine, materials, model):
    saved = edit(engine, '填写说明\n' * 390 + '仅支持退款金额为正数。')
    with Session(engine) as db:
        rule(db)
        db.commit()
    result = check_editor(materials, expected_updated_at=saved['expected_updated_at'])
    assert result.status_code == 200 and result.json()['rule_count'] == 1
