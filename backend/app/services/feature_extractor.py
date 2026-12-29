"""归档文档产品归一化 + 自动识别抽取「产品 → 模块 → 功能点（FeatureSpec）」引擎。

解决人工逐一新建功能点的高成本问题：
1. 按研发大盘统一产品主字典清洗所有归档文档的 `product` / `project` 标签（不覆盖人工纯化状态）；
2. 从 `Antank产品文档`、`飞书关联文档`、`Antank接口文档`、`Antank文档`（自动排除发版日志与杂记）中，
   按语雀父目录主题 + 规范化标题聚类，自动抽取结构化功能点（FeatureSpec），匹配用例库模块并自动挂接对应语雀/飞书文档；
3. 全流程幂等：重复执行只会增量补充新文档关联，绝不覆盖人工已编辑的 `current_prd` 或已审核状态。
"""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import datetime, timezone

from sqlalchemy.orm import Session, defer

from ..domain.product_catalog import (
    OFFICIAL_PRODUCT_MODULES,
    PRODUCT_CATEGORY,
    canonical_product,
    infer_doc_classification,
    infer_modules_for_doc,
)
from ..models.knowledge import PrdFile
from ..models import ArchiveDocument, FeatureSpec, FeatureSpecDocument, Module
from .audit import record

_SKIP_FOLDER_PATTERNS = (
    "随便记记写写",
    "栗子——测试用例",
    "发版日志",
    "发布日志",
    "测试人员分组",
    "未整理",
    "项目管理 / 版本",
    "项目管理 / A组",
    "机器部署",
    "系统运维",
    "团队知识库",
)

# 标题清洗：去掉编号、版本号、产品前缀、PRD/副本后缀，提取干净的功能点主题名
_PREFIX_RE = re.compile(
    r"^(?:(?:【[^】]{1,20}】|\[[^\]]{1,20}\])\s*)*"
    r"(?:需求[:：]\s*)?"
    r"(?:\d{1,4}[\s_.\-—]*)?"
    r"(?:AnTank|Antank|antank)?[\s_.\-—]*"
    r"(?:系统[\s_.\-—]*)?",
    re.I,
)
_VERSION_RE = re.compile(r"[\s_\-]*(?:v|V)\d+(?:\.\d+)*(?:[._\-]?(?:alpha|beta|rc\d*|待定))?(?![0-9A-Za-z])")
_SUFFIX_RE = re.compile(
    r"[\s_\-]*(?:需求文档|产品需求文档|PRD|prd|功能说明|业务功能流程说明|业务流程介绍|副本|优化需求|需求|升级|改造|说明|相关)$"
)
_NOISE_TITLE_RE = re.compile(
    r"^(?:index|测试记录|问题记录|会议纪要|周报|日报|\d{4}[-/.]\d{1,2}|上线确认|其他历史版本|历史版本|（第[一二三四五]部分）|加急部分|前言|概述|目录|修订记录)",
    re.I,
)
_JUNK_NAMES = {"系统", "功能", "模块", "优化", "文档", "说明", "其他", "加急部分", "其他历史版本", "前言", "概述", "目录", "需求", "测试", "配置", "管理"}


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _clean_feature_name(raw: str, product: str = "") -> str:
    s = (raw or "").strip()
    if not s:
        return ""
    s = _PREFIX_RE.sub("", s).strip()
    # Remove leading product name if redundant (e.g. "选座票务系统_座位方案管理" -> "座位方案管理")
    if product:
        short_prod = re.sub(r"[（(][^）)]*[）)]", "", product).strip()
        for p in (product, short_prod, "选座票务系统", "门票票务系统", "高级票务管理", "订单管理",
                  "数据报表系统", "数据报表管理", "商品管理系统", "营销优惠系统", "营销百宝箱",
                  "会员系统", "会员卡", "线下服务中心", "内容管理系统", "企业管理员系统", "核销小程序"):
            if p and s.startswith(p) and len(s) > len(p) + 2:
                rest = s[len(p):].lstrip(" _-—·:：/、")
                if len(rest) >= 2:
                    s = rest
                    break
    s = _VERSION_RE.sub(" ", s)
    s = re.sub(r"\s+", " ", s).strip(" _-—·:：/、")
    for _ in range(2):
        s2 = _SUFFIX_RE.sub("", s).strip(" _-—·:：/、")
        if len(s2) >= 2:
            s = s2
    # Keep first meaningful segment if overly long sentence
    if len(s) > 26:
        parts = re.split(r"[—\-:：，,、/（(]", s)
        if parts and 2 <= len(parts[0].strip()) <= 26:
            s = parts[0].strip()
        else:
            s = s[:26].strip()
    return s


def _build_module_lookup(db: Session, library_id: int) -> dict[str, list[tuple[str, int]]]:
    """返回 canonical_product -> [(module_name, module_id), ...] 映射。"""
    mods = db.query(Module).filter_by(library_id=library_id).order_by(Module.sort, Module.id).all()
    by_id = {m.id: m for m in mods}
    out: dict[str, list[tuple[str, int]]] = defaultdict(list)
    for m in mods:
        if m.parent_id and m.parent_id in by_id and by_id[m.parent_id].parent_id is None:
            canon_prod = canonical_product(by_id[m.parent_id].name)
            out[canon_prod].append((m.name, m.id))
    return out


def _match_module(product: str, text: str, mod_lookup: dict[str, list[tuple[str, int]]]) -> tuple[str, int | None]:
    candidates = mod_lookup.get(product) or []
    if not candidates:
        return "", None
    low = (text or "").casefold()
    # Exact substring match first
    for mname, mid in candidates:
        if mname.casefold() in low:
            return mname, mid
    # Keyword heuristics for well-known modules
    hints = {
        "次卡": ("次卡", "次兑卡", "兑换卡"),
        "权益卡": ("权益卡",),
        "储值卡": ("储值卡",),
        "线下售卡": ("线下售卡", "线下购卡", "线下订单"),
        "优惠券管理": ("优惠券", "券"),
        "促销优惠活动管理": ("促销", "满减", "活动", "优惠叠加"),
        "渠道优惠管理": ("渠道", "分销"),
        "门票退单管理": ("门票退", "退票", "退单", "退款"),
        "选座退单管理": ("选座退",),
        "门票订单管理": ("门票订单", "订单"),
        "选座订单管理": ("选座订单",),
        "退票手续费规则": ("退票手续费", "手续费"),
        "选座票务": ("选座", "座位", "锁座", "预留"),
        "线下配票": ("配票", "团票", "工作票"),
        "门票票务": ("门票", "场次", "票种", "套票", "联票"),
        "线下票房": ("票房", "线下", "窗口"),
        "线上商城": ("商城", "商品", "零售"),
        "积分商城": ("积分",),
    }
    for mname, mid in candidates:
        for h in hints.get(mname, ()):
            if h in low:
                return mname, mid
    return "", None


def normalize_archive_products(db: Session, library_id: int = 1, actor: str = "admin") -> dict:
    """用研发大盘统一主字典与标准模块字典，批量归一化归档文档的 product / module_name / project。"""
    rows = db.query(ArchiveDocument).options(defer(ArchiveDocument.body_text)).filter_by(library_id=library_id).all()
    updated = 0
    with_prod = 0
    with_mod = 0
    with_proj = 0
    for doc in rows:
        inferred_prod, inferred_proj = infer_doc_classification(
            doc.repo, doc.folder_path, doc.title, doc.linked_stories
        )
        cur_prod = canonical_product(doc.product) if doc.product else ""
        cur_proj = canonical_product(doc.project) if doc.project else ""

        new_prod = inferred_prod or cur_prod
        # If doc.product was previously a non-canonical alias, upgrade it; if empty, fill inferred
        if cur_prod in PRODUCT_CATEGORY and PRODUCT_CATEGORY[cur_prod] == "标准产品":
            new_prod = cur_prod
        elif inferred_prod:
            new_prod = inferred_prod

        new_proj = inferred_proj or cur_proj
        if new_proj and PRODUCT_CATEGORY.get(new_proj) == "标准产品":
            new_proj = ""

        # Never change the security boundary of an explicitly scoped project via label inference.
        if doc.project:
            new_proj = doc.project

        # Infer official modules for this product (supports multi-module docs; preserves manual valid list if already reviewed)
        valid_mods = OFFICIAL_PRODUCT_MODULES.get(new_prod, ())
        cur_mods = [m.strip() for m in (doc.module_names or []) if isinstance(m, str) and m.strip() in valid_mods]
        if doc.reviewed_by and cur_mods:
            new_mods = cur_mods
        elif valid_mods:
            new_mods = infer_modules_for_doc(new_prod, doc.folder_path, doc.title, doc.excerpt)
        else:
            new_mods = []
        new_mod = new_mods[0] if new_mods else ""

        changed = (
            (doc.product != new_prod[:128])
            or ((doc.module_name or "") != new_mod[:128])
            or ((doc.module_names or []) != new_mods)
            or (doc.project != new_proj[:128])
        )
        if changed:
            doc.product = new_prod[:128]
            doc.module_name = new_mod[:128]
            doc.module_names = new_mods
            doc.project = new_proj[:128]
            updated += 1
        if doc.product:
            with_prod += 1
        if doc.module_names:
            with_mod += 1
        if doc.project:
            with_proj += 1

    record(
        db, actor, "归档文档产品与模块归一化", f"库 #{library_id}",
        f"更新 {updated} 篇 · 命中产品 {with_prod}/{len(rows)} · 命中模块 {with_mod}",
    )
    db.commit()
    return {
        "total": len(rows),
        "updated": updated,
        "with_product": with_prod,
        "with_module": with_mod,
        "with_project": with_proj,
    }


def extract_features_from_archive(
    db: Session,
    library_id: int = 1,
    actor: str = "admin",
    product: str = "",
) -> dict:
    """从归档文档自动识别并聚合「产品 → 模块 → 功能点」，幂等创建 FeatureSpec 并挂接文档。"""
    target_product = canonical_product(product) if (product or "").strip() else ""
    mod_lookup = _build_module_lookup(db, library_id)
    query = (
        db.query(ArchiveDocument)
        .options(defer(ArchiveDocument.body_text))
        .filter(
            ArchiveDocument.library_id == library_id,
            ArchiveDocument.is_release_log.is_(False),
            ArchiveDocument.status != "deprecated",
        )
    )
    if target_product:
        query = query.filter(ArchiveDocument.product == target_product)
    docs = query.all()

    # Group docs into candidate feature clusters: (product, module_name, module_id, feature_name) -> [ArchiveDocument]
    clusters: dict[tuple[str, str], list[ArchiveDocument]] = defaultdict(list)
    cluster_mod: dict[tuple[str, str], tuple[str, int | None]] = {}

    for doc in docs:
        if not doc.product or doc.product not in PRODUCT_CATEGORY:
            continue
        if any(p in (doc.folder_path or "") for p in _SKIP_FOLDER_PATTERNS):
            continue
        if doc.repo not in ("Antank产品文档", "飞书关联文档", "Antank接口文档") and doc.doc_type != "PRD":
            continue
        if _NOISE_TITLE_RE.search(doc.title or ""):
            continue

        # Determine feature topic name:
        # 1) If inside a nested PRD topic folder (depth >= 2 in Antank产品文档, e.g. "AnTankPRD-001-050 / 03Antank系统_卡产品管理PRD")
        #    use the topic folder name when it's not a generic container!
        folder_parts = [p.strip() for p in (doc.folder_path or "").split("/") if p.strip()]
        generic_folders = {
            "语雀增量补录", "飞书", "wiki", "docx", "定制项目PRD-早期", "定制项目PRD-I", "定制项目PRD-II",
            "Saas版小程序PRD", "AnTankPRD-001-050", "AnTankPRD-51-100", "AnTankPRD-101-150",
            "AnTankPRD-151-200", "AntankPRD-201-END", "AnTankPRD-501", "OTA票务接口",
        }
        topic_raw = ""
        if len(folder_parts) >= 2 and folder_parts[-1] not in generic_folders:
            # Skip pure customer-name folders under 定制项目PRD-*, use doc title for those!
            if not folder_parts[0].startswith("定制项目PRD") and not re.match(r"^50\d", folder_parts[-1]):
                topic_raw = folder_parts[-1]
        if not topic_raw:
            topic_raw = doc.title

        fname = _clean_feature_name(topic_raw, doc.product)
        if not fname or len(fname) < 2 or fname == doc.product or fname in _JUNK_NAMES or _NOISE_TITLE_RE.search(fname):
            continue

        key = (doc.product, fname)
        clusters[key].append(doc)
        if key not in cluster_mod:
            mname, mid = _match_module(doc.product, f"{doc.folder_path} {doc.title} {fname}", mod_lookup)
            cluster_mod[key] = (mname, mid)

    # Keep high-signal clusters:
    # - Any cluster with >= 2 documents, OR
    # - Any 1-doc cluster that is linked to a 2025/2026 Zentao story, OR
    # - Any 1-doc cluster from 2025/2026 (doc_updated_at >= 2025-01-01) in Antank产品文档 / 飞书关联文档
    existing_specs = {
        (f.product, f.name): f
        for f in db.query(FeatureSpec).filter_by(library_id=library_id)
        .filter(~FeatureSpec.id.in_(db.query(PrdFile.feature_id))).all()
    }
    existing_links = {
        (l.feature_id, l.archive_doc_id)
        for l in db.query(FeatureSpecDocument.feature_id, FeatureSpecDocument.archive_doc_id).all()
    }

    now = _utc_now()
    created_features = 0
    bound_docs = 0
    cutoff_2025 = datetime(2025, 1, 1, tzinfo=timezone.utc)

    # Limit per-product max auto-features to keep tree crisp & navigable (top 25 most recent/dense per product)
    by_prod: dict[str, list[tuple[tuple[str, str], list[ArchiveDocument]]]] = defaultdict(list)
    for key, group in clusters.items():
        has_story = any(d.linked_stories for d in group)
        latest_ts = max((d.doc_updated_at.timestamp() if d.doc_updated_at else 0.0) for d in group)
        is_recent = latest_ts >= cutoff_2025.timestamp()
        if len(group) >= 2 or has_story or is_recent:
            by_prod[key[0]].append((key, group))

    for prod, items in by_prod.items():
        # Rank clusters by: linked stories > doc count > recency
        items.sort(
            key=lambda kv: (
                1 if any(d.linked_stories for d in kv[1]) else 0,
                len(kv[1]),
                max((d.doc_updated_at.timestamp() if d.doc_updated_at else 0.0) for d in kv[1]),
            ),
            reverse=True,
        )
        for key, group in items[:25]:
            product, fname = key
            mname, mid = cluster_mod.get(key, ("", None))
            feat = existing_specs.get(key)
            group.sort(key=lambda d: (d.doc_updated_at.timestamp() if d.doc_updated_at else 0.0), reverse=True)
            latest_doc = group[0]
            if feat is None:
                proj = ""
                if PRODUCT_CATEGORY.get(product) == "定制":
                    proj = product
                elif latest_doc.project:
                    proj = latest_doc.project
                feat = FeatureSpec(
                    library_id=library_id,
                    module_id=mid,
                    product=product[:128],
                    module_name=mname[:128],
                    name=fname[:256],
                    project=proj[:128],
                    version="",
                    status="draft",
                    summary=f"自动识别自 {len(group)} 篇关联文档（最新：{latest_doc.title[:40]}）"[:500],
                    current_prd="",
                    clarification_notes="",
                    updated_by=actor,
                    created_at=now,
                    updated_at=now,
                )
                db.add(feat)
                db.flush()
                existing_specs[key] = feat
                created_features += 1
            for idx_d, d in enumerate(group[:20]):
                if (feat.id, d.id) not in existing_links:
                    db.add(FeatureSpecDocument(
                        feature_id=feat.id,
                        archive_doc_id=d.id,
                        relation="primary" if idx_d == 0 else "reference",
                        note="",
                        added_by=actor,
                        added_at=now,
                    ))
                    existing_links.add((feat.id, d.id))
                    bound_docs += 1

    record(
        db,
        actor,
        "自动识别功能点并挂接文档",
        f"库 #{library_id}",
        f"新增功能点 {created_features} 个 · 新增文档挂接 {bound_docs} 条",
    )
    db.commit()
    return {
        "created_features": created_features,
        "bound_docs": bound_docs,
        "total_features": len(existing_specs),
    }
