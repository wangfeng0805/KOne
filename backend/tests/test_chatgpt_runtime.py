"""Exercise the real Chat Completions SDK over an in-memory, network-free transport."""
from io import BytesIO
import json

import httpx
import pytest
from PIL import Image

from app.agent import loop
from app.ai_platform import activity, dispatch, gateway, model_settings as models
from app.ai_platform.model_mode import current_mode, use_mode
from app.api import chat
from app.api.delivery_delegate import Automation
from app.config import settings
from app.db import SessionLocal
from app.schemas import ChatRequest
from app.services import coverage, llm, ollama, visual_engine
from test_core import client


@pytest.fixture
def calls(monkeypatch):
    log = []
    sdk = llm.OpenAI

    def send(request):
        body = json.loads(request.content)
        log.append((str(request.url), request.headers['authorization'], body))
        if request.url.path.endswith("/responses"):
            return httpx.Response(200, json=dict(
                id="resp_test", object="response", status="completed", model=body["model"],
                output=[dict(type="function_call", call_id="call_1", name="propose_cases", arguments="{}")],
                usage=dict(input_tokens=100, output_tokens=20, total_tokens=120,
                           input_tokens_details=dict(cached_tokens=12))))
        return httpx.Response(200, json=dict(
            id="test", object="chat.completion", created=1, model=body["model"],
            choices=[dict(index=0, finish_reason="stop", message=dict(
                role="assistant", content='{"answer":"核对关联用例","sources":["matrix"]}'))],
            usage=dict(prompt_tokens=100, completion_tokens=20, total_tokens=120,
                       prompt_tokens_details=dict(cached_tokens=12))))

    def fake(**kwargs):
        return sdk(http_client=httpx.Client(transport=httpx.MockTransport(send)), **kwargs)

    monkeypatch.setattr(llm, "OpenAI", fake)
    monkeypatch.setattr(ollama, "complete", lambda **kw: pytest.fail("Unexpected local model"))
    monkeypatch.setattr(ollama, "available", lambda: False)
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "fixture-openai")
    monkeypatch.setattr(settings, "CHAT_API_KEY", "")
    monkeypatch.setattr(settings, "VISION_API_KEY", "")
    monkeypatch.setattr(settings, "AI_PRICES_JSON", "{}")
    monkeypatch.setattr(models, "_state", models.State(mode="chatgpt"))
    return log


def test_gpt_only_routes_every_scene_and_accounts_for_usage(calls):
    events = []
    with activity.listen(events.append), gateway.collect("tester") as runs:
        for scene in models.SCENES:
            client = llm.vision_client() if scene in models.VISUAL else llm.chat_client()
            assert client is gateway.MANAGED
            extra = {}
            if scene == "kasiqa.generate":
                extra = dict(tools=[dict(type="function", function=dict(name="propose_cases"))],
                             tool_choice="auto")
            gateway.complete(client, scene, messages=[dict(role="user", content="测试")],
                             temperature=0.2, max_tokens=135, **extra)
    assert len(calls) == len(runs) == len(models.SCENES)
    assert events and all(event["route"] == "云端" for event in events)
    for scene, (url, auth, body), run in zip(models.SCENES, calls, runs):
        assert url == "https://api.openai.com/v1/chat/completions" and auth == "Bearer fixture-openai"
        assert body["model"] == run.model == models.CHATGPT_DEFAULTS[scene].removeprefix("openai:")
        sol = run.model == "gpt-6.2-sol"
        assert body["reasoning_effort"] == ("low" if sol else "none")
        assert body["max_completion_tokens"] == (135 + 2048 if sol else 135) and "max_tokens" not in body
        assert not {"temperature", "thinking"} & body.keys()
        if run.task == "generate":
            assert body["tool_choice"] == "auto" and body["tools"][0]["function"]["name"] == "propose_cases"
        assert (run.provider, run.mode, run.status) == ("openai", "chatgpt", "ok")
        assert (run.input_tokens, run.cached_tokens, run.output_tokens) == (100, 12, 20)
        assert run.pricing == "openai_standard" and run.cost > 0


@pytest.mark.parametrize("mode", ["hybrid", "cloud", "chatgpt"])
def test_gpt_overrides_when_only_openai_key_is_configured(calls, monkeypatch, mode, tmp_path):
    choices = {mode: {"kasiqa.chat": "openai:gpt-5.4-mini", "kasiqa.vision": "openai:gpt-5.4"}}
    monkeypatch.setattr(models, "_state", models.State(mode=mode, choices=choices))
    monkeypatch.setattr(settings, "LOCAL_CHAT_MODEL", "")
    monkeypatch.setattr(settings, "AI_PRICES_JSON", '{"gpt-5.4-mini":{"input":1,"output":2}}')
    with gateway.collect("tester") as runs:
        gateway.complete(llm.chat_client(), "kasiqa.chat", messages=[], max_tokens=120)
    assert runs[0].pricing == "configured" and runs[0].cost == pytest.approx(0.00014)
    file = tmp_path / "photo.png"
    file.write_bytes(b"pic")
    monkeypatch.setattr(settings, "AI_ALLOW_CLOUD_IMAGES", False)
    assert not llm.caption_image(str(file), "image/png")
    monkeypatch.setattr(settings, "AI_ALLOW_CLOUD_IMAGES", True)
    assert llm.caption_image(str(file), "image/png")
    assert [body["model"] for _, _, body in calls] == ["gpt-5.4-mini", "gpt-5.4"]
    assert calls[1][2]["messages"][0]["content"][1]["image_url"]["url"] == "data:image/png;base64,cGlj"


def test_chatgpt_uses_per_scene_provider_and_never_reuses_other_keys(calls, monkeypatch):
    monkeypatch.setattr(settings, "CHAT_API_KEY", "fixture-ds")
    monkeypatch.setattr(settings, "VISION_API_KEY", "fixture-vision")
    monkeypatch.setattr(settings, "VISION_BASE_URL", "https://vision.invalid/v1")
    choices = {"chatgpt": {"kasiqa.generate": "deepseek:deepseek-flash", "kasiqa.vision": "vision:legacy"}}
    monkeypatch.setattr(models, "_state", models.State(mode="chatgpt", choices=choices))
    handle = llm.chat_client()
    gateway.complete(handle, "kasiqa.generate", messages=[], temperature=0, max_tokens=77)
    gateway.complete(llm.vision_client(), "kasiqa.vision", messages=[])
    gateway.complete(handle, "kasiqa.chat", messages=[])
    url, auth, ds = calls[0]
    assert url == "https://api.deepseek.com/chat/completions" and auth == "Bearer fixture-ds"
    assert ds["model"] == "deepseek-flash" and ds["thinking"] == {"type": "disabled"}
    assert ds["temperature"] == 0 and ds["max_tokens"] == 77
    assert calls[1][:2] == ("https://vision.invalid/v1/chat/completions", "Bearer fixture-vision")
    assert calls[2][:2] == ("https://api.openai.com/v1/chat/completions", "Bearer fixture-openai")
    monkeypatch.setattr(models, "_state", models.State(mode="chatgpt", choices=choices, sealed={"openai": None}))
    with pytest.raises(RuntimeError, match="未配置 OpenAI 密钥"):
        gateway.complete(llm.chat_client(), "kasiqa.chat", messages=[])
    monkeypatch.setattr(models, "_state", models.State(mode="chatgpt", sealed={"openai": None}))
    assert llm.chat_client() is None and llm.vision_client() is None
    with pytest.raises(RuntimeError, match="未配置 OpenAI 密钥"):
        gateway.complete(handle, "kasiqa.chat", messages=[])
    with pytest.raises(RuntimeError, match="未配置 OpenAI 密钥"):
        gateway.complete(gateway.MANAGED, "kasiqa.analyze", evaluation_route="openai:gpt-6-luna", messages=[])
    assert len(calls) == 3


def test_missing_openai_key_is_explained_in_conversation(client, calls, monkeypatch):
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "")
    choices = {"chatgpt": {"kasiqa.generate": "deepseek:deepseek-flash"}}
    monkeypatch.setattr(models, "_state", models.State(mode="hybrid", choices=choices))
    with use_mode("chatgpt"), SessionLocal() as db:
        events = list(loop.run_chat(db, "admin", "用例", "no-key", 1, None,
                                    card_action={"type": "question", "_database": False}))
        loop.clear_session("admin", "no-key")
        answer = "".join(e["text"] for e in events if e["type"] == "token")
        assert "未配置 OpenAI 密钥" in answer and "CHAT_API_KEY" not in answer
        assert "OpenAI" not in gateway.missing_model_notice("kasiqa.generate")
    assert not calls


def test_one_gpt_override_does_not_activate_unconfigured_scenes(client, calls, monkeypatch):
    choices = {"cloud": {"workspace.intent": "openai:gpt-5.4-mini"}}
    monkeypatch.setattr(models, "_state", models.State(mode="cloud", choices=choices))
    assert llm.scene_client(llm.chat_client(), "workspace.intent") is gateway.MANAGED
    monkeypatch.setattr(gateway, "complete", lambda *a, **kw: pytest.fail("Unconfigured scene"))
    monkeypatch.setattr(loop, "_no_model_fallback", lambda *_: ("本地规则", "none", []))
    with SessionLocal() as db:
        for action in ("question", "analyze", "confirm_generation"):
            events = list(loop.run_chat(db, "admin", "用例", action, 1, None,
                                        card_action={"type": action, "_database": False}))
            assert "".join(e["text"] for e in events if e["type"] == "token") == "本地规则"
            loop.clear_session("admin", action)
    assert coverage._model_points({1: ("需求", "按钮")}, [], stop_on_error=True) == []
    assert not calls


def test_mixed_vision_credentials_do_not_spend_other_scenes_budget(client, calls, monkeypatch, tmp_path):
    buf = BytesIO()
    Image.new("RGB", (8, 8)).save(buf, format="PNG")
    file = tmp_path / "example.png"
    file.write_bytes(buf.getvalue())
    monkeypatch.setattr(visual_engine, "_ocr", lambda *_: [])
    monkeypatch.setattr(gateway, "complete", lambda *a, **kw: pytest.fail("Unconfigured scene"))
    choices = {"cloud": {"guide.image": "openai:gpt-5.4"}}
    monkeypatch.setattr(models, "_state", models.State(mode="cloud", choices=choices))
    assert not llm.caption_image(str(file), "image/png")
    result = visual_engine.analyze(buf.getvalue(), actor="admin", budget=1)
    assert result["calls"] == 0 and "仅使用本机 OCR" in str(result["warnings"])
    choices = {"cloud": {"kasiqa.vision": "openai:gpt-5.4"}}
    monkeypatch.setattr(models, "_state", models.State(mode="cloud", choices=choices))
    result = client.post("/api/guide/ask", data={"allow_cloud_image": "true"},
                         files={"image": ("example.png", buf.getvalue(), "image/png")}).json()
    assert result["fallback"] and "未配置云端视觉模型" in result["answer"]
    assert not calls


def test_hybrid_keeps_automatic_local_fallback_for_unmodified_text_scenes(calls, monkeypatch):
    choices = {"hybrid": {"workspace.intent": "openai:gpt-5.4-mini"}}
    monkeypatch.setattr(models, "_state", models.State(mode="hybrid", choices=choices))
    monkeypatch.setattr(settings, "LOCAL_CHAT_MODEL", "fixture-local")
    monkeypatch.setattr(ollama, "complete", lambda **kw: kw["model"])
    handle = llm.scene_client(llm.chat_client(), "kasiqa.generate")
    assert handle is gateway.MANAGED
    assert gateway.complete(handle, "kasiqa.generate", messages=[]) == "fixture-local"
    assert not calls


def test_platform_local_blocks_even_stale_chatgpt_handle(calls, monkeypatch):
    handle = llm.chat_client()
    monkeypatch.setattr(models, "_state", models.State(mode="local"))
    monkeypatch.setattr(ollama, "complete", lambda **kw: "local only")
    with use_mode("chatgpt"):
        assert llm.chat_client() is llm.vision_client() is ollama.LOCAL_ONLY
        assert gateway.complete(handle, "kasiqa.generate", messages=[]) == "local only"
        with pytest.raises(RuntimeError), llm.cloud_client("openai", models.snapshot()):
            pytest.fail("local mode cannot open a cloud client")
    assert not calls


def test_cloud_data_switch_blocks_remote_index_without_changing_embedding_space(calls, monkeypatch):
    monkeypatch.setattr(settings, "EMBED_PROVIDER", "openai")
    monkeypatch.setattr(settings, "EMBED_API_KEY", "fixture-embed")
    monkeypatch.setattr(settings, "AI_ALLOW_CLOUD_DATA", False)
    monkeypatch.setattr(llm, "_get_local_embedder", lambda: pytest.fail("Unexpected index switch"))
    assert llm.active_embed_provider() == "off"
    assert llm._embed_client() is None and llm.embed(["测试"]) is None
    monkeypatch.setattr(settings, "AI_ALLOW_CLOUD_DATA", True)
    assert llm.active_embed_provider() == "openai"
    assert not calls


def test_revoked_cloud_access_stops_embedding_between_batches(calls, monkeypatch):
    from types import SimpleNamespace as NS
    monkeypatch.setattr(settings, "EMBED_PROVIDER", "openai")
    monkeypatch.setattr(settings, "EMBED_API_KEY", "fixture-embed")
    batches = []

    def embedder(*, model, input):
        batches.append(len(input))
        monkeypatch.setattr(settings, "AI_ALLOW_CLOUD_DATA", False)
        return NS(data=[NS(embedding=[1]) for _ in input])

    monkeypatch.setattr(llm, "_embed_client", lambda: NS(embeddings=NS(create=embedder)))
    assert llm.embed(["测试"] * 65) is None
    assert batches == [64]
    assert not calls


def test_background_question_keeps_chatgpt_mode_and_uses_selected_model(client, calls, monkeypatch):
    monkeypatch.setattr(models, "_state", models.State(mode="hybrid"))

    def reply(*args, **kwargs):
        completion = gateway.complete(llm.chat_client(), "kasiqa.chat", messages=[])
        yield {"type": "token", "text": completion.model}

    monkeypatch.setattr(chat, "run_chat", reply)
    with use_mode("chatgpt"):
        live = dispatch.reserve_question("admin", "kasiqa")
    try:
        with use_mode("cloud"):
            events = list(chat.conversation("admin", ChatRequest(message="验证模型选择"), live))
            assert current_mode() == "cloud"
    finally:
        live.close()
    assert [item["text"] for item in events if item["type"] == "token"] == ["gpt-6-luna"]
    assert len(calls) == 1 and calls[0][1] == "Bearer fixture-openai"


def test_mode_header_guide_screenshot_and_automation(client, calls, monkeypatch):
    monkeypatch.setattr(models, "_state", models.State(mode="hybrid"))
    headers = {"X-AI-Mode": "chatgpt"}
    status = client.get("/api/platform/model-modes", headers=headers).json()
    assert status["mode"] == "chatgpt" and status["chatgpt_configured"]
    assert status["cloud_model"] == "gpt-6.1-terra" and status["cloud_configured"]
    assert not client.get("/api/platform/model-modes").json()["cloud_configured"]
    assert Automation(project_id=1, enabled=True, expected_mode="chatgpt").expected_mode == "chatgpt"
    buf = BytesIO()
    Image.new("RGB", (8, 8)).save(buf, format="PNG")
    files = {"image": ("shot.png", buf.getvalue(), "image/png")}
    assert client.post("/api/guide/ask", headers=headers, files=files).status_code == 422
    assert not calls
    result = client.post("/api/guide/ask", headers=headers, files=files,
                         data={"article_id": "matrix", "allow_cloud_image": "true"}).json()
    assert result["route"] == "model" and result["model"] == "gpt-6.1-terra"
    assert len(calls) == 1 and calls[0][1] == "Bearer fixture-openai"
    assert calls[0][2]["response_format"] == {"type": "json_object"}
    assert calls[0][2]["messages"][-1]["content"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,")


@pytest.mark.parametrize("model,effort", [
    ("gpt-6-luna", "none"), ("gpt-6.1-terra", "none"),
    ("gpt-6.2-sol", "low"), ("gpt-6.3-astra", "low"),
])
def test_new_models_support_tools_vision_and_structured_output(calls, monkeypatch, model, effort):
    monkeypatch.setattr(settings, "AI_ALLOW_CLOUD_IMAGES", True)
    scenes = {"kasiqa.generate", "guide.answer", "kasiqa.vision"}
    profile = {scene: "openai:" + model for scene in scenes}
    monkeypatch.setattr(models, "_state", models.State(mode="chatgpt", choices={"chatgpt": profile}))
    tools = [dict(type="function", function=dict(name="propose_cases"))]
    messages = [dict(role="user", content="测试")]
    result = gateway.complete(llm.chat_client(), "kasiqa.generate", messages=messages, tools=tools,
                     tool_choice="auto", max_tokens=8192, temperature=.3)
    gateway.complete(llm.chat_client(), "guide.answer", messages=messages,
                     response_format={"type": "json_object"}, max_tokens=120)
    image = {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,AA=="}}
    gateway.complete(llm.vision_client(), "kasiqa.vision",
                     messages=[dict(role="user", content=[image])], max_tokens=120)
    assert len(calls) == 3
    for (_, _, body), budget in zip(calls, [8192, 120, 120]):
        if budget == 8192 and effort == "low":
            assert calls[0][0].endswith("/responses") and body["store"] is False
            assert body["reasoning"]["effort"] == effort and body["max_output_tokens"] == 10240
            assert result.choices[0].message.tool_calls[0].id == "call_1"
            assert result.usage.prompt_tokens == 100 and result.usage.completion_tokens == 20
            assert body["tools"][0]["name"] == "propose_cases"
            continue
        assert body["model"] == model and body["reasoning_effort"] == effort
        assert body["max_completion_tokens"] == budget + (2048 if effort == "low" else 0)
        assert not {"temperature", "max_tokens", "thinking"} & body.keys()
    if effort == "none":
        assert calls[0][2]["tools"] == tools and calls[0][2]["tool_choice"] == "auto"
    assert calls[1][2]["response_format"] == {"type": "json_object"}
    assert calls[2][2]["messages"][0]["content"] == [image]


def test_evaluation_has_one_explicit_route_and_does_not_switch_platform(calls, monkeypatch):
    monkeypatch.setattr(settings, "CHAT_API_KEY", "fixture-ds")
    policy = models.snapshot()
    with use_mode("hybrid"), gateway.collect("admin") as runs:
        for route in ["openai:gpt-6-luna", "openai:gpt-6.2-sol", "deepseek:deepseek-flash"]:
            gateway.complete(gateway.MANAGED, "kasiqa.analyze", evaluation_route=route,
                             messages=[dict(role="user", content="样本")], max_tokens=4096)
            assert current_mode() == "hybrid"
            assert models.snapshot() is policy
    assert [row.model for row in runs] == ["gpt-6-luna", "gpt-6.2-sol", "deepseek-flash"]
    assert all(row.prompt == "model-evaluation.v1" for row in runs)
    assert all("evaluation_route" not in body for _, _, body in calls)
    assert calls[1][2]["max_completion_tokens"] == 4096
    assert calls[-1][1] == "Bearer fixture-ds"


def test_evaluation_rejects_unavailable_or_unsafe_routes_without_fallback(calls, monkeypatch):
    def attempt(route, scene="kasiqa.analyze"):
        with pytest.raises((ValueError, RuntimeError)):
            gateway.complete(gateway.MANAGED, scene, evaluation_route=route, messages=[])

    for route in ["auto", "", "local:qwen3", "openai:any", "deepseek:deepseek-v4-pro",
                  "deepseek:deepseek-flash", "vision:gpt-6.1-terra"]:
        attempt(route)
    attempt("openai:gpt-6-luna", "kasiqa.chat")
    with use_mode("local"):
        attempt("openai:gpt-6-luna")
    monkeypatch.setattr(settings, "AI_ALLOW_CLOUD_DATA", False)
    with use_mode("hybrid"):
        attempt("openai:gpt-6-luna")
    assert not calls


def test_evaluation_never_inherits_job_retries(calls, monkeypatch):
    attempts = []
    def unavailable(**kw):
        attempts.append(kw["base_url"])
        raise TimeoutError()
    monkeypatch.setattr(llm, "OpenAI", unavailable)
    with gateway.job_retries(lambda *a: pytest.fail("Evaluation attempted to retry")), gateway.collect("admin") as rows:
        with pytest.raises(gateway.CloudFailure):
            gateway.complete(gateway.MANAGED, "kasiqa.analyze", evaluation_route="openai:gpt-6-luna", messages=[])
    assert len(attempts) == len(rows) == 1
    assert rows[0].status == "error"


def test_sol_tool_output_is_paired_without_server_history(calls):
    messages = [
        {"role": "user", "content": "查规则"},
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": "call_1", "type": "function", "function": {"name": "lookup", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "call_1", "content": "已查到规则"},
    ]
    gateway.complete(llm.chat_client(), "kasiqa.analyze", messages=messages, max_tokens=512)
    url, _, body = calls[0]
    assert url.endswith("/responses") and body["store"] is False
    assert body["input"][1:] == [
        dict(type="function_call", call_id="call_1", name="lookup", arguments="{}"),
        dict(type="function_call_output", call_id="call_1", output="已查到规则"),
    ]
