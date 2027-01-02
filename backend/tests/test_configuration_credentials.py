"""Synthetic only. No credentials, production records or model I/O."""
import json
from types import SimpleNamespace as NS

import pytest

from app.ai_platform import data_safety as policy, gateway, pool
from app.ai_platform.model_mode import use_mode
from app.ai_platform.trace_privacy import sanitize
from app.db import SessionLocal
from app.models import UserRequirement
from app.services.zentao import redact_source
from test_core import client


APP = "10101010-abcd-1010-abcd-abcdef010101"
TENANT = "20202020-abcd-2020-abcd-abcdef020202"
REF = "30303030-abcd-3030-abcd-abcdef030303"
PUBLIC = "40404040-abcd-4040-abcd-abcdef040404"
KEY = "Synthetic~" + "A1" * 15
OTHER = "Synthetic~" + "B2." * 10
BODY = f"""| Application (client) ID | {APP} |
| Directory (tenant) ID | {TENANT} |
| Client Secret (Expires) | 2030-12-31 |
| Value | {KEY} |
| Secret ID | {REF} |
| Permission | Mail.Send |"""
ROWS = [{"source": f"原文第 5 行 | Value | {KEY} |", "id": "T01"},
        {"source": f"原文第 6 行 | Value | {OTHER} |", "id": "T02"},
        {"precondition": f"输入租户标识（{TENANT}）", "steps": [{"expected": f"客户端应匹配 {APP}"}]},
        {"notes": json.dumps({"Secret ID": REF})}]


def check_masked(value):
    data = json.dumps(value, default=str, ensure_ascii=False)
    assert not any(raw in data for raw in (APP, TENANT, REF, KEY, OTHER))


@pytest.mark.parametrize("mask", [policy.redact, sanitize])
def test_matrix_fragments_and_encoded_json(mask):
    for value in (ROWS, json.dumps(ROWS), json.dumps(ROWS, ensure_ascii=False), f"依据 {json.dumps(ROWS)}",
                  f"复述 {KEY} 和 {OTHER}"):
        safe = mask(value)
        check_masked(safe)
        if isinstance(value, str) and value.startswith("["):
            assert json.loads(safe)[0]["id"] == "T01"
        if isinstance(value, list):
            assert safe[1]["id"] == "T02" and len(safe[2]["steps"]) == 1
    assert KEY in ROWS[0]["source"]


def test_credential_only_mask_retains_links_mappings_and_approved_placeholders():
    safe = {"job_id": "a" * 32, "url": f"https://example.invalid/{PUBLIC}?page=2", "id": PUBLIC,
            "steps": [{"expected": "确认 SMTP 端口 587 和 Mail.Send 权限", "step_id": PUBLIC}],
            "amount": "| Value | 12 |", "secret_id": "【已脱敏标识1】", "client_id": "[已脱敏]",
            "caption": "检查客户端 ID 和客户端密钥，校验 API 约束。", "value": "正常业务值"}
    assert not policy.has_credentials(safe)
    assert policy.redact_credentials(safe, sources=[BODY]) == safe
    old = dict(safe, echo=f"【{APP.upper()}】、{TENANT}、{KEY}", nested=[{"quote": REF}])
    assert policy.has_credentials(old, sources=[BODY])
    result = policy.redact_credentials(old, sources=[BODY])
    check_masked(result)
    assert APP.upper() not in result["echo"]
    assert not policy.has_credentials(result, sources=[BODY])
    assert result["steps"] == safe["steps"] and result["id"] == PUBLIC


def test_configuration_crossline_and_already_redacted_sources():
    content = BODY.replace(" | ", " ｜ ").replace("| ", "｜ ").replace(" |", " ｜")
    content += f"\n客户端密钥（值）：{OTHER}\n| Value | 12 |"
    for clean in (redact_source, policy.redact_credentials):
        masked = clean(content)
        check_masked(masked)
        assert "2030-12-31" in masked and "Mail.Send" in masked and "| Value | 12 |" in masked
        assert clean(masked) == masked
    assert not policy.has_credentials(redact_source(BODY))


def test_configuration_value_is_contextual_and_echoes_cross_fields():
    raw = "synthetic.key~without-special-shape"
    payload = {"copy": raw, "notes": "Client Secret (Expires) | 2030-01-01\n\n| Value | " + raw + " |",
               "else": {"Value": "业务字段 123"}, "wrapped": json.dumps({"Client Secret (Value)": raw})}
    for clean in (policy.redact_credentials, policy.redact, sanitize):
        masked = clean(payload)
        assert raw not in str(masked) and masked["else"] == payload["else"]
        assert "Client Secret (Value)" in json.loads(masked["wrapped"])


def test_request_and_tool_replies_cleaned_together(monkeypatch):
    sent, logs = [], []
    def simulate(**kwargs):
        sent.append(kwargs)
        call = NS(id="f1", function=NS(name="search_cases", arguments=json.dumps({"query": OTHER})))
        return NS(choices=[NS(message=NS(content=f"引用 {TENANT}", tool_calls=[call]))])
    monkeypatch.setattr(policy, "audit", lambda *args: logs.append(args))
    monkeypatch.setattr(gateway.tracing, "model_call", lambda *_args, **_kwargs: None)
    messages = [{"role": "user", "content": f"对照 {TENANT}"},
                {"role": "tool", "tool_call_id": "f0", "content": json.dumps(ROWS, ensure_ascii=False)}]
    remote = NS(chat=NS(completions=NS(create=simulate)))
    with use_mode("cloud"), gateway.collect("fixture"):
        reply = gateway.complete(remote, "kasiqa.chat", messages=messages)
    assert len(sent) == 1 and json.loads(sent[0]["messages"][1]["content"])[0]["id"] == "T01"
    check_masked([sent, logs, reply])
    assert KEY in messages[1]["content"]


def test_requirement_import_update_masks_before_database(client):
    code = "SR-44820099"
    source = dict(id=code, title="邮件授权", spec_text=BODY, verify_text=f"核对 {TENANT} 和 Mail.Send")
    with SessionLocal() as db:
        try:
            for action, record in (("imported", source),
                                   ("updated", dict(source, spec_text=BODY.replace(KEY, OTHER)))):
                assert pool.import_zentao_records(db, 1, [record])[action] == 1
                db.expire_all()
                row = db.get(UserRequirement, (1, code))
                check_masked([row.description, row.acceptance])
                assert "Mail.Send" in row.acceptance and "2030-12-31" in row.description
        finally:
            db.query(UserRequirement).filter_by(library_id=1, external=code).delete()
            db.commit()


def test_ordinary_uuid_nearby_is_not_a_credential():
    text = f"订单号 {PUBLIC}\nClient Secret: 【已脱敏密钥1】"
    assert not policy.has_credentials(text)
    assert policy.redact_credentials(f"SMTP 核对 https://t.invalid/{PUBLIC}") == f"SMTP 核对 https://t.invalid/{PUBLIC}"
    assert policy.redact_credentials({"Client Secret (Expires)": "2030-01-01", "Value": "private-test"})["Value"] != "private-test"


def test_context_is_not_lost_around_embedded_json():
    doc = f'支付订单 {PUBLIC}，下文为配置内容：\n{json.dumps(ROWS)}'
    safe = policy.redact_credentials(doc)
    check_masked(safe)
    assert PUBLIC in safe


def test_deep_job_layout_is_not_credential_evidence():
    nested = "正常备注"
    for _ in range(24):
        nested = {"item": [nested]}
    assert not policy.has_credentials(nested)
    assert policy.redact_credentials(nested) == nested


@pytest.mark.parametrize("label", ["secretKey", "secret_key", "api-key", "password"])
def test_literal_assignment_is_protected_without_matching_business_descriptions(label):
    raw = "Synthetic#12345!"
    for source in (f"{label}: {raw}", {label: raw}, f"| {label} | {raw} |"):
        assert policy.has_credentials(source)
        assert raw not in str(policy.redact_credentials(source))
    assert not policy.has_credentials(f"校验 {label} 是否匹配，错误三次锁定")
    assert not policy.has_credentials(f"{label}: 【已脱敏密钥1】")


def test_bearer_echoes_and_unrelated_tokens():
    raw = "Synthetic-token.123456"
    values = [f"复述 {raw}", f"Authorization: Bearer {raw}"]
    assert policy.has_credentials(values)
    assert raw not in str(policy.redact_credentials(values))
    assert not policy.has_credentials("Bearer 验证是否有效，核对 Token 消耗。")


def test_preserve_standard_business_payload_and_duplicate_key_rejection():
    payload = {"source": "Authorization: Bearer 【已脱敏密钥1】", "foo": "| Value | 显示值 |"}
    assert not policy.has_credentials(payload)
    assert policy.redact_credentials(payload) == payload
    assert policy.redact('{"case_id":5,"case_id":6}') == "[已脱敏]"


def test_previously_masked_values_and_blank_cells_are_not_new_credentials():
    for line in ("Client Secret: [已脱敏]", "| Client ID | | Tenant ID | |", 'password: ""'):
        assert not policy.has_credentials(line)
    assert policy.has_credentials("password: 2030-01-01")


def test_zentao_aliases_do_not_collide_between_table_formats():
    mixed = "| Client Secret ｜ secret-input-b ｜\n| Client Secret | secret-input-a |\n重复 secret-input-b"
    masked = redact_source(mixed)
    assert "secret-input" not in masked
    assert "【已脱敏密钥1】" in masked and "【已脱敏密钥2】" in masked


def test_nested_credential_cells_and_repeated_fragments_stay_in_same_scope():
    raw = "Synthetic_key.v2"
    for entry in ({"client_secret": {"value": raw}}, {"tenant_id": [raw]}, {"label": "Client ID", "value": raw}):
        payload = [{"title": raw}, entry]
        assert policy.has_credentials(payload)
        assert raw not in str(policy.redact_credentials(payload))
    assert policy.redact_credentials("普通字段: 文本", sources=[{"client_id": raw}]) == "普通字段: 文本"
    assert not policy.has_credentials("示例：" + '{"case_id":1, "case_id":2}')


@pytest.mark.parametrize("entry", [{"password": 24681012}, {"Client Secret": {"value": 12345678}}])
def test_numeric_fields_are_private_without_masking_business_numbers(entry):
    mixed = {"row": entry, "price": 45678, "value": 5, "id": 18}
    assert policy.has_credentials(entry)
    for data in (mixed, json.dumps(mixed)):
        safe = policy.redact_credentials(data)
        safe = json.loads(safe) if isinstance(safe, str) else safe
        assert "24681012" not in str(safe) and "12345678" not in str(safe)
        assert safe["price"] == 45678 and safe["value"] == 5 and safe["id"] == 18
        assert not policy.has_credentials(safe)


def test_numeric_echo_in_json_does_not_break_tool_arguments():
    text = '{"password":24681012, "reference":24681012, "case_id":3}'
    clean = policy.redact_credentials(text)
    assert "24681012" not in clean
    assert json.loads(clean)["case_id"] == 3
