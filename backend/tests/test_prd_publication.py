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
from test_object_images import bucket


@pytest.mark.parametrize('migrate', [False, True])
def test_product_preview_only_uses_exact_reviewed_image(engine, project, materials, bucket, migrate):
    from app.models import FeaturePrdImage
    from app.services import object_storage
    from test_archive_reading import _png
    _, post, _ = project
    story, _, client, auth = materials
    with Session(engine) as db:
        img = db.get(FeaturePrdImage, '1' * 32)
        img.data = _png()
        if migrate:
            object_storage.store(db, img)
        db.add(FeaturePrdImage(id='a'*32, feature_id=1, actor='pm', created_at=img.created_at,
                               media_type='image/png', data=_png("blue")))
        db.commit()
    first = feature_prd._image_path(1, 1, '1' * 32)
    second = feature_prd._image_path(1, 1, 'a' * 32)
    body = f'# 首节\n![确认]({first})\n\n## 审核\n![确认]({second})'
    submit(post, story, edit(engine, body))
    edit(engine, '本次未经批准的草稿')
    approve(post, story)
    with Session(engine) as db:
        src = db.query(EnterpriseSource).one()
        src.allow_product = True
        db.commit()
        pid = f'ek:{src.id}:{src.revision}:2'
        citation, = ek.resolve(db, 'pm', None, [pid], space_id='*')
    assert '/images/' not in citation['text'] and '配图说明' in citation['text']
    page = client.get(citation['local_url'], headers=auth['pm']).json()
    image, other = page['images']
    assert image['ref'] != other['ref']
    assert page['body_text'] == body.replace(first, image['ref']).replace(second, other['ref'])
    assert page['line'] == 4
    assert client.get(image['url'], headers=auth['pm']).status_code == 200
    with Session(engine) as db:
        db.get(FeaturePrdImage, '1' * 32).attached = False
        db.commit()
    assert client.get(image['url'], headers=auth['pm']).status_code == 404
    assert client.get(other['url'], headers=auth['pm']).status_code == 200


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


def test_restore_grants_is_pinned_to_review_not_current_editor(engine, project, materials):
    _, post, _ = project
    story, get, client, auth = materials
    path = '/api/enterprise/features/1/promote'
    manual = dict(folder='受限规则', allow_ai=False, team_confirmed=True)
    first = client.post(path, headers=auth['admin'], json=manual).json()['feature']
    submit(post, story, dict(ref(), expected_updated_at=first['updated_at']))
    approve(post, story)
    assert get()['items'][0]['documents'][0]['publication_status'] == 'restricted'
    with Session(engine) as db:
        src = db.query(EnterpriseSource).one()
        restricted = src.revision
        assert not src.allow_ai and src.folder == '受限规则'
    newer = edit(engine, '新一轮核准版')
    second = another(post)
    submit(post, second, newer)
    edit(engine, '不得发布的私有草稿')
    approve(post, second)
    restore = dict(folder='忽略', version='篡改', team_confirmed=True, expected_source_revision=restricted)
    assert client.post(path, headers=auth['admin'], json=restore).status_code == 409
    with Session(engine) as db:
        restore['expected_source_revision'] = db.query(EnterpriseSource).one().revision
    assert client.post(path, headers=auth['pm'], json=restore).status_code == 403
    response = client.post(path, headers=auth['admin'], json=restore)
    assert response.status_code == 200, response.text
    with Session(engine) as db:
        src = db.query(EnterpriseSource).one()
        assert src.allow_ai and not src.allow_product and src.folder == '受限规则' and src.version == 'v1'
        assert db.query(EnterprisePassage).one().text == '新一轮核准版'


def test_old_scope_cannot_reopen_after_product_removed(engine, project, materials):
    from app.services.delivery import Project
    _, post, snapshot = project
    story, get, *_ = materials
    submit(post, story, ref())
    with Session(engine) as db:
        pid = snapshot()['project']['id']
        p = db.get(Project, pid)
        db.query(Project).filter_by(id=pid).update({Project.settings: dict(p.settings, products=['其他产品'])})
        db.get(FeatureSpec, 1).product = '其他产品'
        db.commit()
    assert get()['items'][0]['restricted']
    approve(post, story, denied=True)
    with Session(engine) as db:
        assert not db.query(EnterpriseSource).count()


def test_reapproval_order_preserves_scope_and_locks_metadata(engine, project, materials):
    ids, post, _ = project
    first, get, client, auth = materials
    for name in ("pm", "lead"):
        for label in ("仅限客户甲", "仅限客户乙"):
            assert client.put("/api/enterprise/access/grant", headers=auth["admin"], json=dict(
                library_id=1, user_id=ids[name], project=label, access="read", revision=0)).is_success
    submit(post, first, ref())
    second, third = another(post), another(post)
    for row, scope in [(second, '仅限客户甲'), (third, '')]:
        with Session(engine) as db:
            db.get(FeatureSpec, 1).project = scope
            db.commit()
        submit(post, row, ref())
    with Session(engine) as db:
        feat = db.get(FeatureSpec, 1)
        feat.project, feat.name, feat.version = '仅限客户乙', '后编辑的标题', 'v3'
        feat.clarification_notes = '未核对的口径'
        db.commit()
    approve(post, first)
    approve(post, third)
    approve(post, second, denied=True)
    with Session(engine) as db:
        src = db.query(EnterpriseSource).one()
        assert src.project == '' and src.version == 'v1' and '保密文档1' in src.title
        assert db.query(EnterpriseChange).count() == 1
        assert '未核对' not in db.query(EnterprisePassage).one().text


def test_inline_xiaoka_uses_current_grants_and_rechecks_after_answer(engine, project, materials, monkeypatch):
    from types import SimpleNamespace
    from app.ai_platform import gateway
    from app.services import llm, user_memory
    _, post, _ = project
    story, _, client, auth = materials
    submit(post, story, ref())
    approve(post, story)
    edit(engine, '编辑中的新方案')
    monkeypatch.setattr(llm, 'chat_client', lambda: None)
    monkeypatch.setattr(user_memory, 'recall_for_prompt', lambda *args, **kw: ([], ''))
    monkeypatch.setattr(user_memory, 'record_from_turn_async', lambda *args, **kw: None)
    path = '/api/enterprise/features/1/ask'
    payload = dict(question='旧版规则有什么变化', history=[dict(role='assistant', content='过时答复')])
    assert not client.post(path, headers=auth['pm'], json=payload).json()['sources']
    assert client.post(path, headers=auth['qa'], json=payload).json()['sources']
    def change(*args, **kwargs):
        assert '过时答复' not in str(kwargs['messages'])
        assert '旧版规则1' in str(kwargs['messages'])
        with Session(engine) as db:
            ek.revoke(db, db.query(EnterpriseSource).one(), 'admin')
            db.commit()
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='旧版答复'))])
    monkeypatch.setattr(llm, 'chat_client', lambda: object())
    monkeypatch.setattr(gateway, 'complete', change)
    res = client.post(path, headers=auth['qa'], json=payload)
    assert res.status_code == 409 and '旧版答复' not in res.text


def test_approval_retires_exact_archive_and_refuses_direct_reauthorization(engine, project, materials):
    from app.models import ArchiveDocument
    from app.models.knowledge import PrdFile
    from app.services import archive_knowledge as archive
    _, post, _ = project
    story, _, client, auth = materials
    with Session(engine) as db:
        feat = db.get(FeatureSpec, 1)
        doc = ArchiveDocument(library_id=1, source_key='original', title=feat.name, product=feat.product,
                              url='https://www.yuque.com/team/orders/old', body_text='手续费为十元',
                              imported_at=feat.created_at)
        db.add(doc)
        db.flush()
        db.get(PrdFile, 1).archive_id = doc.id
        db.commit()
        archive.promote_to_enterprise(db, library_id=1, doc_id=doc.id, actor='admin',
                                      folder='旧版', team_confirmed=True)
        original_id = doc.promoted_source_id
        archive_id = doc.id
    submit(post, story, ref())
    approve(post, story)
    with Session(engine) as db:
        original = db.get(EnterpriseSource, original_id)
        assert original.status == 'revoked' and original.parts == 0
        assert not db.query(EnterprisePassage).filter_by(source_id=original.id).count()
        doc = db.get(ArchiveDocument, archive_id)
        assert doc.status == 'deprecated' and doc.body_text == '手续费为十元'
        target = dict(id=original.id, revision=original.revision)
    res = client.post('/api/enterprise/read-yuque', headers=auth['admin'],
                      json=dict(team_confirmed=True, folder='恢复', reauthorize=True, targets=[target]))
    assert res.status_code == 409, res.text


def test_deprecating_reviewed_feature_stops_ai_without_erasing_history(engine, project, materials):
    _, post, _ = project
    story, get, client, auth = materials
    submit(post, story, ref())
    approve(post, story)
    result = client.put('/api/enterprise/features/1', headers=auth['qa'], json={'status': 'deprecated'})
    assert result.status_code == 200, result.text
    assert result.json()['review_publication']['status'] == 'revoked'
    assert get()['items'][0]['documents'][0]['publication_status'] == 'revoked'
    with Session(engine) as db:
        assert not ek.retrieve(db, 'qa', 1, '旧版规则', product='商品系统', version='v1')
        assert db.get(FeaturePrdRevision, 1).current_prd.startswith('旧版规则')
