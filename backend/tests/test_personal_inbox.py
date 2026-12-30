"""Personal story tasks must stay actionable and private across role and review changes."""
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.ai_platform import dispatch
from app.models import FeatureSpec, Profile, User
from test_delivery_bugs import engine, project, tested_sr
from test_delivery_review import materials
from test_review_dispatch import URL, prep
from test_story_impact import call


def _mine(engine, uid):
    from app.services.personal_inbox import inbox

    with Session(engine) as db:
        rows = inbox(db, db.get(User, uid), library_id=2)
        assert not (db.dirty or db.new or db.deleted)
        return rows


def test_recheck_only_for_actual_owner_until_reply(call, tested_sr, project, engine):
    ids, _, snapshot = project
    info = call()
    key = next(item['key'] for item in info['impacts'] if item['role'] == '测试')
    pending = call('pm', 'request', keys=[key], note='内部复核意见', revision=info['revision'])
    item, = _mine(engine, ids['qa2'])
    story = tested_sr[0]
    assert item['kind'] == 'recheck' and item['action'] == '去复核'
    assert item['target_id'] == item['story_id'] == story['id']
    assert item['project_id'] == snapshot()['project']['id']
    assert '测试' in item['summary'] and '内部复核意见' not in str(item)
    assert not _mine(engine, ids['qa']) and not _mine(engine, ids['admin'])
    call('qa2', 'reply', id=pending['history'][0]['id'], revision=pending['revision'], result='已复核', key=key)
    assert not _mine(engine, ids['qa2'])


def test_missed_dispatch_validates_current_owner_and_documents(prep, materials, project, engine, monkeypatch):
    session, params, turns, subscribe, submit = prep
    ids, post, _ = project
    story, _, client, auth = materials
    assert subscribe().is_success
    submit()

    def full(*args, **kwargs):
        raise HTTPException(429, '队列已满')

    with monkeypatch.context() as blocked:
        blocked.setattr(dispatch, 'enqueue', full)
        post('lead', 'story_tech', story, passed=True, note='通过')
    item, = _mine(engine, ids['qa'])
    assert item['kind'] == 'missed_review' and item['target_kind'] == 'stories'
    assert item['target_id'] == item['story_id'] == story['id'] and item['round_id'] == 1
    assert '排队已满' in item['summary'] and '保密文档' not in str(item)
    assert not _mine(engine, ids['qa2']) and not _mine(engine, ids['admin'])
    with session() as db:
        db.get(Profile, ids['qa']).jobs = ['DEV']
        db.commit()
        assert not _mine(engine, ids['qa'])
        db.get(Profile, ids['qa']).jobs = ['QA']
        feat = db.get(FeatureSpec, 1)
        original = feat.product
        feat.product = '其他产品'
        db.commit()
        assert not _mine(engine, ids['qa'])
        feat.product = original
        db.commit()
    assert _mine(engine, ids['qa']) == [item] and not turns
    response = client.post(URL, headers=auth['qa'], json=params)
    assert response.is_success, response.text
    assert not _mine(engine, ids['qa'])
