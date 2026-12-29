"""Versioned design dependency analysis, with no network or production writes."""
from datetime import datetime, timezone
import json

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from app.db import Base
from app.models import ArchiveDocument, Attachment, EnterpriseSource, FeaturePrdImage, FeatureSpec, Library
from app.services import design_graph as dg, figma


def action(target, kind="NAVIGATE"):
    return {"type": "NODE", "destinationId": target, "navigation": kind}


def frame(id_, name, target=None, *, actions=None, caption="", component=""):
    button = {"id": f"{id_.split(':')[0]}:9", "type": "TEXT",
              "name": "去使用", "characters": caption or "优惠券"}
    if target:
        button["transitionNodeID"] = target
    if actions:
        button["interactions"] = [{"trigger": {"type": "ON_CLICK"}, "actions": actions}]
    children = [button]
    if component:
        children.append({"id": "8:4", "name": "登录弹窗", "type": "INSTANCE", "componentId": component})
    return {"id": id_, "type": "FRAME", "name": name, "children": children}


def fetch(*frames, key="FileA", version="v1", components=None, whole=False):
    root = {"type": "DOCUMENT", "id": "0:0", "children": [
        {"type": "CANVAS", "name": "活动", "id": "0:1", "children": frames,
         "flowStartingPoints": [{"nodeId": frames[0]["id"], "name": "领券流程"}]}]} if whole else frames[0]
    node = root["id"]
    def handle(request):
        if "/images/" in request.url.path:
            return httpx.Response(200, json={"images": {node: None}})
        assert ("depth" in request.url.params) == whole
        data = dict(document=root, components=components or {})
        if not whole:
            assert request.url.params["ids"] == node
            data = {"nodes": {node: data}}
        return httpx.Response(200, json=dict(version=version, name="西岸", **data))
    url = f"https://www.figma.com/proto/{key}" + ("" if whole else "?starting-point-node-id=" + node)
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        return figma.fetch(client, url, "mock")


@pytest.fixture()
def db():
    from app.services import delivery_review  # noqa: F401 - register review and publication tables

    engine = create_engine("sqlite:///:memory:")
    event.listen(engine, "connect", lambda con, _: con.execute("PRAGMA foreign_keys=ON"))
    Base.metadata.create_all(engine)
    with Session(engine, autoflush=False) as session:
        from app.models import User
        from app.services.knowledge_acl import protect_session
        reviewer = User(username="design_reviewer", role="admin", password_hash="!")
        session.add_all([Library(name="A"), Library(name="B"), reviewer])
        protect_session(session, reviewer)
        session.flush()
        yield session
    engine.dispose()


def archive(db, design, *, library=1, module="", published=False, product="", project=""):
    stamp = datetime.now(timezone.utc)
    row = ArchiveDocument(library_id=library, source_key=design["source_url"]+design["version"],
                          source_type="figma", title=design["title"], url=design["source_url"],
                          product=product, project=project, module_name=module, imported_at=stamp)
    if published:
        source = EnterpriseSource(library_id=library, folder="测试", url=row.url, source="figma",
            product=product, project=project, module=module, version="", allow_ai=True, status="active",
            updated_by="tester", checked_at=stamp)
        db.add(source)
        db.flush()
        row.status = "verified"
        row.promoted_source_id = source.id
    db.add(row)
    db.flush()
    dg.store_archive(db, row, design["graph"])
    db.commit()
    return row


def test_proto_semantics_and_binding(db):
    assert figma.parse_link("https://figma.com/proto/A?starting-point-node-id=4-5&node-id=2-1") == ("A", "2:1")
    with pytest.raises(figma.SourceError):
        figma.parse_link("https://figma.com/proto/A?starting-point-node-id=abc")
    a = frame("1:1", "领取", "2:1", actions=[action("2:1"), action("3:1","SCROLL_TO"),
             action("4:1","CHANGE_TO"), {"type":"URL","url":"https://evil.test/?token=secret"}])
    b = frame("2:1", "下单", "5:1")
    c = frame("5:1", "支付", "1:1")
    hidden = dict(frame("7:1","隐藏"), visible=False)
    d = fetch(a,b,c,hidden,frame("3:1","说明"),frame("4:1","选项"),whole=True)
    assert "secret" not in json.dumps(d["graph"])
    doc = archive(db, d)
    dg.bind(db,1,"2:1","订单中心",archive_id=doc.id)
    db.commit()
    report = dg.report(db,1,archive_id=doc.id)
    assert len(report["frames"]) == 5
    assert len(report["edges"]) == 5  # transitionNodeID is a legacy fallback
    assert {e["kind"] for e in report["edges"]} >= {"NAVIGATE","SCROLL_TO","CHANGE_TO"}
    assert len(report["candidates"]) == 2
    assert report["candidates"][0]["module"] == "订单中心"
    assert "支付" in report["candidates"][1]["point"]
    assert report["warnings"] and not report["previous_version"]
    with pytest.raises(HTTPException):
        dg.bind(db,1,"99:1","任意",archive_id=doc.id)
    with pytest.raises(HTTPException):
        dg.bind(db,2,"2:1","越权",archive_id=doc.id)
    assert not dg.report(db,2,archive_id=doc.id)["frames"]


def test_version_diff_and_removal_are_bounded_to_source(db):
    old = archive(db, fetch(frame("1:1","活动","2:1"),frame("2:1","旧订单"),whole=True))
    dg.bind(db,1,"1:1","营销",archive_id=old.id)
    db.commit()
    archive(db, fetch(frame("1:1","另一库"),whole=True,version="unrelated"),library=2)
    new = archive(db, fetch(frame("1:1","活动","3:1",caption="仅限当日"),
                            frame("3:1","新订单"),whole=True,version="v2"))
    r = dg.report(db,1,archive_id=new.id)
    assert r["previous_version"] == "v1"
    assert r["version"] == "v2"
    assert any("旧订单" in c for c in r["changes"])
    assert any("新订单" in c for c in r["changes"])
    assert any(f["module"] == "营销" for f in r["frames"])
    assert any("新订单" in c["point"] for c in r["candidates"])
    assert "unrelated" not in str(r)
    dg.store_archive(db,new,fetch(frame("1:1","坏数据"),whole=True,version="v2")["graph"])
    db.commit()
    assert "坏数据" not in str(dg.report(db,1,archive_id=new.id))
    same = archive(db, fetch(frame("1:1","活动","3:1",caption="仅限当日"),
                             frame("3:1","新订单"),whole=True,version="v3"))
    report = dg.report(db,1,archive_id=same.id)
    assert not report["changes"] and not report["candidates"]


def test_shared_component_keys_and_live_authorization(db):
    def design(id_, key, title, ref, alias):
        comps = {ref: {"name":"登录弹窗", "key":alias}}
        return fetch(frame(id_,title,component=ref),key=key,components=comps)
    d = design("1:1","A","领券","3:7","published")
    obj = archive(db,d,product="小程序",project="西岸")
    shared = archive(db,design("1:1","B","购票","9:9","published"),module="票务",published=True,
                     product="小程序",project="西岸")
    archive(db,design("1:1","C","伪同号","3:7","different"),published=True)
    archive(db,design("1:1","D","待核验","2:9","published"))
    archive(db,design("1:1","E","跨库","9:8","published"),published=True,library=2)
    archive(db,design("1:1","F","跨产品","9:8","published"),published=True,product="其他")
    r=dg.report(db,1,archive_id=obj.id)
    assert [c["module"] for c in r["candidates"]] == ["票务"]
    assert "登录弹窗" in str(r["candidates"])
    assert not dg.report(db,1,archive_id=obj.id,include_shared=False)["candidates"]
    db.get(EnterpriseSource,shared.promoted_source_id).allow_ai=False
    db.commit()
    assert not dg.report(db,1,archive_id=obj.id)["candidates"]


def test_attachment_and_image_lifetimes_and_approved_hops(db):
    d = fetch(frame("1:1","领取","2:1"))
    archive(db,fetch(frame("2:1","订单","3:1")),published=True)
    archive(db,fetch(frame("3:1","支付","1:1")),published=True)
    att = Attachment(filename="活动",stored_path="",source_type="figma")
    feat=FeatureSpec(library_id=1,created_at=datetime.now(timezone.utc),updated_at=datetime.now(timezone.utc), name="消费券", product="小程序")
    db.add_all([att,feat])
    db.flush()
    img=FeaturePrdImage(feature_id=feat.id,id="x"*32,actor="demo",data=b"x",media_type="image/png",
                        created_at=datetime.now(timezone.utc), attached=True)
    db.add(img)
    db.flush()
    dg.store_attachment(db,att.id,1,d)
    dg.store_image(db,img.id,1,feat.id,d)
    db.commit()
    for args in ({"image_id":img.id},{"attachment_id":att.id}):
        report = dg.report(db,1,**args)
        assert len(report["candidates"])==2
        assert not dg.report(db,2,**args)["frames"]
        assert "支付" not in str(dg.report(db,1,include_shared=False,**args))
    db.delete(att)
    db.delete(img)
    db.commit()
    assert db.query(dg.DesignGraph).count()==2


def test_conditional_branches_and_component_revision(db):
    raw = {"type":"CONDITIONAL", "conditionalBlocks":[
        {"actions":[action("2:1","OVERLAY")]}, {"actions":[action("3:1")]}]}
    frames = [frame("1:1", "领取", actions=[raw], component="99:9"),
              frame("2:1", "确认弹层"), frame("3:1","查看券包")]
    archive(db,fetch(*frames,whole=True,components={"99:9":{"key":"old","name":"旧登录组件"}}))
    newer = archive(db,fetch(*frames,whole=True,version="v2",
                             components={"99:9":{"key":"new","name":"新登录组件"}}))
    diff = dg.report(db,1,archive_id=newer.id)
    assert "旧登录组件" in str(diff["changes"]) and "新登录组件" in str(diff["changes"])
    assert {e["kind"] for e in diff["edges"]} == {"NAVIGATE","OVERLAY"}
    assert "分支1" in diff["candidates"][0]["reason"]
    assert "分支2" in diff["candidates"][1]["reason"]
