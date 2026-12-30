"""Job summaries and accepted provenance must honor current delivery access."""
from copy import deepcopy

import pytest
from sqlalchemy import event

from app.models import DraftReceipt, GenerationJob, RatingImage, TestCase
from app.services import jobs
from app.services.delivery import Project
from app.services.delivery_analysis import ReviewJob
from app.services.delivery_review import ReviewDocument, ReviewRound
from test_delivery_bugs import engine, project
from test_delivery_delegate import handoff, URL
from test_delivery_review import check_review_projection, materials


@pytest.fixture
def assigned(handoff, materials, project):
    session, ref, queue = handoff
    _, _, client, auth = materials
    response = client.post(URL, json=ref, headers=auth['qa'])
    assert response.status_code == 202, response.text
    key = response.json()['job_id']
    queue.pop()()
    with session() as db:
        row = db.get(GenerationJob, key)
        assert row.status == 'coverage'
        image = RatingImage(job_id=key, media_type='image/png', data=b'private')
        row.rating_comment = '保密截图'
        db.add(image)
        jobs.create(db, row.owner, '仍可查看的普通任务', 'decision', [])
        db.commit()
    return key, image.id


def revoke(db, pid, actor):
    project = db.get(Project, pid)
    roles = dict(project.settings['roles'])
    del roles[str(actor)]
    project.settings = dict(project.settings, roles=roles)
    db.commit()


@pytest.mark.parametrize('url', ['/api/jobs', '/api/platform/work-report', '/api/platform/rule-points'])
def test_removed_member_cannot_list_tasks_or_points(url, assigned, handoff, materials, project):
    key, _ = assigned
    session, ref, _ = handoff
    ids, _, _ = project
    _, _, client, auth = materials
    before = client.get(url, headers=auth['qa'])
    assert before.is_success and key in before.text and '退款接口' in before.text
    with session() as db:
        revoke(db, ref['project_id'], ids['qa'])
    after = client.get(url, headers=auth['qa'])
    assert after.is_success and key not in after.text
    assert all(s not in after.text for s in ('退款接口', '保密截图', '旧版规则1'))
    if url != '/api/platform/rule-points':
        assert '仍可查看的普通任务' in after.text


def test_removed_member_cannot_change_worker_or_rate_or_read_screenshot(assigned, handoff, materials, project):
    key, image_id = assigned
    session, ref, _ = handoff
    ids, _, _ = project
    _, _, client, auth = materials
    base = '/api/jobs/' + key
    qa = auth['qa']
    photo = f'{base}/rating/images/{image_id}'
    assert client.get(photo, headers=qa).content == b'private'
    with session() as db:
        worker = db.get(GenerationJob, key).state['delegation']['worker_id']
        revoke(db, ref['project_id'], ids['qa'])
    assert client.put(base + '/worker', json=dict(worker_id=worker, expected_worker_id=worker),
                      headers=qa).status_code in (403, 404)
    assert client.get(photo, headers=qa).status_code in (403, 404)
    assert client.put(base + '/rating', json={'rating': 5}, headers=qa).status_code in (403, 404)
    assert client.put(base + '/rating/images', data={'clear_comment': 'true'}, headers=qa).status_code in (403, 404)
    with session() as db:
        row = db.get(GenerationJob, key)
        assert not row.rating and row.rating_comment == '保密截图'


def test_accepted_case_trace_rechecks_the_viewer(assigned, handoff, materials, project):
    key, _ = assigned
    session, ref, _ = handoff
    ids, _, _ = project
    _, _, client, auth = materials
    with session() as db:
        job = db.get(GenerationJob, key)
        case = TestCase(library_id=1, title='已采纳用例')
        deleted = TestCase(library_id=1, title='已删除用例', status='deleted')
        db.add_all([case, deleted])
        db.flush()
        point = jobs.card_of(job, 'coverage')['items'][0]
        point['case_ids'] = [deleted.id, case.id]
        jobs.append(job, '', [dict(type='case_drafts', items=[
            dict(draft_id='accepted1', accepted_case_id=case.id, point_ids=[point['id']])])])
        job.status = 'completed'
        jobs.save(job)
        db.add(DraftReceipt(job_id=job.id, draft_id='accepted1', case_id=case.id))
        db.commit()
    points = client.get('/api/platform/rule-points', headers=auth['qa']).json()['items']
    assert points[0]['cases'] == [dict(id=case.id, title=case.title, status=case.status)]
    url = f'/api/cases/{case.id}/trace'
    assert client.get(url, headers=auth['qa2']).json()[0]['id'] == point['id']
    with session() as db:
        revoke(db, ref['project_id'], ids['qa2'])
    assert client.get(url, headers=auth['qa2']).json() == []
    assert client.get(url, headers=auth['qa']).json()[0]['id'] == point['id']


def test_listing_queries_do_not_grow_per_round_or_point(assigned, handoff, materials, project, engine):
    key, _ = assigned
    session, ref, _ = handoff
    ids, _, _ = project
    _, _, client, auth = materials

    def count_queries(expected):
        counts = []
        for path in ('/api/jobs', '/api/platform/work-report', '/api/platform/rule-points'):
            statements = []

            def collect(conn, cursor, statement, parameters, context, executemany):
                if statement.startswith('SELECT'):
                    check_review_projection(statement, parameters)
                    statements.append(statement)

            event.listen(engine, 'before_cursor_execute', collect)
            try:
                response = client.get(path, headers=auth['qa'])
            finally:
                event.remove(engine, 'before_cursor_execute', collect)
            assert response.is_success and expected in response.text
            assert not any('feature_prd_revisions.current_prd' in s for s in statements)
            counts.append(len(statements))
        return counts

    def seed(first, stop):
        with session() as db:
            original = db.get(GenerationJob, key)
            source = db.query(ReviewRound).filter_by(**ref).one()
            case = TestCase(library_id=1, title='复用用例')
            db.add(case)
            db.flush()
            for n in range(first, stop):
                review = ReviewRound(**dict(ref, round_id=n), status='已通过',
                                     library_id=source.library_id, material=source.material,
                                     documents=[ReviewDocument(feature_id=d.feature_id, revision_id=d.revision_id,
                                                               position=d.position, snapshot=d.snapshot)
                                                for d in source.documents])
                job = jobs.create(db, original.owner, f'本轮回归 {n}', original.status, [])
                job.state = deepcopy(original.state)
                job.state['delivery_review']['round_id'] = n
                for point in jobs.card_of(job, 'coverage')['items']:
                    point['case_ids'] = [case.id]
                db.add(review)
                db.flush()
                db.add(ReviewJob(review_id=review.id, actor_id=ids['qa'], job_id=job.id))
            db.commit()

    seed(2, 3)
    small = count_queries('本轮回归 2')
    seed(3, 10)
    assert count_queries('本轮回归 9') == small


def test_panorama_reads_frozen_revision_and_rechecks_its_sources(assigned, handoff, materials, project):
    from app.models import FeatureSpec
    session, ref, _ = handoff
    job_id, _ = assigned
    _, _, client, auth = materials
    params = dict(library_id=1, key=f"stories:{ref['project_id']}:{ref['story_id']}")

    def load(actor):
        response = client.get('/api/home/panorama/detail', params=params, headers=auth[actor])
        assert response.is_success, response.text
        assert '保密截图' not in response.text
        return response.json()

    with session() as db:
        case = TestCase(library_id=1, title='通过评审后采纳', requirement_ids=f"SR-{ref['story_id']}")
        db.add(case)
        db.flush()
        db.add(DraftReceipt(case_id=case.id, draft_id='pano', job_id=job_id))
        db.commit()
    d = load('qa')
    assert [j['id'] for j in d['jobs']] == [job_id]
    assert [c['title'] for c in d['cases']] == ['通过评审后采纳']
    assert '旧版规则1' in str(d['documents']) and '相同订单号' in str(d['documents'])
    assert any(doc['url']=='https://www.figma.com/design/privatefile' for doc in d['documents'])
    assert d['item']['doc_count'] == len(d['documents'])
    assert not load('qa2')['jobs'] and not load('qa2')['cases']
    assert not load('peer')['documents']
    with session() as db:
        db.get(FeatureSpec,1).product = '其他产品'
        db.commit()
    d = load('qa')
    assert not d['jobs'] and not d['cases'] and not d['documents']
    listing = client.get('/api/home/panorama?library_id=1', headers=auth['qa']).json()
    assert not any(r['case_count'] or r['job_count'] or r['doc_count'] for r in listing['items'])
