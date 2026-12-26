"""Figma archive ingestion uses the test database and synthetic design files only."""
from io import BytesIO
from unittest.mock import MagicMock

import pytest
from PIL import Image

from app.config import settings
from app.db import SessionLocal
from app.models import ArchiveDocument, EnterpriseSource
from app.services import archive_knowledge as ak, external_docs as ext
from test_archive_knowledge import ARCHIVE, _member_headers, isolate_archive_and_pool
from test_core import client
from test_figma import FILE as API_FILE, NODE as API_NODE, api


FILE = "https://www.figma.com/design/ExampleFigma123"
FRAME = FILE + "?node-id=2-35"


def _png(color: str) -> bytes:
    stream = BytesIO()
    Image.new("RGB", (2, 2), color).save(stream, "PNG")
    return stream.getvalue()


@pytest.fixture
def frame(monkeypatch):
    snapshot = {
        "file_key": "ExampleFigma123", "node_id": "2:35", "source_url": FRAME,
        "title": "会员卡入口", "text": "有效期至次日 18 点", "image": _png("red"),
        "version": "1523", "last_modified": "2026-12-11T18:00:00Z",
        "fetched_at": "2026-12-20T09:02:00Z", "frames": [], "warning": "",
    }
    monkeypatch.setattr(ext, "fetch_figma", lambda url: snapshot.copy())
    return snapshot


def _import(client, *urls):
    response = client.post(f"{ARCHIVE}/import-links", json={"urls": urls, "auto_promote": True})
    assert response.status_code == 200, response.text
    return response.json()


def test_figma_file_and_node_in_one_batch_use_distinct_archives(client, api):
    data = _import(client, API_FILE, API_NODE, API_NODE + "&t=different-share")
    assert data["ok_count"] == 2 and not data["failed_count"] and not data["kb_count"]
    assert api["calls"].count("/demo") == 1
    docs = [client.get(f"{ARCHIVE}/{item['doc_id']}").json() for item in data["items"]]
    outline, node = docs
    assert outline["id"] != node["id"] and API_NODE in outline["body_text"] and not outline["local_images"]
    assert "可退金额" in node["body_text"] and node["local_images"][0]["exists"]
    assert "signature=" not in str((data, docs)) and "different-share" not in str((data, docs))
    api["status"] = 403
    failed = _import(client, API_NODE)
    assert failed["failed_count"] == 1 and "权限" in failed["items"][0]["message"]
    assert client.get(f"{ARCHIVE}/{node['id']}").json()["body_text"] == node["body_text"]


def test_figma_versions_are_reviewed_independently_and_preview_is_private(client, frame):
    data = _import(client, FRAME + "&t=unused")
    assert (data["ok_count"], data["kb_count"], data["failed_count"]) == (1, 0, 0)
    item = data["items"][0]
    path = f"{ARCHIVE}/{item['doc_id']}"
    doc = client.get(path).json()
    assert doc["source_type"] == "figma" and doc["doc_type"] == "设计稿"
    assert doc["url"] == FRAME and "unused" not in doc["body_text"]
    assert doc["status"] == "unverified" and not doc["reviewed_by"] and not doc["promoted_source_id"]
    assert doc["doc_updated_at"].startswith("2026-12-11T18:00:00")
    assert all(s in doc["body_text"] for s in (frame["text"], FRAME, frame["version"]))
    assert frame["version"] in doc["title"]
    assert len(doc["local_images"]) == 1 and doc["local_images"][0]["exists"]
    asset = path + "/asset"
    ref = doc["local_images"][0]["ref"]
    assert client.get(asset, params={"ref": ref}).content == _png("red")
    assert client.get(asset, params={"ref": "../" + ref}).status_code == 403
    assert client.get(asset, params={"ref": ref, "library_id": 987}).status_code == 404
    assert client.get(asset, params={"ref": ref}, headers={"Authorization": ""}).status_code in (401, 403)

    promote = {"folder": "原型", "team_confirmed": True}
    assert client.post(path + "/promote", headers=_member_headers(), json=promote).status_code == 403
    assert client.post(path + "/promote", json={**promote, "team_confirmed": False}).status_code == 422
    assert client.post(path + "/promote", json=promote).status_code == 200
    frame.update(fetched_at="2026-12-22T10:00:00Z")
    again = _import(client, FRAME)["items"][0]
    assert again["action"] == "unchanged" and again["doc_id"] == doc["id"]
    assert again["kb_synced"] is False and client.get(path).json()["status"] == "verified"

    frame.update(version="1598", image=_png("blue"))
    new_id = _import(client, FRAME)["items"][0]["doc_id"]
    assert new_id != doc["id"]
    assert client.get(f"{ARCHIVE}/{new_id}").json()["status"] == "unverified"
    assert client.get(asset, params={"ref": ref}).content == _png("red")
    with SessionLocal() as db:
        src = db.query(EnterpriseSource).filter_by(source="figma", url=FRAME).one()
        assert "1523" in src.title
    assert client.post(f"{ARCHIVE}/{new_id}/promote", json=promote).status_code == 200
    assert not client.get(path).json()["promoted_source_id"]
    assert client.get(f"{ARCHIVE}/{new_id}").json()["promoted_source_id"]


def test_figma_file_archives_outline_and_safe_frame_links_without_preview(client, frame):
    frame.update(node_id="", image=None, source_url=FILE, text="页面及画板目录",
                 frames=[{"name": "购买入口", "url": FRAME}], warning="请指定画板链接获取截图")
    data = _import(client, FILE)
    assert data["ok_count"] == 1 and data["kb_count"] == 0
    item = data["items"][0]
    doc = client.get(f"{ARCHIVE}/{item['doc_id']}").json()
    assert not doc["local_images"] and frame["text"] in doc["body_text"]
    assert frame["warning"] in item["warning"] and frame["warning"] in doc["body_text"]
    assert f"[购买入口]({FRAME})" in doc["body_text"]


def test_figma_nested_in_two_stories_deduplicates_and_keeps_both_relations(client, frame, monkeypatch):
    monkeypatch.setattr(settings, "ZENTAO_BASE_URL", "https://fixture.chandao.net")
    zentao = MagicMock()
    mock_client = zentao.return_value.__enter__.return_value
    mock_client.base = settings.ZENTAO_BASE_URL
    mock_client.ocr_inline_images.return_value = []
    mock_client.get_story.side_effect = lambda n, execution: {
        "id": n, "title": "设计走查", "spec": "测试描述", "product": "会员卡", "module": "/次卡",
        "verify": f'<a href="{FRAME}&amp;t=temporary-share-parameter">查看设计</a>',
    }
    monkeypatch.setattr(ak, "ZentaoClient", zentao)
    fetch = MagicMock(return_value=frame)
    monkeypatch.setattr(ext, "fetch_figma", fetch)
    data = _import(client, "#6001", "#6002", FRAME)
    assert (data["ok_count"], data["kb_count"], data["failed_count"]) == (3, 2, 0)
    fetch.assert_called_once()
    item = next(s for s in data["items"] if s["source_type"] == "figma")
    assert item["from_story"] == "6001" and item["product"] == "会员卡"
    assert "次卡" in item["module_names"]
    with SessionLocal() as db:
        doc = db.query(ArchiveDocument).filter_by(source_type="figma").one()
        assert [s["id"] for s in doc.linked_stories] == ["6001", "6002"]
        assert doc.status == "unverified" and doc.promoted_source_id is None
        story = db.query(ArchiveDocument).filter_by(source_key="zentao:story:6001").one()
        assert "temporary-share-parameter" not in story.body_text
        assert FRAME in story.body_text

    fetch.side_effect = ext.SourceError("无权读取设计稿")
    failed = _import(client, "#6001")
    assert (failed["ok_count"], failed["failed_count"]) == (1, 1)
    error = failed["items"][-1]
    assert error["from_story"] == "6001" and "无权读取设计稿" in error["message"]


def test_figma_preview_retry_does_not_discard_previous_image_or_review(client, frame):
    frame.update(image=None, warning="画板截图暂不可用")
    item = _import(client, FRAME)["items"][0]
    assert "画板截图暂不可用" in item["warning"]
    path = f"{ARCHIVE}/{item['doc_id']}"
    assert not client.get(path).json()["local_images"]
    frame.update(image=_png("green"), warning="")
    assert _import(client, FRAME)["items"][0]["doc_id"] == item["doc_id"]
    assert client.get(path).json()["local_images"][0]["exists"]
    assert client.patch(path + "/status", json={"status": "partial_deprecated", "deprecation_note": "旧入口"}).is_success
    frame.update(image=None, warning="画板截图暂不可用")
    _import(client, FRAME)
    current = client.get(path).json()
    assert current["local_images"][0]["exists"] and current["status"] == "partial_deprecated"
