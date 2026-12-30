"""产品知识问答引用只打开本次获准的版本，归档对象仍经服务端代理。"""
from datetime import datetime, timezone

import pytest

from app.ai_platform.records import Profile
from app.config import settings
from app.db import SessionLocal
from app.models import ArchiveDocument, EnterpriseSource, FeatureSpec, User
from app.services import archive_knowledge, enterprise, llm, object_storage
from app.services.auth import create_token
from test_feature_specs import client, isolate_features
from test_object_images import bucket

BODY = "# 退票规则\n\n## 次卡\n次卡转赠退款按实付金额结算。"


def _publish(tmp_path, *, url="", project="", header=False, body=BODY, source_type="yuque"):
    path = tmp_path / "doc.md"
    prefix = f"# 退票规则\n\n> 来源：{url}\n\n" if header else ""
    path.write_text(prefix + body, encoding="utf-8")
    with SessionLocal() as db:
        doc = ArchiveDocument(library_id=1, source_key="fixture:citation", title="退票规则",
                              url=url, source_type=source_type, local_path=str(path), body_text=body,
                              product="会员卡", project=project, imported_at=datetime.now(timezone.utc))
        db.add(doc)
        db.flush()
        object_storage.sync_archive(db, doc)
        db.flush()
        archive_knowledge.promote_to_enterprise(db, library_id=1, doc_id=doc.id, actor="admin",
                                                folder="测试", allow_product=True, team_confirmed=True)
        db.commit()
        key = doc.object_manifest[""]["key"]
        pid = f"ek:{doc.promoted_source_id}:1:2"
        hit, = enterprise.resolve(db, "admin", None, [pid], space_id="*")
        path.unlink()
        return hit, key, doc.id


def _public(client, hit, *, original=True):
    saved = client.put("/api/enterprise/access/document", json=dict(
        library_id=1, source_id=hit["source_id"], revision=hit["revision"], expected=0,
        level="public", allow_cloud=False, allow_original=original, summary="核准的摘要"))
    assert saved.is_success, saved.text


def _reader(role):
    with SessionLocal() as db:
        user = User(username="feat_member", role="member", password_hash="unused")
        db.add(user)
        db.flush()
        if role is not None:
            db.add(Profile(user_id=user.id, jobs=[role] if role else []))
        db.commit()
        return {"Authorization": "Bearer " + create_token(user)}


@pytest.mark.parametrize("url", ["", "https://www.yuque.com/example/repo/refund"])
def test_product_local_citation_reads_real_object_and_preserves_only_true_reference(
        client, bucket, tmp_path, monkeypatch, url):
    hit, key, did = _publish(tmp_path, url=url, header=bool(url))
    auth = _reader("PM")
    monkeypatch.setattr(llm, "chat_client", lambda: None)
    response = client.post("/api/platform/product", json={"question": "次卡转赠退款"}, headers=auth)
    assert response.is_success, response.text
    source = next(s for s in response.json()["sources"] if s["id"] == hit["id"])
    assert source["local_url"] == f"/api/enterprise/product-citations/{hit['id']}"
    assert source["reference_url"] == url and "/archive/doc/" not in response.text
    page = client.get(source["local_url"], headers=auth)
    assert page.is_success, page.text
    assert page.headers["cache-control"] == "private, no-store"
    data = page.json()
    assert data["body_text"] == BODY and data["line"] == 3
    assert data["storage"] == "本地 OSS" and data["revision"] == 1
    assert data["zentao_links"] == source["zentao_links"] == []
    assert key not in page.text and "archive_id" not in data
    assert bucket.reads == [key]
    assert client.get(source["local_url"]).json()["archive_id"] == did


def test_product_citation_checks_role_and_standard_scope_before_reading(client, bucket, tmp_path):
    hit, key, did = _publish(tmp_path, project="客户项目")
    auth = _reader("DEV")
    path = hit["local_url"]
    assert client.get(path, headers={"Authorization": ""}).status_code == 401
    assert client.get(path, headers=auth).status_code == 403
    assert client.get(path + "?learn=true", headers=auth).status_code == 404
    assert client.get(path.replace(":1:2", ":2:2")).status_code == 404
    with SessionLocal() as db:
        assert not enterprise.resolve(db, "admin", None, [hit["id"]], space_id="*", standard_only=True)
        assert all(s["id"] != hit["id"] for s in enterprise.retrieve(
            db, "admin", None, "次卡转赠退款", space_id="*", standard_only=True))
        db.get(EnterpriseSource, hit["source_id"]).project = ""
        db.commit()
        # 历史批量入库曾将部分客户定制来源的项目清空，仍须核对归档的客户项目。
        assert not enterprise.resolve(db, "admin", None, [hit["id"]], space_id="*", standard_only=True)
        db.get(ArchiveDocument, did).project = ""
        db.commit()
        _public(client, hit)
        learner, = enterprise.resolve(db, "admin", None, [hit["id"]], space_id="*", standard_only=True)
    assert not bucket.reads
    assert learner["local_url"] == path + "?learn=true"
    page = client.get(learner["local_url"], headers=auth)
    assert page.json()["body_text"] == BODY and "archive_id" not in page.json()


@pytest.mark.parametrize("change", [
    {"allow_product": False}, {"allow_ai": False}, {"space_id": "missing"}, {"revision": 2}, {"status": "revoked"},
])
def test_product_citation_rechecks_grants_and_revision(client, bucket, tmp_path, change):
    hit, key, did = _publish(tmp_path)
    with SessionLocal() as db:
        db.query(EnterpriseSource).filter_by(id=hit["source_id"]).update(change)
        db.commit()
    assert client.get(hit["local_url"]).status_code == 404
    assert not bucket.reads


@pytest.mark.parametrize("failure", ["missing", "corrupt", "changed", "detached"])
def test_product_citation_missing_or_mismatched_object_shows_approved_snapshot_only(
        client, bucket, tmp_path, failure):
    hit, key, did = _publish(tmp_path)
    if failure == "missing":
        del bucket.files[key]
    elif failure == "corrupt":
        bucket.files[key] = b"private data"
    else:
        with SessionLocal() as db:
            doc = db.get(ArchiveDocument, did)
            if failure == "changed":
                doc.body_text = "private data"
            else:
                doc.promoted_source_id = None
            db.commit()
    response = client.get(hit["local_url"])
    assert response.is_success and "private data" not in response.text
    body = response.json()
    assert body["storage"] == "本地知识快照"
    assert body["body_text"].splitlines()[body["line"] - 1] == "## 次卡"
    assert hit["text"] in body["body_text"]
    if failure in ("changed", "detached"):
        assert not bucket.reads and "archive_id" not in body


@pytest.mark.parametrize("change", [
    {"product": "西九"}, {"product": "香港西九龙文化区"}, {"product": "未分类产品"},
    {"product": ""}, {"knowledge_type": "已上线规则"},
])
def test_learning_requires_explicit_standard_classification(client, bucket, tmp_path, change):
    hit, _, _ = _publish(tmp_path)
    _public(client, hit)
    with SessionLocal() as db:
        db.query(EnterpriseSource).filter_by(id=hit["source_id"]).update(change)
        db.commit()
        assert not enterprise.resolve(db, "admin", None, [hit["id"]], space_id="*", standard_only=True)
    assert client.get(hit["local_url"] + "?learn=true").status_code == 404
    assert not bucket.reads


def test_learning_accepts_catalog_alias_and_rechecks_grant_after_object_read(
        client, bucket, tmp_path, monkeypatch):
    hit, _, _ = _publish(tmp_path)
    with SessionLocal() as db:
        db.get(EnterpriseSource, hit["source_id"]).product = "会员基础管理"
        db.commit()
        _public(client, hit)
        learner, = enterprise.resolve(db, "admin", None, [hit["id"]], space_id="*", standard_only=True)
    read = object_storage.read_file

    def revoke(key):
        with SessionLocal() as db:
            db.get(EnterpriseSource, hit["source_id"]).allow_ai = False
            db.commit()
        return read(key)

    monkeypatch.setattr(object_storage, "read_file", revoke)
    response = client.get(learner["local_url"])
    assert response.status_code == 404 and "次卡转赠退款" not in response.text
    assert bucket.reads


@pytest.mark.parametrize("role", [None, "", "UNKNOWN"])
def test_learning_requires_registered_job_even_for_direct_links(client, bucket, tmp_path, role):
    hit, _, _ = _publish(tmp_path)
    _public(client, hit)
    auth = _reader(role)
    with SessionLocal() as db:
        assert not enterprise.retrieve(db, "feat_member", None, "次卡转赠退款", standard_only=True)
        assert not enterprise.resolve(db, "feat_member", None, [hit["id"]], standard_only=True)
    assert client.get(hit["local_url"] + "?learn=true", headers=auth).status_code == 403
    assert not bucket.reads


@pytest.mark.parametrize("origin", ["archive", "prd"])
def test_learning_excludes_hidden_project_origins(client, bucket, tmp_path, origin):
    hit, _, did = _publish(tmp_path)
    _public(client, hit)
    auth = _reader("DEV")
    with SessionLocal() as db:
        if origin == "archive":
            db.get(ArchiveDocument, did).project = "客户项目"
        else:
            now = datetime.now(timezone.utc)
            db.add(FeatureSpec(library_id=1, name="定制退款", product="会员卡", project="客户项目",
                               promoted_source_id=hit["source_id"], created_at=now, updated_at=now))
        db.commit()
        assert not enterprise.retrieve(db, "feat_member", None, "次卡转赠退款", standard_only=True)
        assert not enterprise.resolve(db, "feat_member", None, [hit["id"]], standard_only=True)
    page = client.get(hit["local_url"] + "?learn=true", headers=auth)
    assert page.status_code == 404 and "次卡转赠退款" not in page.text
    assert not bucket.reads


def test_summary_only_disables_preview_for_both_product_and_learning(client, bucket, tmp_path):
    hit, _, _ = _publish(tmp_path)
    auth = _reader("PM")
    assert client.get(hit["local_url"] + "?learn=true", headers=auth).status_code == 404
    _public(client, hit, original=False)
    for path in (hit["local_url"], hit["local_url"] + "?learn=true"):
        assert client.get(path, headers=auth).status_code == 404
    assert not bucket.reads


def test_zentao_links_in_authorized_evidence_and_full_snapshot(client, bucket, tmp_path, monkeypatch):
    base = "https://qa.chandao.net/"
    monkeypatch.setattr(settings, "ZENTAO_BASE_URL", base)
    monkeypatch.setattr(llm, "chat_client", lambda: None)
    ref = base + "execution-storyView-101-2.html"
    sprint = base + "execution-story-123.html"
    requirement = base + "requirement-view-123-0-0-requirement.html"
    text = f"{BODY}\n[详情]({ref}?token=private) {ref}\n## 其他\n|{sprint}|\n{requirement}\n<think>{base}bug-view-3.html</think>"
    hit, key, did = _publish(tmp_path, url="https://www.yuque.com/test/repo/doc", body=text)
    with SessionLocal() as db:
        # 历史导出按同名 slug 猜测的关联可能属于其他项目，不得拿它补链接。
        db.get(ArchiveDocument, did).linked_stories = [{"url": base + "story-view-42.html"}]
        db.commit()
    auth = _reader("PM")
    reply = client.post("/api/platform/product", json={"question": "次卡转赠退款"}, headers=auth)
    source = next(s for s in reply.json()["sources"] if s["id"] == hit["id"])
    assert source["reference_url"] == "https://www.yuque.com/test/repo/doc"
    assert [link["url"] for link in source["zentao_links"]] == [ref]
    assert not bucket.reads
    for expected in ("本地 OSS", "本地知识快照"):
        page = client.get(hit["local_url"], headers=auth).json()
        assert page["storage"] == expected
        assert [link["url"] for link in page["zentao_links"]] == [ref, sprint, requirement]
        assert all(link["title"] and "host" not in link for link in page["zentao_links"])
        bucket.files.pop(key, None)


def test_zentao_source_and_summary_only(client, bucket, tmp_path, monkeypatch):
    base = "https://team.example.org/zentao/"
    monkeypatch.setattr(settings, "ZENTAO_BASE_URL", base)
    monkeypatch.setattr(llm, "chat_client", lambda: None)
    url = base + "story-view-100.html"
    hit, _, _ = _publish(tmp_path, url=url + "?signature=secret", source_type="zentao")
    auth = _reader("PM")
    page = client.get(hit["local_url"], headers=auth).json()
    assert page["zentao_links"] == hit["zentao_links"] == [
        {"url": url, "host": "team.example.org", "title": "禅道研发需求 #100"}]
    _public(client, hit, original=False)
    for path in ("/api/platform/product", "/api/platform/product/learn"):
        response = client.post(path, headers=auth, json={"question": "核准的摘要"})
        item = next(s for s in response.json()["sources"] if s.get("summary_only"))
        assert item["zentao_links"] == [] and url not in response.text
    assert client.get(hit["local_url"], headers=auth).status_code == 404


def test_zentao_links_reject_foreign_hosts_mutating_urls_and_arbitrary_ids(monkeypatch):
    base = "https://qa.chandao.net/"
    monkeypatch.setattr(settings, "ZENTAO_BASE_URL", base)
    bad = ["#101", "https://qa.chandao.net.evil.org/story-view-1.html", "http://qa.chandao.net/story-view-1.html",
           "https://user@qa.chandao.net/story-view-1.html", "https://qa.chandao.net:444/story-view-1.html",
           "https://other.chandao.net/story-view-1.html", base + "story-edit-1.html", base + "redirect.html",
           base + "../story-view-1.html", base + "story-view-1.html/next"]
    assert enterprise.zentao_links("", " ".join(bad)) == []
    monkeypatch.setattr(settings, "ZENTAO_BASE_URL", "")
    assert enterprise.zentao_links("", "https://qa.example.org/story-view-1.html") == []
    assert enterprise.zentao_links("", base + "task-view-18.html")[0]["url"] == base + "task-view-18.html"


def test_zentao_index_only_retains_readonly_route_and_id(monkeypatch):
    base = "https://qa.chandao.net/index.php?"
    monkeypatch.setattr(settings, "ZENTAO_BASE_URL", "https://qa.chandao.net")
    detail = base + "m=story&f=view&storyID=42"
    links = enterprise.zentao_links("", f"[详情]({detail}&token=private) {detail} {base}m=story&f=edit&storyID=7")
    assert links == [{"url": detail, "title": "禅道研发需求 #42"}]
    assert not enterprise.zentao_links(base + "m=task&f=view&taskID=1&taskID=2", "")
    assert not enterprise.zentao_links(base + "m=story&f=view&storyID=2&f=edit", "")
