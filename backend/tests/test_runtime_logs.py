from test_core import client
from test_support import member

BASE = "/api/platform/runtime-logs"


def test_private_runtime_logs(client, monkeypatch):
    from app.api import runtime_logs as logs
    user = member()
    assert client.get(BASE, headers=user).status_code == 403
    assert client.get(BASE, headers={"Authorization":""}).status_code == 401
    monkeypatch.setattr(logs, "SLOW_MS", -1)
    result = client.get("/api/guide?secret=hidden", headers=user)
    rid = result.headers["x-request-id"]
    res = client.get(BASE, params={"kind":"slow","q":rid})
    assert res.headers["cache-control"] == "no-store"
    item, = res.json()["items"]
    assert item["actor"].startswith("support_") and item["status"] == 200
    assert item["path"] == "/api/guide" and 'hidden' not in res.text
    assert client.post(BASE+"/browser", headers=user, json={"kind":"error","message":"secret"}).status_code == 422
    assert client.post(BASE+"/browser", headers=user, json={"kind":"script","source":"app.js","line":42}).status_code == 204
    events = client.get(BASE, params={"kind":"browser","actor":item["actor"]}).json()["items"]
    assert events[0]["path"]=="app.js" and events[0]["line"]==42
    assert client.get(BASE,params={"start":"2026-01-02","end":"2026-01-01"}).status_code==422


def test_retention(tmp_path, monkeypatch):
    from app.api import runtime_logs as logs
    monkeypatch.setattr(logs,"ROOT",tmp_path)
    old=tmp_path/"2000-01-01.jsonl"
    old.touch()
    logs.cleanup()
    assert not old.exists()
