"""Read-only comparisons must never substitute the editor draft for a review revision."""
from sqlalchemy.orm import Session

from app.models import EnterpriseSource
from app.services import delivery_patrol, enterprise
from test_delivery_bugs import engine, project
from test_delivery_review import materials, ref
from test_prd_publication import another, approve, edit, no_embeddings, submit


def compare(get, revision_id=1, **kwargs):
    return get('review-diff', library_id=1, feature_id=1, revision_id=revision_id, **kwargs)


def test_compare_selection_and_frozen_round(engine, project, materials, monkeypatch):
    _, post, snapshot = project
    story, get, client, auth = materials
    assert not compare(get)['available']
    submit(post, story, ref())
    approve(post, story)
    assert compare(get)['same']
    chosen = edit(engine, '退款期限调整为七天。')
    next_story = another(post)
    submit(post, next_story, chosen)
    latest = edit(engine, '草稿不应展示')
    # Both workspace reads compute a fresh patrol.checked_at. Compare the full
    # workspace at one instant, even if the two requests cross a second boundary.
    checked_at = delivery_patrol.now()
    monkeypatch.setattr(delivery_patrol, 'now', lambda: checked_at)
    before = snapshot()
    result = compare(get, chosen['revision_id'])
    assert result['available'] and not result['same']
    assert result['baseline'] == 1 and result['target'] == chosen['revision_id']
    assert result['removed'] == 1 and result['added'] == 1
    assert '旧版规则1' in result['lines'][0]['text'] and result['lines'][1]['text'] == '退款期限调整为七天。'
    assert result['designs'] == [dict(side='before', title='原始设计', version='A', node_id='1:2')]
    assert all(x not in str(result) for x in ['草稿', 'privatefile', '/images/'])
    ctx = dict(story_id=next_story['id'], round_id=1, user='lead')
    assert compare(get, chosen['revision_id'], **ctx) == result
    assert snapshot() == before
    for rid in (latest['revision_id'], 1):
        compare(get, rid, status=403, **ctx)
    params = dict(project_id=before['project']['id'], library_id=1, feature_id=1, revision_id=1)
    resp = client.get('/api/delivery/review-diff', headers=auth['pm'], params=params)
    assert resp.headers['cache-control'] == 'private, no-store'
    approve(post, next_story)
    history = compare(get, user='lead', story_id=story['id'], round_id=1)
    assert history['baseline'] == chosen['revision_id'] and history['target'] == 1
    assert history['designs'][0]['side'] == 'after'
    with Session(engine) as db:
        enterprise.revoke(db, db.query(EnterpriseSource).one(), 'admin')
        db.commit()
    hidden = compare(get)
    assert not hidden['available'] and '撤回' in hidden['reason'] and 'lines' not in hidden


def test_access_checks_include_whole_round_and_selected_revision(project, materials):
    _, post, _ = project
    story, get, *_ = materials
    for user in ('pm2', 'peer', 'lead'):
        compare(get, user=user, status=403)
    for part in [dict(story_id=story['id']), dict(round_id=1)]:
        compare(get, status=422, **part)
    compare(get, 2, status=403)
    for fid, lid in ((3, 1), (1, 2)):
        get('review-diff', library_id=lid, feature_id=fid, revision_id=fid, user='admin', status=403)
    post('admin', 'story_submit', story, prd_revisions=[ref(), ref(2, 2)])
    compare(get, story_id=story['id'], round_id=1, status=403)
    compare(get, user='lead', story_id=story['id'], round_id=2, status=403)


def test_moved_document_does_not_reveal_out_of_scope_publication(engine, project, materials):
    _, post, _ = project
    story, get, *_ = materials
    submit(post, story, ref())
    approve(post, story)
    with Session(engine) as db:
        db.query(EnterpriseSource).one().product = '其他产品'
        db.commit()
    compare(get, status=403)


def test_compare_is_order_sensitive_and_bounds_work_and_output():
    from app.services.review_diff import line_changes
    assert line_changes('甲\n乙\n甲', '甲\n甲\n乙')['added'] == 1
    old = '重复\n' * 15000 + '长' * 24000
    result = line_changes(old + '旧', old + '新')
    assert [x['number'] for x in result['lines']] == [15001, 15001]
    assert len(str(result)) < 2000 and '旧' in str(result) and '新' in str(result)
    result = line_changes('甲\n乙\n' * 8000, '乙\n甲\n' * 8000)
    assert result['coarse'] and result['truncated'] and len(result['lines']) <= 60
    assert {x['side'] for x in result['lines']} == {'before', 'after'}


def test_multiline_images_keep_original_line_numbers_and_hide_private_urls(monkeypatch):
    from app.services import feature_prd, review_diff
    monkeypatch.setattr(feature_prd, 'designs', lambda *_: [])
    prefix = '![确认](\n/api/enterprise/features/1/images/' + 'a'*32 + '?library_id=1\n)\n'
    result = review_diff.compare(None, 1, 1, 1, 2, {1: prefix + '旧', 2: prefix + '新'})
    assert [x['number'] for x in result['lines']] == [4, 4]
    removed = review_diff.compare(None, 1, 1, 1, 2, {1: prefix + '旧', 2: '旧'})
    assert '/images/' not in str(removed)
    assert removed['removed'] == 3
