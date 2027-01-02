"""Only user-visible progress summaries, on disposable jobs and simulated models."""
import json
from types import SimpleNamespace as NS
from uuid import uuid4

from app.agent import loop
from app.services import jobs
from test_core import client, _call
from test_delegate import assign, detail, queue
from test_execution_trace import _member
from test_jobs import story_fixture


def events(client, **body):
    r = client.post('/api/chat/stream', json=body)
    assert r.is_success, r.text
    return [json.loads(s[5:]) for s in r.text.splitlines() if s.startswith('data:')]


def timeline(stream):
    rows = [s['event'] for s in stream if s['type'] == 'process']
    assert rows and 'SECRET' not in str(rows)
    final = {e['id']:e for e in rows}
    assert final[rows[-1]['id']]['kind'] == 'result'
    assert all(e['status'] != 'running' for e in final.values())
    return list(final.values())


def test_coverage_stream_counts_local_fallback_and_replay(client, monkeypatch):
    jid = story_fixture('允许上传 SECRET 格式的图片')
    first = timeline(events(client, job_id=jid))
    assert '核对资料' in str(first)
    stream = events(client, job_id=jid, card_action={'type':'confirm_generation'})
    assert any(e['type']=='step' and '提取测试点' in e['label'] for e in stream)
    second = timeline(stream)
    assert '原文规则' in str(second) and '资料分段' in str(second)
    assert '测试点' in second[-1]['detail']
    assert not {r['id'] for r in first}.intersection(r['id'] for r in second)
    data = detail(client, jid)
    assert [m['process'] for m in data['messages'] if 'process' in m] == [first, second]
    assert data['running_process'] == []
    url = f'/api/jobs/{jid}/process'
    out = client.get(url)
    assert out.json()==dict(status='coverage', running_process=[])
    assert 'no-store' in out.headers['cache-control']
    assert client.get(url, headers=_member()).status_code==404


def test_question_tool_and_gateway_without_arguments_or_results(client, monkeypatch):
    turns = iter([[_call('one','list_modules',{})],
                  [_call('two','final_answer',dict(answer='SECRET 文本'))]])
    def create(**kwargs):
        msg = NS(content='SECRET',tool_calls=next(turns),reasoning_content='SECRET')
        return NS(choices=[NS(message=msg)],usage=NS(prompt_tokens=7,completion_tokens=4))
    monkeypatch.setattr(loop,'chat_client', lambda:NS(chat=NS(completions=NS(create=create))))
    monkeypatch.setattr(loop,'dispatch', lambda *args:dict(count=2, modules=['SECRET']))
    rows = timeline(events(client,message='SECRET 模块',session_id=uuid4().hex))
    tools = [r for r in rows if r['kind']=='tool']
    assert len(tools)==1 and '2' in tools[0]['detail']
    models = [r for r in rows if r['kind']=='model']
    assert len(models)==2 and models[0]['input_tokens']==7 and models[1]['output_tokens']==4
    assert rows[-1]['status']=='ok'


def test_failed_stage_preserves_safe_history_and_retry(client, monkeypatch):
    jid = story_fixture('SECRET')
    events(client,job_id=jid)
    with monkeypatch.context() as patch:
        def fail(*args,**kwargs):
            raise ValueError('SECRET')
        patch.setattr(jobs,'build_coverage',fail)
        failed = timeline(events(client,job_id=jid,card_action={'type':'confirm_generation'}))
    assert failed[-1]['status']=='error'
    failure = detail(client,jid)['messages'][-1]
    assert failure['process'] == failed and failure['case_step'] == 4
    success = timeline(events(client,job_id=jid,card_action={'type':'retry'}))
    assert success[-1]['status']=='ok'
    assert detail(client,jid)['messages'][-1]['process']==success


def test_delegated_live_process_authorized_and_split_per_stage(client, queue, monkeypatch):
    key = assign(client)
    url = f'/api/jobs/{key}/process'
    original = jobs.build_coverage
    samples=[]
    def read(*args, **kwargs):
        r = client.get(url)
        samples.append(r.json())
        return original(*args, **kwargs)
    monkeypatch.setattr(jobs, 'build_coverage', read)
    queue.pop()()
    assert samples and samples[0]['running_process']
    assert '提取测试点' in str(samples[0])
    data = detail(client,key)
    assert data['status']=='drafts' and not data['running_process']
    history = [m['process'] for m in data['messages'] if 'process' in m]
    assert len(history)==3
    assert all(h[-1]['kind']=='result' and h[-1]['elapsed_ms']>=0 for h in history)
    assert len({r['id'] for h in history for r in h})==sum(map(len,history))


def test_poll_rechecks_sr_access_without_loading_full_state(client, monkeypatch):
    from fastapi import HTTPException
    from sqlalchemy import event
    from app.api import chat
    from app.db import SessionLocal, engine
    from app.models import GenerationJob
    jid = story_fixture('SECRET')
    scope = dict(project_id=11,story_id=123,round_id=7)
    with SessionLocal() as db:
        job = db.get(GenerationJob,jid)
        job.state = dict(job.state,delivery_review=scope)
        db.commit()
    calls, statements = [], []
    def revoked(db,user,**ref):
        calls.append((user.username,ref))
        raise HTTPException(403,'权限撤回')
    def observe(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)
    monkeypatch.setattr(chat.delivery_review,'authorize_review',revoked)
    event.listen(engine,'before_cursor_execute',observe)
    try:
        response = client.get('/api/jobs/'+jid+'/process')
    finally:
        event.remove(engine,'before_cursor_execute',observe)
    assert response.status_code==403 and 'SECRET' not in response.text
    assert calls==[('admin',scope)]
    assert all('generation_jobs.state AS' not in sql for sql in statements)


def test_large_timeline_bounded_with_explicit_omissions_without_cross_job_replay():
    from app.services import job_process
    stream=[]
    job = NS(id='one',owner='qa')
    with job_process.capture(stream.append,job.owner,job.id):
        with job_process.operation('分批提取'):
            for _ in range(100):
                job_process.mark('本批结束')
            assert not job_process.running(NS(id='two',owner='qa'))
            assert not job_process.running(NS(id='one',owner='another'))
        rows = job_process.finish('完成')
    assert rows[0]['omitted']==6 and len(rows)==97
    assert len({r['event']['id'] for r in stream})==rows[0]['omitted']+len(rows)-1
    assert not job_process.running(job)


def test_retried_model_attempts_do_not_publish_private_errors(client, monkeypatch):
    from contextlib import nullcontext
    from app.ai_platform import gateway
    from app.services import llm
    jid = story_fixture('SECRET')
    events(client,job_id=jid)
    attempts, delays = [], []
    def create(**kwargs):
        attempts.append(kwargs['model'])
        if len(attempts)==1:
            raise TimeoutError('SECRET')
        return NS(choices=[NS(message=NS(content='{"points":[]}'))],
                  usage=NS(prompt_tokens=11, completion_tokens=3))
    fake = NS(chat=NS(completions=NS(create=create)))
    monkeypatch.setattr(llm, 'cloud_client', lambda *args:nullcontext(fake))
    monkeypatch.setattr(gateway, 'sleep', delays.append)
    monkeypatch.setattr(gateway, 'current_mode', lambda:'cloud')
    monkeypatch.setattr(gateway.model_settings, 'routes', lambda *a:['cloud:test'])
    monkeypatch.setattr(gateway.model_settings, 'chat_provider', lambda:'cloud')
    monkeypatch.setattr(llm, 'chat_client', lambda:gateway.MANAGED)
    rows = timeline(events(client,job_id=jid,card_action={'type':'confirm_generation'}))
    assert delays==[3]
    models = [r for r in rows if r['kind']=='model' and r['model']=='test']
    assert [r['status'] for r in models]==['error','ok']
    assert models[0]['input_tokens'] is None and models[1]['input_tokens']==11
    assert '3 秒后进行第 1 次重试' in str(rows)
    assert rows==detail(client,jid)['messages'][-1]['process']


def test_question_stream_emits_attempt_before_model_completes(client, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from app.api import chat
    from app.ai_platform import gateway
    from app.schemas import ChatRequest

    started, release, ready = Event(), Event(), Event()
    ready.set()

    def slow_question(*args, **kwargs):
        with gateway.meter("local", "demo", "kasiqa.chat", "fixture"):
            started.set()
            assert release.wait(5)
        yield dict(type="token", text="done")

    monkeypatch.setattr(chat, "run_chat", slow_question)
    stream = chat.conversation("admin", ChatRequest(message="test"), NS(ready=ready, ai_mode="local"))
    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(next, stream)
        try:
            assert started.wait(3)
            event = first.result(timeout=1)
            assert event["type"] == "process" and event["event"]["status"] == "running"
        finally:
            release.set()
    assert timeline([event, *stream])[0]["status"]=="ok"


def test_requested_interrupt_has_same_safe_process_live_and_saved(client, monkeypatch):
    from app.ai_platform import interrupts

    def stop(*_args, **_kwargs):
        raise interrupts.Interrupted('SECRET')

    monkeypatch.setattr(jobs, 'decision', stop)
    jid = story_fixture()
    stream = events(client, job_id=jid)
    assert [e['type'] for e in stream][-2:]==['interrupted', 'done']
    finished = timeline(stream)
    assert finished[-1]['status']=='stopped'
    assert detail(client, jid)['messages'][-1]['process']==finished
