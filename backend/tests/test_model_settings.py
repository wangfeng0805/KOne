"""Integration of live model selection, credential isolation and the gateway."""
from types import SimpleNamespace as NS
from uuid import uuid4

import pytest

from app.ai_platform import gateway, model_settings as models
from app.ai_platform.model_mode import current_mode, use_mode
from app.config import settings
from app.db import SessionLocal
from app.models import Operation, User
from app.services import llm, ollama
from app.services.auth import create_token
from test_core import client

URL = "/api/platform/models"
BIG = "qwen3.8:27b-q4_K_M"
SMALL = "qwen3:8b"


@pytest.fixture(autouse=True)
def isolated(client, monkeypatch):
    monkeypatch.setattr(settings, "LOCAL_CHAT_MODEL", BIG)
    monkeypatch.setattr(settings, "CHAT_API_KEY", "existing-secret")
    monkeypatch.setattr(ollama, "installed", lambda: [BIG, SMALL, "bge-m3:latest"])
    with SessionLocal() as db:
        db.query(models.Policy).delete()
        db.commit()
        models.load(db)
        yield
        db.query(models.Policy).delete()
        db.commit()
        models.load(db)


def change(c, revision, **kw):
    reply = c.put(URL, json=dict(revision=revision, confirmed=True, **kw))
    assert reply.status_code == 200, reply.text
    assert reply.json()["revision"] == revision + 1
    return reply.json()


def scene(data, key):
    return next(item for item in data["scenes"] if item["key"] == "kasiqa." + key)


def test_permissions_confirmation_and_persistence(client):
    initial = client.get(URL)
    assert initial.json()["mode"] == "hybrid" and "existing-secret" not in initial.text
    assert "no-store" in initial.headers["cache-control"]
    assert scene(initial.json(),"coverage")["model"] == "auto"
    assert scene(initial.json(),"generate")["model"].startswith("deepseek:")
    assert not any(SMALL in o["id"] for o in scene(initial.json(),"vision")["options"])
    with SessionLocal() as db:
        user = User(username=uuid4().hex, role="member", password_hash="unused")
        db.add(user)
        db.commit()
        headers = {"Authorization":"Bearer " + create_token(user)}
    assert client.get(URL, headers=headers).status_code == 403
    valid = dict(revision=0,mode="local",confirmed=True)
    assert client.put(URL,headers=headers,json=valid).status_code == 403
    for body in (dict(mode="local",revision=0),dict(valid,confirmed=False),dict(valid,mode="x"),
                 dict(valid,model="local:cloud"),dict(valid,confirmed=1)):
        assert client.put(URL,json=body).status_code == 422
    local = change(client,0,mode="local")
    assert current_mode() == "local"
    assert client.get("/api/auth/me", headers=headers).status_code == 200
    assert client.get("/api/guide", headers={**headers, "X-AI-Mode":"cloud"}).status_code == 403
    assert client.get("/api/guide", headers={**headers, "X-AI-Mode":"chatgpt"}).status_code == 403
    assert client.get("/api/platform/model-modes",headers={"X-AI-Mode":"chatgpt"}).json()["mode"]=="local"
    assert client.get("/api/auth/me").json()["default_ai_mode"] == "local"
    assert client.get("/api/platform/model-modes",headers={"X-AI-Mode":"cloud"}).json()["mode"]=="local"
    assert all(o["provider"]=="local" for s in local["scenes"] for o in s["options"])
    assert client.put(URL,json=valid).status_code == 409
    for name in ("deepseek:deepseek-flash", "local:hosted-cloud","local:bge-m3:latest"):
        assert client.put(URL,json=dict(scene="kasiqa.review",model=name,confirmed=True,revision=1)).status_code==422
    change(client,1,scene="kasiqa.review",model="local:"+SMALL)
    assert change(client,2,mode="cloud")["mode"]=="cloud"
    assert client.get("/api/auth/me", headers=headers).status_code == 200
    assert client.get("/api/guide", headers={**headers, "X-AI-Mode":"hybrid"}).status_code == 403
    with SessionLocal() as db:
        models.load(db)
    assert current_mode()=="cloud"
    assert scene(change(client,3,mode="local"),"review")["model"]=="local:"+SMALL


def test_switches_instantly_and_local_never_falls_through(client,monkeypatch):
    calls=[]
    def local(payload):
        calls.append(payload["model"])
        return {"message":{"content":"ok"},"prompt_eval_count":15,"eval_count":5}
    def cloud(**kw):
        calls.append(kw["model"])
        return NS(usage=NS(prompt_tokens=25,completion_tokens=5,prompt_cache_hit_tokens=3))
    monkeypatch.setattr(ollama,"_send",local)
    fake=NS(chat=NS(completions=NS(create=cloud)))
    with gateway.track("admin") as rows:
        gateway.complete(fake,"kasiqa.coverage",messages=[])
        assert rows[-1].cost==0 and rows[-1].mode=="hybrid"
        change(client,0,scene="kasiqa.coverage",model="deepseek:deepseek-v4-pro")
        gateway.complete(fake,"kasiqa.coverage",messages=[])
        assert rows[-1].cost>0 and rows[-1].cached_tokens==3
        change(client,1,scene="kasiqa.coverage",model="local:"+SMALL)
        gateway.complete(fake,"kasiqa.coverage",messages=[])
        monkeypatch.setattr(ollama,"_send",lambda p: (_ for _ in ()).throw(TimeoutError()))
        with pytest.raises(ollama.LocalModelError):
            gateway.complete(fake,"kasiqa.coverage",messages=[])
        change(client,2,mode="local")
        with use_mode("cloud"),pytest.raises(ollama.LocalModelError):
            gateway.complete(fake,"kasiqa.generate",messages=[])
    assert calls==[BIG,"deepseek-v4-pro",SMALL]


@pytest.mark.parametrize("prefix", ["sk-proj-", "sk-svcacct-"])
def test_deepseek_rejects_misplaced_openai_key_before_saving_or_sending(client, monkeypatch, prefix):
    key = prefix + "test-only"
    monkeypatch.setattr(settings, "CHAT_BASE_URL", "https://api.deepseek.com/v1")
    reply = client.put(URL, json=dict(confirmed=True, revision=0, credential="chat", key=key))
    assert reply.status_code == 422 and "OpenAI" in reply.text and key not in reply.text
    assert client.get(URL).json()["revision"] == 0
    # Old installations can contain the wrong key even after save validation is added.
    monkeypatch.setattr(settings, "CHAT_API_KEY", key)
    monkeypatch.setattr(llm, "OpenAI", lambda **kw: pytest.fail("must reject before creating a client"))
    with pytest.raises(RuntimeError, match="DeepSeek") as error:
        with llm.cloud_client("deepseek", models.snapshot()):
            pytest.fail("unexpected client")
    assert key not in str(error.value)
    # The same key can still be used with OpenAI or a custom compatible endpoint.
    change(client, 0, credential="openai", key=key)
    monkeypatch.setattr(settings, "CHAT_BASE_URL", "https://chat.example.invalid/v1")
    change(client, 1, credential="chat", key=key)
    monkeypatch.setattr(settings, "CHAT_BASE_URL", "https://api.deepseek.com")
    with pytest.raises(RuntimeError, match="DeepSeek"):
        with llm.cloud_client("deepseek", models.snapshot()):
            pytest.fail("unexpected client")


def test_rotating_keys_never_echoed_or_falling_back_to_env(client,monkeypatch):
    secret="sk-"+uuid4().hex
    bad=client.put(URL,json=dict(confirmed=True,revision=0,credential="chat",key=[secret]))
    assert bad.status_code==422 and secret not in bad.text
    seen=[]
    def fake(**config):
        def send(**kwargs):
            seen.append(config["api_key"])
            return NS(choices=[])
        return NS(chat=NS(completions=NS(create=send)))
    monkeypatch.setattr(llm,"OpenAI",fake)
    handle=llm.chat_client()
    gateway.complete(handle,"kasiqa.generate",messages=[])
    result=change(client,0,credential="chat",key=secret)
    assert secret not in str(result) and secret not in client.get(URL).text
    with SessionLocal() as db:
        assert secret not in str(db.get(models.Policy,1).sealed)
        assert all(secret not in str(op.detail) for op in db.query(Operation))
        models.load(db)
    gateway.complete(handle,"kasiqa.generate",messages=[])
    assert seen==["existing-secret",secret]
    change(client,1,credential="chat",key=None)
    assert not next(c for c in client.get(URL).json()["credentials"] if c["id"]=="chat")["configured"]
    change(client,2,mode="cloud")
    assert llm.chat_client() is None
    with pytest.raises(RuntimeError):
        gateway.complete(handle,"kasiqa.generate",messages=[])
    assert len(seen)==2


def test_local_json_example_is_not_a_test_title(monkeypatch):
    from app.services import coverage
    import json
    rule="验证码连续输错 3 次后锁定账号"
    def example(payload):
        data={"points":[dict(source_id=1,quote=rule,point="验证场景及可观察结果",expected="锁定账号"),
                        dict(source_id=1,quote="伪造的要求",point="验证场景及可观察结果")]}
        return {"message":{"content":json.dumps(data)}}
    monkeypatch.setattr(ollama,"_send",example)
    with use_mode("local"):
        points=coverage._model_points({1:("来源",rule)}, [], stop_on_error=True)
    assert len(points)==1 and rule in points[0][1]


def test_cloud_names_and_non_admin_statistics_are_accurate(client,monkeypatch):
    monkeypatch.setattr(settings,"CHAT_MODEL","deepseek-chat")
    assert scene(client.get(URL).json(),"generate")["model"]=="deepseek:deepseek-flash"
    change(client,0,scene="kasiqa.generate",model="deepseek:deepseek-v4-pro")
    assert client.get("/api/platform/model-modes").json()["cloud_model"]=="deepseek-v4-pro"
    change(client,1,scene="kasiqa.coverage",model="local:"+SMALL)
    assert client.get("/api/platform/model-modes").json()["local_model"]==SMALL


def test_track_standalone_model_usage(client,monkeypatch):
    from app.ai_platform.records import Run
    import numpy as np
    from app.services import cases
    monkeypatch.setattr(settings,"EMBED_PROVIDER","local")
    monkeypatch.setattr(llm,"_get_local_embedder",lambda: NS(encode=lambda *a,**kw: np.array([[1.0]])))
    def run(*args,**kw):
        llm.embed(["query"],is_query=True)
        return []
    monkeypatch.setattr(cases,"search",run)
    with SessionLocal() as db:
        runs=db.query(Run).filter_by(actor="admin",task="embedding",provider="local")
        before=runs.count()
        resp=client.post("/api/search",json={"query":"测试向量","mode":"fuzzy"})
        assert resp.status_code==200
        assert runs.count()==before+1


@pytest.mark.parametrize("credential", ["chat", "openai"])
def test_http_remote_rejects_key(client, credential):
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app,client=("192.0.2.17",1234)) as other:
        result=other.put(URL,headers={"Authorization":client.headers["Authorization"]},
                         json=dict(confirmed=True,revision=0,credential=credential,key="never-store-this"))
        assert result.status_code==403 and "never-store-this" not in result.text


def test_chatgpt_defaults_and_profile_isolation(client, monkeypatch):
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "test-openai-key")
    monkeypatch.setattr(settings, "AI_TASK_MODELS_JSON", '{"kasiqa.generate":"custom-model"}')
    cloud = change(client, 0, mode="cloud")
    assert scene(cloud, "generate")["model"] == "deepseek:custom-model"
    change(client, 1, scene="kasiqa.review", model="openai:gpt-5.4-mini")
    all_gpt = change(client, 2, mode="chatgpt")
    assert set(all_gpt["chatgpt_defaults"]) == set(models.SCENES)
    assert len(all_gpt["scenes"]) == 13
    assert all_gpt["embedding"] == cloud["embedding"]
    for row in all_gpt["scenes"]:
        assert row["model"] == all_gpt["chatgpt_defaults"][row["key"]]
        assert row["model"] == "openai:" + row["resolved"]
        options = {o["id"] for o in row["options"] if o["available"]}
        assert {row["model"], "openai:gpt-5.4", "openai:gpt-5.4-mini", "deepseek:deepseek-flash"} <= options
        assert not any(o.startswith("local:") or o == "auto" for o in options)
    assert client.put(URL, json=dict(confirmed=True, revision=3, scene="guide.image",
                                     model="deepseek:deepseek-v4-pro")).status_code == 422
    change(client, 3, scene="guide.image", model="deepseek:deepseek-flash")
    change(client, 4, scene="kasiqa.generate", model="openai:gpt-5.4-mini")
    with SessionLocal() as db:
        models.load(db)
    assert models.routes(models.snapshot(), current_mode(), "guide.image") == ["deepseek:deepseek-flash"]
    cloud = change(client, 5, mode="cloud")
    assert scene(cloud, "review")["model"] == "openai:gpt-5.4-mini"
    assert client.put(URL, json=dict(confirmed=True, revision=6, reset_chatgpt=True)).status_code == 422
    custom = change(client, 6, mode="chatgpt")
    assert scene(custom, "generate")["model"] == "openai:gpt-5.4-mini"
    for patch, status in [({"revision":6}, 409), ({"confirmed":False}, 422),
                          ({"reset_chatgpt":1}, 422), ({"mode":"local"}, 422)]:
        body = dict(confirmed=True, revision=7, reset_chatgpt=True)
        assert client.put(URL, json=body | patch).status_code == status
    restored = change(client, 7, reset_chatgpt=True)
    assert restored["scenes"] == all_gpt["scenes"]
    assert change(client, 8, mode="cloud")["scenes"] == cloud["scenes"]


def test_chatgpt_respects_server_cloud_permissions(client, monkeypatch):
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "fixture-openai")
    monkeypatch.setattr(settings, "AI_ALLOW_CLOUD_IMAGES", False)
    monkeypatch.setattr(settings, "AI_ALLOW_CLOUD_DATA", True)
    config = change(client, 0, mode="chatgpt")
    assert config["cloud_data_allowed"] and not config["cloud_images_allowed"]
    monkeypatch.setattr(settings, "AI_ALLOW_CLOUD_IMAGES", True)
    assert client.get(URL).json()["cloud_images_allowed"]
    monkeypatch.setattr(settings, "AI_ALLOW_CLOUD_DATA", False)
    config = client.get(URL).json()
    assert not config["cloud_data_allowed"] and not config["cloud_images_allowed"]


def test_openai_key_is_separate_and_required(client, monkeypatch):
    monkeypatch.setattr(settings, "VISION_API_KEY", "separate-vision-key")
    monkeypatch.setattr(settings, "EMBED_API_KEY", "separate-embed-key")
    def blocked(revision, **action):
        reply = client.put(URL, json=dict(confirmed=True, revision=revision, **action))
        assert reply.status_code == 422 and "OpenAI" in reply.text
        assert models.snapshot().revision == revision
    blocked(0, mode="chatgpt")
    secret = "sk-" + uuid4().hex
    saved = change(client, 0, credential="openai", key=secret)
    assert secret not in str(saved) and secret not in client.get(URL).text
    key_info = next(c for c in saved["credentials"] if c["id"] == "openai")
    assert key_info["host"] == "api.openai.com" and key_info["source"] == "saved"
    with SessionLocal() as db:
        assert secret not in str(db.get(models.Policy, 1).sealed)
        assert all(secret not in str(op.detail) for op in db.query(Operation))
        models.load(db)
    assert models.snapshot().secret("openai") == secret
    assert models.snapshot().secret("chat") == "existing-secret"
    change(client, 1, mode="chatgpt")
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "env-fallback")
    cleared = change(client, 2, credential="openai", key=None)
    assert not models.snapshot().secret("openai")
    assert cleared["embedding"] == saved["embedding"]
    assert models.routes(models.snapshot(), current_mode(), "kasiqa.vision") == ["openai:gpt-6.1-terra"]
    blocked(3, reset_chatgpt=True)
    change(client, 3, mode="hybrid")
    blocked(4, mode="chatgpt")


def test_change_preserves_inflight_call(client,monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    entered, release = Event(), Event()
    def run(packet):
        entered.set()
        assert release.wait(timeout=8)
        return {"message":{"content":"{}"}}
    monkeypatch.setattr(ollama,"_send",run)
    def infer():
        with gateway.track("admin") as rows:
            gateway.complete(llm.chat_client(),"kasiqa.coverage",messages=[])
            return rows[-1].model
    with ThreadPoolExecutor(max_workers=1) as executor:
        first=executor.submit(infer)
        try:
            assert entered.wait(timeout=5)
            change(client,0,scene="kasiqa.coverage",model="local:"+SMALL)
        finally:
            release.set()
        assert first.result()==BIG
        assert infer()==SMALL


def test_saved_but_unreadable_key_is_not_reported_ready(client, caplog):
    secret = "sk-" + uuid4().hex
    change(client, 0, credential="openai", key=secret)
    from pathlib import Path
    path = Path(settings.DATA_DIR) / "model-secrets.key"
    backup = path.with_suffix(".backup")
    path.rename(backup)
    try:
        with SessionLocal() as db:
            models.load(db)
        assert "model-secrets.key" in caplog.text and secret not in caplog.text
        def credential():
            return next(c for c in client.get(URL).json()["credentials"] if c["id"] == "openai")
        assert credential()["configured"] and not credential()["readable"]
        with pytest.raises(models.CredentialUnavailable) as caught:
            models.snapshot().secret("openai")
        failure = gateway.CloudFailure(caught.value, 0)
        assert "解密" in str(failure) and not failure.retryable
        assert not path.exists()
    finally:
        backup.rename(path)
    assert credential()["readable"]
