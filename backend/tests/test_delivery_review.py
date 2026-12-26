"""Structured reviews, real HTTP permissions and saved images. Temporary databases only."""
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.main import app
from app.models import FeaturePrdImage, FeatureSpec, Library, Profile, User
from app.models.knowledge import PrdDesignSnapshot, PrdFile
from app.services import feature_prd
from app.services.auth import create_token
from app.services.delivery import Project
from app.services.delivery_review import approved_review, authorize_review
from test_delivery_bugs import engine, project
from test_delivery_intake import REQUEST, STORY


@pytest.fixture
def materials(engine, project):
    ids, post, snapshot = project
    story = post('pm', 'story_create', request_id=post('reporter', 'request_create', **REQUEST)['id'], **STORY)
    pid = snapshot()['project']['id']
    now = datetime(2026, 10, 11, tzinfo=timezone.utc)
    with Session(engine) as db:
        db.add_all([Library(id=1, name='默认'), Library(id=2, name='另一个库'),
                    Profile(user_id=ids['pm'], jobs=['PM']), Profile(user_id=ids['pm2'], jobs=['PM']),
                    Profile(user_id=ids['peer'], jobs=['DEV'])])
        db.flush()
        for i in range(1, 5):
            feat = FeatureSpec(id=i, library_id=2 if i == 4 else 1, name=f'保密文档{i}', version='v1',
                               product='无关产品' if i == 3 else '商品系统', module_name='下单',
                               created_at=now, updated_at=now, current_prd='')
            db.add(feat)
            db.flush()
            db.add(PrdFile(feature_id=i, owner_id=ids['pm2' if i == 2 else 'pm']))
            image_id = str(i) * 32
            db.add(FeaturePrdImage(id=image_id, feature_id=i, media_type='image/png',
                                   actor='pm', data=b'local', created_at=now))
            db.flush()
            db.add(PrdDesignSnapshot(image_id=image_id, file_key='privatefile', node_id=f'{i}:2',
                                     title='原始设计', source_url='https://www.figma.com/design/privatefile',
                                     version='A', fetched_at=now))
            url = feature_prd._image_path(i, feat.library_id, image_id)
            feature_prd.set_body(db, feat, f'旧版规则{i} ![确认]({url})', 'pm', now)
            db.flush()
        db.commit()
        auth = {name: {'Authorization': 'Bearer ' + create_token(db.get(User, uid))} for name, uid in ids.items()}
    client = TestClient(app)

    def get(path='reviews', user='pm', status=200, **params):
        params.setdefault('project_id', pid)
        if path == 'reviews':
            params.setdefault('story_id', story['id'])
        response = client.get('/api/delivery/' + path, headers=auth[user], params=params)
        assert response.status_code == status, response.text
        return response.json()

    yield story, get, client, auth
    client.close()


def ref(feature_id=1, revision_id=1):
    return dict(feature_id=feature_id, revision_id=revision_id, expected_updated_at='2026-10-11T00:00:00Z')


def test_frozen_revision_design_and_technical_resubmission(engine, project, materials):
    ids, post, snapshot = project
    story, get, client, auth = materials
    opts = get('review-options')
    assert opts['library_id'] == 1 and [d['feature_id'] for d in opts['items']] == [1]
    doc = opts['items'][0]
    assert doc['revisions'][0]['id'] == 1 and '旧版规则' not in str(doc)
    selected = dict(ref(), expected_updated_at=doc['updated_at'])
    submitted = post('pm', 'story_submit', story, prd_revisions=[selected], prototype='https://example.test/a')
    assert submitted['review_round_id'] == 1 and submitted['has_review_history']
    post('pm', 'story_submit', story, prd_revisions=[selected], denied=True)
    assert get()['items'][0]['documents'][0]['updated'] is False
    with Session(engine) as db:
        feat = db.get(FeatureSpec, 1)
        feat.updated_at += timedelta(days=1)
        feat.name, feat.version = '改名', 'v2'
        feature_prd.set_body(db, feat, '新版无图', 'pm', feat.updated_at)
        db.commit()
    post('lead', 'story_review', story, passed=True, note='认可原版本')
    post('dev', 'story_design', story, design='设计一')
    post('lead', 'story_tech', story, passed=False, note='增加并发处理')
    post('dev', 'story_design', story, design='设计二')
    post('lead', 'story_tech', story, passed=True, note='符合')
    current, returned = get(user='qa')['items']
    assert (current['round_id'], current['design'], current['status']) == (2, '设计二', '已通过')
    assert (returned['round_id'], returned['design'], returned['status']) == (1, '设计一', '技术退回')
    doc = current['documents'][0]
    assert doc['name'] == '保密文档1' and doc['version'] == 'v1' and doc['updated']
    assert doc['designs'][0]['version'] == 'A' and doc['designs'][0]['image_id'] == '1' * 32
    assert current['prototype'] == 'https://example.test/a' and current['approved_at']
    assert client.delete('/api/enterprise/features/1', headers=auth['qa']).status_code == 409
    pid = snapshot()['project']['id']
    with Session(engine) as db:
        user = db.get(User, ids['qa'])
        material = approved_review(db, user, pid, story['id'], 2)
        assert material['documents'][0]['current_prd'].startswith('旧版规则1')
        assert material['title'] == STORY['title'] and material['design'] == '设计二'
        with pytest.raises(HTTPException):
            approved_review(db, user, pid, story['id'], 1, historical=True)
    edited = post('pm', 'story_edit', story, note='调整', **dict(STORY, title='新标题'))
    assert not edited['review_round_id'] and edited['has_review_history']
    with Session(engine) as db:
        user = db.get(User, ids['qa'])
        with pytest.raises(HTTPException):
            approved_review(db, user, pid, story['id'], 2)
        assert approved_review(db, user, pid, story['id'], 2, historical=True)['title'] == STORY['title']
        db.add(Profile(user_id=ids['qa'], jobs=['DEV']))
        db.commit()
        with pytest.raises(HTTPException):
            approved_review(db, user, pid, story['id'], 2, historical=True)


def test_scope_rejections_and_legacy_return(engine, project, materials):
    ids, post, snapshot = project
    story, get, client, auth = materials
    get('review-options', user='peer', status=403)
    get('review-options', library_id=2, status=403)
    get(project_id=999, status=403)
    get(story_id=story['request_id'], status=404)
    for refs in ([ref(1, 2)], [ref(), ref()], [ref(2, 2)], [ref(3, 3)], [ref(4, 4)],
                 [dict(ref(), expected_updated_at='2025-01-01')], [dict(ref(), revision_id=True)],
                 [dict(ref(), designs=[])], [dict(feature_id=1, revision_id=1)], 'forged'):
        post('pm', 'story_submit', story, prd='补充说明', prd_revisions=refs, denied=True)
    assert not get()['items']
    post('pm', 'story_submit', story, prd='保密补充', prd_revisions=[ref()])
    with Session(engine) as db:
        db.add(Profile(user_id=ids['lead'], jobs=['DEV']))
        db.commit()
    post('lead', 'story_review', story, passed=True, note='无权限', denied=True)
    for who in ('pm2', 'lead', 'peer'):
        restricted = get(user=who)['items'][0]
        assert restricted['restricted'] and not restricted['documents']
        data = client.get('/api/delivery', headers=auth[who]).json()
        result = post(who, 'comment', story, note='核对资料')
        for secret in ('保密文档', '保密补充', 'privatefile', '旧版规则', '原始设计'):
            assert secret not in str((restricted, data, result))
    post('lead', 'story_review', story, passed=False, note='请调整材料')
    assert get()['items'][0]['status'] == '产品退回'
    assert client.delete('/api/enterprise/features/1', headers=auth['qa']).status_code == 409
    legacy = post('pm', 'story_submit', story, prd='旧式文本')
    assert not legacy['review_round_id'] and legacy['prd'] == '旧式文本'
    post('lead', 'story_review', story, passed=True, note='通过')
    post('dev', 'story_design', story, design='文本设计')
    post('lead', 'story_tech', story, passed=True, note='通过')
    assert len(get()['items']) == 1


def test_multiple_documents_order_and_project_library(engine, project, materials):
    ids, post, snapshot = project
    story, get, _, _ = materials
    pid = snapshot()['project']['id']
    with Session(engine) as db:
        p = db.get(Project, pid)
        # Seed a fixed project library without advancing the HTTP fixture's revision.
        db.query(Project).filter_by(id=pid).update({Project.settings: dict(p.settings, library_id=1)})
        owner = db.get(Profile, ids['pm'])
        owner.jobs = ['QA']
        db.commit()
    assert get('review-options', library_id=2)['library_id'] == 1
    post('pm', 'story_submit', story, library_id=2, prd_revisions=[ref(4, 4)], denied=True)
    post('pm', 'story_submit', story, library_id=1, prd_revisions=[ref(3, 3)], denied=True)
    post('pm', 'story_submit', story, library_id=1, prd_revisions=[ref(2, 2), ref()])
    assert [d['feature_id'] for d in get()['items'][0]['documents']] == [2, 1]
    assert get(user='pm2')['items'][0]['restricted']
    post('lead', 'story_review', story, passed=True, note='同意')
    post('peer', 'story_design', story, design='无权', denied=True)
    post('dev', 'story_design', story, design='设计')
    post('pm', 'story_edit', story, note='重新提交', **STORY)
    assert get()['items'][0]['status'] == '已变更'


def test_picking_older_revision_checks_freshness_and_preserves_product_rejection(engine, project, materials):
    _, post, snapshot = project
    story, get, _, _ = materials
    with Session(engine) as db:
        feat = db.get(FeatureSpec, 1)
        feat.updated_at += timedelta(hours=2)
        feature_prd.set_body(db, feat, '无图新版', 'pm', feat.updated_at)
        db.commit()
    post('pm', 'story_submit', story, prd_revisions=[ref()], denied=True)
    item = get('review-options')['items'][0]
    assert [r['id'] for r in item['revisions']] == [5, 1]
    selected = dict(ref(), expected_updated_at=item['updated_at'])
    post('pm', 'story_submit', story, prd_revisions=[selected])
    post('lead', 'story_review', story, passed=False, note='请使用新版')
    selected.update(revision_id=5)
    post('pm', 'story_submit', story, prd_revisions=[selected])
    current, rejected = get()['items']
    assert rejected['product_review']['note'] == '请使用新版'
    assert rejected['documents'][0]['designs'][0]['image_id'] == '1' * 32
    assert rejected['documents'][0]['updated'] and rejected['status'] == '产品退回'
    assert current['round_id'] == 2 and not current['documents'][0]['designs']
    assert not current['documents'][0]['updated'] and current['status'] == '待产品评审'
    assert '请使用新版' not in str(snapshot()['events'])


def test_cross_project_members_and_wrong_story_cannot_read_round(engine, project, materials):
    ids, post, snapshot = project
    story, get, _, _ = materials
    post('pm', 'story_submit', story, prd_revisions=[ref()])
    post('lead', 'story_review', story, passed=True, note='通过')
    post('dev', 'story_design', story, design='设计待复核')
    current = get(user='lead')['items'][0]
    assert current['design'] == snapshot()['stories'][0]['design'] == '设计待复核'
    assert '设计待复核' not in str(snapshot()['events'])
    post('lead', 'story_tech', story, passed=True, note='通过')
    pid = snapshot()['project']['id']
    with Session(engine) as db:
        p = db.get(Project, pid)
        alternate = Project(product=p.product, title='同产品另一项目', settings=p.settings)
        db.add(alternate)
        db.commit()
        get(project_id=alternate.id, status=404)
        qa = db.get(User, ids['qa'])
        with pytest.raises(HTTPException) as exc:
            approved_review(db, qa, alternate.id, story['id'], 1)
        assert exc.value.status_code == 404
        with pytest.raises(HTTPException) as exc:
            approved_review(db, qa, pid, story['request_id'], 1, historical=True)
        assert exc.value.status_code == 404
        members = dict(p.settings['roles'])
        del members[str(qa.id)]
        p.settings = dict(p.settings, roles=members)
        db.commit()
        get(user='qa', status=403)
        with pytest.raises(HTTPException) as exc:
            approved_review(db, qa, pid, story['id'], 1, historical=True)
        assert exc.value.status_code == 403


def test_review_material_access_only_loads_prd_bodies_on_demand(engine, project, materials):
    from sqlalchemy import event

    ids, post, snapshot = project
    story, get, _, _ = materials
    post('pm', 'story_submit', story, prd_revisions=[ref()])
    post('lead', 'story_review', story, passed=True, note='通过')
    post('dev', 'story_design', story, design='设计')
    post('lead', 'story_tech', story, passed=True, note='通过')
    pid = snapshot()['project']['id']
    sql = []

    @event.listens_for(engine, 'before_cursor_execute')
    def observe_sql(conn, cursor, statement, parameters, context, executemany):
        sql.append(statement)

    with Session(engine) as db:
        user = db.get(User, ids['qa'])
        authorize_review(db, user, pid, story['id'], 1)
    assert all('rd_review_rounds.material' not in query and 'rd_review_documents.snapshot' not in query
               for query in sql)
    get(user='qa')
    assert all('current_prd' not in statement for statement in sql)


def test_concurrent_submissions_share_one_project_revision_and_round(engine, project, materials):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from sqlalchemy import event

    _, _, snapshot = project
    story, get, _, auth = materials
    p = snapshot()['project']
    payload = dict(op='story_submit', project_id=p['id'], id=story['id'], revision=p['revision'],
                   prd_revisions=[ref()])
    gate = Barrier(2, timeout=10)

    def synchronize(conn, cursor, statement, parameters, context, executemany):
        # Both requests have checked the same revision before either SQLite writer acquires the lock.
        if statement.startswith('UPDATE feature_specs'):
            gate.wait()

    def send(_):
        return TestClient(app).post('/api/delivery', headers=auth['pm'], json=payload)

    event.listen(engine, 'before_cursor_execute', synchronize)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(send, range(2)))
    finally:
        event.remove(engine, 'before_cursor_execute', synchronize)
    assert sorted(r.status_code for r in responses) == [200, 409]
    assert [item['round_id'] for item in get()['items']] == [1]
    result = snapshot()
    assert result['project']['revision'] == p['revision'] + 1
    assert sum(e['op'] == 'story_submit' for e in result['events']) == 1


def test_database_restricts_deletion_of_a_referenced_revision(engine, project, materials):
    from sqlalchemy.exc import IntegrityError
    from app.models import FeaturePrdRevision

    _, post, _ = project
    story, get, _, _ = materials
    post('pm', 'story_submit', story, prd_revisions=[ref()])
    with Session(engine) as db:
        db.connection().exec_driver_sql('PRAGMA foreign_keys=ON')
        with pytest.raises(IntegrityError):
            db.query(FeaturePrdRevision).filter_by(id=1).delete()
        db.rollback()
        assert db.get(FeaturePrdRevision, 1)
    assert get()['items'][0]['documents'][0]['revision_id'] == 1


def test_job_rechecks_current_role_in_a_long_lived_worker_session(engine, project, materials):
    ids, post, snapshot = project
    story, _, _, _ = materials
    post('pm', 'story_submit', story, prd_revisions=[ref()])
    post('lead', 'story_review', story, passed=True, note='通过')
    post('dev', 'story_design', story, design='设计')
    post('lead', 'story_tech', story, passed=True, note='通过')
    pid = snapshot()['project']['id']
    with Session(engine, expire_on_commit=False) as db:
        profile = Profile(user_id=ids['qa'], jobs=['QA'])
        db.add(profile)
        db.commit()
        user = db.get(User, ids['qa'])
        authorize_review(db, user, pid, story['id'], 1)
        with Session(engine) as update:
            update.get(Profile, ids['qa']).jobs = ['DEV']
            update.commit()
        with pytest.raises(HTTPException) as exc:
            authorize_review(db, user, pid, story['id'], 1)
        assert exc.value.status_code == 403
