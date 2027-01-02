"""产品 → 模块 → 功能点 当前态 PRD 澄清工作区服务。

核心定位：
- 复用用例库现有的「产品 → 模块」目录树，在其下挂载「功能点（FeatureSpec）」；
- 每个功能点维护一份唯一的「现行 PRD 口径（current_prd）」，并挂载多份底层历史归档文档（语雀/飞书）、关联禅道需求（2025/2026 SR·UR）与测试用例；
- 支持一键基于关联文档（自动按真实时间先后、自动注入部分废弃批注与图片解析补充）由 AI 合成「现行 PRD 初稿」；
- 人工定稿后，管理员可一键将功能点现行口径同步至顶层权威企业知识库（enterprise_sources），进入向量库供小卡与产品助手自动查证。
"""
from __future__ import annotations

import logging
from collections import defaultdict
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import Text, desc, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, defer

from ..models.knowledge import PrdFile

from ..ai_platform import gateway
from ..ai_platform.spaces import bind as bind_space
from ..domain.product_catalog import (
    OFFICIAL_PRODUCT_CATALOG,
    OFFICIAL_PRODUCT_MODULES,
    PRODUCT_CATEGORY,
    canonical_product,
    search_terms_for_module,
    search_terms_for_product,
)
from ..models import (
    ArchiveDocument,
    EnterpriseSource,
    FeaturePrdImage,
    FeatureSpec,
    FeatureSpecDocument,
    Library,
    Module,
    TestCase,
    UserRequirement,
)
from . import enterprise as ek, feature_prd, figma, llm, object_storage, prd_publication
from ..domain.errors import SourceError
from .archive_knowledge import STATUS_LABELS as ARCHIVE_STATUS_LABELS
from .audit import record

log = logging.getLogger(__name__)

FEATURE_STATUSES = ("draft", "verified", "deprecated")
FEATURE_STATUS_LABELS = {
    "draft": "待澄清",
    "verified": "现行有效",
    "deprecated": "已废弃",
}
DOC_RELATIONS = ("primary", "reference", "supplement")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _brief(f: FeatureSpec, doc_count: int = 0) -> dict:
    return {
        "id": f.id,
        "library_id": f.library_id,
        "module_id": f.module_id,
        "product": f.product,
        "module_name": f.module_name,
        "name": f.name,
        "project": f.project,
        "version": f.version,
        "status": f.status,
        "status_label": FEATURE_STATUS_LABELS.get(f.status, f.status),
        "summary": f.summary,
        "has_prd": bool((f.current_prd or "").strip()),
        "prd_chars": len(f.current_prd or ""),
        "promoted_source_id": f.promoted_source_id,
        "doc_count": doc_count,
        "updated_by": f.updated_by,
        "updated_at": f.updated_at.isoformat() if f.updated_at else None,
    }


def feature_tree(db: Session, library_id: int) -> dict:
    """构建左侧统一导航树：以研发大盘统一主字典为骨架（标准产品 / 定制分组），融合用例库模块、自动识别功能点与文档计数。"""
    mods = (
        db.query(Module)
        .filter_by(library_id=library_id)
        .order_by(Module.sort, Module.id)
        .all()
    )
    by_parent: dict[int | None, list[Module]] = defaultdict(list)
    for m in mods:
        by_parent[m.parent_id].append(m)

    features = (
        db.query(FeatureSpec)
        .filter_by(library_id=library_id)
        .filter(~FeatureSpec.id.in_(db.query(PrdFile.feature_id)))
        .order_by(FeatureSpec.product, FeatureSpec.module_name, FeatureSpec.id)
        .all()
    )
    doc_counts: dict[int, int] = defaultdict(int)
    if features:
        fids = [f.id for f in features]
        for (fid,) in db.query(FeatureSpecDocument.feature_id).filter(FeatureSpecDocument.feature_id.in_(fids)).all():
            doc_counts[fid] += 1

    # Count non-release-log, non-deprecated archive docs per canonical product & module (multi-module aware)
    prod_doc_counts: dict[str, int] = defaultdict(int)
    mod_doc_counts: dict[tuple[str, str], int] = defaultdict(int)
    arch_rows = (
        db.query(
            ArchiveDocument.product,
            ArchiveDocument.module_name,
            ArchiveDocument.module_names,
            ArchiveDocument.project,
        )
        .filter(
            ArchiveDocument.library_id == library_id,
            ArchiveDocument.is_release_log.is_(False),
            ArchiveDocument.status != "deprecated",
        )
        .all()
    )
    for ap, amod, amods, aproj in arch_rows:
        seen_p: set[str] = set()
        doc_mods: list[str] = []
        for item in (amods or []):
            s = str(item or "").strip()
            if s and s not in doc_mods:
                doc_mods.append(s)
        if amod and amod.strip() and amod.strip() not in doc_mods:
            doc_mods.insert(0, amod.strip())
        if ap:
            cp = canonical_product(ap)
            prod_doc_counts[cp] += 1
            seen_p.add(cp)
            for m in doc_mods:
                mod_doc_counts[(cp, m)] += 1
        if aproj:
            cj = canonical_product(aproj)
            if cj not in seen_p:
                prod_doc_counts[cj] += 1
                for m in doc_mods:
                    mod_doc_counts[(cj, m)] += 1

    prod_nodes: dict[str, dict] = {}

    def ensure_product(name: str, category: str = "", module_id: int | None = None) -> dict:
        canon = canonical_product(name) or "未归类产品"
        node = prod_nodes.get(canon)
        if node is None:
            node = {
                "product": canon,
                "category": category or PRODUCT_CATEGORY.get(canon, "其他"),
                "module_id": module_id,
                "modules": {},
                "direct_features": [],
                "feature_count": 0,
                "verified_count": 0,
                "doc_count": prod_doc_counts.get(canon, 0),
                "has_prd": False,
                "spec_id": None,
            }
            prod_nodes[canon] = node
        elif module_id and not node["module_id"]:
            node["module_id"] = module_id
        return node

    def ensure_module(prod_node: dict, mod_name: str, module_id: int | None = None) -> dict:
        key = mod_name.strip()
        mnode = prod_node["modules"].get(key)
        if mnode is None:
            mnode = {
                "module_name": key,
                "module_id": module_id,
                "doc_count": mod_doc_counts.get((prod_node["product"], key), 0),
                "has_prd": False,
                "spec_id": None,
                "features": [],
            }
            prod_node["modules"][key] = mnode
        elif module_id and not mnode["module_id"]:
            mnode["module_id"] = module_id
        return mnode

    # 1. Seed Official R&D Dashboard Product Master Dictionary + Official Zentao Modules
    for name, cat, _ in OFFICIAL_PRODUCT_CATALOG:
        pnode = ensure_product(name, category=cat)
        for mname in OFFICIAL_PRODUCT_MODULES.get(name, ()):
            ensure_module(pnode, mname)

    # 2. Merge existing Case Library Module tree via canonical_product alias mapping
    for root in by_parent.get(None, []):
        pnode = ensure_product(root.name, module_id=root.id)
        for child in by_parent.get(root.id, []):
            ensure_module(pnode, child.name, child.id)

    for product, module in (db.query(FeatureSpec.product, FeatureSpec.module_name)
                            .join(PrdFile).filter(FeatureSpec.library_id == library_id).distinct()):
        node = ensure_product(product)
        if module:
            ensure_module(node, module)

    # 3. Mount FeatureSpecs (module-level or product-level PRD specs)
    for f in features:
        pnode = ensure_product(f.product)
        item = _brief(f, doc_counts.get(f.id, 0))
        pnode["feature_count"] += 1
        if f.status == "verified":
            pnode["verified_count"] += 1
        if (f.module_name or "").strip():
            mnode = ensure_module(pnode, f.module_name, f.module_id)
            mnode["features"].append(item)
            if item["has_prd"] or item["promoted_source_id"]:
                mnode["has_prd"] = True
            if not mnode["spec_id"] or f.name == mnode["module_name"]:
                mnode["spec_id"] = f.id
        else:
            pnode["direct_features"].append(item)
            if item["has_prd"] or item["promoted_source_id"]:
                pnode["has_prd"] = True
            if not pnode["spec_id"] or f.name == pnode["product"]:
                pnode["spec_id"] = f.id

    products_out = []
    for pnode in prod_nodes.values():
        official_order = {m: i for i, m in enumerate(OFFICIAL_PRODUCT_MODULES.get(pnode["product"], ()))}
        modules_list = list(pnode["modules"].values())
        modules_list.sort(key=lambda m: (official_order.get(m["module_name"], 999), -m["doc_count"], m["module_name"]))
        products_out.append({
            "product": pnode["product"],
            "category": pnode["category"],
            "module_id": pnode["module_id"],
            "feature_count": pnode["feature_count"],
            "verified_count": pnode["verified_count"],
            "doc_count": pnode["doc_count"],
            "has_prd": pnode["has_prd"],
            "spec_id": pnode["spec_id"],
            "direct_features": pnode["direct_features"],
            "modules": modules_list,
        })

    # Order within each category: products with docs/modules first
    cat_order = {"标准产品": 0, "定制": 1, "其他": 2}
    products_out.sort(
        key=lambda x: (
            cat_order.get(x["category"], 9),
            0 if (x["doc_count"] > 0 or len(x["modules"]) > 0 or x["feature_count"] > 0) else 1,
            -x["doc_count"],
            -len(x["modules"]),
            x["product"],
        )
    )

    archive_total = db.query(ArchiveDocument).filter_by(library_id=library_id).count()
    return {
        "products": products_out,
        "feature_total": len(features),
        "verified_total": sum(1 for f in features if f.status == "verified"),
        "archive_total": archive_total,
    }


def list_features(
    db: Session,
    *,
    library_id: int = 1,
    product: str = "",
    module_name: str = "",
    status: str = "",
    q: str = "",
) -> dict:
    query = db.query(FeatureSpec).filter_by(library_id=library_id)
    query = query.filter(~FeatureSpec.id.in_(db.query(PrdFile.feature_id)))
    if product:
        terms = search_terms_for_product(product)
        query = query.filter(FeatureSpec.product.in_(terms))
    if module_name:
        query = query.filter(FeatureSpec.module_name == module_name)
    if status:
        query = query.filter(FeatureSpec.status == status)
    if q.strip():
        pat = f"%{q.strip()}%"
        query = query.filter(
            or_(
                FeatureSpec.name.ilike(pat),
                FeatureSpec.product.ilike(pat),
                FeatureSpec.module_name.ilike(pat),
                FeatureSpec.summary.ilike(pat),
                FeatureSpec.current_prd.ilike(pat),
            )
        )
    rows = query.order_by(desc(FeatureSpec.updated_at), desc(FeatureSpec.id)).all()
    fids = [r.id for r in rows]
    counts: dict[int, int] = defaultdict(int)
    if fids:
        for (fid,) in db.query(FeatureSpecDocument.feature_id).filter(FeatureSpecDocument.feature_id.in_(fids)).all():
            counts[fid] += 1
    return {"items": [_brief(r, counts.get(r.id, 0)) for r in rows], "total": len(rows)}


def list_files(db, library_id, product="", module_name="", owner_id=None):
    query = (db.query(FeatureSpec.id, FeatureSpec.name, FeatureSpec.product, FeatureSpec.module_name,
                      FeatureSpec.status, FeatureSpec.updated_at, PrdFile.archive_id)
             .join(PrdFile).filter(FeatureSpec.library_id == library_id))
    if owner_id is not None:
        query = query.filter(PrdFile.owner_id == owner_id)
    if product:
        query = query.filter(FeatureSpec.product == product)
    if module_name:
        query = query.filter(FeatureSpec.module_name == module_name)
    return {"items": [row._asdict() for row in query.order_by(FeatureSpec.updated_at.desc(), FeatureSpec.id.desc())]}


def create_feature(
    db: Session,
    *,
    library_id: int,
    actor: str,
    product: str,
    name: str,
    module_name: str = "",
    module_id: int | None = None,
    project: str = "",
    version: str = "",
    status: str = "draft",
    summary: str = "",
    current_prd: str = "",
    clarification_notes: str = "",
    doc_ids: list[int] | None = None,
    file_owner_id: int | None = None,
    archive_id: int | None = None,
    author_only: bool = False,
) -> dict:
    if not db.get(Library, library_id):
        raise HTTPException(404, "资料库不存在")
    if status not in FEATURE_STATUSES:
        raise HTTPException(422, "不支持的功能点状态")
    if not name.strip() or not product.strip():
        raise HTTPException(422, "请填写产品和文档标题")
    if archive_id is not None:
        doc = db.query(ArchiveDocument).filter_by(library_id=library_id, id=archive_id).first()
        if not doc:
            raise HTTPException(404, "归档文档不存在")
        existing = db.query(PrdFile).filter_by(archive_id=archive_id).first()
        if existing:
            return get_feature_detail(db, library_id, existing.feature_id)
        project = doc.project or project
        doc_ids = [archive_id]
    now = _utc_now()
    feat = FeatureSpec(
        library_id=library_id,
        module_id=module_id,
        product=product.strip()[:128],
        module_name=module_name.strip()[:128],
        name=name.strip()[:256],
        project=project.strip()[:128],
        version=version.strip()[:64],
        status=status,
        summary=summary.strip()[:500],
        current_prd="",
        clarification_notes=(clarification_notes or "").replace("\x00", ""),
        updated_by=actor,
        created_at=now,
        updated_at=now,
    )
    db.add(feat)
    db.flush()
    if file_owner_id is not None:
        db.add(PrdFile(feature_id=feat.id, owner_id=file_owner_id, archive_id=archive_id))
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
            existing = archive_id and db.query(PrdFile).filter_by(archive_id=archive_id).first()
            if not existing:
                raise
            return get_feature_detail(db, library_id, existing.feature_id)
        if archive_id is not None:
            current_prd = feature_prd.copy_archive_body(db, feat, doc, actor, now)
    feature_prd.set_body(db, feat, current_prd or "", actor, now)
    if doc_ids:
        valid_ids = {
            doc_id
            for (doc_id,) in db.query(ArchiveDocument.id)
            .filter(ArchiveDocument.library_id == library_id, ArchiveDocument.id.in_(doc_ids))
            .all()
        }
        for did in dict.fromkeys(doc_ids):
            if did in valid_ids:
                db.add(FeatureSpecDocument(
                    feature_id=feat.id, archive_doc_id=did, relation="reference",
                    note="", added_by=actor, added_at=now,
                ))
    record(db, actor, "新建功能点PRD", f"{feat.product}/{feat.module_name or '-'}/{feat.name}", f"#{feat.id}")
    db.commit()
    return get_feature_detail(db, library_id, feat.id, author_only=author_only)


def _doc_card(doc: ArchiveDocument, link: FeatureSpecDocument | None = None) -> dict:
    return {
        "id": doc.id,
        "title": doc.title,
        "source_type": doc.source_type,
        "repo": doc.repo,
        "doc_type": doc.doc_type,
        "folder_path": doc.folder_path,
        "product": doc.product,
        "project": doc.project,
        "url": doc.url,
        "status": doc.status,
        "status_label": ARCHIVE_STATUS_LABELS.get(doc.status, doc.status),
        "deprecation_note": doc.deprecation_note,
        "has_image_notes": bool(doc.image_notes),
        "doc_updated_at": doc.doc_updated_at.isoformat() if doc.doc_updated_at else None,
        "excerpt": doc.excerpt,
        "char_count": doc.char_count,
        "linked_stories": doc.linked_stories or [],
        "relation": link.relation if link else "",
        "relation_note": link.note if link else "",
    }


def get_feature_detail(db: Session, library_id: int, feature_id: int, *, author_only=False) -> dict:
    feat = db.query(FeatureSpec).filter_by(library_id=library_id, id=feature_id).first()
    if not feat:
        raise HTTPException(404, "找不到该功能点")

    designs = feature_prd.designs(db, library_id, feature_id, feat.current_prd)
    review_publication = prd_publication.summary(db, feat)
    if author_only:
        return {**_brief(feat), "review_publication": review_publication, "designs": designs, "is_file": True, "current_prd": feat.current_prd, "clarification_notes": feat.clarification_notes,
                "docs": [], "suggested_docs": [], "cases": [], "stories": []}

    # 1. Bound archive documents
    bound_rows = (
        db.query(FeatureSpecDocument, ArchiveDocument)
        .join(ArchiveDocument, ArchiveDocument.id == FeatureSpecDocument.archive_doc_id)
        .options(defer(ArchiveDocument.body_text))
        .filter(FeatureSpecDocument.feature_id == feat.id)
        .all()
    )
    bound_rows.sort(
        key=lambda pair: (
            0 if pair[1].status == "verified" else 1,
            -(pair[1].doc_updated_at.timestamp() if pair[1].doc_updated_at else 0.0),
            -pair[1].id,
        )
    )
    bound_ids = {doc.id for _, doc in bound_rows}
    docs = [_doc_card(doc, link) for link, doc in bound_rows]

    # 2. Smart candidate suggestions (unlinked archive docs matching feature name / module / product)
    terms = [t for t in (feat.name, feat.module_name) if t and len(t) >= 2]
    sug_query = (
        db.query(ArchiveDocument)
        .options(defer(ArchiveDocument.body_text))
        .filter(
            ArchiveDocument.library_id == library_id,
            ArchiveDocument.is_release_log.is_(False),
            ArchiveDocument.status != "deprecated",
        )
    )
    if bound_ids:
        sug_query = sug_query.filter(ArchiveDocument.id.notin_(bound_ids))
    if terms:
        conds = [ArchiveDocument.title.ilike(f"%{t}%") for t in terms] + [
            ArchiveDocument.folder_path.ilike(f"%{t}%") for t in terms
        ]
        sug_query = sug_query.filter(or_(*conds))
    elif feat.product:
        sug_query = sug_query.filter(
            or_(ArchiveDocument.product.ilike(f"%{feat.product}%"), ArchiveDocument.title.ilike(f"%{feat.product}%"))
        )
    suggested_rows = sug_query.order_by(desc(ArchiveDocument.doc_updated_at), desc(ArchiveDocument.id)).limit(8).all()
    suggested_docs = [_doc_card(d) for d in suggested_rows]

    # 3. Related Zentao requirements (2025/2026 SR & UR)
    story_map: dict[str, dict] = {}
    for _, doc in bound_rows:
        for s in doc.linked_stories or []:
            sid = str(s.get("id") or "")
            if sid and sid not in story_map:
                story_map[sid] = {
                    "external": sid,
                    "title": s.get("title") or "",
                    "kind": "SR",
                    "project": s.get("year") or "",
                    "product": s.get("product") or "",
                    "status": s.get("status") or "",
                    "opened_date": "",
                    "url": s.get("url") or "",
                    "source": "doc_link",
                }
    req_query = (
        db.query(UserRequirement)
        .options(defer(UserRequirement.description), defer(UserRequirement.acceptance))
        .filter(UserRequirement.library_id == library_id)
    )
    if feat.name and len(feat.name) >= 2:
        req_query = req_query.filter(
            or_(
                UserRequirement.title.ilike(f"%{feat.name}%"),
                UserRequirement.executions.ilike(f"%{feat.name}%"),
            )
        )
    elif feat.product:
        req_query = req_query.filter(UserRequirement.product.ilike(f"%{feat.product}%"))
    else:
        req_query = req_query.filter(UserRequirement.external == "__none__")
    keyword_matches = req_query.order_by(desc(UserRequirement.opened_date), desc(UserRequirement.external)).limit(25).all()
    # Same design means a matching file AND node, not the same title, page or product.
    # This is a discovery hint, never a delivery approval or a cross-library binding.
    design_matches = []
    if designs:
        targets = {d["source_url"] for d in designs}
        possible = (db.query(UserRequirement)
                    .options(defer(UserRequirement.description), defer(UserRequirement.acceptance))
                    .filter(UserRequirement.library_id == library_id,
                            UserRequirement.external_links.cast(Text).ilike("%figma.com/%")))
        for req in possible:
            for link in (req.external_links or {}).get("figma") or []:
                try:
                    if isinstance(link, str) and figma.canonical_figma_url(link) in targets:
                        design_matches.append(req)
                        break
                except SourceError:
                    continue
    for ur in keyword_matches + design_matches:
        story_map[ur.external] = {
            "external": ur.external,
            "title": ur.title,
            "kind": (ur.kind or "UR").upper(),
            "project": ur.project,
            "product": ur.product,
            "status": ur.status,
            "opened_date": ur.opened_date or "",
            "url": ur.url,
            "source": "figma" if ur in design_matches else ("doc_link" if ur.external in story_map else "keyword"),
        }
    stories = sorted(story_map.values(), key=lambda x: (x["source"] != "keyword", x["opened_date"], x["external"]),
                     reverse=True)[:30]

    # 4. Related test cases from Case Library
    case_query = db.query(TestCase).filter(
        TestCase.library_id == library_id,
        TestCase.status.notin_(["deprecated", "deleted"]),
    )
    case_conds = []
    if feat.module_id:
        case_conds.append(TestCase.module_id == feat.module_id)
    if feat.name and len(feat.name) >= 2:
        case_conds.append(TestCase.title.ilike(f"%{feat.name}%"))
    if feat.product and feat.module_name:
        case_conds.append((TestCase.product == feat.product) & (TestCase.module_name == feat.module_name))
    if case_conds:
        cases_rows = case_query.filter(or_(*case_conds)).order_by(desc(TestCase.id)).limit(30).all()
    else:
        cases_rows = []
    cases = [
        {
            "id": c.id,
            "title": c.title,
            "priority": c.priority,
            "status": c.status,
            "product": c.product,
            "module_name": c.module_name,
            "requirement_ids": c.requirement_ids,
        }
        for c in cases_rows
    ]

    promoted_source = None
    if feat.promoted_source_id:
        src = db.get(EnterpriseSource, feat.promoted_source_id)
        if src:
            promoted_source = {
                "id": src.id,
                "title": src.title,
                "folder": src.folder,
                "status": src.status,
                "revision": src.revision,
                "content_current": feature_prd.matches_publication(feat, src),
                "parts": src.parts,
                "allow_ai": src.allow_ai,
                "allow_product": src.allow_product,
            }

    return {
        **_brief(feat, len(docs)),
        "is_file": db.get(PrdFile, feat.id) is not None,
        "current_prd": feat.current_prd or "",
        "designs": designs,
        "clarification_notes": feat.clarification_notes or "",
        "promoted_source": promoted_source,
        "review_publication": review_publication,
        "docs": docs,
        "suggested_docs": suggested_docs,
        "stories": stories,
        "cases": cases,
    }


def update_feature(
    db: Session,
    *,
    library_id: int,
    feature_id: int,
    actor: str,
    name: str | None = None,
    product: str | None = None,
    module_name: str | None = None,
    module_id: int | None = None,
    project: str | None = None,
    version: str | None = None,
    status: str | None = None,
    summary: str | None = None,
    current_prd: str | None = None,
    clarification_notes: str | None = None,
    expected_updated_at: datetime | None = None,
    author_only: bool = False,
) -> dict:
    feat = feature_prd.feature(db, library_id, feature_id, lock=True, expected_updated_at=expected_updated_at)
    if status is not None:
        if status not in FEATURE_STATUSES:
            raise HTTPException(422, "不支持的功能点状态")
        if status == "deprecated" and prd_publication.latest_publication(db, feat.id):
            source = prd_publication.source_for(db, feat)
            if source and source.status == "active":
                ek.revoke(db, source, actor)
                source.reason = "评审版 PRD 已标为废弃"
        feat.status = status
    if name is not None and name.strip():
        feat.name = name.strip()[:256]
    if product is not None and product.strip():
        feat.product = product.strip()[:128]
    if module_name is not None:
        feat.module_name = module_name.strip()[:128]
    if module_id is not None:
        feat.module_id = module_id or None
    if project is not None:
        feat.project = project.strip()[:128]
    if version is not None:
        feat.version = version.strip()[:64]
    if summary is not None:
        feat.summary = summary.strip()[:500]
    now = _utc_now()
    if current_prd is not None:
        feature_prd.set_body(db, feat, current_prd, actor, now)
    if clarification_notes is not None:
        feat.clarification_notes = clarification_notes.replace("\x00", "")
    feat.updated_by = actor
    feat.updated_at = now
    record(db, actor, "更新功能点PRD", f"#{feat.id} · {feat.product}/{feat.name}", f"状态={FEATURE_STATUS_LABELS.get(feat.status, feat.status)}")
    db.commit()
    return get_feature_detail(db, library_id, feat.id, author_only=author_only)


def delete_feature(db: Session, *, library_id: int, feature_id: int, actor: str,
                   expected_updated_at: datetime | None = None) -> dict:
    from .delivery_review import ReviewDocument

    feat = feature_prd.feature(db, library_id, feature_id, lock=True, expected_updated_at=expected_updated_at)
    if db.query(ReviewDocument.review_id).filter_by(feature_id=feature_id).first():
        raise HTTPException(409, "该 PRD 已被研发评审引用，请保留文档及其历史版本")
    label = f"#{feat.id} · {feat.product}/{feat.name}"
    object_storage.delete_rows(db, FeaturePrdImage, FeaturePrdImage.feature_id == feat.id)
    db.delete(feat)
    record(db, actor, "删除功能点PRD", label, "已移除功能点及其文档关联")
    db.commit()
    return {"deleted": feature_id}


def bind_docs(
    db: Session,
    *,
    library_id: int,
    feature_id: int,
    doc_ids: list[int],
    relation: str = "reference",
    note: str = "",
    actor: str = "admin",
    expected_updated_at: datetime | None = None,
) -> dict:
    feat = feature_prd.feature(db, library_id, feature_id, lock=True, expected_updated_at=expected_updated_at)
    if relation not in DOC_RELATIONS:
        raise HTTPException(422, "不支持的文档关联类型")
    valid = {
        did
        for (did,) in db.query(ArchiveDocument.id)
        .filter(ArchiveDocument.library_id == library_id, ArchiveDocument.id.in_(doc_ids))
        .all()
    }
    now = _utc_now()
    added = 0
    for did in dict.fromkeys(doc_ids):
        if did not in valid:
            continue
        existing = db.get(FeatureSpecDocument, (feat.id, did))
        if existing is None:
            db.add(FeatureSpecDocument(
                feature_id=feat.id, archive_doc_id=did, relation=relation,
                note=note.strip()[:300], added_by=actor, added_at=now,
            ))
            added += 1
        else:
            existing.relation = relation
            if note.strip():
                existing.note = note.strip()[:300]
    feat.updated_by = actor
    feat.updated_at = now
    record(db, actor, "功能点关联归档文档", f"#{feat.id} · {feat.name}", f"新增关联 {added} 篇")
    db.commit()
    return get_feature_detail(db, library_id, feat.id)


def unbind_doc(db: Session, *, library_id: int, feature_id: int, doc_id: int, actor: str,
               expected_updated_at: datetime | None = None) -> dict:
    feat = feature_prd.feature(db, library_id, feature_id, lock=True, expected_updated_at=expected_updated_at)
    link = db.get(FeatureSpecDocument, (feat.id, doc_id))
    if link:
        db.delete(link)
        feat.updated_by = actor
        feat.updated_at = _utc_now()
        record(db, actor, "功能点解除文档关联", f"#{feat.id} · {feat.name}", f"移除文档 #{doc_id}")
        db.commit()
    return get_feature_detail(db, library_id, feat.id)


def synthesize_prd(
    db: Session,
    *,
    library_id: int,
    feature_id: int,
    actor: str,
    doc_ids: list[int] | None = None,
    instruction: str = "",
) -> dict:
    """基于功能点关联的历史文档（自动按时间先后排序，注入部分废弃批注与图片解析补充）由 AI 合成当前态 PRD 初稿。"""
    feat = db.query(FeatureSpec).filter_by(library_id=library_id, id=feature_id).first()
    if not feat:
        raise HTTPException(404, "找不到该功能点")

    bound = (
        db.query(ArchiveDocument)
        .join(FeatureSpecDocument, FeatureSpecDocument.archive_doc_id == ArchiveDocument.id)
        .filter(FeatureSpecDocument.feature_id == feat.id)
        .all()
    )
    from .archive_knowledge import retired_origin_ids
    wanted = set(doc_ids or ())
    docs = [d for d in bound if d.status != "deprecated" and (not wanted or d.id in wanted)]
    if not docs:
        raise HTTPException(422, "请先为该功能点关联至少 1 篇未废弃的语雀或飞书文档")

    def check_origins():
        # 合成期间原资料也可能被新版 PRD 取代，发给模型前和返回草稿前都要核实。
        from . import knowledge_acl as acl
        acl.require_model_docs(db, acl.actor(db, actor), FeatureSpec, [feat.id])
        if retired_origin_ids(db, library_id, [d.id for d in docs]):
            raise HTTPException(409, "所选归档已由评审版 PRD 取代，请刷新后重新选择")

    check_origins()

    docs.sort(
        key=lambda d: (
            d.doc_updated_at is None,
            d.doc_updated_at or datetime.max.replace(tzinfo=timezone.utc),
            d.id,
        )
    )
    from .archive_knowledge import combined_notes
    from . import visual_review
    docs = docs[:6]
    per_doc_budget = min(10000, max(3500, 36000 // len(docs)))
    warnings: list[str] = []
    blocks: list[str] = []
    doc_refs: list[dict] = []

    for idx, doc in enumerate(docs, 1):
        updated = doc.doc_updated_at.strftime("%Y-%m-%d %H:%M") if doc.doc_updated_at else "时间未知"
        st_label = ARCHIVE_STATUS_LABELS.get(doc.status, doc.status)
        lines = [
            f"=== [文档{idx}] {doc.title} ===",
            f"真实更新时间: {updated} | 状态: {st_label} | 产品: {doc.product or '-'} | 项目: {doc.project or '标准'}",
        ]
        if doc.status == "partial_deprecated":
            note = doc.deprecation_note or "部分条款已废弃，请结合更新的文档处理"
            lines.append(f"【重要废弃批注 — 严禁把废弃条款写入现行 PRD】{note}")
            warnings.append(f"[文档{idx}]《{doc.title}》为部分废弃，已自动注入废弃批注")
        elif doc.status == "deprecated":
            lines.append(f"【警告：该文档已废弃，仅作历史背景对照】{doc.deprecation_note or ''}")
            warnings.append(f"[文档{idx}]《{doc.title}》已标记废弃")

        body, truncated = visual_review.prompt_excerpt((doc.body_text or "").strip(), combined_notes(db, doc), per_doc_budget)
        if truncated:
            body += "\n[...正文或配图内容已截断...]"
            warnings.append(f"[文档{idx}]《{doc.title}》超过 {per_doc_budget} 字已截断")
        blocks.append("\n".join(lines) + "\n\n" + body)
        doc_refs.append({"index": idx, "id": doc.id, "title": doc.title, "doc_updated_at": updated, "status": doc.status})

    system_prompt = (
        "你是 AnTank 资深产品架构师。你需要根据按真实更新时间从早到晚排列的多篇关联历史文档，"
        "为指定功能点梳理一份清晰、可验收的「当前态现行 PRD 口径」Markdown 初稿。\n"
        "硬性原则：\n"
        "1. 严格以提供的文档为依据，每条核心规则后用 [文档N] 标明出处，严禁编造；\n"
        "2. 出现口径演进时，以更新时间更晚或标为「现行有效」的文档为准，并简注被替代的旧口径；\n"
        "3. 严格遵守【重要废弃批注】，不得把已废弃规则写入现行口径；\n"
        "4. 若文档间仍有未决冲突或缺失边界，单列在「待澄清项」小节，供产品/测试人工拍板。"
    )
    user_prompt = (
        f"目标功能点：{feat.product} / {feat.module_name or '通用模块'} / {feat.name}"
        f"（适用范围：{feat.project or '标准产品'}，版本：{feat.version or '当前态'}）\n"
        "请按以下结构输出 Markdown：\n"
        "## 1. 功能定位与适用范围\n"
        "## 2. 核心业务流程与状态流转\n"
        "## 3. 关键业务规则与边界条件（含数值、时间、权限口径）\n"
        "## 4. 客户定制例外（如有）\n"
        "## 5. 待人工澄清与确认项\n"
    )
    if instruction.strip():
        user_prompt += f"\n用户补充要求：{instruction.strip()}\n"
    if (feat.current_prd or "").strip():
        current, _ = visual_review.prompt_excerpt(feature_prd.for_ai(feat.current_prd), visual_review.notes(db, feat), 3000)
        user_prompt += f"\n当前已有现行口径供参考增量更新：\n{current}\n"
    user_prompt += "\n" + "\n\n".join(blocks)

    from ..ai_platform.activity_sources import archive_pin, details, editor_pin
    pins = [archive_pin(d) for d in docs]
    prior = editor_pin(feat, prior=True) if (feat.current_prd or "").strip() else None
    if prior:
        pins.append(prior)
    record(db, actor, "AI合成功能点现行PRD", f"#{feat.id} · {feat.name}", f"基于 {len(docs)} 篇文档")
    db.commit()  # release DB transaction before calling LLM

    client = llm.scene_client(llm.chat_client(), "kasiqa.analyze")
    if client is None:
        raise HTTPException(503, "当前未配置可用对话模型，请先在「平台管理 → 模型设置」检查配置")

    trace = f"feat-syn-{feat.id}-{uuid4().hex[:8]}"
    try:
        from ..ai_platform.data_safety import local_only
        with local_only(), gateway.track(actor, trace):
            resp = gateway.complete(
                client,
                "kasiqa.analyze",
                citations=pins,
                temperature=0.1,
                max_tokens=2400,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            )
        draft = (resp.choices[0].message.content or "").strip()
    except Exception as exc:
        log.warning("Feature PRD synthesis failed: %s", exc)
        raise HTTPException(502, f"AI 合成失败：{exc}") from None

    check_origins()
    result = {"draft_prd": draft, "docs": doc_refs, "warnings": warnings}
    if prior:
        visible = details(db, actor, "kasiqa.analyze", [prior])["sources"]
        if visible:
            result["prior_prd"] = visible[0]
    return result


def promote_feature(
    db: Session,
    *,
    library_id: int,
    feature_id: int,
    actor: str,
    folder: str,
    version: str = "",
    domain: str = "",
    allow_ai: bool = True,
    allow_product: bool = False,
    team_confirmed: bool = False,
    expected_source_revision: int | None = None,
    expected_updated_at: datetime | None = None,
) -> dict:
    """将功能点已澄清的现行 PRD 同步至顶层权威企业知识库（进入向量库供小卡与产品助手查证）。"""
    if not team_confirmed:
        raise HTTPException(422, "需确认该功能点现行 PRD 口径已核验，可进入团队权威知识库")
    if allow_product and not allow_ai:
        raise HTTPException(422, "产品助手引用需同时允许模型使用")
    if not (folder or "").strip():
        raise HTTPException(422, "请填写权威知识库目录名称")
    feat = feature_prd.feature(db, library_id, feature_id, lock=True, expected_updated_at=expected_updated_at)
    if feat.status == "deprecated":
        raise HTTPException(409, "已废弃功能点不能同步至权威知识库")
    pub = prd_publication.latest_publication(db, feat.id)
    source = prd_publication.source_for(db, feat)
    if pub:
        if source and source.status == "active" and source.allow_ai:
            raise HTTPException(409, "该 PRD 由产品评审自动发布，请提交新版本评审")
        # 评审发布不会修改工作稿时间，恢复授权需单独核对管理员打开弹窗时的知识修订号。
        if not source or source.revision != expected_source_revision:
            raise HTTPException(409, "评审版或引用授权已变更，请刷新页面后重新核对")
        result = prd_publication.restore(db, feat, pub, source, actor, allow_ai, allow_product)
    else:
        if not (feat.current_prd or "").strip():
            raise HTTPException(422, "功能点现行 PRD 正文为空，请先编写或由 AI 合成并保存")
        source, result = _manual_sync(db, feat, source, actor, folder, version, domain, allow_ai, allow_product)
    db.commit()
    return {
        "result": result,
        "feature": get_feature_detail(db, library_id, feat.id),
        "source": {
            "id": source.id, "title": source.title, "status": source.status,
            "revision": source.revision, "parts": source.parts,
            "allow_ai": source.allow_ai, "allow_product": source.allow_product, "folder": source.folder,
        },
    }


def _manual_sync(db, feat, source, actor, folder, version, domain, allow_ai, allow_product):
    library_id = feat.library_id
    canonical = prd_publication.canonical(feat)
    if source is None:
        source = EnterpriseSource(
            library_id=library_id,
            source="yuque",
            url=canonical,
            folder=folder.strip()[:128],
            product=feat.product[:128],
            module=feat.module_name[:128],
            project=feat.project[:128],
            version=(version or feat.version).strip()[:128],
            domain=domain.strip()[:128],
            knowledge_type="PRD",
            allow_ai=allow_ai,
            allow_product=allow_product,
            status="pending",
            updated_by=actor,
            checked_at=_utc_now(),
        )
    else:
        source.folder = folder.strip()[:128]
        source.product = feat.product[:128]
        source.module = feat.module_name[:128]
        source.project = feat.project[:128]
        source.version = (version or feat.version).strip()[:128]
        source.domain = domain.strip()[:128]
        source.knowledge_type = "PRD"
        source.allow_ai = allow_ai
        source.allow_product = allow_product

    source.space_id = bind_space(db, library_id).id
    full_title, body = feature_prd.publication(feat)
    from . import design_graph
    result = ek.promote_text(db, source, full_title, body, actor,
                             refresh=design_graph.feature_changes(db, feat, source))
    design_graph.publish_feature(db, feat, source)
    feat.status = "verified"
    feat.promoted_source_id = source.id
    feat.updated_by = actor
    feat.updated_at = _utc_now()
    record(
        db,
        actor,
        "功能点PRD同步权威库",
        f"功能点 #{feat.id} → 权威 #{source.id}",
        f"{result} · allow_ai={allow_ai} · allow_product={allow_product}",
    )
    return source, result


def ensure_scope_feature(
    db: Session,
    *,
    library_id: int,
    actor: str,
    product: str,
    module_name: str = "",
) -> dict:
    """按「产品」或「产品 → 模块」维度幂等获取或初始化唯一现行 PRD 澄清记录，并自动关联最新历史文档。"""
    if not db.get(Library, library_id):
        raise HTTPException(404, "资料库不存在")
    canon_prod = canonical_product(product)
    if not canon_prod:
        raise HTTPException(422, "所属产品不能为空")
    clean_mod = (module_name or "").strip()
    spec_name = clean_mod or canon_prod

    existing = (
        db.query(FeatureSpec)
        .filter_by(library_id=library_id, product=canon_prod, module_name=clean_mod)
        .filter(~FeatureSpec.id.in_(db.query(PrdFile.feature_id)))
        .order_by(FeatureSpec.id)
        .all()
    )
    feat = next((f for f in existing if f.name == spec_name), None) or (existing[0] if existing else None)
    if feat is None:
        now = _utc_now()
        feat = FeatureSpec(
            library_id=library_id,
            product=canon_prod[:128],
            module_name=clean_mod[:128],
            name=spec_name[:256],
            summary=f"{canon_prod} · {clean_mod} 现行 PRD 口径" if clean_mod else f"{canon_prod} 现行 PRD 口径",
            status="draft",
            updated_by=actor,
            created_at=now,
            updated_at=now,
        )
        db.add(feat)
        db.flush()

        # Auto-bind top 10 most recent non-release-log, non-deprecated archive docs for this product/module
        q = (
            db.query(ArchiveDocument.id)
            .filter(
                ArchiveDocument.library_id == library_id,
                ArchiveDocument.is_release_log.is_(False),
                ArchiveDocument.status != "deprecated",
            )
        )
        p_terms = search_terms_for_product(canon_prod)
        p_conds = []
        for pt in p_terms:
            ppat = f"%{pt}%"
            p_conds.extend([
                ArchiveDocument.product == pt,
                ArchiveDocument.project.ilike(ppat),
                ArchiveDocument.folder_path.ilike(ppat),
                ArchiveDocument.title.ilike(ppat),
            ])
        q = q.filter(or_(*p_conds))
        if clean_mod:
            m_terms = search_terms_for_module(canon_prod, clean_mod)
            m_conds = [ArchiveDocument.module_name == clean_mod]
            for mt in m_terms:
                mpat = f"%{mt}%"
                m_conds.extend([
                    ArchiveDocument.folder_path.ilike(mpat),
                    ArchiveDocument.title.ilike(mpat),
                ])
            q = q.filter(or_(*m_conds))
        doc_ids = [did for (did,) in q.order_by(desc(ArchiveDocument.doc_updated_at), desc(ArchiveDocument.id)).limit(10).all()]
        for did in doc_ids:
            db.add(FeatureSpecDocument(feature_id=feat.id, archive_doc_id=did, relation="reference", added_by=actor, added_at=now))
        record(db, actor, "初始化产品/模块现行PRD", f"#{feat.id} · {canon_prod}/{clean_mod or '总览'}", f"自动关联 {len(doc_ids)} 篇文档")
        db.commit()
    return get_feature_detail(db, library_id, feat.id)

