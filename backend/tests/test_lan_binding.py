"""Pairing is one-shot and scoped. No real local files or external connections."""
import secrets

from nacl.public import PrivateKey,PublicKey
from test_core import client
from test_delivery import member
from test_home_local import folder
from runner.workspace_lan import invite, Channel

API = "/api/workspace-device/lan"
HOST = '10.1.2.3:8000'


def start(ws, private, link, device="", token=True):
    origin, public, code = invite(link)
    nonce = secrets.token_hex(24)
    session = Channel(private, PublicKey(bytes.fromhex(public)), 'device', nonce)
    ws.send_json({"public":bytes(private.public_key).hex(), "nonce":nonce})
    session.session += session.decode(ws.receive_bytes())["challenge"]
    ws.send_bytes(session.encode(dict(origin=origin, token=code if token else '', device=device, system='Mac')))
    return session,session.decode(ws.receive_bytes())


def test_native_approval_browser_confirmation_revocation_and_separation(client):
    _,auth = member("pair_a")
    _,other = member("pair_b")
    auth["Host"]=other["Host"]=HOST
    private = PrivateKey.generate()
    link = client.post(API+"/invite",headers=auth).json()["link"]
    with client.websocket_connect(API+'/channel',headers={"Host":HOST}) as ws:
        session, info = start(ws,private,link)
        assert info["username"] == "pair_a"
        ws.send_bytes(session.encode({"approve":True}))
        device = session.decode(ws.receive_bytes())["device"]
    with client.websocket_connect(API+'/channel',headers={"Host":HOST}) as ws:
        _,replay = start(ws,PrivateKey.generate(),link)
        assert 'code' not in replay
    listing = client.get(API+"/devices",headers=auth).json()
    assert listing[0]["state"]=="pending" and listing[0]['code']==info['code']
    assert not client.get(API+"/devices",headers=other).json()
    assert client.delete(API+'/devices/'+device,headers=other).status_code==404
    body=dict(device=device,library_id=1,folder_id=folder(client,auth),action='scan',args={})
    assert client.post(API+'/execute',json=body,headers=auth).status_code==409
    path=API+"/devices/"+device+"/approve"
    assert client.post(path,json={"code":"wrong"},headers=auth).status_code!=200
    assert client.post(path,json={"code":info["code"]},headers=auth).is_success
    assert client.post(path,json={"code":info["code"]},headers=auth).status_code!=200
    assert client.post(API+'/execute',json={**body,'action':'shell'},headers=auth).status_code==422
    assert client.post(API+'/execute',json=body,headers=other).status_code==404
    assert client.post(API+'/execute',json=body,headers=auth).status_code==409
    assert client.get(API+'/devices?all_devices=true',headers=auth).status_code==403
    with client.websocket_connect(API+'/channel',headers={"Host":HOST}) as ws:
        session, info = start(ws,private,link,device,False)
        assert info['online']
        assert client.get(API+'/devices',headers=auth).json()[0]['online']
        assert client.delete(API+'/devices/'+device,headers=auth).is_success
    with client.websocket_connect(API+'/channel',headers={"Host":HOST}) as ws:
        _,state=start(ws,private,link,device,False)
        assert state['revoked']
    assert client.get(API+'/devices',headers=auth).json()==[]


def test_product_access_rechecked_and_admin_can_only_revoke(client):
    from concurrent.futures import ThreadPoolExecutor
    from app.db import SessionLocal
    from app.services.delivery import Project
    from test_delivery import Project as ProjectFixture

    product = ProjectFixture(client, 'lan_product')
    auth = {**product.qa_headers, 'Host': HOST}
    admin = {'Host': HOST}
    private = PrivateKey.generate()
    with SessionLocal() as db:
        p = db.get(Project, product.id)
        p.settings = dict(p.settings, kind='product', library_id=1)
        db.commit()
    link = client.post(API+'/invite', headers=auth).json()['link']
    with client.websocket_connect(API+'/channel', headers=admin) as ws:
        session, info = start(ws, private, link)
        ws.send_bytes(session.encode({'approve':True}))
        device = session.decode(ws.receive_bytes())['device']
    path = API+'/devices/'+device
    listing = client.get(API+'/devices?all_devices=true', headers=admin).json()
    assert any(r['id']==device and not r['code'] and not r['mine'] for r in listing)
    assert client.post(path+'/approve',headers=admin,json={'code':info['code']}).status_code==404
    assert client.post(path+'/approve',headers=auth,json={'code':info['code']}).is_success
    payload = dict(device=device,project_id=product.id,library_id=1,action='search',args={'query':'sample'})
    assert client.post(API+'/execute',headers=admin,json=payload).status_code==404
    with client.websocket_connect(API+'/channel', headers=admin) as ws, ThreadPoolExecutor(1) as pool:
        session, state = start(ws,private,link,device,False)
        assert state['online']
        def search():
            return client.post(API+'/execute', headers=auth,json=payload)
        for change in ('ok','remove_role','unbind'):
            future = pool.submit(search)
            request = session.decode(ws.receive_bytes())
            assert request['who']['username']=='qa_lan_product' and request['action']=='search'
            if change=='unbind':
                assert client.delete(path,headers=admin).is_success
            else:
                if change=='remove_role':
                    with SessionLocal() as db:
                        p = db.get(Project,product.id)
                        roles = p.settings['roles']
                        p.settings = dict(p.settings,roles={})
                        db.commit()
                ws.send_bytes(session.encode(dict(id=request['id'],result={'text':'private_sample'})))
            response = future.result(4)
            if change=='ok':
                assert response.json()=={'text':'private_sample'}
                assert 'no-store' in response.headers['cache-control']
            else:
                assert response.status_code in (403,404,409) and 'private_sample' not in response.text
            if change=='remove_role':
                with SessionLocal() as db:
                    p = db.get(Project,product.id)
                    p.settings = dict(p.settings,roles=roles)
                    db.commit()


def test_invite_expiry_and_origin_mismatch(client,monkeypatch):
    from app.api import workspace_lan
    auth={'Host':HOST}
    assert client.post(API+'/invite',headers={**auth,'Origin':'http://10.0.0.2'}).status_code==403
    assert client.post(API+'/invite',headers={'Host':'203.0.113.8'}).status_code==400
    monkeypatch.setattr(workspace_lan,'TTL',0)
    link=client.post(API+'/invite',headers=auth).json()['link']
    with client.websocket_connect(API+'/channel',headers=auth) as ws:
        _,info=start(ws,PrivateKey.generate(),link)
        assert info=={'expired':True}
