"""Pairing is one-shot and scoped. No real local files or external connections."""
import secrets

from nacl.public import PrivateKey,PublicKey
from test_core import client
from test_delivery import member
from test_home_local import folder
from runner.workspace_lan import invite, Channel

API = "/api/workspace-device/lan"
HOST = '10.1.2.3:8000'


def start(ws, private, link, device="", token=True, modes=False,desktop=None):
    origin, public, code = invite(link)
    nonce = secrets.token_hex(24)
    session = Channel(private, PublicKey(bytes.fromhex(public)), 'device', nonce)
    ws.send_json({"public":bytes(private.public_key).hex(), "nonce":nonce})
    session.session += session.decode(ws.receive_bytes())["challenge"]
    ws.send_bytes(session.encode(dict(origin=origin, token=code if token else '', device=device, system='Mac', read_modes=modes,desktop=desktop)))
    return session,session.decode(ws.receive_bytes())


def test_native_approval_browser_confirmation_revocation_and_separation(client):
    _,auth = member("pair_a")
    _,other = member("pair_b")
    auth["Host"]=other["Host"]=HOST
    private = PrivateKey.generate()
    link = client.post(API+"/invite",headers=auth).json()["link"]
    with client.websocket_connect(API+'/channel',headers={"Host":HOST}) as ws:
        session, info = start(ws,private,link)
        assert info["username"] == "pair_a" and not info["grant"]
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
        device_row = client.get(API+'/devices',headers=auth).json()[0]
        assert device_row['online'] and device_row['mode']=='ask' and not device_row['supports_modes']
        rejected = client.post(API+'/devices/'+device+'/mode',headers={**auth,'X-Kasi-Browser':'c'*64},
                               json={'mode':'continuous'})
        assert rejected.status_code==409 and '更新并保留内网绑定' in rejected.text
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


def test_grant_bound_to_authorized_browser_and_rechecked_on_return(client):
    from concurrent.futures import ThreadPoolExecutor
    _, owner = member('lan_read')
    headers = {**owner, 'Host': HOST, 'X-Kasi-Browser': 'a'*64}
    other = {**headers,'X-Kasi-Browser':'b'*64}
    admin = {'Host':HOST}
    private = PrivateKey.generate()
    mode = dict(mode='continuous')
    assert client.post(API+'/invite',headers={**owner,'Host':HOST},json=mode).status_code==400
    link = client.post(API+'/invite',headers=headers,json=mode).json()['link']
    with client.websocket_connect(API+'/channel',headers=admin) as ws:
        session, info = start(ws,private,link,modes=True)
        grant=info['grant']
        ws.send_bytes(session.encode({'approve':True}))
        device=session.decode(ws.receive_bytes())['device']
    path=API+'/devices/'+device
    code={'code':info['code']}
    assert client.post(path+'/approve',headers=other,json=code).status_code==403
    assert client.post(path+'/approve',headers=headers,json=code).is_success
    listing=client.get(API+'/devices',headers=headers)
    assert listing.json()[0]['mode']=='continuous' and grant not in listing.text
    assert client.get(API+'/devices',headers=other).json()[0]['trusted'] is False
    assert client.post(path+'/mode',json=mode,headers=admin).status_code==404
    payload=dict(device=device,library_id=1,folder_id=folder(client,headers),action='recall',args={'query':'sample'})
    with client.websocket_connect(API+'/channel',headers=admin) as ws, ThreadPoolExecutor(1) as pool:
        session,state=start(ws,private,link,device,False,modes=True)
        assert state['online']
        assert client.post(API+'/execute',headers=headers,json={**payload,'args':{'grant':grant}}).status_code==422
        def submit(h):
            f=pool.submit(client.post,API+'/execute',headers=h,json=payload)
            return f,session.decode(ws.receive_bytes())
        def reply(msg,**fields):
            ws.send_bytes(session.encode(dict(id=msg['id'],**fields)))
        for h,expected in ((other,''),(headers,grant)):
            f,msg=submit(h)
            assert msg.get('grant','')==expected
            if expected:
                assert client.post(path+'/mode',headers=headers,json={'mode':'ask'}).is_success
            reply(msg,result={'text':'discard_me'})
            response=f.result(3)
            if expected:
                assert response.status_code==409 and 'discard_me' not in response.text
            else:
                assert response.is_success
        for accepted in (False,True):
            f=pool.submit(client.post,path+'/mode',headers=headers,json=mode)
            msg=session.decode(ws.receive_bytes())
            assert msg['permission']!=grant
            reply(msg,accepted=accepted)
            assert f.result(3).is_success==accepted
            assert client.get(API+'/devices',headers=headers).json()[0]['trusted']==accepted
        f,req=submit(headers)
        assert req['grant']==msg['permission']
        reply(req,result={})
        assert f.result(3).is_success
        f=pool.submit(client.post,API+'/execute',headers=headers,json={**payload,'action':'validate'})
        validation=session.decode(ws.receive_bytes())
        assert not validation['grant']
        reply(validation,error='电脑端未同意本次操作，未返回资料。')
        assert f.result(3).status_code==400
    assert client.post(path+'/mode',headers=headers,json={'mode':'ask'}).is_success
    assert client.post(path+'/mode',headers=headers,json=mode).status_code==409
    assert client.delete(path,headers=headers).is_success


def test_only_owner_can_request_advertised_update_and_no_permissions_change(client):
    from concurrent.futures import ThreadPoolExecutor
    _,auth = member("update_owner")
    auth['Host']=HOST
    admin={'Host':HOST}
    private = PrivateKey.generate()
    link=client.post(API+'/invite',headers=auth).json()['link']
    with client.websocket_connect(API+'/channel',headers=admin) as ws:
        session,info=start(ws,private,link)
        ws.send_bytes(session.encode({'approve':True}))
        device=session.decode(ws.receive_bytes())['device']
    path=API+'/devices/'+device
    assert client.post(path+'/approve',json={'code':info['code']},headers=auth).is_success
    def update(version,headers=auth,**extra):
        return client.post(path+'/update',json=dict(version=version,**extra),headers=headers)
    assert update('check').status_code==409
    status=dict(version='0.3.0',latest='0.4.0',state='available',platform='mac-arm64')
    with client.websocket_connect(API+'/channel',headers=admin) as ws:
        session,online=start(ws,private,link,device,False,True,dict(status,path='/private'))
        assert online['online']
        def listing():
            return client.get(API+'/devices',headers=auth).json()[0]
        assert listing()['desktop']==status
        assert update('0.4.0',admin).status_code==404
        assert update('0.4.0',url='http://other.test').status_code==422
        assert update('0.5.0').status_code==409
        assert update('0.4.0',{**auth,'Origin':'https://other.test'}).status_code==403
        with ThreadPoolExecutor(1) as pool:
            for version in ('check','0.4.0'):
                result=pool.submit(update,version)
                command=session.decode(ws.receive_bytes())
                assert command=={'id':command['id'],'update':version}
                if version!='check':
                    status['state']='downloading'
                ws.send_bytes(session.encode(dict(id=command['id'],accepted=True,desktop=status)))
                assert result.result(timeout=3).is_success
        assert listing()['desktop']==status and listing()['mode']=='ask'
        assert update('0.4.0').status_code==409
