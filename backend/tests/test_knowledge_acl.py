"""Knowledge policy integration tests use synthetic documents and accounts only."""
from types import SimpleNamespace as NS
from app.ai_platform import gateway
from app.db import SessionLocal
from app.services import enterprise, external_docs, llm
from test_core import client
from test_feature_specs import isolate_features
from test_enterprise import FEISHU, offline, sync
from test_home_shelf import account

BASE = '/api/enterprise'
ACL = BASE + '/access'
ASK = '/api/platform/product'
ARCH = BASE + '/archive'
PROJECT = '专属验收项目'
TITLE = '样例规则查询'
TEXT = '样例规则查询只有原文能看到的标记'
QUESTION = {'question': TITLE}


def add(client, monkeypatch, project=PROJECT):
    monkeypatch.setattr(llm, 'chat_client', lambda: None)
    monkeypatch.setattr(external_docs, 'fetch_feishu', lambda url: dict(title=TITLE, text=TEXT))
    return sync(client, [FEISHU+'ACL'], allow_product=True, project=project).json()['items'][0]


def grant(client, uid, level='read', confidential=False, revision=0):
    body = dict(library_id=1, project=PROJECT, user_id=uid, access=level, confidential=confidential,
                revision=revision)
    r = client.put(ACL + '/grant', json=body)
    assert r.is_success, r.text
    return r.json()['revision']


def policy(doc, **params):
    return {**dict(library_id=1, source_id=doc['id'], revision=doc['revision'], expected=0, level='internal',
                   allow_cloud=False, allow_original=True, summary=''), **params}


def test_project_grant_controls_search_citations_and_model_input(client, monkeypatch):
    pm, uid = account(client, 'acl_pm', 'PM')
    qa, qid = account(client, 'acl_qa', 'QA')
    d = add(client, monkeypatch)
    pid = f"ek:{d['id']}:1:1"
    path = BASE + '/product-citations/' + pid
    assert client.get(ACL, headers=qa).status_code == 403
    assert client.put(ACL + '/document', json=policy(d), headers=pm).status_code == 403
    assert PROJECT not in client.get('/api/platform', headers=pm).text
    assert PROJECT not in client.get(BASE + '/sources', headers=qa).text
    assert client.get(path, headers=pm).status_code == 404
    assert TEXT not in client.post(ASK, json=QUESTION, headers=pm).text
    assert TEXT not in client.post(ASK, json=dict(QUESTION, project=PROJECT), headers=pm).text
    args = dict(query=TITLE, project=PROJECT)
    assert not client.post(BASE + '/search', json=args, headers=qa).json()['items']
    with SessionLocal() as db:
        assert not enterprise.resolve(db, 'acl_qa', 1, [pid], project=PROJECT)
    assert client.put(ACL + '/document', json=policy(d, summary='样例规则查询适用特定渠道')).is_success
    v = grant(client, uid, 'answer')
    assert client.get(path, headers=pm).status_code == 404
    r = client.post(ASK, json=QUESTION, headers=pm)
    assert '特定渠道' in r.text and TEXT not in r.text and FEISHU not in r.text
    seen = []
    monkeypatch.setattr(llm, 'chat_client', lambda: object())
    def answer(*args, **kwargs):
        seen.append(str(kwargs['messages']))
        return NS(choices=[NS(message=NS(content='适用特定渠道 [1]'))])
    monkeypatch.setattr(gateway, 'complete', answer)
    assert client.post(ASK, json=QUESTION, headers=pm).json()['mode'] == 'model'
    assert '适用特定渠道' in seen[0] and TEXT not in seen[0]
    v = grant(client, uid, revision=v)
    assert TEXT in client.get(path, headers=pm).text
    grant(client, qid)
    assert TEXT in client.post(BASE + '/search', json=args, headers=qa).text
    def revoke(*args, **kwargs):
        grant(client, uid, 'none', revision=v)
        return NS(choices=[NS(message=NS(content='绝不返回 [1]'))])
    monkeypatch.setattr(gateway, 'complete', revoke)
    result = client.post(ASK, json=QUESTION, headers=pm)
    assert result.status_code == 409 and '绝不返回' not in result.text
    assert client.get(path, headers=pm).status_code == 404


def test_archive_and_prd_scope_and_original_read(client, monkeypatch):
    qa, uid = account(client, 'acl_archive', 'QA')
    archive = client.post(ARCH, json=dict(title=TITLE, body_text=TEXT, project=PROJECT)).json()
    did = archive['id']
    prd = client.post(BASE + '/features', json=dict(product='会员卡', name=TITLE, current_prd=TEXT, project=PROJECT)).json()
    assert client.get(f"{ARCH}/{did}", headers=qa).status_code == 404
    assert client.get(f"{ARCH}/{did}/reading", headers=qa).status_code == 404
    assert TITLE not in client.post(ARCH + '/search', json={'project':PROJECT}, headers=qa).text
    assert TITLE not in client.get(BASE + '/features', headers=qa).text
    assert client.get(f"{BASE}/features/{prd['id']}", headers=qa).status_code == 404
    v = grant(client, uid)
    assert TEXT in client.get(f"{ARCH}/{did}", headers=qa).text
    assert TEXT in client.get(f"{BASE}/features/{prd['id']}", headers=qa).text
    assert client.patch(f"{ARCH}/{did}/status", json={'status':'verified','project':''}, headers=qa).status_code == 403
    grant(client, uid, 'none', revision=v)
    assert TEXT not in client.get(f"{ARCH}/{did}", headers=qa).text


def test_classification_and_revision_bound_cloud_controls(client, monkeypatch):
    from app.services.knowledge_acl import cloud_permitted
    d = add(client, monkeypatch)
    pm, uid = account(client, 'acl_confidential', 'PM')
    pid = f"ek:{d['id']}:1:1"
    v = grant(client, uid)
    with SessionLocal() as db:
        assert not cloud_permitted(db, [pid], username="acl_confidential", scope="product")
    assert client.put(ACL + '/document', json=policy(d, level='confidential', allow_cloud=True)).status_code == 422
    assert client.put(ACL + '/document', json=policy(d, level='public')).status_code == 422
    saved = client.put(ACL + '/document', json=policy(d, allow_cloud=True)).json()
    with SessionLocal() as db:
        assert cloud_permitted(db, [pid], username="acl_confidential", scope="product")
        assert not cloud_permitted(db, [pid, 'br:1:1'], scope='product', username='acl_confidential')
        assert not cloud_permitted(db, [pid.replace(':1:1', ':2:1')], scope='product', username='acl_confidential')
    assert client.put(ACL + '/document', json=policy(d)).status_code == 409
    saved = client.put(ACL + '/document', json=policy(d, level='confidential', expected=saved['expected'])).json()
    assert TEXT not in client.post(ASK, json=QUESTION, headers=pm).text
    grant(client, uid, confidential=True, revision=v)
    assert TEXT in client.post(ASK, json=QUESTION, headers=pm).text
    assert client.put(ACL + '/document', json=policy(d, level='restricted', expected=saved['expected'])).is_success
    assert TEXT not in client.post(ASK, json=QUESTION).text
    assert TEXT not in client.post(ASK, json=QUESTION, headers=pm).text
    assert TEXT in client.post(BASE + '/search', json=dict(query=TITLE, project=PROJECT)).text


def test_access_audits_and_stale_approval_cannot_authorize_revised_text(client, monkeypatch):
    from app.services.knowledge_acl import cloud_permitted
    from app.services.ai_safety import SecurityEvent
    pm, uid = account(client, 'acl_revised', 'PM')
    qa, _ = account(client, 'acl_denied', 'QA')
    doc = add(client, monkeypatch)
    pid = f"ek:{doc['id']}:1:1"
    with SessionLocal() as db:
        count = db.query(SecurityEvent).filter_by(actor='admin', channel='knowledge', outcome='updated').count()
    v = grant(client, uid)
    saved = client.put(ACL + '/document', json=policy(doc, allow_cloud=True, summary='样例规则查询摘要')).json()
    with SessionLocal() as db:
        assert cloud_permitted(db, [pid], scope='product', username='acl_revised')
        assert not cloud_permitted(db, [pid], scope='product', username='acl_denied')
        assert not cloud_permitted(db, [pid], scope='product', username='missing')
        assert db.query(SecurityEvent).filter_by(actor='admin', channel='knowledge', outcome='updated').count() == count + 2
    assert TEXT not in client.post(BASE+'/search', json=dict(query=TITLE, project=PROJECT), headers=qa).text
    response = client.get(ACL)
    assert response.is_success and PROJECT in response.json()['projects']
    assert any(p['expected'] == saved['expected'] for p in response.json()['policies'])
    grant(client, uid, 'answer', revision=v)
    assert '样例规则查询摘要' in client.post(ASK, json=QUESTION, headers=pm).text
    with SessionLocal() as db:
        assert not cloud_permitted(db, [pid], scope='product', username='acl_revised')
    monkeypatch.setattr(external_docs, 'fetch_feishu', lambda url: dict(title=TITLE, text=TEXT+'改版'))
    updated = sync(client, [FEISHU+'ACL'], allow_product=True, project=PROJECT).json()['items'][0]
    assert updated['revision'] == 2
    with SessionLocal() as db:
        assert not cloud_permitted(db, [pid.replace(':1:1', ':2:1')], scope='product', username='admin')
    assert '样例规则查询摘要' not in client.post(ASK, json=QUESTION, headers=pm).text
    assert client.put(ACL + '/document', json=policy(doc, expected=saved['expected'])).status_code == 409


def test_qa_permission_rechecked_in_job_after_role_change(client, monkeypatch):
    auth, uid = account(client, 'acl_job', 'QA')
    doc = add(client, monkeypatch)
    grant(client, uid)
    keys = [f"ek:{doc['id']}:1:1"]
    with SessionLocal() as db:
        assert enterprise.resolve(db, 'acl_job', 1, keys, project=PROJECT)
        assert client.put('/api/platform/jobs', json={'user_id':uid, 'jobs':['DEV']}).is_success
        assert not enterprise.resolve(db, 'acl_job', 1, keys, project=PROJECT)
        assert not enterprise.retrieve(db, 'acl_job', 1, TITLE, project=PROJECT)
    assert client.get(BASE + '/sources', headers=auth).status_code == 403


def test_archive_and_prd_inherit_policy_after_demoting_source(client, monkeypatch):
    qa, _ = account(client, 'acl_origin', 'QA')
    monkeypatch.setattr(enterprise, '_model', lambda: '')
    doc = client.post(ARCH, json=dict(title=TITLE, body_text=TEXT)).json()
    path = f"{ARCH}/{doc['id']}"
    prd = client.post(BASE + '/features', json=dict(product='会员卡', name=TITLE, doc_ids=[doc['id']])).json()
    feature = f"{BASE}/features/{prd['id']}"
    assert client.get(feature, headers=qa).is_success
    assert client.post(path + '/promote', json=dict(folder='标准产品', team_confirmed=True)).is_success
    source = client.get(path).json()['promoted_source']
    saved = client.put(ACL + '/document', json=policy(source, level='restricted'))
    assert saved.is_success, saved.text
    for endpoint in [path, feature]:
        assert client.get(endpoint, headers=qa).status_code == 404
    assert client.post(path + '/demote', json={}).is_success
    for endpoint in [path, feature]:
        assert client.get(endpoint, headers=qa).status_code == 404
        assert client.get(endpoint).is_success
