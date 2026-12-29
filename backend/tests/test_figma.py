"""No production network, token or archive writes in these tests."""
from io import BytesIO

import httpx
import pytest
from PIL import Image

from app.config import settings
from app.db import SessionLocal
from app.models import Profile, User
from app.services import external_docs as ext
from app.services.auth import create_token
from test_core import client
from test_feature_specs import _new_prd, isolate_features

FILE = "https://www.figma.com/design/Abc123"
NODE = FILE + "?node-id=2-3"
IMAGE = "https://figma-alpha-api.s3.us-west-2.amazonaws.com/demo?signature=sensitive"


@pytest.fixture
def api(monkeypatch):
    png = BytesIO()
    Image.new("RGB", (40, 20), "green").save(png, "PNG")
    frame = {"type": "FRAME", "name": "明细", "id": "2:3",
             "children": [{"type": "TEXT", "characters": "可退金额"}]}
    root = {"type": "DOCUMENT", "children": [{"type": "CANVAS", "name": "订单",
            "children": [{"type": "SECTION", "name": "退款", "children": [frame]}]}]}
    state = dict(status=200, calls=[], image=IMAGE, png=png.getvalue(), version="111", node=frame)

    def handle(req):
        state["calls"].append(req.url.path)
        if req.url.host != "api.figma.com":
            assert "x-figma-token" not in req.headers and str(req.url) == IMAGE
            return httpx.Response(200, content=state["png"])
        assert req.headers["x-figma-token"] == "mock"
        if state["status"] != 200:
            return httpx.Response(state["status"], headers={"retry-after": "60"}, text="secret")
        if req.url.path.startswith("/v1/images/"):
            assert req.url.params["version"] == state["version"]
            return httpx.Response(200, json={"images": {"2:3": state["image"]}})
        if req.url.path.endswith("/nodes"):
            assert req.url.params["ids"] == "2:3"
        return httpx.Response(200, json={"document": root, "nodes": {"2:3": {"document": state["node"]}},
                                        "version": state["version"], "name": "会员",
                                        "lastModified": "2026-01-12T00:00:00Z"})

    monkeypatch.setattr(settings, "FIGMA_TOKEN", "mock")
    monkeypatch.setattr(ext, "_transport", httpx.MockTransport(handle))
    return state


def test_url_and_tree(api):
    for u in ("http://figma.com/file/Abc", FILE + "?node-id=abc", FILE + "?node-id=",
              "https://figma.com.evil.test/design/A", "https://a@figma.com/file/A", NODE + "&node-id=3-4"):
        with pytest.raises(ext.SourceError):
            ext.fetch_figma(u)
    assert not api["calls"]
    assert ext.canonical_figma_url("https://figma.com/proto/Abc123/x?t=test&node-id=2%3A3") == NODE
    doc = ext.fetch_figma(FILE)
    assert not doc["image"] and doc["frames"][0]["url"] == NODE and "订单" in doc["frames"][0]["name"]
    assert len(api["calls"]) == 1
    node = ext.fetch_figma(NODE + "&t=transient")
    assert node["source_url"] == NODE and node["node_id"] == "2:3"
    assert node["image"] == api["png"] and "可退金额" in node["text"] and node["version"] == "111"


@pytest.mark.parametrize("status,word", [(403, "权限"), (404, "不存在"), (429, "60")])
def test_sanitized_errors(api, status, word):
    api["status"] = status
    with pytest.raises(ext.SourceError, match=word) as error:
        ext.fetch_figma(NODE)
    assert "secret" not in str(error.value)


def test_unavailable_and_partial(api, client):
    api["node"] = None
    with pytest.raises(ext.SourceError, match="节点"):
        ext.fetch_figma(NODE)
    api["node"] = {"type": "VECTOR", "name": "图标"}
    assert ext.fetch_figma(NODE)["image"] == api["png"]
    api["image"] = "https://untrusted.invalid/a"
    assert ext.fetch_figma(NODE)["warning"] and api["calls"].count("/demo") == 1
    api.update(image=IMAGE, png=b"not a png")
    assert not ext.fetch_figma(NODE)["image"]
    base, _ = _new_prd(client)
    assert client.post(base+"/figma", json={"url": NODE}).status_code == 422


def test_prd_snapshots_bound_to_revision_and_owner(api, client):
    base, _ = _new_prd(client)
    with SessionLocal() as db:
        author = User(username="feat_member", role="member", password_hash="unused")
        db.add(author)
        db.flush()
        db.add(Profile(user_id=author.id, jobs=["PM"]))
        db.commit()
        auth = {"Authorization": "Bearer " + create_token(author)}
    path = base+"/figma"
    assert client.post(path, json={"url": NODE}, headers=auth).status_code == 403
    assert client.post(path+"?library_id=999", json={"url": NODE}).status_code == 404
    assert not api["calls"]
    listing = client.post(path, json={"url": FILE}).json()
    assert listing["frames"][0]["url"] == NODE and "url" not in listing
    snaps = []
    for v in ("111", "222"):
        api["version"] = v
        r = client.post(path, json={"url": NODE})
        assert r.status_code == 200, r.text
        item = r.json()
        assert item["version"] == v and item["source_url"] == NODE and item["fetched_at"]
        assert "signature" not in r.text
        assert client.get(item["url"]).content == api["png"]
        assert client.get(item["url"], headers=auth).status_code == 403
        md = f'![设计稿]({item["url"]})'
        assert client.put(base, json={"current_prd": md}).status_code == 200
        snaps.append(item)
    assert snaps[0]["url"] != snaps[1]["url"]
    assert client.get(base).json()["designs"][0]["version"] == "222"
    rev = client.get(base+"/revisions").json()["items"][-1]["id"]
    old = client.get(f"{base}/revisions/{rev}").json()["designs"][0]
    assert old["version"] == "111" and old["node_id"] == "2:3"
    assert old["url"] == snaps[0]["url"]
    assert client.get(old["url"]).content == api["png"]


def test_zentao_node_deduplication_and_degraded_render(client, api, monkeypatch):
    from app.api.zentao import _link_sources
    monkeypatch.setattr(ext, "ocr_image_bytes", lambda data: "")
    shared = {}
    with SessionLocal() as db:
        rows = _link_sources(db, "demo", [NODE + "&t=temp"], "demo.invalid", "design", "任务 1", shared)
        assert [s["kind"] for s in rows] == ["design", "image"]
        assert all(s["url"] == NODE and s["version"] == "111" for s in rows)
        assert not _link_sources(db, "demo", [NODE], "demo.invalid", "design", "任务 2", shared)
        assert all(s["parents"] == ["任务 1", "任务 2"] for s in rows)
        assert api["calls"].count("/demo") == 1
        api["image"] = None
        partial = _link_sources(db, "demo", [NODE], "demo.invalid", "design", "任务 3")
        assert len(partial) == 1 and partial[0]["status"] == "ok" and "未取得" in partial[0]["message"]
        assert partial[0]["snapshot_missing"] is True


def test_prd_matches_only_identical_design_nodes(client, api):
    from app.models import UserRequirement
    with SessionLocal() as db:
        for sid, url in (("7251", FILE + "/demo?node-id=2%3A3&t=demo"), ("7252", FILE+"?node-id=2-4"),
                         ("7253", FILE), ("7254", "https://www.figma.com/design/Other?node-id=2-3")):
            db.add(UserRequirement(library_id=1, external=sid, kind="SR", title="其他业务",
                                   url="https://example.org/story-view-"+sid+".html", description="",
                                   external_links={"figma": [url]}))
        db.commit()
    base, _ = _new_prd(client)
    snap = client.post(base+"/figma", json={"url": NODE}).json()
    saved = client.put(base, json={"current_prd": f'![设计]({snap["url"]})'}).json()
    assert [s["external"] for s in saved["stories"] if s["source"] == "figma"] == ["7251"]
    assert not client.put(base, json={"current_prd": "移除快照"}).json()["stories"]


def test_archive_to_prd_preserves_design_version(client, api):
    result = client.post("/api/enterprise/archive/import-links", json={"urls": [NODE]}).json()
    archive_id = result["items"][0]["doc_id"]
    doc = client.post("/api/enterprise/features/files",
                      json={"product":"会员卡","name":"退款","archive_id":archive_id})
    assert doc.status_code == 201, doc.text
    snapshot = doc.json()["designs"][0]
    assert snapshot["version"] == "111" and snapshot["source_url"] == NODE
    assert client.get(snapshot["url"]).content == api["png"]


def test_only_published_prd_graphs_are_shared_even_when_the_caption_does_not_change(api, client, monkeypatch):
    from app.models import Attachment, EnterpriseSource
    from app.services import design_graph, figma, enterprise
    monkeypatch.setattr(enterprise, "_model", lambda: "")
    url, _ = _new_prd(client)
    api["node"]["children"].append(dict(type="INSTANCE", id="7:8", name="弹窗", componentId="4:5"))

    def insert(version, label):
        api["version"], api["node"]["name"] = version, label
        picture = client.post(url + "/figma", json={"url": NODE}).json()
        result = client.put(url, json={"current_prd": f'![设计稿]({picture["url"]})'})
        assert result.status_code == 200
        return result.json()

    def publish():
        res = client.post(url + "/promote", json={"folder": "退款", "team_confirmed": True, "allow_ai": True})
        assert res.status_code == 200, res.text
        return res.json()["source"]

    with SessionLocal() as db:
        att = Attachment(filename="另一个画框", stored_path="", source_type="figma")
        db.add(att)
        db.flush()
        frame = dict(type="FRAME", id="8:9", name="领券",
                     children=[dict(type="INSTANCE", id="1:8", name="弹窗", componentId="4:5")])
        design_graph.store_attachment(db, att.id, 1, figma._graph(frame, {}, "Abc123", "8:9", "111"))
        db.commit()

        actor = db.query(User).filter_by(role="admin").first()
        assert actor is not None

        def suggestions(user=actor):
            db.expire_all()
            return str(design_graph.report(db, 1, attachment_id=att.id, product="订单管理",
                                           for_job=True, user=user)["candidates"])

        try:
            insert("111", "已核对的明细")
            assert suggestions() == "[]"
            source = publish()
            assert suggestions(None) == "[]"
            assert "已核对的明细" in suggestions()
            new = insert("222", "变更后的退款页面")
            assert not new["promoted_source"]["content_current"]
            assert "变更后的退款页面" not in suggestions()
            assert publish()["revision"] > source["revision"]
            assert "变更后的退款页面" in suggestions() and "已核对的明细" not in suggestions()
            db.get(EnterpriseSource, source["id"]).allow_ai = False
            db.commit()
            assert suggestions() == "[]"
        finally:
            db.delete(att)
            db.commit()
