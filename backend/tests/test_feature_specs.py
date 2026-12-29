"""归档本地图片安全代理、视觉解析与「产品-模块-功能点」PRD 澄清工作区隔离测试。"""
from datetime import datetime, timezone
from io import BytesIO
from types import SimpleNamespace as NS

import pytest
from PIL import Image

from test_core import add_tester, client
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

    # Legacy preview also needs review before any evidence is published.
    monkeypatch.setattr(llm.settings, "AI_ALLOW_CLOUD_IMAGES", True)
    def fake_vision(**kw):
        return NS(
            choices=[NS(message=NS(content="- 步骤1：运营在后台配置渠道二维码\n- 步骤2：用户扫码进入指定项目"))],
            usage=NS(prompt_tokens=80, completion_tokens=30),
        )
    monkeypatch.setattr(llm.ollama, "complete", fake_vision)
    parsed = client.post(f"{ARCHIVE}/{doc_id}/parse-images", json={"library_id": 1, "limit": 6},
                         headers={"X-AI-Mode": "local"})
    assert parsed.status_code == 200, parsed.text
    assert "运营在后台配置渠道二维码" in parsed.json()["image_notes"]
    assert parsed.json()["pending_review"]
    assert not client.get(f"{ARCHIVE}/{doc_id}").json()["image_notes"]
    candidate = client.get(f"{ARCHIVE}/{doc_id}/reading").json()["images"][0]
    assert "运营在后台配置渠道二维码" in candidate["graph"]["text"] and not candidate["approved"]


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
    monkeypatch.setattr(llm.ollama, "complete", fake_chat)
    syn = client.post(f"{FEAT}/{fid}/synthesize", json={"library_id": 1}, headers={"X-AI-Mode": "local"})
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





def _new_prd(client, name="退款", body=""):
    res = client.post(FEAT, json=dict(product="订单管理", name=name, current_prd=body))
    assert res.status_code == 201, res.text
    return f"{FEAT}/{res.json()['id']}", res.json()


def test_prd_revisions_legacy_recovery_and_conflicts(client):
    url, initial = _new_prd(client, body="原稿")
    # Simulate an existing document without a revision ledger.
    from app.models import FeaturePrdRevision
    with SessionLocal() as db:
        db.query(FeaturePrdRevision).filter_by(feature_id=initial["id"]).delete()
        db.commit()
    stale = dict(expected_updated_at=initial["updated_at"])
    body = "## 退款\n\n|类型|费率|\n|---|---|\n|普通|5%|"
    saved = client.put(url, json=dict(**stale, current_prd=body)).json()
    assert saved["current_prd"] == body
    assert client.put(url, json=dict(**stale, current_prd="过期")).status_code == 409
    assert client.post(url + "/docs", json=dict(**stale, doc_ids=[1])).status_code == 409
    assert client.delete(url + "/docs/1", params=stale).status_code == 409
    assert client.delete(url, params=stale).status_code == 409
    assert client.post(url + "/promote", json=dict(**stale, team_confirmed=True, folder="退款")).status_code == 409
    same = client.put(url, json={"current_prd": body, "version": "v2", "expected_updated_at": saved["updated_at"]})
    assert same.status_code == 200, same.text
    articles = client.get(url + "/revisions").json()["items"]
    latest, original = articles
    assert latest["actor"] == "admin" and latest["chars"] == len(body) and latest["created_at"]
    assert "current_prd" not in latest
    old = client.get(url + f"/revisions/{original['id']}").json()
    assert old["current_prd"] == "原稿"
    assert client.get(url + "/revisions?library_id=2").status_code == 404
    other, _ = _new_prd(client, "另一文档")
    assert client.get(other + f"/revisions/{latest['id']}").status_code == 404
    assert client.get(url + "/revisions", headers={"Authorization": "Bearer invalid"}).status_code == 401
    assert client.get(url).json()["current_prd"] == body
    client.put(url, json={"current_prd": old["current_prd"]})
    assert len(client.get(url + "/revisions").json()["items"]) == 3


def test_prd_uploaded_images_authenticated_scoped_cached_and_published_text_only(client, tmp_path):
    url, initial = _new_prd(client)
    other, _ = _new_prd(client, "其他规则")
    endpoint = url + "/images?library_id=1"
    _make_png(tmp_path / "shot.png")
    files = dict(file=("shot.png", (tmp_path / "shot.png").read_bytes(), "image/png"))
    assert client.post(endpoint, files=files, headers={"Authorization": "Bearer invalid"}).status_code == 401
    assert client.post(endpoint, files={"file": ("file.png", b"<svg/>", "image/png")}).status_code == 422
    assert client.post(endpoint, files={"file": ("file.png", bytes(5*1024**2+1), "image/png")}).status_code == 413
    image = client.post(endpoint, files=files)
    assert image.status_code == 201, image.text
    ref = image.json()["url"]
    assert ref.startswith(url + "/images/") and ref.endswith("?library_id=1")
    req = client.get(ref)
    assert req.status_code == 200 and req.headers["content-type"] == "image/png"
    assert Image.open(BytesIO(req.content)).size == (64, 48)
    assert req.headers["x-content-type-options"] == "nosniff" and "no-store" in req.headers["cache-control"]
    assert client.get(ref, headers={"Authorization": ""}).status_code == 401
    assert client.get(ref.replace(url, other)).status_code == 404
    assert client.get(ref.replace("library_id=1", "library_id=2")).status_code == 404
    body = f"## 退款\n到账次日可查\n\n![退款界面]({ref})"
    assert client.put(other, json={"current_prd": body}).status_code == 422
    for bad in (ref.replace(url, other), ref + "&token=wrong", "blob:test", "data:image/png;base64,AAAA"):
        assert client.put(url, json={"current_prd": f"![注]({bad})"}).status_code == 422
    res = client.put(url, json=dict(current_prd=body, expected_updated_at=initial["updated_at"]))
    assert res.status_code == 200 and res.json()["current_prd"] == body
    assert res.json()["promoted_source"] is None
    promoted = client.post(url + "/promote", json={"folder": "退款", "team_confirmed": True,
                                                   "expected_updated_at": res.json()["updated_at"]}).json()
    assert promoted["feature"]["promoted_source"]["content_current"]
    with SessionLocal() as db:
        rows = db.query(EnterprisePassage).filter_by(source_id=promoted["source"]["id"]).all()
        text = "\n".join(row.text for row in rows)
        assert "【配图说明：退款界面】" in text and "/api/" not in text and "![" not in text
    edited = client.put(url, json={"current_prd": "更改规则"}).json()
    assert not edited["promoted_source"]["content_current"]
    assert client.get(ref).status_code == 200  # still referenced in history
    assert client.delete(url).status_code == 200
    assert client.get(ref).status_code == 404


def test_prd_draft_image_access_permissions_and_expiry(client, tmp_path):
    from datetime import timedelta
    from app.models import FeaturePrdImage, Profile

    url, _ = _new_prd(client)
    endpoint = url + "/images"
    _make_png(tmp_path / "shot.png")
    files = {"file": ("shot.png", (tmp_path / "shot.png").read_bytes(), "image/png")}
    ref, abandoned = [client.post(endpoint, files=files).json()["url"] for _ in range(2)]
    with SessionLocal() as db:
        member = User(username="feat_member", role="member", password_hash="unused")
        add_tester(db, member)
        db.commit()
        member_id = member.id
        auth = {"Authorization": "Bearer " + create_token(member)}
    md = f"![退款明细]({ref})"
    assert client.get(ref, headers=auth).status_code == 404
    assert client.put(url, json={"current_prd": md}, headers=auth).status_code == 422
    assert client.put(url, json={"current_prd": md}).status_code == 200
    assert client.get(ref, headers=auth).status_code == 200
    with SessionLocal() as db:
        db.merge(Profile(user_id=member_id, jobs=["PM"]))
        db.query(FeaturePrdImage).filter_by(feature_id=int(url.split("/")[-1])).update(
            {FeaturePrdImage.created_at: datetime.now(timezone.utc) - timedelta(days=2)}
        )
        db.commit()
    assert client.get(ref, headers=auth).status_code == 403
    assert client.post(endpoint, files=files, headers=auth).status_code == 403
    assert client.get(url + "/revisions", headers=auth).status_code == 403
    assert client.post(endpoint, files=files).status_code == 201
    assert client.get(ref).status_code == 200
    assert client.get(abandoned).status_code == 404
    assert client.put(url, json={"current_prd": f"![未保存]({abandoned})"}).status_code == 422
    assert client.get(url).json()["current_prd"] == md
    assert len(client.get(url + "/revisions").json()["items"]) == 1


def test_prd_files_are_separate_from_scope_and_reopen_archive(client, tmp_path):
    scope = {"product": "会员卡", "module_name": "次卡"}
    url = FEAT + "/files"
    first = client.post(url, json={**scope, "name": "次卡"}).json()
    second = client.post(url, json={**scope, "name": "退款规则"}).json()
    assert first["id"] != second["id"]
    assert client.post(FEAT + "/ensure-scope", json=scope).json()["id"] not in (first["id"], second["id"])
    assert client.post(url, json={**scope, "name": "   "}).status_code == 422
    _make_png(tmp_path / "flow.png")
    original = "# 退款\n\n![流程](./flow.png)"
    with SessionLocal() as db:
        doc = ArchiveDocument(library_id=1, source_key="example:prd-file", title="退款",
                              local_path=str(tmp_path / "doc.md"), body_text=original,
                              imported_at=datetime.now(timezone.utc))
        db.add(doc)
        db.commit()
        doc_id = doc.id
    params = {**scope, "name": "退款", "archive_id": doc_id}
    copy = client.post(url, json=params).json()
    assert copy["id"] not in (first["id"], second["id"])
    assert copy["current_prd"].startswith("# 退款\n\n![流程](/api/enterprise/features/")
    assert client.get(copy["current_prd"].split("](")[1][:-1]).status_code == 200
    response = client.put(f'{FEAT}/{copy["id"]}', json={"current_prd": "修订", "expected_updated_at":copy["updated_at"]})
    assert response.status_code == 200
    again = client.post(url, json=params).json()
    assert again["id"] == copy["id"] and again["current_prd"] == "修订"
    assert client.get(f'{ARCHIVE}/{doc_id}').json()["body_text"] == original
    assert {a['id'] for a in client.get(url, params=scope).json()['items']} == {first['id'],second['id'],copy['id']}


def test_product_author_can_write_only_own_prd_files(client, tmp_path):
    from app.models import Profile
    with SessionLocal() as db:
        member = User(username="feat_member", role="member", password_hash="unused")
        db.add(member)
        db.flush()
        db.add(Profile(user_id=member.id, jobs=["PM"]))
        db.commit()
        auth = {"Authorization": "Bearer " + create_token(member)}
        uid = member.id
    params = {"product":"会员卡", "name":"退卡"}
    url = FEAT + "/files"
    other = client.post(url, json=params).json()
    assert client.get(f'{FEAT}/{other["id"]}', headers=auth).status_code == 403
    assert client.post(url, json={**params,"archive_id":123}, headers=auth).status_code == 403
    assert client.post(url, json={**params,"library_id":99}, headers=auth).status_code == 403
    options = FEAT + "/file-options"
    assert client.get(options + "?library_id=99", headers=auth).status_code == 403
    catalog = client.get(options, headers=auth).json()
    assert set(catalog) == {"product_groups", "product_modules"}
    assert "会员卡" in catalog["product_groups"]["标准产品"]
    assert "次卡" in catalog["product_modules"]["会员卡"]
    assert client.post(url, json={**params, "module_name":"目录外模块"}, headers=auth).status_code == 422
    assert client.post(url, json={**params, "product":"随意输入产品"}, headers=auth).status_code == 422
    own = client.post(url, json=params, headers=auth).json()
    path = f'{FEAT}/{own["id"]}'
    assert [r['id'] for r in client.get(url, headers=auth).json()['items']] == [own['id']]
    assert client.get(FEAT + "/tree", headers=auth).status_code == 403
    assert client.post(path+"/promote", json={"folder":"PRD","team_confirmed":True}, headers=auth).status_code == 403
    assert client.put(path, json={"status":"verified"}, headers=auth).status_code == 403
    _make_png(tmp_path / "shot.png")
    files = {"file": ("shot.png", (tmp_path / "shot.png").read_bytes(), "image/png")}
    ref = client.post(path+"/images", files=files, headers=auth).json()["url"]
    body = {"current_prd": f"![截图]({ref})", "expected_updated_at":own["updated_at"]}
    result = client.put(path, json=body, headers=auth).json()
    assert result["current_prd"] == body["current_prd"] and not result.get("suggested_docs")
    assert client.put(path, json=body, headers=auth).status_code == 409
    assert client.get(ref, headers=auth).status_code == 200
    assert client.get(path+"/revisions", headers=auth).json()["items"]
    with SessionLocal() as db:
        db.get(Profile, uid).jobs = ["BA"]
        db.commit()
    assert client.get(path, headers=auth).status_code == 403
    assert client.get(options, headers=auth).status_code == 403
    assert client.post(url, json=params, headers=auth).status_code == 403


def test_prd_templates_default_render_settings_and_permissions(client):
    from app.models import Profile
    path = FEAT + "/templates"
    files = FEAT + "/files"
    params = {"product":"会员卡", "module_name":"次卡", "name":"转赠", "version":"V2.1"}
    settings = client.get(path).json()
    assert settings["default_id"] == "header-202701"
    assert settings["items"][0]["name"] == "202701抬头样式"
    doc = client.post(files, json=params).json()
    body = doc["current_prd"]
    assert body.startswith("# 转赠") and "会员卡V2.1" in body
    for text in ("文档信息", "产品评审通过日期", "技术评审通过日期", "禅道迭代链接", "修订信息", "文档创建"):
        assert text in body
    from zoneinfo import ZoneInfo
    assert "{{" not in body and datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat() in body
    assert client.post(files, json={**params,"template_id":""}).json()["current_prd"] == ""
    assert client.post(files, json={**params,"template_id":"deleted"}).status_code == 422
    with SessionLocal() as db:
        author = User(username="template_writer", display_name="产品甲", role="member", password_hash="unused")
        db.add(author)
        db.flush()
        db.add(Profile(user_id=author.id, jobs=["PM"]))
        db.commit()
        auth = {"Authorization":"Bearer "+create_token(author)}
    custom = {"id":"intro","name":"功能介绍","body":"# {{文档标题}}\n\n{{产品}} / {{模块}} / {{创建人}}"}
    change = {"revision":settings["revision"], "items":[custom], "default_id":"intro"}
    assert client.put(path, json=change, headers=auth).status_code == 403
    assert client.put(path, json={**change,"items":[custom,custom]}).status_code == 422
    assert client.put(path, json={**change,"default_id":"missing"}).status_code == 422
    assert client.put(path, json=change).status_code == 200
    assert client.put(path, json=change).status_code == 409
    assert client.get(path,headers=auth).json()["default_id"] == "intro"
    own = client.post(files, json=params, headers=auth).json()
    assert own["current_prd"] == "# 转赠\n\n会员卡 / 次卡 / 产品甲"
    select = {**params, "template_id":"header-202701"}
    assert client.post(f'{FEAT}/{doc["id"]}/template',json=select,headers=auth).status_code == 403
    rendered = client.post(f'{FEAT}/{own["id"]}/template',json=select,headers=auth).json()
    assert "修订信息" in rendered["body"]
    assert client.get(f'{FEAT}/{own["id"]}', headers=auth).json()["current_prd"] == own["current_prd"]
    change.update(revision=client.get(path).json()["revision"], items=[], default_id="")
    assert client.put(path,json=change).status_code == 200
    assert client.post(files,json=params).json()["current_prd"] == ""
    assert client.get(f'{FEAT}/{doc["id"]}').json()["current_prd"] == body
    assert client.put(path,json={**change,"default_id":"header-202701","revision":change["revision"]+1}).status_code == 200
