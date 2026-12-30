"""Home routing is a read-only API. The client cannot grant itself a role or tool."""
from types import SimpleNamespace

import pytest

from app.ai_platform import gateway
from test_core import client
from test_home_shelf import account

PATH = '/api/home/assistant'


def ask(client, question, **payload):
    res = client.post(PATH, json=dict(question=question, **payload))
    assert res.is_success, res.text
    assert 'no-store' in res.headers['cache-control']
    return res.json()


@pytest.mark.parametrize('question,intent', [
    ('我的需求现在的研发进展如何了，什么时候能上线？', 'progress'),
    ('查一下禅道需求 #4482 的开发进度', 'progress'),
    ('我要写 PRD', 'prd'), ('帮我写一个会员卡转赠的产品需求文档', 'prd'),
    ('我要查看近一周发版的迭代的风险点和任务完成情况', 'release'),
    ('看看下周发布的风险', 'release'),
    ('我要组织用例评审', 'review'), ('给会员卡 V3.2 的用例拉个评审', 'review'),
    ('我要查看我相关的bug情况', 'bugs'), ('我还有几个未关闭的缺陷', 'bugs'),
    ('查询我今天需要处理的工作', 'today'), ('今天我有哪些开发任务？', 'today'),
    ('综合评估 V3.2 版本是否具备上线条件', 'readiness'), ('这个版本可以上线吗？', 'readiness'),
    ('#4482 生成测试用例', 'test'), ('BUG-42 生成回归用例', 'test'),
    ('用例编写 禅道号4482', 'test'),
    ('查退款业务规则', 'product'),
])
def test_routes(client, question, intent, monkeypatch):
    monkeypatch.setattr(gateway, 'complete', lambda *a,**kw: pytest.fail('unexpected model'))
    assert ask(client, question)['intent'] == intent


@pytest.mark.parametrize('text', ['用例编写 禅道号4482', '用例编写 禅道号：＃４４８２', '禅道号44\u200b82 编写用例'])
def test_missing_story_source_offers_legacy_client_a_retry(client, monkeypatch, text):
    monkeypatch.setattr(gateway, 'complete', lambda *a, **kw: pytest.fail('unexpected model'))
    response = ask(client, text, source_kind='')
    assert response['intent'] == 'test' and response['mode'] == 'data'
    assert '已识别禅道研发需求 #4482' in response['answer']
    assert response['hints'] == ['分析禅道需求 #4482，编写测试用例']
    assert ask(client, response['hints'][0], source_kind='story')['mode'] == 'handoff'
    assert ask(client, text, source_kind='story')['mode'] == 'handoff'


def test_legacy_story_retry_does_not_override_other_intents(client):
    for text in ('查询用例 #4482', '用例编写 禅道任务号4482', '用例编写 禅道号0', '用例编写 禅道号4482 是什么意思？'):
        assert ask(client, text)['mode'] == 'handoff'
    assert ask(client, '用例编写 禅道号4482', choice='product')['intent'] == 'product'


def test_clarify_and_access(client):
    assert client.post(PATH, headers={'Authorization':''},json={'question':'a'}).status_code == 401
    r = ask(client, '#4482')
    assert r['intent'] == 'choose' and {x['intent'] for x in r['choices']} == {'progress','test','product'}
    assert ask(client, '#4482', choice='progress')['intent'] == 'progress'
    assert ask(client, '我要写 PRD')['action'] == 'new_prd'
    assert ask(client, '组织一次用例评审')['action'] == 'new_review'
    assert not ask(client, '查看用例评审')['action']
    for extra in ({'choice':'admin'}, {'actor':'admin'}, {'context':{'owner':'admin'}}, {'question':' '}):
        assert client.post(PATH,json={'question':'查需求',**extra}).status_code == 422
    dev,_ = account(client,'desk_router_dev','DEV')
    pm,_ = account(client,'desk_router_pm','PM')
    def post(h, q, **extra):
        return client.post(PATH, headers=h,json={'question':q,**extra})
    choices=post(dev,'#123').json()['choices']
    assert [x['intent'] for x in choices]==['progress']
    assert post(dev,'我要写PRD').status_code==403
    assert post(dev,'看我的bug').is_success
    assert post(pm,'我要写PRD').is_success
    assert post(pm,'我要写PRD',library_id=42).status_code==403
    for h in [dev,pm]:
        assert post(h,'编写用例').status_code==403
        assert post(h,'用例编写 禅道号4482').status_code==403
        assert post(h,'组织用例评审').status_code==403
        assert post(h,'测试',choice='review').status_code==403
        assert post(h,'当前评审',context={'intent':'review'}).status_code==403
    assert post(dev,'查看我的工作',choice='test').status_code==403


def test_context_and_model_advice(client, monkeypatch):
    calls=[]
    def fake(*a,**kw):
        calls.append((a[1],kw))
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='{"intent":"review"}'))])
    monkeypatch.setattr(gateway, 'complete', fake)
    assert ask(client,'还有多少待评审？',context={'intent':'review'})['intent']=='review'
    assert ask(client,'我相关的缺陷',context={'intent':'prd'})['intent']=='bugs'
    assert ask(client,'帮我看看')['intent']=='choose'
    assert not calls
    r=ask(client,'帮我看看',use_model=True)
    assert r['intent']=='choose' and r['choices'][0]['intent']=='review'
    assert len(calls)==1 and calls[0][0]=='workspace.intent'
    assert calls[0][1]['messages'][-1]['content']=='帮我看看'
    monkeypatch.setattr(gateway, 'complete', lambda *a,**kw: None)
    assert ask(client,'帮我看看',use_model=True)['intent']=='choose'


@pytest.mark.parametrize('q,previous,expected', [
    ('我要查看我相关的 Bug 情况', 'progress', 'bugs'),
    ('还有哪些任务没有完成？', 'progress', 'progress'),
    ('哪些任务没完成？', 'readiness', 'readiness'),
    ('近7天发版的迭代有哪些风险点？', '', 'release'),
    ('查询我负责的UI任务', '', 'today'),
    ('我想看看这条需求的任务完成情况', 'progress', 'progress'),
    ('帮我看一下未完成的任务', 'readiness', 'readiness'),
    ('我的任务清单', 'progress', 'today'),
    ('帮我查一下现在有哪些需求需要跟进', '', 'progress'),
    ('我想看看这个评审还有多少待评用例', 'review', 'review'),
    ('现在进度如何', 'review', 'review'),
    ('看看这周发版风险', 'progress', 'release'),
    ('查我今天的测试任务', '', 'today'),
    ('我要发起一个用例评审', '', 'review'),
    ('版本 V3.2 能不能发布？', '', 'readiness'),
    ('上线了吗？', 'progress', 'progress'),
    ('我想了解这个版本的上线风险', 'readiness', 'readiness'),
    ('还有哪些阻塞项？', 'readiness', 'readiness'),
    ('下周呢', 'readiness', 'release'),
    ('#4482 什么时候上线', '', 'progress'),
    ('帮我检查下 V1.2 是否满足发布条件', '', 'readiness'),
    ('支付什么时候上线', '', 'progress'),
    ('帮我写 PRD 的测试用例', '', 'test'),
    ('我想查我待验证的 Bug', '', 'bugs'),
    ('BUG-123', '', 'test'),
    ('我的 Bug 还有几条未关闭', 'today', 'bugs'),
    ('写一份用例评审通知', '', 'review'),
    ('产品知识库有哪些转赠规则？', 'bugs', 'product'),
])
def test_intent_changes(q, previous, expected):
    from app.services.workspace_assistant import classify, TOOLS
    assert classify(q, previous, TOOLS, 'bug' if q=='BUG-123' else '') == expected


def test_optional_classifier_gateway(client, monkeypatch):
    """Use the real prompt, policy and metering boundary, with only inference stubbed."""
    from app.ai_platform import model_settings
    from app.ai_platform.records import Run
    from app.db import SessionLocal

    monkeypatch.setattr(model_settings, 'snapshot', lambda: model_settings.State(
        mode='local', choices={'local': {'workspace.intent': 'local:qwen3:8b'}}))
    messages = []

    def local(**kwargs):
        messages.append(kwargs['messages'])
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content='{"intent":"review"}'))],
            usage=SimpleNamespace(prompt_tokens=46, completion_tokens=6))

    monkeypatch.setattr(gateway.ollama, 'complete', local)
    dev, _ = account(client, 'desk_classifier_dev', 'DEV')
    reply = client.post(PATH, headers=dev, json={
        'question': '请帮我看看', 'use_model': True, 'context': {'project_id': 98765}}).json()
    assert reply['intent'] == 'choose'
    assert 'review' not in {c['intent'] for c in reply['choices']}
    assert len(messages) == 1
    assert messages[0][-1]['content'] == '请帮我看看' and '98765' not in str(messages[0])
    with SessionLocal() as db:
        run = db.query(Run).filter_by(actor='desk_classifier_dev', agent='workspace', task='intent').first()
        assert run.status == 'ok' and run.input_tokens == 46 and run.output_tokens == 6
