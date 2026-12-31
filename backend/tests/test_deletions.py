from test_core import client
import pytest


@pytest.mark.parametrize('include', [False, True])
def test_job_delete(client, include, monkeypatch):
    from app.db import SessionLocal
    from app.services import jobs, llm
    from app.models import DraftReceipt
    monkeypatch.setattr(llm,'embedding_enabled',lambda:False)
    def create(title):
        return client.post('/api/cases',json=dict(title=title,requirement_ids='4482')).json()['id']
    cid, other = create('任务生成'), create('复用')
    with SessionLocal() as db:
        job = jobs.create(db,'admin','取消的需求','completed',[])
        db.flush()
        db.add(DraftReceipt(job_id=job.id,draft_id='a',case_id=cid))
        db.commit()
        url='/api/jobs/'+job.id
    data=client.get(url+'/deletion').json()
    assert [c['id'] for c in data['cases']]==[cid]
    payload=dict(version=data['version'],delete_cases=True,revisions={cid:1},reason=' ')
    def delete():
        return client.request('DELETE',url,json=payload)
    assert delete().status_code==422
    payload.update(reason='需求取消',revisions={other:1})
    assert delete().status_code==409 and client.get(url).is_success
    payload.update(delete_cases=include,revisions={cid:1})
    result=delete().json()
    assert result['deleted']==int(include)
    assert client.get(url).status_code==404
    assert client.get(f'/api/cases/{other}').is_success
    if include:
        assert client.get(f'/api/cases/{cid}').status_code==404
        assert client.post(f"/api/operations/{result['operation_id']}/undo").is_success
        assert client.get(url).status_code==404
    assert client.get(f'/api/cases/{cid}').is_success


def test_delete_and_revert(client,monkeypatch):
    from app.services import llm
    monkeypatch.setattr(llm,'embedding_enabled',lambda:False)
    cid=client.post('/api/cases',json=dict(title='删除恢复样本',status='draft')).json()['id']
    url=f'/api/cases/{cid}'
    payload=dict(revisions={cid:1},reason='   ')
    assert client.post('/api/cases/remove',json=payload).status_code==422
    payload['reason']='需求变更'
    op=client.post('/api/cases/remove',json=payload).json()['operation_id']
    assert client.post('/api/cases/remove',json=payload).status_code==409
    assert client.post('/api/cases/batch',json=dict(ids=[cid],status='active')).status_code==409
    assert client.get('/api/cases?status=deleted').json()['total']==0
    assert '需求变更' in client.get('/api/operations?q=删除恢复样本').text
    result=client.post(f'/api/operations/{op}/undo').json()
    assert client.get(url).json()['status']=='draft'
    assert len(client.get(url+'/history').json())==3
    assert client.post(f"/api/operations/{result['operation_id']}/undo").is_success
    assert client.get(url).status_code==404


def test_delete_job_releases_folder_and_keeps_fork(client):
    from app.api.home_context import HomeFolder, HomeTask
    from app.db import SessionLocal
    from app.models import User
    from app.models.platform import HomeItem
    from app.services import jobs

    with SessionLocal() as db:
        uid = db.query(User.id).filter_by(username="admin").scalar()
        job = jobs.create(db, "admin", "首页任务清理", "completed", [])
        folder = HomeFolder(owner_id=uid, library_id=1, name="测试任务归组")
        db.add(folder)
        db.flush()
        key = "job:" + job.id
        linked = HomeTask(owner_id=uid, library_id=1, external_key=key, folder_id=folder.id)
        marker = HomeItem(owner=uid, kind="job", title=job.id, shortcut=key, text="", target="auto", pinned=True)
        fork = HomeTask(owner_id=uid, library_id=1, source_key=key, draft="独立目标")
        db.add_all([linked, marker, fork])
        db.commit()
    path = "/api/jobs/" + job.id
    assert client.request("DELETE", path, json={"version": "旧版本"}).status_code == 409
    with SessionLocal() as db:
        assert db.get(HomeTask, linked.id) and db.get(HomeItem, marker.id)
    version = client.get(path + "/deletion").json()["version"]
    assert client.request("DELETE", path, json={"version": version}).is_success
    with SessionLocal() as db:
        assert not db.get(HomeTask, linked.id) and not db.get(HomeItem, marker.id)
        assert db.get(HomeTask, fork.id).draft == "独立目标"
    assert client.delete(f"/api/home/contexts/folders/{folder.id}?library_id=1&revision=1").is_success
