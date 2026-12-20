"""Local snapshots only. Never access a real tracker or remote model."""
from datetime import datetime

from test_core import client
from test_enterprise import FEISHU, offline, sync
from app.db import SessionLocal
from app.models import GenerationJob, Library, TestCase as Case, User
from app.ai_platform.records import Profile, Space
from app.services import external_docs, jobs
from app.services.auth import create_token

POOL = "/api/platform/requirement-pool"


def test_product_default_all_authorized_only(client, monkeypatch):
    monkeypatch.setattr(external_docs, "fetch_feishu", lambda url: {
        "title": "跨项目退票", "text": "跨项目退票规则按票种计算" + url[-1]})
    with SessionLocal() as db:
        other = Library(name="跨空间试点")
        db.add(other)
        db.commit()
        other_id = other.id
    for suffix, lib, proj, allowed in [("A", 1, "甲方场馆", True), ("B", other_id, "乙方场馆", True),
                                        ("C", 1, "未授权", False), ("D", 1, "已撤回", True)]:
        res = sync(client, [FEISHU+suffix], project=proj, product="票务", version="V2",
                   library_id=lib, allow_product=allowed)
        doc = res.json()["items"][0]
        if suffix == "D":
            assert client.post(f"/api/enterprise/sources/{doc['id']}/revoke",
                               json={"revision": doc["revision"]}).is_success
    cfg = client.get("/api/platform").json()["spaces"]
    space = next(s["id"] for s in cfg if "甲方场馆" in s["options"]["project"])
    def ask(**filters):
        reply = client.post("/api/platform/product", json=dict(question="跨项目退票", **filters))
        assert reply.is_success, reply.text
        return {hit["project"] for hit in reply.json()["sources"]}

    assert ask(space_id=space) == {"甲方场馆"}
    assert ask() == ask(space_id="*") == {"甲方场馆", "乙方场馆"}
    assert ask(project="乙方场馆") == {"乙方场馆"}
    assert ask(version="V1") == set()
    assert ask(product="票务", knowledge_type="PRD") == {"甲方场馆", "乙方场馆"}
    assert not client.post("/api/enterprise/search", json={"query": "跨项目退票"}).json()["items"]
    with SessionLocal() as db:
        db.query(Space).filter_by(legacy_library=other_id).delete()
        db.commit()


def test_pool_current_scope_and_owner(client):
    with SessionLocal() as db:
        reader = User(username="pool_readonly", role="member", password_hash="disabled")
        db.add(reader)
        db.flush()
        db.add(Profile(user_id=reader.id, jobs=["PM"]))
        auth = {"Authorization": "Bearer " + create_token(reader)}
        other = Library(name="需求池其他库")
        db.add(other)
        db.flush()
        for name, req, status, lib in [
            ("已关联", "#81732，CR 88; #81732", "active", 1),
            ("相似号", "817321", "active", 1),
            ("已废弃", "81732", "deprecated", 1),
            ("其他库", "81732", "active", other.id),
        ]:
            db.add(Case(title=name, requirement_ids=req, status=status, library_id=lib,
                        bug_ids="B-5", prd_doc="https://example.org/req"))
        for n, owner, title in [(1, "admin", "旧需求"), (2, "admin", "闸机改造"), (3, "pool_readonly", "他人任务")]:
            job = jobs.story_job(db, owner, dict(story=dict(id=81732, title=title, stage="developing",
                status="active", pri=1, product="入场", url="https://example.org/story-view-81732.html"),
                tasks=[dict(id=7, name="接口", status="已关闭"), dict(id=8, name="联调", status="进行中")],
                sources=[dict(title="私有资料", source_type="yuque", status="ok",
                              files=[dict(name="示例.doc", status="pending", key="hidden-secret")])], attachment_ids=[]))
            job.updated_at = datetime(2026, 10, n)
        db.commit()
    assert client.get(POOL, headers=auth).status_code == 403
    res = client.get(POOL, params={"q": "闸机改造", "library_id": 1})
    assert res.status_code == 200, res.text
    assert res.json()["total"] == 1
    item = res.json()["items"][0]
    assert item["external"] == "81732" and item["title"] == "闸机改造"
    assert item["story_status"] == "active" and item["analysis"] == "tasks"
    assert item["case_count"] == 1 and item["pending_files"] == 1
    assert item["task_count"] == 2 and item["done_count"] == 1
    assert item["job_count"] == 2
    assert client.get(POOL, params={"q":"81732","status":"closed"}).json()["total"] == 0
    res = client.get(POOL + "/detail", params={"key": item["key"]})
    assert res.is_success and "hidden-secret" not in res.text and "他人任务" not in res.text
    data = res.json()
    assert [c["title"] for c in data["cases"]] == ["已关联"]
    assert data["cases"][0]["bug_ids"] == "B-5"
    assert len(data["jobs"]) == 2 and data["tasks"][1]["name"] == "联调"
    assert client.get(POOL + "/detail", params={"key": item["key"]}, headers=auth).status_code == 403
    page = client.get(POOL,params={"q":"CR 88","size":1}).json()
    assert page["items"][0]["external"] == "CR 88"
    assert page["items"][0]["analysis"] == "" and not page["items"][0]["story_status"]
    assert client.get(POOL,params={"q":"81732","size":1,"page":2}).json()["total"] == 2
    with SessionLocal() as db:
        db.query(GenerationJob).filter(GenerationJob.title.like("#81732 %")).delete()
        db.query(Case).filter(Case.requirement_ids.contains("81732")).delete()
        db.query(User).filter_by(username="pool_readonly").delete()
        db.delete(db.get(Library,other.id))
        db.commit()


def test_imported_user_requirement_without_case_or_analysis(client):
    from app.ai_platform.records import UserRequirement
    with SessionLocal() as db:
        db.add(UserRequirement(library_id=1, external="UR-9604", title="体验卡门店", product="会员卡",
                               project="示例", status="reviewing", stage="wait", priority=3,
                               url="https://example.org/requirement-view-9604.html",
                               description="后台更换体验卡门店", requested_date="2026-12-18"))
        db.commit()
    try:
        result = client.get(POOL, params={"q": "#9604", "status": "reviewing", "analysis": "none"}).json()
        assert result["total"] == 1
        item = result["items"][0]
        assert item["external"] == "UR-9604" and item["kind"] == "UR"
        assert item["job_count"] == item["case_count"] == 0
        assert client.get(POOL, params={"q": "体验卡门店", "library_id": 2}).json()["total"] == 0
        assert client.get(POOL + "/detail", params={"key": item["key"], "library_id": 2}).status_code == 404
        data = client.get(POOL + "/detail", params={"key": item["key"]}).json()
        assert data["description"] == "后台更换体验卡门店"
        assert data["requested_date"] == "2026-12-18" and not data["acceptance"]
        assert data["story_url"].endswith("requirement-view-9604.html")
        assert data["cases"] == [] and data["jobs"] == []
    finally:
        with SessionLocal() as db:
            db.delete(db.get(UserRequirement, (1, "UR-9604")))
            db.commit()
