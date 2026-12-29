"""历史文档搜索纯化中心与 2025/2026 禅道需求批量入库隔离测试。"""
import json
from types import SimpleNamespace as NS

import pytest

from test_core import client
from app.db import SessionLocal
from app.models import ArchiveDocument, EnterpriseChange, EnterprisePassage, EnterpriseSource, User, UserRequirement
from app.services import archive_knowledge as ak, enterprise as ek, llm
from app.services.auth import create_token

ARCHIVE = "/api/enterprise/archive"
POOL = "/api/platform/requirement-pool"


@pytest.fixture(autouse=True)
def isolate_archive_and_pool(client, monkeypatch):
    monkeypatch.setattr(llm, "embed_info", lambda: {"enabled": False, "provider": "off", "model": ""})
    with SessionLocal() as db:
        before_archive = {k for (k,) in db.query(ArchiveDocument.id)}
        before_sources = {k for (k,) in db.query(EnterpriseSource.id)}
        before_reqs = {(r.library_id, r.external) for r in db.query(UserRequirement.library_id, UserRequirement.external)}
    yield
    with SessionLocal() as db:
        created_archive = [k for (k,) in db.query(ArchiveDocument.id) if k not in before_archive]
        if created_archive:
            db.query(ArchiveDocument).filter(ArchiveDocument.id.in_(created_archive)).update(
                {ArchiveDocument.replaced_by_id: None, ArchiveDocument.promoted_source_id: None},
                synchronize_session=False,
            )
            db.query(ArchiveDocument).filter(ArchiveDocument.id.in_(created_archive)).delete(synchronize_session=False)
        created_sources = [k for (k,) in db.query(EnterpriseSource.id) if k not in before_sources]
        if created_sources:
            db.query(EnterprisePassage).filter(EnterprisePassage.source_id.in_(created_sources)).delete(synchronize_session=False)
            db.query(EnterpriseChange).filter(EnterpriseChange.source_id.in_(created_sources)).delete(synchronize_session=False)
            db.query(EnterpriseSource).filter(EnterpriseSource.id.in_(created_sources)).delete(synchronize_session=False)
        for lib_id, ext_id in list(db.query(UserRequirement.library_id, UserRequirement.external).all()):
            if (lib_id, ext_id) not in before_reqs:
                db.query(UserRequirement).filter_by(library_id=lib_id, external=ext_id).delete(synchronize_session=False)
        db.query(User).filter_by(username="archive_member").delete(synchronize_session=False)
        db.commit()
    ek._cache.clear()


def _member_headers():
    with SessionLocal() as db:
        u = User(username="archive_member", role="member", password_hash="unused")
        db.add(u)
        db.commit()
        return {"Authorization": "Bearer " + create_token(u)}


def test_local_yuque_import_isolation_purification_and_promotion(client, tmp_path):
    # 1. Build mock local Yuque folder with progress.json + Zentao JSON
    prod_repo = tmp_path / "Antank产品文档"
    prod_repo.mkdir()
    (prod_repo / "次卡转赠V1.md").write_text("# 次卡转赠 V1\n每人只能转赠一次，退票扣 20% 手续费。", encoding="utf-8")
    (prod_repo / "次卡转赠V2.md").write_text("# 次卡转赠 V2\n每张次卡只能转赠一次，24 小时前免手续费。", encoding="utf-8")
    (prod_repo / "已取消方案.md").write_text("# 废案\n旧活动临时方案。", encoding="utf-8")
    (prod_repo / "progress.json").write_text(json.dumps([
        {
            "path": "次卡转赠V1.md",
            "pathTitleList": ["标准产品PRD", "会员卡", "次卡转赠V1"],
            "toc": {"title": "次卡转赠规则 V1", "url": "slug_v1"},
            "createAt": "2024-03-01T08:00:00.000Z",
            "contentUpdatedAt": "2024-05-10T10:00:00.000Z",
        },
        {
            "path": "次卡转赠V2.md",
            "pathTitleList": ["标准产品PRD", "会员卡", "次卡转赠V2"],
            "toc": {"title": "次卡转赠规则 V2", "url": "slug_v2"},
            "createAt": "2025-11-01T08:00:00.000Z",
            "contentUpdatedAt": "2026-04-15T12:30:00.000Z",
        },
        {
            "path": "已取消方案.md",
            "pathTitleList": ["定制项目PRD", "西九", "已取消方案"],
            "toc": {"title": "西九临时废案", "url": "slug_cancel"},
            "contentUpdatedAt": "2025-02-01T08:00:00.000Z",
        },
    ], ensure_ascii=False), encoding="utf-8")

    log_repo = tmp_path / "Antank文档" / "发版日志"
    log_repo.mkdir(parents=True)
    (log_repo / "2026-06-01发版.md").write_text("本次发版修复次卡转赠样式问题。", encoding="utf-8")

    zentao_json = tmp_path / "stories_2026.json"
    zentao_json.write_text(json.dumps([
        {
            "year_project": "2026", "id": "6100", "title": "次卡转赠升级",
            "product_name": "【标准产品】会员卡", "status": "active", "status_label": "激活",
            "closed_reason": "", "url": "https://example.org/story-view-6100.html",
            "yuque_links": ["https://www.yuque.com/gebiao/kmdpen/slug_v2?singleDoc#"],
        },
        {
            "year_project": "2026", "id": "6101", "title": "取消的方案",
            "product_name": "【定制】香港西九龙文化区", "status": "closed", "status_label": "已关闭",
            "closed_reason": "cancel", "url": "https://example.org/story-view-6101.html",
            "yuque_links": ["https://www.yuque.com/gebiao/kmdpen/slug_cancel"],
        },
    ], ensure_ascii=False), encoding="utf-8")

    with SessionLocal() as db:
        st = ak.import_local_yuque(db, library_id=1, root_dir=tmp_path, zentao_json_paths=[zentao_json])
    assert st["imported"] == 4 and st["linked_docs"] == 2 and st["suspect_deprecated"] == 1

    # 2. Strict two-tier isolation: Xiaoka / Enterprise top pool MUST NOT see unverified archive docs!
    with SessionLocal() as db:
        assert not ek.retrieve(db, "admin", 1, "每张次卡只能转赠一次", for_model=True)
    assert not client.post("/api/enterprise/search", json={"query": "每张次卡只能转赠一次"}).json()["items"]

    # 3. Search excludes release logs by default and orders newest first using progress.json contentUpdatedAt
    res = client.post(ARCHIVE + "/search", json={"q": "次卡转赠"}).json()
    assert res["total"] == 2
    assert [i["slug"] for i in res["items"]] == ["slug_v2", "slug_v1"]
    assert res["items"][0]["doc_updated_at"].startswith("2026-04-15")
    assert res["items"][0]["linked_stories"][0]["id"] == "6100"

    # Opt-in release logs
    res_with_logs = client.post(ARCHIVE + "/search", json={"q": "次卡转赠", "include_release_logs": True}).json()
    assert res_with_logs["total"] == 3

    # Suspect deprecated filter
    suspect = client.post(ARCHIVE + "/search", json={"only_suspect": True}).json()
    assert suspect["total"] == 1 and suspect["items"][0]["slug"] == "slug_cancel"

    v2_id = res["items"][0]["id"]
    v1_id = res["items"][1]["id"]

    # 4. Purification: mark V1 as deprecated pointing to V2, V2 as partial_deprecated then verified
    assert client.patch(f"{ARCHIVE}/{v1_id}/status", json={"status": "deprecated", "replaced_by_id": v1_id}).status_code == 422
    dep = client.patch(
        f"{ARCHIVE}/{v1_id}/status",
        json={"status": "deprecated", "deprecation_note": "已被 V2 替代", "replaced_by_id": v2_id},
    )
    assert dep.status_code == 200 and dep.json()["replaced_by"]["id"] == v2_id

    # Deprecated hidden by default, visible when opted in
    assert client.post(ARCHIVE + "/search", json={"q": "次卡转赠"}).json()["total"] == 1
    assert client.post(ARCHIVE + "/search", json={"q": "次卡转赠", "include_deprecated": True}).json()["total"] == 2

    # Idempotent re-import MUST preserve human purification status
    with SessionLocal() as db:
        st2 = ak.import_local_yuque(db, library_id=1, root_dir=tmp_path, zentao_json_paths=[zentao_json])
    assert st2["imported"] == 0 and st2["unchanged"] == 4
    assert client.get(f"{ARCHIVE}/{v1_id}").json()["status"] == "deprecated"

    # 5. Promotion to top-tier EnterpriseSource
    auth = _member_headers()
    assert client.post(
        f"{ARCHIVE}/{v2_id}/promote",
        json={"folder": "会员卡规则", "team_confirmed": True, "allow_ai": True},
        headers=auth,
    ).status_code == 403
    assert client.post(
        f"{ARCHIVE}/{v1_id}/promote",
        json={"folder": "会员卡规则", "team_confirmed": True, "allow_ai": True},
    ).status_code == 409

    promoted = client.post(
        f"{ARCHIVE}/{v2_id}/promote",
        json={"folder": "会员卡规则", "product": "会员卡", "team_confirmed": True, "allow_ai": True, "allow_product": True},
    )
    assert promoted.status_code == 200, promoted.text
    assert promoted.json()["document"]["status"] == "verified"
    assert promoted.json()["source"]["allow_ai"] is True

    # Now Xiaoka / Enterprise top pool CAN retrieve the promoted verified rule!
    with SessionLocal() as db:
        hits = ek.retrieve(db, "admin", 1, "每张次卡只能转赠一次", product="会员卡", for_model=True)
        assert hits and "24 小时前免手续费" in hits[0]["text"]


def test_manual_create_and_ai_multi_version_compare(client, monkeypatch):
    d1 = client.post(ARCHIVE, json={
        "title": "退款规则 2025 版",
        "source_type": "feishu",
        "product": "订单管理",
        "doc_updated_at": "2025-06-01T10:00:00Z",
        "status": "partial_deprecated",
        "deprecation_note": "第 2 条固定扣 10% 手续费已废弃",
        "body_text": "1. 开场前 24 小时可退。\n2. 固定扣 10% 手续费。",
    })
    assert d1.status_code == 201, d1.text
    d2 = client.post(ARCHIVE, json={
        "title": "退款规则 2026 版",
        "source_type": "feishu",
        "product": "订单管理",
        "doc_updated_at": "2026-11-20T10:00:00Z",
        "status": "verified",
        "body_text": "1. 开场前 48 小时免手续费，24~48 小时扣 5%。",
    })
    assert d2.status_code == 201, d2.text
    id1, id2 = d1.json()["id"], d2.json()["id"]

    captured = {}
    def fake_create(**kw):
        captured["messages"] = kw["messages"]
        return NS(
            choices=[NS(message=NS(content="2026 版将免手续费窗口从 24h 调整为 48h [文档1][文档2]。"))],
            usage=NS(prompt_tokens=120, completion_tokens=40),
        )
    # Archived documents are restricted to local inference even with a cloud key.
    monkeypatch.setattr(llm.settings, "LOCAL_CHAT_MODEL", "test-local")
    monkeypatch.setattr(llm.ollama, "complete", fake_create)
    monkeypatch.setattr(llm, "cloud_client", lambda *a: pytest.fail("Archive leaked to a cloud client"))

    # Send in reverse order — backend must sort oldest → newest and inject deprecation note!
    res = client.post(ARCHIVE + "/analyze", headers={"X-AI-Mode": "local"}, json={
        "doc_ids": [id2, id1],
        "mode": "compare",
        "question": "免手续费窗口怎么变了？",
    })
    assert res.status_code == 200, res.text
    body = res.json()
    assert [d["id"] for d in body["docs"]] == [id1, id2]
    assert any("部分废弃" in w for w in body["warnings"])
    user_msg = captured["messages"][1]["content"]
    assert "【重要废弃批注" in user_msg and "固定扣 10% 手续费已废弃" in user_msg
    assert user_msg.index("[文档1]") < user_msg.index("[文档2]")
    assert "48h" in body["answer"]


def test_zentao_batch_import_and_pool_server_filters(client):
    auth = _member_headers()
    payload = {
        "library_id": 1,
        "items": [
            {
                "year_project": "2025", "id": "4901", "type": "story",
                "title": "票务退款手续费阶梯计算", "product_name": "【标准产品】订单管理",
                "product_line": "【标准】运营类", "executions": "501:订单v2.1",
                "priority": "2", "status": "closed", "stage": "released",
                "closed_reason": "done", "opened_by": "张三", "opened_date": "2025-08-10 10:00:00",
                "assigned_to": "李四", "url": "https://lengliwh.chandao.net/story-view-4901.html",
                "spec_text": "按开场前时间阶梯扣费", "verify_text": "24h 内扣 10%",
                "yuque_links": ["https://www.yuque.com/gebiao/kmdpen/abc123"],
                "feishu_links": [], "figma_links": [],
            },
            {
                "year_project": "2026", "id": "6006", "type": "requirement",
                "title": "根据西九业务情况对BU报表进行调整", "product_name": "【定制】香港西九龙文化区",
                "product_line": "【定制】定制前端类", "executions": "",
                "priority": "3", "status": "reviewing", "stage": "projected",
                "closed_reason": "", "opened_by": "王五", "opened_date": "2026-12-22 11:11:42",
                "assigned_to": "赵六", "url": "https://lengliwh.chandao.net/story-view-6006.html",
                "spec_text": "西九 BU 维度汇总", "verify_text": "",
                "yuque_links": [], "feishu_links": ["https://wtvrhpmlkj.feishu.cn/wiki/TestToken"], "figma_links": [],
            },
        ],
    }
    assert client.post(POOL + "/import", json=payload, headers=auth).status_code == 403
    imp = client.post(POOL + "/import", json=payload)
    assert imp.status_code == 200, imp.text
    assert imp.json() == {"imported": 2, "updated": 0, "skipped": 0, "total": 2}

    # Re-import is idempotent
    imp2 = client.post(POOL + "/import", json=payload)
    assert imp2.json()["imported"] == 0 and imp2.json()["updated"] == 2

    # Server-side filtering by kind, project (year), product, executions keyword
    sr_only = client.get(POOL, params={"kind": "SR", "project": "2025"}).json()
    assert sr_only["total"] == 1 and sr_only["items"][0]["external"] == "4901"
    assert sr_only["items"][0]["kind"] == "SR" and sr_only["items"][0]["doc_link_count"] == 1
    assert "2025" in sr_only["projects"] and "【标准产品】订单管理" in sr_only["products"]

    ur_only = client.get(POOL, params={"kind": "UR", "project": "2026"}).json()
    assert ur_only["total"] == 1 and ur_only["items"][0]["external"] == "6006"

    by_exec = client.get(POOL, params={"q": "订单v2.1"}).json()
    assert by_exec["total"] == 1 and by_exec["items"][0]["external"] == "4901"

    detail = client.get(POOL + "/detail", params={"key": "req:6006"}).json()
    assert detail["kind"] == "UR"
    assert detail["opened_by"] == "王五"
    assert detail["external_links"]["feishu"] == ["https://wtvrhpmlkj.feishu.cn/wiki/TestToken"]


def test_demote_and_deprecated_auto_remove_from_ai_kb(client):
    d = client.post(ARCHIVE, json={
        "title": "AI知识库移出测试规则",
        "source_type": "yuque",
        "product": "会员卡",
        "body_text": "移出测试唯一口令：KONE_DEMOTE_RULE_9981。",
    }).json()
    prom = client.post(f"{ARCHIVE}/{d['id']}/promote", json={
        "library_id": 1, "folder": "会员卡", "product": "会员卡",
        "team_confirmed": True, "allow_ai": True, "allow_product": True,
    })
    assert prom.status_code == 200
    assert prom.json()["document"]["promoted_source_id"] is not None

    # Member cannot demote
    assert client.post(f"{ARCHIVE}/{d['id']}/demote", json={"library_id": 1}, headers=_member_headers()).status_code == 403

    # Admin demotes cleanly -> immediately invisible to enterprise retrieve
    dem = client.post(f"{ARCHIVE}/{d['id']}/demote", json={"library_id": 1})
    assert dem.status_code == 200, dem.text
    assert dem.json()["document"]["promoted_source_id"] is None
    with SessionLocal() as db:
        assert ek.retrieve(db, "admin", 1, "KONE_DEMOTE_RULE_9981", product="会员卡", for_model=True) == []

    # Re-promote then mark deprecated -> auto-removed from AI KB
    prom2 = client.post(f"{ARCHIVE}/{d['id']}/promote", json={
        "library_id": 1, "folder": "会员卡", "product": "会员卡",
        "team_confirmed": True, "allow_ai": True, "allow_product": True,
    })
    assert prom2.status_code == 200 and prom2.json()["document"]["promoted_source_id"] is not None
    dep = client.patch(f"{ARCHIVE}/{d['id']}/status", json={"library_id": 1, "status": "deprecated"})
    assert dep.status_code == 200 and dep.json()["promoted_source_id"] is None
    with SessionLocal() as db:
        assert ek.retrieve(db, "admin", 1, "KONE_DEMOTE_RULE_9981", product="会员卡", for_model=True) == []


def test_import_archive_from_zentao_and_feishu_links_and_local_file(client, monkeypatch):
    from app.config import settings
    from app.services import external_docs as ext, zentao as zt_mod

    monkeypatch.setattr(settings, "ZENTAO_BASE_URL", "https://lengliwh.chandao.net")

    feishu_body = {"ver": "V1"}

    def fake_feishu(url: str) -> dict:
        return {
            "title": f"次卡线上转赠PRD_{feishu_body['ver']}",
            "text": f"次卡转赠口令 KONE_FEISHU_LINK_7712 版本 {feishu_body['ver']}：每张次卡仅可转赠 1 次。",
        }

    class FakeZentaoClient:
        def __init__(self, base_url: str):
            self.base = base_url

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get_story(self, story_id: int, execution_id=None) -> dict:
            assert story_id == 6088
            return {
                "id": 6088,
                "title": "次卡线上转赠体验优化",
                "product": "【标准产品】会员卡",
                "module": "/次卡",
                "status": "active",
                "stage": "developing",
                "pri": 2,
                "url": "https://lengliwh.chandao.net/story-view-6088.html",
                "spec": '<p>禅道需求口令 KONE_ZENTAO_STORY_6088，详见飞书PRD：<a href="https://wtvrhpmlkj.feishu.cn/wiki/AbcDef123">飞书PRD</a></p>',
                "verify": "<p>转赠成功后原持卡人不可核销</p>",
                "files": [],
            }

        def ocr_inline_images(self, html: str, attachments=None) -> list:
            return []

    monkeypatch.setattr(ext, "fetch_feishu", fake_feishu)
    monkeypatch.setattr(ak, "ZentaoClient", FakeZentaoClient)
    monkeypatch.setattr(zt_mod, "ZentaoClient", FakeZentaoClient)

    # 1. Import via Zentao URL (auto-imports BOTH Zentao story AND its embedded Feishu PRD into Archive + AI KB!)
    res = client.post(f"{ARCHIVE}/import-links", json={
        "library_id": 1,
        "urls": [
            "https://lengliwh.chandao.net/story-view-6088.html",
            "https://evil.example.com/story-view-1.html",
        ],
        "auto_promote": True,
    })
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["ok_count"] == 2
    assert data["kb_count"] == 2
    assert data["failed_count"] == 1

    ok_types = {r["source_type"]: r for r in data["items"] if r["status"] == "ok"}
    assert "zentao" in ok_types and "feishu" in ok_types
    assert ok_types["zentao"]["product"] == "会员卡"
    assert "次卡" in ok_types["zentao"]["module_names"]
    assert ok_types["feishu"]["product"] == "会员卡"
    assert ok_types["feishu"]["from_story"] == "6088"

    # Both Zentao story text and embedded Feishu PRD are immediately searchable in AI Knowledge Base!
    with SessionLocal() as db:
        hits_fs = ek.retrieve(db, "admin", 1, "KONE_FEISHU_LINK_7712", product="会员卡", for_model=True)
        hits_zt = ek.retrieve(db, "admin", 1, "KONE_ZENTAO_STORY_6088", product="会员卡", for_model=True)
        hits_ac = ek.retrieve(db, "admin", 1, "转赠成功后原持卡人不可核销", product="会员卡", for_model=True)
        assert hits_fs and "V1" in hits_fs[0]["text"]
        assert hits_zt and "KONE_ZENTAO_STORY_6088" in hits_zt[0]["text"]
        assert hits_ac and "转赠成功后原持卡人不可核销" in hits_ac[0]["text"]

    # 2. Re-importing direct Feishu URL after PRD update performs idempotent update + revision bump (no duplicate)
    feishu_body["ver"] = "V2"
    res2 = client.post(f"{ARCHIVE}/import-links", json={
        "library_id": 1,
        "urls": ["https://wtvrhpmlkj.feishu.cn/wiki/AbcDef123"],
        "auto_promote": True,
    })
    assert res2.status_code == 200
    item2 = res2.json()["items"][0]
    assert item2["action"] == "updated" and item2["doc_id"] == ok_types["feishu"]["doc_id"]
    with SessionLocal() as db:
        hits_v2 = ek.retrieve(db, "admin", 1, "KONE_FEISHU_LINK_7712", product="会员卡", for_model=True)
        assert hits_v2 and "V2" in hits_v2[0]["text"]

    # 3. Upload local Markdown file into archive + AI KB
    up = client.post(
        f"{ARCHIVE}/upload-file",
        files={"file": ("退票阶梯手续费补充说明.md", "# 退票手续费\n开场前24小时退票口令 KONE_LOCAL_MD_5519。".encode("utf-8"), "text/markdown")},
        data={"library_id": "1", "product": "高级票务管理", "auto_promote": "true"},
    )
    assert up.status_code == 200, up.text
    assert up.json()["kb_synced"] is True and up.json()["product"] == "高级票务管理"
    with SessionLocal() as db:
        hits_md = ek.retrieve(db, "admin", 1, "KONE_LOCAL_MD_5519", product="高级票务管理", for_model=True)
        assert hits_md and "开场前24小时" in hits_md[0]["text"]

    # 4. Guard against accidental online re-sync on local-archive / uploaded docs without real external URL
    local_src_id = up.json()["promoted_source_id"]
    with SessionLocal() as db:
        local_src = db.get(EnterpriseSource, local_src_id)
        rev_before = local_src.revision
    sync_resp = client.post("/api/enterprise/read-yuque", json={
        "library_id": 1,
        "targets": [{"id": local_src_id, "revision": rev_before}],
        "team_confirmed": True,
        "allow_ai": True,
    })
    assert sync_resp.status_code == 200, sync_resp.text
    assert sync_resp.json()["items"][0]["result"] == "skipped"
    # Existing vector & active status MUST remain intact!
    with SessionLocal() as db:
        local_src_after = db.get(EnterpriseSource, local_src_id)
        assert local_src_after.status == "active" and local_src_after.parts >= 1
        hits_after = ek.retrieve(db, "admin", 1, "KONE_LOCAL_MD_5519", product="高级票务管理", for_model=True)
        assert hits_after and "开场前24小时" in hits_after[0]["text"]



