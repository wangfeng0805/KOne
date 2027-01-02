"""LAN pairing and data boundaries, using synthetic files and independent users."""
import secrets
from pathlib import Path

import pytest
from nacl.public import PrivateKey

from runner.workspace_lan import Channel, LanDevice, invite, lan_site


def test_lan_link_and_protected_channel():
    origin = "http://10.15.9.200:8000"
    public = bytes(PrivateKey.generate().public_key).hex()
    link = f"KASI1 {origin} {public} {'a'*48}"
    assert invite(link) == (origin, public, 'a'*48)
    for bad in ["https://10.1.1.1", "http://127.0.0.1", "http://10.1.1.1/x",
                "http://169.254.169.254", "http://8.8.8.8", "http://evil@10.1.1.1"]:
        with pytest.raises(ValueError):
            lan_site(bad)
    a,b = PrivateKey.generate(),PrivateKey.generate()
    sender,recipient = Channel(a,b.public_key,'web'),Channel(b,a.public_key,'device')
    frame = sender.encode({"test":"never-plaintext"})
    assert b"never-plaintext" not in frame
    with pytest.raises(ValueError):
        sender.decode(frame)
    assert recipient.decode(frame) == {"test":"never-plaintext"}
    with pytest.raises(ValueError):
        recipient.decode(frame)
    with pytest.raises(ValueError):
        recipient.decode(b'wrong')


def test_lan_requires_native_review_and_hides_history(tmp_path):
    approvals = []
    def review(title, text):
        approvals.append(text)
        return False
    d=LanDevice("http://192.168.1.2:8000",tmp_path/'cache',review)
    data=tmp_path/'sample'
    data.mkdir()
    (data/'sample.md').write_text('finance SPECIAL_SECRET',encoding='utf8')
    d.picker=lambda _:str(data)
    who=dict(username='qa',name='测试',scope='mine')
    def call(action,**kw):
        return d.perform(who,action,kw)
    token=call('choose')
    result=call('add',**token)
    assert result['count']==1
    with pytest.raises(PermissionError):
        call("search",query="finance")
    assert "SPECIAL_SECRET" in approvals[-1]
    assert "finance" not in str(call('scan'))
    assert 'SPECIAL_SECRET' not in str(call('scan'))
    with pytest.raises(PermissionError):
        call('clear')
    d.review=lambda *_:True
    assert 'SPECIAL_SECRET' in str(call("search",query="finance"))
    assert call('clear')['count']==0


def test_lan_login_item_has_no_credentials_and_direct_binding_stays_strict(tmp_path):
    import plistlib
    from runner import workspace_desktop as desk
    from runner.workspace_device import site
    target=tmp_path / "KasiOne"
    assert desk.windows_command(target, "lan").endswith("--background lan")
    assert plistlib.loads(desk.launch_agent(target,"lan"))["ProgramArguments"] == [str(target),"--background","lan"]
    with pytest.raises(ValueError):
        site("http://10.1.1.1")
    with pytest.raises(ValueError):
        desk.windows_command(target, "http://10.1.1.1")
