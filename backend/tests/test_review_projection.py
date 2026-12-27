"""Measure only the review rows returned by SQLite during isolated HTTP requests."""
from contextlib import contextmanager

from sqlalchemy import event
from sqlalchemy.orm import Session

from app.services.delivery_review import ReviewDocument, ReviewRound
from test_delivery_bugs import engine, project
from test_delivery_review import materials, ref
from test_prd_publication import another, no_embeddings


@contextmanager
def review_reads(engine):
    queries, values = [], []

    def collect(conn, cursor, statement, params, context, many):
        if not statement.startswith('SELECT') or 'FROM rd_review_' not in statement:
            return
        queries.append(statement)

        def capture(cursor, row):
            values.extend(v for v in row if isinstance(v, str))
            return row
        cursor.row_factory = capture

    event.listen(engine, 'before_cursor_execute', collect)
    try:
        yield queries, values
    finally:
        event.remove(engine, 'before_cursor_execute', collect)


def test_workspace_projects_only_three_fields_after_whole_round_check(engine, project, materials):
    _, post, _ = project
    story, _, client, auth = materials
    post('pm', 'story_submit', story, prd='首轮已退回', prd_revisions=[ref()])
    post('lead', 'story_review', story, passed=False, note='调整')
    with review_reads(engine) as (_, values):
        record = post('pm', 'story_submit', story, prd='修改稿', prototype='https://example.test/prototype',
                      prd_revisions=[ref()])
    assert record['prd'] == '修改稿' and record['review_round_id'] == 2
    assert not any('privatefile' in text for text in values)

    for i in range(9):
        post('admin', 'story_submit', another(post), prd=f'受限轮次{i}' if i % 2 else f'可见轮次{i}',
             prd_revisions=[ref(), ref(2, 2)] if i % 2 else [ref()])
    with Session(engine) as db:
        for doc in db.query(ReviewDocument):
            doc.snapshot = dict(doc.snapshot, _regression_snapshot={'flows': ['x' * 65536]})
        db.commit()

    for who, visible_count in [('pm', 6), ('peer', 0), ('qa', 10)]:
        with review_reads(engine) as (queries, values):
            response = client.get('/api/delivery', headers=auth[who])
        assert response.status_code == 200
        stories = response.json()['stories']
        assert len(stories) == 10 and len([s for s in stories if s['prd']]) == visible_count
        if who == 'pm':
            assert stories[0]['prototype'] == record['prototype'] and stories[0]['prd'] == '修改稿'
            assert not any('受限轮次' in v for v in values)
        size = sum(len(text.encode()) for text in values)
        print(who, len(queries), 'review SELECTs,', size, 'bytes in text columns')
        assert size < 4096 and not any('首轮已退回' in v or 'privatefile' in v for v in values)
        assert len(queries) == (3 if visible_count else 2)
        if not visible_count:
            assert not any('rd_review_rounds.material' in query for query in queries)


def test_history_reads_no_private_payload_for_restricted_rounds(engine, project, materials):
    ids, post, _ = project
    story, get, *_ = materials
    post('admin', 'story_submit', story, prd='RESTRICTED_BODY', prd_revisions=[ref(), ref(2, 2)])
    post('lead', 'story_review', story, passed=False, note='绝密批注')
    post('pm', 'story_submit', story, prd='本人新稿', prd_revisions=[ref()])
    with Session(engine) as db:
        hidden = db.query(ReviewRound).filter_by(round_id=1).one()
        for doc in hidden.documents:
            doc.snapshot = dict(doc.snapshot, _regression_snapshot='RESTRICTED_SNAPSHOT')
        db.commit()
    for who in ('pm', 'peer'):
        with review_reads(engine) as (queries, values):
            current, rejected = get(user=who)['items']
        assert rejected['restricted'] and rejected['submitted_by'] == ids['admin']
        assert rejected['submitted_at'] and not rejected['documents']
        assert not any('RESTRICTED_' in text for text in values)
        if who == 'pm':
            assert current['prd'] == '本人新稿' and current['documents'][0]['designs']
        else:
            assert current['restricted'] and len(queries) == 2
    assert get(user='qa')['items'][1]['product_review']['note'] == '绝密批注'
