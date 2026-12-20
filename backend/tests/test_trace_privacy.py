import json
from types import SimpleNamespace

import pytest

from app.ai_platform.trace_privacy import completion_data, sanitize


def dump(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def test_normal_workflow_preserves_shape_and_public_decisions():
    data = {"model": "qa-model", "max_tokens": 8192, "temperature": 0.2,
            "messages": [{"role": "user", "content": "禅道 #4482 / Task 11407，分析退款。"}],
            "job_id": "a" * 32, "point": "T9", "reason": "与已选用例重复",
            "description": "校验密码是否正确。检查 access_token 过期后能否重试。"}
    assert sanitize(data) == data


def test_sensitive_structured_values_and_json_in_tool_messages_do_not_escape():
    args = dump({"story": 4482, "extra": dump({"clientSecret": "no_show1"}), "reason": "已覆盖"})
    data = {"headers": {"X-Auth": "no_show2"}, "apiKey": "no_show3", "App-Key": "no_show4",
            "token": "no_show5", "refresh_token": "no_show6", "jwt_secret": "no_show7",
            "口令": "no_show8", "Cookie": ["no_show9"], "client_secret": "no_show10",
            "tool_calls": [{"function": {"name": "find", "arguments": args}}],
            "reasoning_content": "no_show11", "more": [{"thinking": "no_show12", "reasoning": "no_show13"}]}
    safe = sanitize(data)
    assert "no_show" not in dump(safe)
    assert "reasoning_content" not in safe
    assert json.loads(safe["tool_calls"][0]["function"]["arguments"])["story"] == 4482
    assert data["apiKey"] == "no_show3"


@pytest.mark.parametrize("text", [
    "Authorization: Bearer no_show",
    "Cookie: session=no_show; xyz=no_show",
    "appKey：no_show; access_token=no_show",
    '凭据 secret="no_show no_show" 需要替换',
    '说明 {"password":"no_show", "client_secret": "no_show"}',
    "测试密码为 no_show，密钥：no_show",
    "https://no_show:no_show@host/file?X-Amz-Signature=no_show&access_token=no_show",
    "https://host/file?foo=ok&sig=no_show#token=no_show",
    "Bearer no_show",
    "-----BEGIN OPENSSH PRIVATE KEY-----\nno_show\n-----END OPENSSH PRIVATE KEY-----",
    "-----BEGIN PRIVATE KEY-----\nno_show",
    "data:image/png;base64,no_show",
    "sk-no_show12345678901234567890",
    "推理 <think>no_show\nno_show</think>确认用户范围",
    "<analysis>no_show",
])
def test_free_text_redaction(text):
    assert "no_show" not in sanitize(text)


def test_personal_data_images_and_binary_are_hidden():
    data = ["接收人 name+abc@example.org 联系电话 +86 138-0013-8000，备用13900000000",
            "身份证 320311199001011234，香港 +852 9876 5432",
            {"image_url": {"url": "https://host/no_show.png"}, "b64_json": "no_show"},
            b"no_show", "A" * 250]
    text = dump(sanitize(data))
    for piece in ("name+", "example.org", "138", "13900000000", "320311", "9876", "no_show", "AAAA"):
        assert piece not in text


def test_bounded_utf8_clipping_and_cycle_protection():
    recursive = []
    recursive.append(recursive)
    for value in ({"content": "测试" * 1000}, list(range(10000)), {"parts": ["检查"] * 500}, recursive):
        text = dump(sanitize(value, limit=160))
        assert "截断" in text
        assert len(text.encode("utf8")) <= 160
    assert "\x00" not in sanitize("文档\x00")
    assert "no_show" not in dump(sanitize({"v": float("nan"), "x": SimpleNamespace(name="no_show")}))


def test_completion_only_includes_visible_model_output_for_objects_and_dicts():
    fields = {"content": "清单", "role": "assistant", "reasoning_content": "no_show", "thinking": "no_show",
              "tool_calls": [SimpleNamespace(id="call-1", type="function", secret="no_show",
                                            function={"name": "lookup", "arguments": '{"story": 4482}'})]}
    reply = SimpleNamespace(choices=[SimpleNamespace(finish_reason="tool_calls",
                                                    message=SimpleNamespace(**fields))], debug="no_show")
    data = completion_data(reply)
    assert "no_show" not in dump(data)
    message = data["choices"][0]["message"]
    assert message["content"] == "清单"
    assert message["tool_calls"][0]["function"]["name"] == "lookup"
    assert data["choices"][0]["finish_reason"] == "tool_calls"
    contents = [{"type": "reasoning", "text": "no_show"}, {"type": "text", "text": "可见"}]
    visible = dump(completion_data({"choices": [{"message": {"content": contents}}]}))
    assert "可见" in visible and "no_show" not in visible


def test_clipped_large_prompts_do_not_hide_the_answer_or_stage():
    data = {"request": {"messages": [{"content": "说明\\\"\n" * 5000}]},
            "response": {"content": "需审核"}, "stage": "draft"}
    result = sanitize(data, limit=512)
    assert result["response"] == data["response"] and result["stage"] == "draft"
    assert "截断" in result["request"]["messages"][0]["content"]
    assert len(dump(result).encode("utf8")) <= 512


@pytest.mark.parametrize("value", [
    {"extra_headers": {"custom": "no_show"}, "apiToken": "no_show", "accessKeySecret": "no_show"},
    {"image": "no_show", "raw": {"type": "input_image", "image_url": "no_show"}},
    {"url": "https://u:p@ssword@host/?auth=no_show&key=no_show"},
    {"url": "https://files.example.org/file?X-Amz-Credential=no_show&X-Amz-Signature=no_show"},
    {"url": "https://files.example.org/file?%74oken=no_show"},
    {"reasoningContent": "no_show", "thinking": "no_show", "chain_of_thought": "no_show"},
    '回复如下\\n```json\\n{"reasoning_content":"no_show","answer":"ok"}\\n```',
    "授权码=no_show；口令为no_show。",
    "Client Secret: no_show",
    "工单号码 4482，联系电话：no_show",
    "测试 key: no_show",
    "密钥 is no_show",
    "凭据 api_key no_show",
])
def test_more_credentials(value):
    assert "no_show" not in dump(sanitize(value))


def test_credential_echoes_in_same_snapshot_are_masked_across_request_and_response():
    value = {"request": {"messages": [{"content": "Client Secret: PrivateExample123"}],
                         "extra_headers": {"Authorization": "Bearer ExampleAuth012"}},
             "response": "拒绝 PrivateExample123 和 ExampleAuth012"}
    text = dump(sanitize(value))
    assert "PrivateExample123" not in text and "ExampleAuth012" not in text
    assert "拒绝" in text


@pytest.mark.parametrize("value", [
    "联系 no_show ＠ example.org",
    "-----BEGIN PGP PRIVATE KEY BLOCK-----\nno_show\n-----END PGP PRIVATE KEY BLOCK-----",
    "请保护 tenant_id=no_show",
    {"authorization": "Bearer no_show", "accessToken": "no_show", "auth": "no_show"},
    {"role": "assistant", "content": "中文sk-no_show1234567890"},
    "数据格式：data:image/jpeg;base64,AB+/A\nno_show",
])
def test_ocr_and_wrapped_secrets(value):
    assert "no_show" not in dump(sanitize(value))
