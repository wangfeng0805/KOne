"""Use synthetic values only. Keep metering fields separate from credential material."""
import json

import pytest

from app.ai_platform.credentials import Credentials, has_credentials, redact_credentials
from app.db import SessionLocal
from app.models import CaseHistory, TestCase
from app.services.zentao import redact_source
from test_core import client


APP_KEY = "8745391"
APP_SECRET = "A0F1E2D3B4A59687"
TOKEN = "SampleAccess.abcd_12-" + "Y7" * 9
VALUES = (APP_KEY, APP_SECRET, TOKEN)
SOURCE = f"接口配置\nAppKey：{APP_KEY}\nAppSecret：{APP_SECRET}\nToken：{TOKEN}"


def test_app_config_visible_only_as_masks_in_case_and_history(client):
    library_id = client.get("/api/libraries").json()[0]["id"]
    with SessionLocal() as db:
        case = TestCase(library_id=library_id, title="模拟接入信息", precondition=SOURCE,
                        steps=[dict(step="核对授权", expected="权限满足时可以提交")])
        db.add(case)
        db.flush()
        db.add(CaseHistory(case_id=case.id, revision=1, snapshot={
            "precondition": SOURCE, "steps": [dict(expected=TOKEN), dict(expected=APP_KEY)]}))
        db.commit()
        try:
            for path in ("", "/history"):
                response = client.get(f"/api/cases/{case.id}{path}")
                assert response.status_code == 200
                assert all(v not in response.text for v in VALUES)
                assert "AppKey" in response.text and "Token" in response.text
            assert client.get(f"/api/cases/export?library_id={library_id}&ids={case.id}").status_code == 409
            db.expire_all()
            assert db.get(TestCase, case.id).precondition == SOURCE
        finally:
            db.delete(case)
            db.commit()


@pytest.mark.parametrize("field", ["APP_KEY", "app-key", "App Key", "Token", "access_token",
                                    "RefreshToken", "Session-Token", "AUTH TOKEN", "apiToken", "id_token"])
def test_labeled_key_and_token_forms_and_echoes(field):
    for item in (f"{field}: {TOKEN}", f"| {field} | {TOKEN} |", {field: TOKEN},
                 {"label": field, "Value": TOKEN}, {field: {"value": TOKEN}},
                 json.dumps({field: TOKEN})):
        raw = [{"quote": TOKEN}, item]
        safe = redact_credentials(raw)
        assert TOKEN not in str(safe)
        assert not has_credentials(safe)
        assert has_credentials(item)
        assert TOKEN not in redact_credentials(TOKEN, sources=[item])
        assert TOKEN not in redact_source(f"{field}={TOKEN}")


def test_auth_bearer_and_links_do_not_leave_values():
    for text in (f"Token: Bearer {TOKEN}", f"Access-Token: Bearer {TOKEN}"):
        assert TOKEN not in redact_credentials(text)
    allowed = "https://example.invalid/page?tokens=48&max_tokens=4096"
    assert Credentials().links([allowed, f"https://example.invalid/page?token={TOKEN}",
                                f"https://example.invalid/page?appKey={APP_KEY}"]) == [allowed, "", ""]


def test_count_fields_and_ordinary_schema_notes_remain_usable():
    ordinary = [
        "核对 AppKey 和 Token 是否存在，失败后刷新 access_token。",
        "模型 Token：32768，输入 Token: 1,024；输出 Token: 8K",
        "每轮 Token=32k。max_token=6144；input_token: 1456；token_count: 1234",
        "| Token | string | 必填 |", "AppKey: String", "access_token: 【已脱敏密钥1】",
        {"token": 8192, "input_tokens": 788, "output_tokens": 0, "cost": 0.01},
        {"Token": "2,048", "token_limit": 4096, "token_type": "Bearer"},
        {"id": "T23", "label": "Token", "value": 123456},
    ]
    assert not has_credentials(ordinary)
    assert not has_credentials(json.dumps(ordinary, ensure_ascii=False))
    assert redact_credentials(ordinary) == ordinary


def test_appkey_is_sensitive_even_when_numeric_but_not_all_numeric_text():
    for payload in ({"AppKey": int(APP_KEY)}, f"appkey：{APP_KEY}"):
        data = [payload, "订单 00" + APP_KEY + "99", "其他金额 1234"]
        safe = redact_credentials(data)
        assert APP_KEY not in str(safe[0])
        assert safe[1:] == data[1:]


def test_numeric_token_in_a_url_is_private_unlike_a_usage_counter():
    urls = ["https://example.invalid/link?token=2468024",
            "https://example.invalid/link?id=2026&Token%3D123456"]
    assert Credentials().links(urls) == ["", ""]
    assert not has_credentials("Token: 2468024")
    assert has_credentials({"accessToken": 2468024})
