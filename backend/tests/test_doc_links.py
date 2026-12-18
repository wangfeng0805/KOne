from test_core import client, _fake_external


def test_link_preview(client, monkeypatch):
    from app.config import settings
    from app.services import external_docs as ext
    monkeypatch.setattr(ext, "_transport", _fake_external())
    monkeypatch.setattr(settings, "FEISHU_APP_ID", "cli")
    monkeypatch.setattr(settings, "FEISHU_APP_SECRET", "sec")
    r = client.post("/api/documents/read", json={"url": "https://xxx.feishu.cn/docx/DocToken123"})
    assert r.status_code == 200
    assert r.json()["kind"] == "prd" and "40013" in r.json()["preview"]
    assert r.json()["source_type"] == "feishu"
    for bad in ("https://notyuque.com/a/b/c", "http://yuque.com/a/b/c",
                "https://www.yuque.com/settings/tokens", "https://notfeishu.cn/docx/DocToken123"):
        assert client.post("/api/documents/read", json={"url": bad}).status_code == 400


def test_yuque_profile_isolation(client, monkeypatch):
    from app.services import external_docs as ext, yuque_browser
    from app.config import settings
    monkeypatch.setattr(settings, "YUQUE_TOKEN", "")
    link = "https://www.yuque.com/team/book/doc"
    assert yuque_browser.profile("alice") != yuque_browser.profile("bob")
    assert yuque_browser.profile("../escape").parent.name == "yuque-profiles"
    monkeypatch.setattr(yuque_browser, "enabled", lambda user: True)
    def read(user, url):
        assert user == "admin" and url == link
        return {"title": "示例文档", "text": "测试正文"}
    monkeypatch.setattr(yuque_browser, "read", read)
    response = client.post("/api/documents/read", json={"url": link})
    assert response.json()["preview"] == "测试正文"
    assert ext.classify_link("https://fakefeishu.cn/docx/id") == "other"


def test_login_page_not_saved(client, monkeypatch):
    from app.services import yuque_browser, external_docs as ext
    from app.config import settings
    monkeypatch.setattr(settings, "YUQUE_TOKEN", "")
    monkeypatch.setattr(yuque_browser, "enabled", lambda user: True)
    def expired(*args):
        raise ext.SourceError("请重新登录语雀")
    monkeypatch.setattr(yuque_browser, "read", expired)
    r = client.post("/api/documents/read", json={"url": "https://www.yuque.com/team/book/doc"})
    assert r.status_code == 422 and "登录" in r.json()["detail"]
