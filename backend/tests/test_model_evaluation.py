"""Exercise the public model-policy endpoints, keeping all calls off the network."""
from types import SimpleNamespace as NS
from uuid import uuid4

import pytest
from app.ai_platform import gateway, model_settings as models
from app.ai_platform.records import Run
from app.config import settings
from app.db import SessionLocal
from app.models import Operation, User
from app.services import llm
from app.services.auth import create_token
from test_core import client
from test_model_settings import URL, change, isolated

EVAL = URL + "/evaluate"
LUNA = "openai:gpt-6-luna"
SOL = "openai:gpt-6.2-sol"
TERRA = "openai:gpt-6.1-terra"
ASTRA = "openai:gpt-6.3-astra"
FLASH = "deepseek:deepseek-flash"
EXPECTED = {
    "kasiqa.coverage": SOL, "kasiqa.analyze": SOL, "kasiqa.resolve": SOL,
    "kasiqa.review": SOL, "product.review": SOL,
    "kasiqa.generate": TERRA, "kasiqa.vision": TERRA, "guide.image": TERRA,
    "kasiqa.repair": LUNA, "product.answer": LUNA, "guide.answer": LUNA,
    "kasiqa.chat": FLASH, "workspace.intent": FLASH, "workspace.methods": LUNA,
}
GPT_DEFAULTS = EXPECTED | {"kasiqa.chat": LUNA, "workspace.intent": LUNA}
REQUEST = dict(model=LUNA, sample_id="4482", revision=0, confirmed=True)


@pytest.fixture
def calls(monkeypatch):
    log = []
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "fixture-test")
    monkeypatch.setattr(settings, "AI_ALLOW_CLOUD_DATA", True)

    def factory(**config):
        def create(**kw):
            log.append((config["base_url"], kw))
            if kw["model"] == "gpt-6.3-astra":
                raise RuntimeError("private provider debug data")
            return NS(choices=[NS(message=NS(content="检查环境隔离、邮件超时。"), finish_reason="length")],
                      usage=NS(prompt_tokens=800, completion_tokens=80,
                               prompt_tokens_details=NS(cached_tokens=32)))
        return NS(chat=NS(completions=NS(create=create)))

    monkeypatch.setattr(llm, "OpenAI", factory)
    return log


def test_atomic_recommendation_and_reset(client, calls):
    config = client.get(URL).json()
    assert len(config["eval_samples"]) == 3
    assert config["usd_cny_rate"] > 0 and len(config["openai_rates"]) == 6
    assert client.put(URL, json=dict(confirmed=True, revision=0, apply_recommended=True)).status_code == 422
    initial = change(client, 0, mode="chatgpt")
    assert initial["recommended"] == EXPECTED and not initial["recommendation_error"]
    assert initial["chatgpt_defaults"] == GPT_DEFAULTS
    assert {s["key"]: s["model"] for s in initial["scenes"]} == GPT_DEFAULTS
    for patch, status in [({"revision":0},409), ({"confirmed":False},422), ({"apply_recommended":1},422),
                          ({"reset_chatgpt":True},422)]:
        body = dict(confirmed=True, revision=1, apply_recommended=True, recommended=EXPECTED)
        assert client.put(URL, json=body | patch).status_code == status
    rec = change(client, 1, apply_recommended=True, recommended=initial["recommended"])
    choices = {s["key"]: s["model"] for s in rec["scenes"]}
    assert choices == rec["recommended"] and set(choices) == set(models.SCENES)
    assert choices == EXPECTED
    with SessionLocal() as db:
        audit = db.query(Operation).filter_by(action="修改模型配置").order_by(Operation.id.desc()).first()
        assert "DeepSeek Flash" in audit.detail and "4 个 Luna" in audit.detail
    assert all({LUNA, TERRA, SOL, ASTRA} <= {o["id"] for o in s["options"] if o["available"]}
               for s in rec["scenes"])
    change(client, 2, scene="kasiqa.review", model=ASTRA)
    change(client, 3, mode="cloud")
    reloaded = change(client, 4, mode="chatgpt")
    assert next(s for s in reloaded["scenes"] if s["key"] == "kasiqa.review")["model"] == ASTRA
    restored = change(client, 5, reset_chatgpt=True)
    assert {s["key"]: s["model"] for s in restored["scenes"]} == GPT_DEFAULTS
    with SessionLocal() as db:
        models.load(db)
        assert "chatgpt" not in models.snapshot().choices
        audit = db.query(Operation).filter_by(action="修改模型配置").order_by(Operation.id.desc()).first()
        assert all(name in audit.detail for name in ("Sol", "Terra", "Luna"))
    assert client.get(URL).json()["scenes"] == initial["scenes"]
    change(client, 6, credential="openai", key=None)
    assert client.put(URL, json=dict(confirmed=True, revision=7, apply_recommended=True)).status_code == 422
    assert not calls


def test_old_recommendation_never_silently_switches_provider(client, calls):
    change(client, 0, mode="chatgpt")
    previous = GPT_DEFAULTS
    with SessionLocal() as db:
        policy = db.get(models.Policy, 1)
        policy.choices = {"chatgpt": previous}
        db.commit()
        models.load(db)
    before = client.get(URL).json()
    assert {s["key"]: s["model"] for s in before["scenes"]} == previous
    # An older tab may have shown an OpenAI-only confirmation at the same revision.
    for patch in ({}, {"recommended": previous}, {"recommended": EXPECTED | {"product.review": ASTRA}}):
        res = client.put(URL, json=dict(confirmed=True, revision=1, apply_recommended=True, **patch))
        assert res.status_code == 409 and "刷新" in res.text
    assert client.get(URL).json() == before and not calls
    change(client, 1, apply_recommended=True, recommended=before["recommended"])
    for scene in ("kasiqa.chat", "workspace.intent", "kasiqa.repair", "kasiqa.analyze", "kasiqa.generate"):
        with gateway.track("routing-test"):
            gateway.complete(gateway.MANAGED, scene, max_tokens=120,
                             messages=[{"role": "user", "content": "验证路由"}])
    assert [(host, data["model"]) for host, data in calls] == [
        (settings.CHAT_BASE_URL, "deepseek-flash"), (settings.CHAT_BASE_URL, "deepseek-flash"),
        (models.OPENAI_BASE_URL, "gpt-6-luna"), (models.OPENAI_BASE_URL, "gpt-6.2-sol"),
        (models.OPENAI_BASE_URL, "gpt-6.1-terra"),
    ]


@pytest.mark.parametrize("url,key", [
    ("https://api.deepseek.com", ""), ("https://api.deepseek.com/v1", "sk-proj-test-only"),
    ("https://chat.example.invalid/v1", "fixture-other"),
])
def test_recommendation_requires_deepseek_without_blocking_openai(client, calls, monkeypatch, url, key):
    monkeypatch.setattr(settings, "CHAT_BASE_URL", url)
    monkeypatch.setattr(settings, "CHAT_API_KEY", key)
    change(client, 0, mode="chatgpt")
    before = change(client, 1, scene="kasiqa.chat", model=ASTRA)
    assert "DeepSeek" in before["recommendation_error"]
    res = client.put(URL, json=dict(confirmed=True, revision=2, apply_recommended=True, recommended=EXPECTED))
    assert res.status_code == 422 and "DeepSeek" in res.text
    assert not key or key not in res.text
    assert client.get(URL).json() == before and not calls
    reset = change(client, 2, reset_chatgpt=True)
    assert {s["key"]: s["model"] for s in reset["scenes"]} == GPT_DEFAULTS


def test_sample_comparison_meters_each_attempt_and_keeps_live_config(client, calls):
    before = client.get(URL).json()
    with SessionLocal() as db:
        query = db.query(Run).filter_by(prompt="model-evaluation.v1")
        count = query.count()
    for model in (LUNA, TERRA, SOL, "deepseek:deepseek-flash"):
        reply = client.post(EVAL, json=REQUEST | {"model": model})
        assert reply.status_code == 200, reply.text
        assert "no-store" in reply.headers["cache-control"]
        row = reply.json()
        assert row["model"] == model and "隔离" in row["answer"] and row["truncated"]
        assert row["input_tokens"] == 800 and row["cached_tokens"] == 32
        assert row["output_tokens"] == 80 and row["cost"] > 0 and row["elapsed_ms"] >= 0
        assert any(check["hit"] for check in row["checks"])
    assert len(calls) == 4
    assert all(data["messages"] == calls[0][1]["messages"] and "tools" not in data for _, data in calls)
    assert calls[-1][0] == settings.CHAT_BASE_URL
    err = client.post(EVAL, json=REQUEST | {"model":ASTRA})
    assert err.status_code == 502 and "private provider" not in err.text
    assert len(calls) == 5 and before == client.get(URL).json()
    with SessionLocal() as db:
        assert db.query(Run).filter_by(prompt="model-evaluation.v1").count() == count + 5


@pytest.mark.parametrize("sample_id", ["4482", "5949", "1225"])
def test_compare_default_models_on_identical_input(client, calls, sample_id):
    config = client.get(URL).json()
    sample = next(s for s in config["eval_samples"] if s["id"] == sample_id)
    for model in (LUNA, TERRA, SOL):
        result = client.post(EVAL, json=REQUEST | {"sample_id": sample_id, "model": model})
        assert result.status_code == 200, result.text
        assert [c["label"] for c in result.json()["checks"]] == sample["checks"]
    assert len(calls) == 3
    prompt = calls[0][1]["messages"]
    assert sample["text"] in prompt[-1]["content"]
    assert all(data["messages"] == prompt for _, data in calls)


def test_eval_scopes_confirmation_and_privacy(client, calls, monkeypatch):
    with SessionLocal() as db:
        member = User(username=uuid4().hex, role="member", password_hash="unused")
        db.add(member)
        db.commit()
        headers = {"Authorization":"Bearer " + create_token(member)}
    assert client.post(EVAL, headers=headers, json=REQUEST).status_code == 403
    assert client.post(EVAL, headers={"X-AI-Mode":"local"}, json=REQUEST).status_code == 403
    for patch, status in [({"confirmed":False},422), ({"revision":2},409), ({"sample_id":"other"},422),
                          ({"model":"openai:bad"},422), ({"sample_id":{}},422), ({"text":"extra"},422),
                          ({"base_url":"https://example.invalid"},422)]:
        assert client.post(EVAL, json=REQUEST | patch).status_code == status
    custom = {k:v for k,v in REQUEST.items() if k != "sample_id"}
    for value in ("    ", "x"*4001, "密码=hidden-personal-value", 42):
        reply = client.post(EVAL, json=custom | {"text":value})
        assert reply.status_code == 422 and "hidden-personal" not in reply.text
    monkeypatch.setattr(settings, "AI_ALLOW_CLOUD_DATA", False)
    assert client.post(EVAL, json=REQUEST).status_code == 403
    monkeypatch.setattr(settings, "AI_ALLOW_CLOUD_DATA", True)
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "")
    assert client.post(EVAL, json=REQUEST).status_code == 422
    assert not calls
    result = client.post(EVAL, json=custom | {"model":"deepseek:deepseek-flash","text":"测试水位达到上限"})
    assert result.status_code == 200 and result.json()["checks"] == []
    assert len(calls) == 1
    change(client, 0, mode="local")
    assert client.post(EVAL, headers={"X-AI-Mode":"chatgpt"}, json=REQUEST | {"revision":1}).status_code == 403
    assert len(calls) == 1
