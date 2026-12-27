"""Product approval and AI indexing share a transaction. All HTTP fixtures use an isolated DB."""
from datetime import timedelta

import pytest
from sqlalchemy.orm import Session

from app.domain.errors import SourceError
from app.models import EnterpriseChange, EnterprisePassage, EnterpriseSource, FeatureSpec, FeaturePrdRevision
from app.services import enterprise as ek, feature_prd
from test_delivery_bugs import engine, project
from test_delivery_intake import REQUEST, STORY
from test_delivery_review import materials, ref


@pytest.fixture(autouse=True)
def no_embeddings(monkeypatch):
    monkeypatch.setattr(ek, '_model', lambda: '')


def edit(engine, text):
    with Session(engine) as db:
        feat = db.get(FeatureSpec, 1)
        feat.updated_at += timedelta(days=1)
        feature_prd.set_body(db, feat, text, 'pm', feat.updated_at)
        db.flush()
        revision = db.query(FeaturePrdRevision).filter_by(feature_id=1).order_by(FeaturePrdRevision.id.desc()).first()
        selection = dict(ref(1, revision.id), expected_updated_at=feat.updated_at.isoformat())
        db.commit()
        return selection


def submit(post, story, selection):
    post('pm', 'story_submit', story, prd_revisions=[selection], prd='本轮临时意见')


def approve(post, story, **kwargs):
    return post('lead', 'story_review', story, passed=True, note='认可送审版', **kwargs)


def another(post):
    return post('pm', 'story_create', request_id=post('reporter', 'request_create', **REQUEST)['id'], **STORY)


def test_publish_replaces_only_this_prd_while_preserving_drafts_and_history(engine, project, materials):
    _, post, _ = project
    story, get, client, auth = materials
    submit(post, story, ref())
    newer = edit(engine, '退款保护期改为七日')
    with Session(engine) as db:
        assert not db.query(EnterpriseSource).count()
    approve(post, story)
    scope = dict(product='商品系统', version='v1', module='下单')
    with Session(engine) as db:
        src = db.query(EnterpriseSource).one()
        assert src.allow_ai and not src.allow_product and src.library_id == 1
        old = ek.retrieve(db, 'qa', 1, '旧版规则', **scope)
        assert old and '旧版规则1' in old[0]['text'] and '确认' in old[0]['text']
        assert all(x not in str(old) for x in ('本轮临时意见', '/images/', '七日', 'privatefile'))
        sid, first = src.id, src.revision
    assert get()['items'][0]['documents'][0]['publication_status'] == 'current'
    post('dev', 'story_design', story, design='新设计')
    post('lead', 'story_tech', story, passed=False, note='重做')
    post('dev', 'story_design', story, design='技术设计二')
    post('lead', 'story_tech', story, passed=True, note='技术通过')
    post('pm', 'story_edit', story, note='调整', **STORY)
    submit(post, story, newer)
    edit(engine, '草稿未评审')
    approve(post, story)
    with Session(engine) as db:
        src = db.query(EnterpriseSource).one()
        assert src.id == sid and src.revision == first + 1
        assert not ek.resolve(db, 'qa', 1, [old[0]['id']], **scope)
        assert not ek.retrieve(db, 'qa', 2, '退款保护期', **scope)
        hits = ek.retrieve(db, 'qa', 1, '退款保护期', **scope)
        assert hits and '七日' in hits[0]['text']
        assert not any(x in str(hits) for x in ('草稿', '旧版规则'))
        assert db.get(FeatureSpec, 1).current_prd == '草稿未评审'
        assert '旧版规则1' in db.get(FeaturePrdRevision, 1).current_prd
    assert [i['documents'][0]['publication_status'] for i in get()['items']] == ['current', 'archived', 'archived']
    path = '/api/enterprise/features/1'
    for user in ('pm', 'admin'):
        detail = client.get(path, headers=auth[user]).json()
        assert detail['review_publication']['revision_id'] == newer['revision_id']
        history = client.get(path + '/revisions', headers=auth[user]).json()['items']
        assert [i.get('publication_status') for i in history] == [None, 'current', 'archived']
    assert client.post(path+'/promote', headers=auth['admin'], json=dict(folder='替换', team_confirmed=True)).status_code == 409


def test_outdated_parallel_approval_is_blocked_and_same_revision_is_idempotent(engine, project, materials):
    _, post, _ = project
    older, get, *_ = materials
    submit(post, older, ref())
    new = edit(engine, '同篇新规')
    for _ in range(2):
        story = another(post)
        submit(post, story, new)
        approve(post, story)
    approve(post, older, denied=True)
    assert get()['items'][0]['status'] == '待产品评审'
    assert get('review-options')['items'][0]['published_revision_id'] == new['revision_id']
    post('lead', 'story_review', older, passed=False, note='请重新选择')
    post('pm', 'story_submit', older, denied=True, prd_revisions=[dict(new, revision_id=1)])
    with Session(engine) as db:
        assert db.query(EnterpriseChange).count() == 1
        assert db.query(EnterprisePassage).one().text == '同篇新规'


def test_all_documents_rollback_on_failure_then_retry(engine, project, materials, monkeypatch):
    _, post, _ = project
    story, get, *_ = materials
    post('admin', 'story_submit', story, prd_revisions=[ref(), ref(2, 2)])
    publish = ek.promote_text
    def fail_second(db, source, title, *args, **kw):
        if title.endswith('保密文档2'):
            raise SourceError('暂不可用')
        return publish(db, source, title, *args, **kw)
    monkeypatch.setattr(ek, 'promote_text', fail_second)
    approve(post, story, denied=True)
    assert get(user='qa')['items'][0]['status'] == '待产品评审'
    with Session(engine) as db:
        assert not db.query(EnterpriseSource).count()
        assert not db.query(EnterpriseChange).count()
        assert not db.get(FeatureSpec, 1).promoted_source_id
    monkeypatch.setattr(ek, 'promote_text', publish)
    approve(post, story)
    with Session(engine) as db:
        assert db.query(EnterpriseSource).count() == 2


def test_legacy_review_and_rejection_never_publish(engine, project, materials):
    _, post, _ = project
    story, get, *_ = materials
    submit(post, story, ref())
    post('lead', 'story_review', story, passed=False, note='退回')
    assert not get()['items'][0]['documents'][0].get('publication_status')
    post('pm', 'story_submit', story, prd='https://example.test/document')
    approve(post, story)
    with Session(engine) as db:
        assert not db.query(EnterpriseSource).count()
