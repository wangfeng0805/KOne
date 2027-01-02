"""ZenTao task reads use independent sessions and expose only safe errors."""
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import httpx
import pytest

from app.config import settings
from app.services import external_docs as ext
from app.services.zentao import ZentaoClient, ZentaoError

BASE = "https://fixture.invalid/zentao/"
TASK = {"id": "4432", "story": "1225", "name": "开发", "desc": "<p>任务描述</p>"}


@pytest.fixture(autouse=True)
def credentials(monkeypatch):
    monkeypatch.setattr(settings, "ZENTAO_ACCOUNT", "fixture")
    monkeypatch.setattr(settings, "ZENTAO_PASSWORD", "secret")
    monkeypatch.setattr(ext, "_transport", httpx.MockTransport(lambda req: pytest.fail("unexpected request")))


def _wrap(data):
    return httpx.Response(200, json={"status": "success", "data": json.dumps(data)})


@pytest.mark.parametrize("mode", ["legacy", "rest"])
def test_fork_reader_reuses_login_without_sharing_mutable_state(monkeypatch, mode):
    posts = []

    def handle(req):
        assert str(req.url).startswith(BASE)
        if req.url.path.endswith("api-getSessionID.json"):
            return _wrap({"sessionName": "sid", "sessionID": "secret"}) if mode == "legacy" else httpx.Response(404)
        if req.method == "POST":
            posts.append(req.url.path)
            return httpx.Response(200, json={"status": "success", "token": "secret"},
                                  headers={"Set-Cookie": "origin=server; Path=/zentao"})
        assert req.headers["X-Reader"] == "original" and "origin=server" in req.headers["Cookie"]
        if mode == "legacy":
            assert req.url.params["sid"] == "secret" and "sid=secret" in req.headers["Cookie"]
            return _wrap({"task": TASK})
        assert req.headers["Token"] == "secret" and not req.url.query
        return httpx.Response(200, json=TASK)

    monkeypatch.setattr(ext, "_transport", httpx.MockTransport(handle))
    with ZentaoClient(BASE) as owner:
        owner.client.headers["X-Reader"] = "original"
        with closing(owner.fork_reader()) as reader:
            assert reader.mode == owner.mode == mode
            assert reader.client is not owner.client
            assert reader.get_task(4432) == dict(TASK, files=[])
            reader.session_param["sid"] = "changed"
            reader.client.headers["X-Reader"] = "changed"
            reader.client.cookies.clear()
        assert reader.client.is_closed
        assert owner.get_task(4432)["story"] == "1225"
    assert posts == ["/zentao/user-login.json" if mode == "legacy" else "/zentao/api.php/v1/tokens"]


@pytest.mark.parametrize("legacy", [httpx.Response(404), httpx.Response(200, text="<html>unsupported</html>"),
                                    _wrap({}), _wrap({"task": {}}), httpx.Response(200, text="")])
def test_legacy_falls_back_once_to_same_origin_rest(monkeypatch, legacy):
    paths = []

    def handle(req):
        paths.append(req.url.path)
        if req.url.path.endswith(".json"):
            return legacy
        assert not req.url.query
        return httpx.Response(200, json={"task": dict(TASK, files={"12": {"id": "12", "title": "图"}})})

    monkeypatch.setattr(ext, "_transport", httpx.MockTransport(handle))
    with closing(ZentaoClient(BASE)) as client:
        client.mode = "legacy"
        client.session_param = {"sid": "secret"}
        assert client.get_task(4432)["files"] == [{"id": 12, "title": "图", "extension": "", "size": None}]
    assert paths == ["/zentao/task-view-4432.json", "/zentao/api.php/v1/tasks/4432"]


@pytest.mark.parametrize("response,error", [
    (httpx.Response(200, text="   "), "空"),
    (httpx.Response(200, text="<html>secret</html>"), "JSON"),
    (httpx.Response(200, text='{"secret":'), "JSON"),
    (httpx.Response(200, text='<form action="/user-login.html">secret</form>'), "登录"),
    (httpx.Response(200, json={"status": "fail", "message": "Access denied secret"}), "权限"),
    (httpx.Response(200, json={"status": "failed", "reason": "请先登录 secret"}), "登录"),
    (httpx.Response(200, json={"error": "Access denied secret"}), "权限"),
    (httpx.Response(200, json={"code": 401, "message": "secret"}), "登录"),
    (httpx.Response(200, json=[]), "格式"),
    (httpx.Response(200, json={"task": ["secret"]}), "格式"),
    (httpx.Response(200, json={"name": "secret"}), "格式"),
    (httpx.Response(200, json=dict(TASK, id=4433)), "不匹配"),
    (httpx.Response(200, json=dict(TASK, desc=["secret"])), "格式"),
    (httpx.Response(200, json=dict(TASK, files=[{"id": "secret"}])), "附件"),
    (httpx.Response(302, headers={"Location": "https://secret.invalid/user-login.html"}), "登录"),
    (httpx.Response(401, text="secret"), "登录"),
    (httpx.Response(403, text="secret"), "权限"),
    (httpx.Response(404, text="secret"), "没有找到任务"),
    (httpx.Response(429, text="secret"), "频繁"),
    (httpx.Response(504, text="secret"), "超时"),
    (httpx.Response(503, text="secret"), "503"),
    (httpx.ReadTimeout("secret"), "超时"),
    (httpx.ConnectError("secret"), "连接"),
])
def test_rest_failures_are_safe_and_actionable(monkeypatch, response, error):
    def handle(req):
        if isinstance(response, Exception):
            raise response
        return response

    monkeypatch.setattr(ext, "_transport", httpx.MockTransport(handle))
    with closing(ZentaoClient(BASE)) as client:
        client.mode = "rest"
        with pytest.raises(ZentaoError, match=error) as failure:
            client.get_task(4432)
        assert all(s not in str(failure.value) for s in ("secret", "fixture", "https://", "<html>"))


@pytest.mark.parametrize("legacy,error", [
    (httpx.Response(403), "权限"),
    (_wrap({"error": "no permission secret"}), "权限"),
    (httpx.Response(200, json={"status": "fail", "reason": "无权限 secret"}), "权限"),
    (httpx.Response(200, json={"status": "fail", "locate": "/user-login.html"}), "登录"),
    (_wrap({"task": dict(TASK, id=4433)}), "不匹配"),
])
def test_legacy_refusal_does_not_attempt_another_endpoint(monkeypatch, legacy, error):
    def handle(req):
        assert req.url.path == "/zentao/task-view-4432.json"
        return legacy

    monkeypatch.setattr(ext, "_transport", httpx.MockTransport(handle))
    with closing(ZentaoClient(BASE)) as client:
        client.mode = "legacy"
        with pytest.raises(ZentaoError, match=error) as failure:
            client.get_task(4432)
        assert "secret" not in str(failure.value)


def test_legacy_login_denial_does_not_log_response(monkeypatch, caplog):
    def handle(req):
        if req.url.path.endswith("api-getSessionID.json"):
            return _wrap({"sessionID": "secret"})
        if req.url.path.endswith("user-login.json"):
            return httpx.Response(200, json={"status": "failed", "reason": "secret"})
        return httpx.Response(201, json=["secret"])

    monkeypatch.setattr(ext, "_transport", httpx.MockTransport(handle))
    caplog.set_level("INFO", logger="app.services.zentao")
    with pytest.raises(ZentaoError, match="登录"):
        with ZentaoClient(BASE):
            pytest.fail("unexpected login")
    assert "secret" not in caplog.text


def test_1225_mixed_legacy_and_malformed_rest_isolate_one_reader(monkeypatch):
    """Reproduce the 12-task pattern with synthetic data and a single failed fallback."""
    calls = []

    def handle(req):
        path = req.url.path.rsplit("/", 1)[-1]
        calls.append(path)
        if path == "api-getSessionID.json":
            return _wrap({"sessionID": "secret"})
        if path == "user-login.json":
            return httpx.Response(200, json={"status": "success"})
        assert req.url.host == "fixture.invalid" and "zentaosid=secret" in req.headers["Cookie"]
        if path == "4433":
            return httpx.Response(200, text="not-json secret")
        if path == "task-view-4433.json" and calls.count(path) == 1:
            return httpx.Response(200, text="")
        return _wrap({"task": dict(TASK, id=int(path[10:-5]))})

    monkeypatch.setattr(ext, "_transport", httpx.MockTransport(handle))
    with ZentaoClient(BASE) as owner:
        def read(tid):
            with owner.fork_reader() as reader:
                return reader.get_task(tid)["id"]

        with ThreadPoolExecutor(max_workers=3) as pool:
            tasks = {tid: pool.submit(read, tid) for tid in range(4432, 4444)}
            assert all(f.result() == tid for tid, f in tasks.items() if tid != 4433)
            with pytest.raises(ZentaoError, match="JSON"):
                tasks[4433].result()
            assert pool.submit(read, 4433).result() == 4433
    assert calls.count("user-login.json") == 1 and calls.count("4433") == 1
    for tid in tasks:
        assert calls.count(f"task-view-{tid}.json") == (2 if tid == 4433 else 1)


@pytest.mark.parametrize("response,error", [
    (httpx.Response(403), "权限"),
    (httpx.Response(429), "频繁"),
    (httpx.Response(503), "503"),
    (httpx.Response(201, json={"token": "secret\r\ninvalid"}), "登录"),
    (httpx.Response(201, text="<html>secret</html>"), "格式"),
    (httpx.ConnectTimeout("secret"), "超时"),
    (httpx.ConnectError("secret"), "连接"),
])
def test_login_fallback_once_and_no_stale_session(monkeypatch, response, error):
    paths = []

    def handle(req):
        paths.append(req.url.path)
        if req.url.path.endswith("api-getSessionID.json"):
            return _wrap({"sessionID": "secret"})
        if req.url.path.endswith("user-login.json"):
            return httpx.Response(200, json={"status": "failed", "user": {"account": "secret"}})
        assert not req.url.query and "Cookie" not in req.headers
        if isinstance(response, Exception):
            raise response
        return response

    monkeypatch.setattr(ext, "_transport", httpx.MockTransport(handle))
    client = ZentaoClient(BASE)
    with pytest.raises(ZentaoError, match=error) as failure:
        with client:
            pytest.fail("unexpected login")
    assert client.client.is_closed and not client.mode
    assert "secret" not in str(failure.value)
    assert paths == ["/zentao/api-getSessionID.json", "/zentao/user-login.json", "/zentao/api.php/v1/tokens"]


@pytest.mark.parametrize("stage", ["session", "task", "unavailable"])
def test_cloud_loading_page_is_not_an_auth_failure(monkeypatch, stage):
    from app.services import zentao
    requests = []
    delays = []

    def handle(req):
        requests.append(req.url.path)
        if stage == "unavailable" or len(requests) < 3:
            return httpx.Response(200, text="<!DOCTYPE html><title>您访问的站点正在加载，请稍后！</title>")
        if stage == "session":
            return _wrap({"sessionID": "secret"}) if req.method == "GET" else httpx.Response(200, json={"status": "success"})
        return _wrap({"task": dict(TASK, desc="您访问的站点正在加载，请稍后！")})

    monkeypatch.setattr(ext, "_transport", httpx.MockTransport(handle))
    monkeypatch.setattr(zentao.interrupts, "wait", delays.append)
    with closing(ZentaoClient(BASE)) as client:
        if stage == "unavailable":
            with pytest.raises(ZentaoError, match="站点正在加载"):
                client.login()
        elif stage == "session":
            client.login()
            assert client.mode == "legacy"
        else:
            client.mode = "legacy"
            assert client.get_task(4432)["id"] == TASK["id"]
    assert len(delays) == 2 and len(requests) == (4 if stage == "session" else 3)
    assert len(set(requests[:3])) == 1
