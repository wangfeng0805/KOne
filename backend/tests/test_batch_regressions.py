from io import BytesIO
from types import SimpleNamespace

import httpx
import pytest
from openpyxl import load_workbook
from sqlalchemy import delete

from test_core import client
from app.agent import loop
from app.ai_platform import model_mode
from app.config import settings
from app.db import SessionLocal
from app.models import SystemParameter
from app.services import jobs, uploads, yuque_agent, zentao, llm


@pytest.mark.parametrize("mode", model_mode.MODES)
@pytest.mark.parametrize("fail", [False, True])
def test_batch_memory(client, monkeypatch, mode, fail):
    monkeypatch.setattr(model_mode, "current_mode", lambda: mode)
    keys = []
    def run(db, user, message, sid, *args, **kwargs):
        assert kwargs["card_action"]["_scope_task_id"] == "batch-job"
        key = f"{mode}:{user}:{sid}"
        keys.append(key)
        loop._merge_session_attachments(key, [1])
        loop._remember(key, message, "reply", [])
        if fail:
            raise ValueError("interrupted")
        yield {"type":"step", "label":"ok"}
    monkeypatch.setattr(loop, "run_chat", run)
    job = SimpleNamespace(id="batch-job", owner="qa", state=dict(library_id=1, module_id=None, attachment_ids=[]))
    try:
        if fail:
            with pytest.raises(ValueError):
                jobs.chat_cards(None, job, {}, "message", lambda _: None)
        else:
            jobs.chat_cards(None, job, {}, "message", lambda _: None)
        assert keys and keys[0] not in loop._memory and keys[0] not in loop._session_files
    finally:
        for key in keys:
            loop._memory.pop(key, None)
            loop._session_files.pop(key, None)


def test_shared_limits(client, monkeypatch):
    monkeypatch.setattr(settings, "MAX_UPLOAD_MB", 2)
    with SessionLocal() as db:
        row = db.get(SystemParameter, "max_upload_mb")
        original = row.value if row else None
        db.execute(delete(SystemParameter).where(SystemParameter.key=="max_upload_mb"))
        db.commit()
    try:
        assert uploads.max_upload_mb() == 2
        assert client.put('/api/system-parameters', json={'max_upload_mb':1}).is_success
        data = b'x' * (1024**2 + 1)
        item = dict(path='a', index=1, name='a', size='1MB')
        monkeypatch.setattr(yuque_agent, '_exchange', lambda *a: dict(item, binary=data))
        with pytest.raises(yuque_agent.SourceError):
            yuque_agent.download("qa", "url", item)
        with httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, content=data))) as http:
            with pytest.raises(zentao.ZentaoError):
                zentao.ZentaoClient._download(SimpleNamespace(client=http, base="https://fixture.test/"), "a", {})
    finally:
        with SessionLocal() as db:
            db.execute(delete(SystemParameter).where(SystemParameter.key=="max_upload_mb"))
            if original is not None:
                db.add(SystemParameter(key="max_upload_mb", value=original))
            db.commit()


def test_requirement_filter(client, monkeypatch):
    monkeypatch.setattr(llm, "embed", lambda *args, **kwargs: None)
    ids = []
    for title, refs in [('边界甲','A；12，B'), ('边界乙','1225,412'), ('边界丙','#12,#4482'), ('边界丁','44820')]:
        ids.append(client.post('/api/cases', json=dict(title=title, requirement_ids=refs,
                   steps=[dict(step='执行',expected='成功')])).json()['id'])
    for term, expected in (('12', {ids[0], ids[2]}), ('#12', {ids[0], ids[2]}),
                           ('4482', {ids[2]}), ('#4482', {ids[2]}),
                           ('%', set()), ('_', set()), ('#', set())):
        rows = client.get('/api/cases', params=dict(requirement_ids=term)).json()['items']
        assert {r['id'] for r in rows}.intersection(ids) == expected, term
    for term, expected in (('12', {ids[0], ids[2]}), ('#12', {ids[0], ids[2]}), ('4482', {ids[2]})):
        params = dict(requirement_ids=term)
        for mode in ('exact', 'fuzzy'):
            for cid in ids:
                rows = client.post('/api/search', json=dict(query=f'#{cid}', mode=mode, filters=params)).json()['items']
                assert (cid in {r['id'] for r in rows}) == (cid in expected), (term, mode, cid)
    data = client.get('/api/cases/export', params=dict(requirement_ids='4482')).content
    book = load_workbook(BytesIO(data), read_only=True)
    values = str(list(book.active.values))
    assert '边界丙' in values and '边界丁' not in values and '边界乙' not in values
