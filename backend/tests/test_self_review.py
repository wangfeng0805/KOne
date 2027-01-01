"""Independent draft review must not depend on a model, a real account or a case library."""
from copy import deepcopy
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.services import self_review as sr


@pytest.fixture
def job(monkeypatch):
    from app.services import resolution
    monkeypatch.setattr(resolution, '_documents', lambda *_: {
        'doc:1':dict(id='doc:1',title='需求',text='查询场次，显示全部场次。')})
    return SimpleNamespace(title='核对场次列表', state={
        'confirmed': {'selected_scopes': ['查看场次'], 'custom_note': '按已确认范围执行'},
        'delegation': {'employee': 'kasiqa', 'sources': []},
    })


def point(n=1, **extra):
    return dict(dict(id=f'T{n}', point='查看场次', operation='查询场次', expected='显示全部场次',
                     source='需求 · 第 1 行 · 查询场次，显示全部场次', action='新增', selected=True), **extra)


def draft(n=1, expected='显示全部场次'):
    return dict(draft_id=f'd{n}', title=f'检查场次{n}', point_ids=[f'T{n}'], precondition='已登录',
                steps=[dict(step='查询场次', expected=expected, attachment_ids=[91])],
                attachment_ids=[11], projects=['项目A'], requirement_ids='#8')


def valid(payload):
    return {'results': [dict(draft_id=d['draft_id'], issues=[]) for d in payload['drafts']]}


def test_exact_batch_boundaries_and_format_only(job, monkeypatch):
    calls = []
    def answer(task, payload):
        assert task == 'review'
        assert set(p['id'] for p in payload['points']) == {d['point_ids'][0] for d in payload['drafts']}
        assert not any(s in str(payload) for s in ('private-input', 'attachment_ids', 'projects'))
        assert all(d['title']==d['title'].strip() for d in payload['drafts'])
        calls.extend(d['draft_id'] for d in payload['drafts'])
        assert len(payload['drafts']) <= 6
        return valid(payload)
    monkeypatch.setattr(sr, '_ask', lambda body: answer('review', body))
    points=[point(i, candidates=['private-input'], evidence=['private-input']) for i in range(8)]
    drafts=[draft(i) for i in range(8)]
    original=deepcopy(drafts)
    drafts[0]['title'] += '  '
    drafts[0]['steps'][0]['step'] = '  查询场次\n'
    result=sr.review(None, job, points, drafts)
    assert calls == [d['draft_id'] for d in drafts]
    assert result['status']=='passed' and result['fixed']==1 and result['checked']==8
    assert result['model_available'] and result['issues']==[] and drafts==original


@pytest.mark.parametrize('reply', [None, {}, {'results': []}, {'results':[{'draft_id':'bad','issues':[]}]},
    {'results':[{'draft_id':'d1','issues':[]}, {'draft_id':'d1','issues':[]}]},
    {'results':[{'draft_id':'d1','issues':[], 'point_ids':['T2']}]},
    {'results':[{'draft_id':'d1','issues':'pass'}]}, RuntimeError('private-input')])
def test_fail_closed_on_missing_malformed_or_forged_review(job, monkeypatch, reply):
    def ask(body):
        if isinstance(reply, Exception):
            raise reply
        return reply
    monkeypatch.setattr(sr, '_ask', ask)
    drafts=[draft()]
    original=deepcopy(drafts)
    result=sr.review(None, job, [point()], drafts)
    assert result['status']=='unavailable' and not result['model_available']
    assert result['checked']==1 and drafts==original
    assert 'private-input' not in str(result)


def test_local_coverage_duplicate_conflict_risk_and_quality(job, monkeypatch):
    monkeypatch.setattr(sr, '_ask', lambda body: None)
    drafts=[draft(expected='收取手续费 9 元'),dict(draft(), draft_id='duplicate',point_ids=['T1'])]
    drafts[1]['steps'][0]['expected']='收取手续费 9 元'
    drafts.append(dict(draft(3), steps=[dict(step='', expected='正常')]))
    before=deepcopy(drafts)
    result=sr.review(None, job, [point(expected='免收手续费', source='免收手续费'),point(2)], drafts)
    assert result['status']=='attention' and not result['model_available']
    assert drafts==before
    messages=' '.join(row['message'] for row in result['issues'])
    for label in ('重复', '冲突', '9', '缺少操作', '预期含糊', 'T2', 'T3'):
        assert label in messages


def test_semantic_findings_never_change_drafts(job, monkeypatch):
    monkeypatch.setattr(sr, '_ask', lambda _:dict(results=[dict(draft_id='d1', issues=['未覆盖登录超时'])],
                                                 issues=['待确认权限边界']))
    drafts=[draft()]
    result=sr.review(None, job, [point()], drafts)
    assert result['status']=='attention' and result['model_available']
    assert {row['draft_id'] for row in result['issues']}=={'','d1'}
    assert drafts==[draft()]


@pytest.mark.parametrize('second', ['passed', 'finding', 'offline'])
def test_exact_grounded_expected_must_survive_independent_recheck(job, monkeypatch, second):
    calls=[]
    def ask(body):
        calls.append(deepcopy(body))
        if len(calls)==1:
            return {'results':[dict(draft_id='d1',issues=[],fix_expected='显示全部场次')]}
        if second=='offline':
            return None
        return valid(body) if second=='passed' else {'results':[dict(draft_id='d1',issues=['存在歧义'])]}
    monkeypatch.setattr(sr, '_ask', ask)
    drafts=[draft(expected='正常')]
    result=sr.review(None, job, [point()], drafts)
    assert len(calls)==2
    assert calls[-1]['drafts'][0]['steps'][0]['expected']=='显示全部场次'
    if second=='passed':
        assert result['fixed']==1 and result['status']=='passed'
        assert drafts[0]['steps']==draft()['steps']
        assert drafts[0]['point_ids']==['T1'] and drafts[0]['attachment_ids']==[11]
    else:
        assert result['fixed']==0 and result['status']=='attention'
        assert drafts==[draft(expected='正常')]


@pytest.mark.parametrize('change', [
    {'operation':'切换场次'}, {'source':'查询场次，不显示全部场次'}, {'expected':'仅展示可用场次'},
    {'unclear':True}, {'source':'查询场次，显示全部场次？'}])
def test_unverified_proposals_do_not_rewrite_expectations(job, monkeypatch, change):
    monkeypatch.setattr(sr, '_ask', lambda body: {'results':[
        dict(draft_id='d1',issues=[],fix_expected='显示全部场次')]})
    drafts=[draft(expected='正常')]
    result=sr.review(None,job,[point(**change)],drafts)
    assert result['status']=='attention' and result['fixed']==0
    assert drafts==[draft(expected='正常')]


def test_denied_knowledge_never_reaches_model(job,monkeypatch):
    monkeypatch.setattr(sr, '_ask', lambda _:pytest.fail('model called without permission'))
    with pytest.raises(HTTPException) as err:
        sr.review(None,job,[point(evidence_ids=['private'])],[draft()])
    assert err.value.status_code == 403


def test_authority_is_checked_between_batches(job,monkeypatch):
    from app.services import delegation
    calls=[]
    def check(db,actor):
        assert actor is job
        if calls:
            raise HTTPException(403, "已撤销授权")
    def answer(payload):
        calls.append(payload)
        return valid(payload)
    monkeypatch.setattr(sr,'_ask',answer)
    monkeypatch.setattr(delegation,'check_access',check)
    with pytest.raises(HTTPException, match="已撤销授权"):
        sr.review(object(),job,[point(i) for i in range(7)],[draft(i) for i in range(7)])
    assert len(calls)==1 and len(calls[0]["drafts"])==6


def test_cross_batch_duplicate_after_repair(job,monkeypatch):
    from app.services import qa_model
    def ask(task,payload):
        assert task=='review'
        response=valid(payload)
        for candidate,row in zip(payload['drafts'],response['results']):
            if candidate['steps'][0]['expected']=='正常':
                row['fix_expected']='显示全部场次'
        return response
    monkeypatch.setattr(qa_model,'ask',ask)
    drafts=[draft(i) for i in range(6)] + [dict(draft(0, '正常'),draft_id='last')]
    result=sr.review(None,job,[point(i) for i in range(6)],drafts)
    assert result['status']=='attention' and result['fixed']==1
    assert any(row['draft_id']=='last' and '重复' in row['message'] for row in result['issues'])
    assert len(drafts)==7


def test_block_unsupported_fix_for_unknown_pin(job,monkeypatch):
    answers=iter([{'results':[dict(draft_id='d1',issues=[],fix_expected='显示全部场次')]},
                  {'results':[dict(draft_id='d1',issues=[])]}])
    monkeypatch.setattr(sr,'_ask',lambda _: next(answers))
    drafts=[dict(draft(expected='正常'),point_ids=['T1','unknown'])]
    result=sr.review(None,job,[point()],drafts)
    assert result['status']=='attention' and result['fixed']==0
    assert drafts[0]['steps'][0]['expected']=='正常'


def test_review_only_compares_authorized_selected_rules(job,monkeypatch):
    refs=[]
    def evidence(db,owner,ids,strict=True,*,points=()):
        assert owner is job
        if ids:
            assert points and points[0]['evidence_ids'] == ['rule']
        refs.extend(ids)
        return {'rule':{'id':'rule','text':'免收手续费', 'private':'不要提供内部字段'}}
    calls=[]
    def check(body):
        calls.append(deepcopy(body))
        return valid(body)
    monkeypatch.setattr(sr.matrix,'evidence',evidence)
    monkeypatch.setattr(sr,'_ask',check)
    p=point(evidence_ids=['rule'], suggestions=['rule','other'], source='查询订单', point='退款手续费',
            expected='每人收取手续费')
    result=sr.review(None,job,[p],[draft(expected='每人收取手续费')])
    assert result['status']=='attention'
    assert any('冲突' in row['message'] for row in result['issues'])
    assert calls[0]['points'][0]['evidence']==[{'id':'rule','text':'免收手续费'}]
    assert set(refs)=={'rule'} and 'other' not in str(calls)


@pytest.mark.parametrize('document,allowed', [
    ('查询场次，显示全部场次。', True),
    ('仅管理员查询场次，显示全部场次。', False),
    ('查询场次，显示全部场次，但不可见会员专场。', False),
    ('查询场次，显示全部场次。查询场次，不显示全部场次。', False),
    ('资料未给出规则', False)])
def test_proposal_must_match_whole_authorized_sentence(job,monkeypatch,document,allowed):
    from app.services import delegation, resolution
    job.owner = 'qa'
    job.state['attachment_ids'] = [1]
    monkeypatch.setattr(delegation, 'check_access', lambda db, job: None)
    monkeypatch.setattr(resolution, '_documents',
                        lambda *_: {'doc:1':dict(id='doc:1',title='需求',text=document)})
    answers=iter([{'results':[dict(draft_id='d1',issues=[],fix_expected='显示全部场次')]},
                  {'results':[dict(draft_id='d1',issues=[])]}])
    monkeypatch.setattr(sr, '_ask', lambda _: next(answers))
    drafts=[draft(expected='正常')]
    result=sr.review(object(),job,[point()],drafts)
    assert result['fixed']==int(allowed)
    assert drafts[0]['steps'][0]['expected']==('显示全部场次' if allowed else '正常')


def test_location_numbers_and_suggested_text_cannot_prove_an_expectation(job, monkeypatch):
    src = '禅道需求 #4482 · 字符 1–11 · 第 1 行 · 查询场次，显示全部场次'
    doc = dict(title='禅道需求 #4482', text='查询场次，显示全部场次。')
    monkeypatch.setattr(sr.resolution, '_documents', lambda *_: {'doc:7': doc})
    monkeypatch.setattr(sr, '_ask', valid)
    expected = '展示 1 场、11 个环节、4482 个座位'
    result = sr.review(None, job, [point(source=src, point=expected, expected=expected)], [draft(expected=expected)])
    messages = ' '.join(row['message'] for row in result['issues'])
    for number in ('1', '11', '4482'):
        assert f'数值 {number} ' in messages


@pytest.mark.parametrize('location', ['第 2 行', '片段 2'])
def test_model_sees_whole_sentence_of_authorized_segment_only(job, monkeypatch, location):
    docs = {'doc:9':dict(title='禅道需求 #4482', text='标题。第一段。\n仅限管理员查询场次，显示 3 个场次。别的规则。'),
            'doc:8':dict(title='其他文档', text='访客查询场次，显示 5 个场次。')}
    monkeypatch.setattr(sr.resolution, '_documents', lambda *_: docs)
    seen = []
    monkeypatch.setattr(sr,'_ask',lambda payload: seen.append(payload) or valid(payload))
    source = f'禅道需求 #4482 · 字符 4–26 · {location} · 查询场次'
    p = point(source=source, expected='')
    result = sr.review(None, job, [p], [draft(expected='显示 3 个场次')])
    assert result['status'] == 'passed', result
    assert seen[0]['points'][0]['source_sentence']=='仅限管理员查询场次，显示 3 个场次'
    assert '访客' not in str(seen) and '别的规则' not in str(seen)


@pytest.mark.parametrize('source', [
    '不存在 · 第 1 行 · 查询场次，显示全部场次',
    '需求 · 第 2 行 · 查询场次，显示全部场次',
    '需求 · 片段 2 · 查询场次，显示全部场次',
    '需求 · 字符 1–3 · 第 1 行 · 查询场次，显示全部场次',
])
def test_no_repair_using_another_location(job, monkeypatch, source):
    answers = iter([{'results':[dict(draft_id='d1',issues=[],fix_expected='显示全部场次')]},
                    {'results':[dict(draft_id='d1',issues=[])]}])
    monkeypatch.setattr(sr, '_ask', lambda _: next(answers))
    drafts = [draft(expected='正常')]
    result = sr.review(None, job, [point(source=source)], drafts)
    assert result['status']=='attention' and not result['fixed']
    assert drafts == [draft(expected='正常')]


def test_derived_point_cannot_hide_conflict_with_actual_requirement(job, monkeypatch):
    docs = {'doc:8': dict(title='需求', text='查询场次，最多显示 3 个场次，收取手续费。')}
    monkeypatch.setattr(sr.resolution, '_documents', lambda *_: docs)
    monkeypatch.setattr(sr, '_ask', valid)
    p = point(expected='免收手续费', source='需求 · 第 1 行 · 查询场次')
    candidate = draft(expected='免收手续费')
    result = sr.review(None, job, [p], [candidate])
    assert result['status'] == 'attention'
    assert any('冲突' in row['message'] for row in result['issues'])


def test_denied_rule_anchored_only_in_another_line_cannot_be_used(job, monkeypatch):
    docs = {'doc:8': dict(title='需求', text='查询场次，显示 4 个场次。\n普通用户查询场次，显示 4 个场次。')}
    monkeypatch.setattr(sr.resolution, '_documents', lambda *_: docs)
    seen = []
    monkeypatch.setattr(sr, '_ask', lambda body: seen.append(body) or valid(body))
    p = point(expected='', source='需求 · 第 2 行 · 查询场次，显示 4 个场次')
    sr.review(None, job, [p], [draft(expected='显示 4 个场次')])
    assert seen[0]['points'][0]['source_sentence']=='普通用户查询场次，显示 4 个场次'


def test_same_title_and_unverified_image_address_are_retained_for_review(job, monkeypatch):
    calls = []
    monkeypatch.setattr(sr, '_ask', lambda payload: calls.append(payload) or valid(payload))
    job.state['attachment_ids'] = [7]
    job.state['confirmed']['custom_note'] = "核对 host.example.test"
    doc = dict(title='需求', text='查询场次，显示全部场次。\n[正文图片1 识别文字]\nhost.example.test')
    monkeypatch.setattr(sr.resolution, '_documents', lambda *_: {'doc:7':doc})
    a, b = draft(1), draft(2, '地址为Host.Example.test')
    b['title'] = a['title']
    drafts = [a, b]
    result = sr.review(None, job, [point(1),point(2)], drafts)
    assert len(drafts) == 2 and result['status'] == 'attention'
    assert 'host.example.test' not in str(calls).lower() and '待核原图' in str(calls)
    assert 'Host.Example.test' in b['steps'][0]['expected']
    findings = [i['message'] for i in result['issues'] if i['draft_id']=='d2']
    assert any('同名' in m for m in findings) and any('原图' in m for m in findings)
    assert not any('原图' in i['message'] for i in result['issues'] if i['draft_id']=='d1')


@pytest.mark.parametrize("stage", ["review", "repair"])
@pytest.mark.parametrize("revoked", [True, False])
def test_denied_or_superseded_turn_is_not_an_offline_review(job, monkeypatch, stage, revoked):
    from app.services import qa_model
    from app.services.turn_guard import StaleTurn
    failure = HTTPException(403, "已撤权") if revoked else StaleTurn()
    def blocked(*args):
        raise failure
    monkeypatch.setattr(qa_model, "ask", blocked)
    with pytest.raises(type(failure)):
        if stage == "review":
            sr.review(None, job, [point()], [draft()])
        else:
            sr.draft_repair.suggestions([dict(draft=draft())])
