"""归档本地图片安全代理、视觉解析与「产品-模块-功能点」PRD 澄清工作区隔离测试。"""
from datetime import datetime, timezone
from io import BytesIO
from types import SimpleNamespace as NS

import pytest
from PIL import Image

from test_core import client
from app.db import SessionLocal
from app.models import (
    ArchiveDocument,
    EnterpriseChange,
    EnterprisePassage,
    EnterpriseSource,
    FeatureSpec,
    FeatureSpecDocument,
    TestCase as Case,
    User,
    UserRequirement,
)
from app.services import enterprise as ek, llm
from app.services.auth import create_token

ARCHIVE = "/api/enterprise/archive"
FEAT = "/api/enterprise/features"


@pytest.fixture(autouse=True)
def isolate_features(client, monkeypatch):
    monkeypatch.setattr(llm, "embed_info", lambda: {"enabled": False, "provider": "off", "model": ""})
    with SessionLocal() as db:
        before_feats = {k for (k,) in db.query(FeatureSpec.id)}
        before_docs = {k for (k,) in db.query(ArchiveDocument.id)}
        before_srcs = {k for (k,) in db.query(EnterpriseSource.id)}
        before_cases = {k for (k,) in db.query(Case.id)}
        before_reqs = {(r.library_id, r.external) for r in db.query(UserRequirement.library_id, UserRequirement.external)}
    yield
    with SessionLocal() as db:
        new_feats = [k for (k,) in db.query(FeatureSpec.id) if k not in before_feats]
        if new_feats:
            db.query(FeatureSpecDocument).filter(FeatureSpecDocument.feature_id.in_(new_feats)).delete(synchronize_session=False)
            db.query(FeatureSpec).filter(FeatureSpec.id.in_(new_feats)).delete(synchronize_session=False)
        new_docs = [k for (k,) in db.query(ArchiveDocument.id) if k not in before_docs]
        if new_docs:
            db.query(ArchiveDocument).filter(ArchiveDocument.id.in_(new_docs)).update(
                {ArchiveDocument.replaced_by_id: None, ArchiveDocument.promoted_source_id: None}, synchronize_session=False
            )
            db.query(ArchiveDocument).filter(ArchiveDocument.id.in_(new_docs)).delete(synchronize_session=False)
        new_srcs = [k for (k,) in db.query(EnterpriseSource.id) if k not in before_srcs]
        if new_srcs:
            db.query(EnterprisePassage).filter(EnterprisePassage.source_id.in_(new_srcs)).delete(synchronize_session=False)
            db.query(EnterpriseChange).filter(EnterpriseChange.source_id.in_(new_srcs)).delete(synchronize_session=False)
            db.query(EnterpriseSource).filter(EnterpriseSource.id.in_(new_srcs)).delete(synchronize_session=False)
        new_cases = [k for (k,) in db.query(Case.id) if k not in before_cases]
        if new_cases:
            db.query(Case).filter(Case.id.in_(new_cases)).delete(synchronize_session=False)
        for lib_id, ext_id in list(db.query(UserRequirement.library_id, UserRequirement.external).all()):
            if (lib_id, ext_id) not in before_reqs:
                db.query(UserRequirement).filter_by(library_id=lib_id, external=ext_id).delete(synchronize_session=False)
        db.query(User).filter_by(username="feat_member").delete(synchronize_session=False)
        db.commit()
    ek._cache.clear()


def _make_png(path):
    buf = BytesIO()
    Image.new("RGB", (64, 48), "white").save(buf, "PNG")
    path.write_bytes(buf.getvalue())


def test_archive_local_asset_security_and_vision_parse(client, tmp_path, monkeypatch):
    doc_dir = tmp_path / "repo"
    img_dir = doc_dir / "img"
    img_dir.mkdir(parents=True)
    md_path = doc_dir / "渠道分销.md"
    png_path = img_dir / "flow.png"
    secret_path = tmp_path / "secret.png"
    _make_png(png_path)
    _make_png(secret_path)
    (doc_dir / "notes.txt").write_text("not an image", encoding="utf-8")
    md_path.write_text("# 渠道分销\n\n![渠道流程图](./img/flow.png)\n", encoding="utf-8")

    with SessionLocal() as db:
        row = ArchiveDocument(
            library_id=1, source_key="test:img:1", source_type="yuque", repo="Antank产品文档",
            doc_type="PRD", is_release_log=False, title="渠道分销流程图测试", folder_path="",
            slug="imgslug1", url="", local_path=str(md_path), product="营销百宝箱", project="",
            doc_updated_at=datetime(2026, 12, 1, tzinfo=timezone.utc), status="unverified",
            deprecation_note="", linked_stories=[], suspect_deprecated=False,
            body_text=md_path.read_text(encoding="utf-8"), excerpt="渠道分销", char_count=30,
            content_hash="abc", imported_at=datetime.now(timezone.utc),
        )
        db.add(row)
        db.commit()
        doc_id = row.id

    # Detail lists local images
    detail = client.get(f"{ARCHIVE}/{doc_id}").json()
    assert len(detail["local_images"]) == 1 and detail["local_images"][0]["exists"] is True

    # Valid relative image succeeds
    r_ok = client.get(f"{ARCHIVE}/{doc_id}/asset", params={"ref": "./img/flow.png"})
    assert r_ok.status_code == 200 and r_ok.headers["content-type"].startswith("image/")

    # Path traversal and non-image extension MUST be rejected
    assert client.get(f"{ARCHIVE}/{doc_id}/asset", params={"ref": "../secret.png"}).status_code == 403
    assert client.get(f"{ARCHIVE}/{doc_id}/asset", params={"ref": "notes.txt"}).status_code == 403
    assert client.get(f"{ARCHIVE}/{doc_id}/asset", params={"ref": "/etc/passwd"}).status_code == 400

    # Vision parse caches image_notes
    def fake_vision(**kw):
        return NS(
            choices=[NS(message=NS(content="- 步骤1：运营在后台配置渠道二维码\n- 步骤2：用户扫码进入指定项目"))],
            usage=NS(prompt_tokens=80, completion_tokens=30),
        )
    monkeypatch.setattr(llm, "vision_client", lambda: NS(chat=NS(completions=NS(create=fake_vision))))
    parsed = client.post(f"{ARCHIVE}/{doc_id}/parse-images", json={"library_id": 1, "limit": 6})
    assert parsed.status_code == 200, parsed.text
    assert "运营在后台配置渠道二维码" in parsed.json()["image_notes"]


def test_feature_spec_tree_bind_synthesize_and_promote(client, monkeypatch):
    # Seed 2 archive docs (one partial_deprecated with image_notes, one newer), 1 Zentao story, 1 TestCase
    d1 = client.post(ARCHIVE, json={
        "title": "渠道分销 V1", "source_type": "yuque", "product": "营销优惠系统",
        "doc_updated_at": "2025-05-01T10:00:00Z", "status": "partial_deprecated",
        "deprecation_note": "仅支持单项目投放的旧限制已废弃",
        "body_text": "渠道只能绑定单个项目，不支持批量导入。",
    }).json()
    d2 = client.post(ARCHIVE, json={
        "title": "渠道分销 V2", "source_type": "yuque", "product": "营销优惠系统",
        "doc_updated_at": "2026-12-20T10:00:00Z", "status": "verified",
        "body_text": "同一渠道可投放多个项目，支持批量导入导出渠道码。",
    }).json()

    with SessionLocal() as db:
        db.add(UserRequirement(
            library_id=1, external="6004", kind="SR", title="渠道分销-促销优惠批量导入导出",
            product="【标准产品】营销百宝箱", project="2026", status="reviewing", stage="projected",
            priority=3, url="https://example.org/story-view-6004.html",
            description="批量导入导出", opened_date="2026-12-22",
        ))
        db.add(Case(
            library_id=1, title="渠道分销批量导入校验", product="营销优惠系统", module_name="渠道优惠管理",
            status="active", priority=2,
        ))
        db.commit()

    # Create FeatureSpec under 营销优惠系统 / 渠道优惠管理
    created = client.post(FEAT, json={
        "library_id": 1, "product": "营销优惠系统", "module_name": "渠道优惠管理",
        "name": "渠道分销", "version": "V2.5", "summary": "多项目投放与渠道专属优惠",
        "doc_ids": [d1["id"]],
    })
    assert created.status_code == 201, created.text
    fid = created.json()["id"]
    assert len(created.json()["docs"]) == 1
    # Smart suggestion should propose d2!
    assert any(s["id"] == d2["id"] for s in created.json()["suggested_docs"])
    # Related Zentao stories & TestCases auto-matched
    assert any(s["external"] == "6004" for s in created.json()["stories"])
    assert any("渠道分销" in c["title"] for c in created.json()["cases"])

    # Tree includes our feature under 营销优惠系统 -> 渠道优惠管理
    tree = client.get(FEAT + "/tree").json()
    assert tree["feature_total"] >= 1
    prod_node = next(p for p in tree["products"] if p["product"] == "营销优惠系统")
    mod_node = next(m for m in prod_node["modules"] if m["module_name"] == "渠道优惠管理")
    assert any(f["id"] == fid for f in mod_node["features"])

    # Bind d2
    bound = client.post(f"{FEAT}/{fid}/docs", json={"library_id": 1, "doc_ids": [d2["id"]], "relation": "primary"})
    assert bound.status_code == 200 and len(bound.json()["docs"]) == 2

    # Synthesize current PRD draft via AI
    captured = {}
    def fake_chat(**kw):
        captured["messages"] = kw["messages"]
        return NS(
            choices=[NS(message=NS(content="## 1. 功能定位\n同一渠道支持多项目投放与批量导入导出 [文档2]。"))],
            usage=NS(prompt_tokens=150, completion_tokens=60),
        )
    monkeypatch.setattr(llm, "chat_client", lambda: NS(chat=NS(completions=NS(create=fake_chat))))
    syn = client.post(f"{FEAT}/{fid}/synthesize", json={"library_id": 1})
    assert syn.status_code == 200, syn.text
    assert "同一渠道支持多项目投放" in syn.json()["draft_prd"]
    assert "仅支持单项目投放的旧限制已废弃" in captured["messages"][1]["content"]

    # Save synthesized PRD & promote to top-tier EnterpriseSource
    upd = client.put(f"{FEAT}/{fid}", json={"library_id": 1, "current_prd": syn.json()["draft_prd"], "status": "verified"})
    assert upd.status_code == 200 and upd.json()["status"] == "verified"

    with SessionLocal() as db:
        m = User(username="feat_member", role="member", password_hash="unused")
        db.add(m)
        db.commit()
        m_auth = {"Authorization": "Bearer " + create_token(m)}
    assert client.post(
        f"{FEAT}/{fid}/promote",
        json={"library_id": 1, "folder": "营销优惠系统 / 渠道优惠管理", "team_confirmed": True, "allow_ai": True},
        headers=m_auth,
    ).status_code == 403

    prom = client.post(
        f"{FEAT}/{fid}/promote",
        json={"library_id": 1, "folder": "营销优惠系统 / 渠道优惠管理", "team_confirmed": True, "allow_ai": True, "allow_product": True},
    )
    assert prom.status_code == 200, prom.text
    assert prom.json()["source"]["allow_ai"] is True
    with SessionLocal() as db:
        hits = ek.retrieve(db, "admin", 1, "同一渠道支持多项目投放", product="营销优惠系统", version="V2.5", for_model=True)
        assert hits and "多项目投放" in hits[0]["text"]


def test_official_product_catalog_auto_extract_and_alias_search(client):
    from app.domain.product_catalog import PRODUCT_CATEGORY, canonical_product

    assert canonical_product("订单管理系统") == "订单管理"
    assert canonical_product("票务高级管理") == "高级票务管理"
    assert canonical_product("【标准产品】营销百宝箱") == "营销百宝箱"
    assert canonical_product("西九") == "香港西九龙文化区"
    assert PRODUCT_CATEGORY["深圳A馆"] == "定制"
    assert PRODUCT_CATEGORY["订单管理"] == "标准产品"

    # Seed archive docs using legacy/unnormalized product names and versioned titles
    d1 = client.post(ARCHIVE, json={
        "title": "订单退单冲正 V1.2", "source_type": "yuque", "doc_type": "PRD",
        "repo": "Antank产品文档", "folder_path": "订单管理系统/订单退单",
        "product": "订单管理系统", "body_text": "订单管理系统支持退票冲正。",
    }).json()
    d2 = client.post(ARCHIVE, json={
        "title": "订单退单冲正 V2.0", "source_type": "yuque", "doc_type": "PRD",
        "repo": "Antank产品文档", "folder_path": "订单管理/订单退单",
        "product": "", "body_text": "订单管理支持部分退单与冲正校验。",
    }).json()

    # Alias-aware archive search: selecting canonical "订单管理" finds legacy "订单管理系统" doc
    s = client.post(ARCHIVE + "/search", json={"library_id": 1, "product": "订单管理", "size": 20}).json()
    hit_ids = {item["id"] for item in s["items"]}
    assert d1["id"] in hit_ids and d2["id"] in hit_ids

    # Archive stats exposes grouped official product catalog
    stats = client.get(ARCHIVE + "/stats").json()
    assert "标准产品" in stats["product_groups"] and "定制" in stats["product_groups"]
    assert "订单管理" in stats["product_groups"]["标准产品"]
    assert "深圳A馆" in stats["product_groups"]["定制"]

    # Auto-extract normalizes products, extracts FeatureSpecs and binds both docs idempotently
    r1 = client.post(FEAT + "/auto-extract", json={"library_id": 1, "product": "订单管理"})
    assert r1.status_code == 200, r1.text
    ex1 = r1.json()["extracted"]
    assert ex1["created_features"] >= 1
    assert ex1["bound_docs"] >= 2

    # Second run is idempotent (0 duplicate features/bindings)
    r2 = client.post(FEAT + "/auto-extract", json={"library_id": 1, "product": "订单管理"})
    assert r2.status_code == 200
    assert r2.json()["extracted"]["created_features"] == 0
    assert r2.json()["extracted"]["bound_docs"] == 0

    # Tree shows official product with category, modules & doc_count
    tree = client.get(FEAT + "/tree").json()
    ord_node = next(p for p in tree["products"] if p["product"] == "订单管理")
    assert ord_node["category"] == "标准产品"
    assert ord_node["feature_count"] >= 1
    assert ord_node["doc_count"] >= 2
    mod_node = next(m for m in ord_node["modules"] if m["module_name"] == "门票退单管理")
    assert mod_node["doc_count"] >= 2

    # Ensure-scope idempotently opens/creates a single module-level PRD spec with auto-bound docs
    es1 = client.post(FEAT + "/ensure-scope", json={"library_id": 1, "product": "订单管理", "module_name": "门票退单管理"})
    assert es1.status_code == 200, es1.text
    assert es1.json()["product"] == "订单管理"
    assert es1.json()["module_name"] == "门票退单管理"
    es2 = client.post(FEAT + "/ensure-scope", json={"library_id": 1, "product": "订单管理", "module_name": "门票退单管理"})
    assert es2.status_code == 200 and es2.json()["id"] == es1.json()["id"]

    # Multi-module doc displays all modules and keeps exact count parity between tree and search status_counts
    d_multi = client.post(ARCHIVE, json={
        "title": "标准小程序选座购票与个人中心升级",
        "source_type": "yuque",
        "doc_type": "PRD",
        "product": "微信小程序 (境内，标准版）",
        "body_text": "涉及座位图选座、购票及个人中心实名观演人。",
    }).json()
    assert set(d_multi["module_names"]) >= {"座位图", "票务", "用户"}

    s_user = client.post(
        ARCHIVE + "/search",
        json={"library_id": 1, "product": "微信小程序 (境内，标准版）", "module_name": "用户"},
    ).json()
    assert s_user["total"] == s_user["status_counts"]["total"] >= 1
    assert any(it["id"] == d_multi["id"] and "用户" in it["module_names"] for it in s_user["items"])

    tree2 = client.get(FEAT + "/tree").json()
    wx_node = next(p for p in tree2["products"] if p["product"] == "微信小程序 (境内，标准版）")
    user_mod = next(m for m in wx_node["modules"] if m["module_name"] == "用户")
    assert user_mod["doc_count"] == s_user["total"]

    # Updating multiple module_names via PATCH /status persists cleanly
    patched = client.patch(
        f"{ARCHIVE}/{d_multi['id']}/status",
        json={"library_id": 1, "status": "verified", "module_names": ["用户", "前端"]},
    ).json()
    assert patched["module_names"] == ["用户", "前端"]
    assert patched["module_name"] == "用户"



