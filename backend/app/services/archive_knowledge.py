"""底层历史文档搜索与纯化中心服务。

双层池硬隔离设计：
- 底层（archive_documents）：承接本地语雀全量归档与后续人工补录的飞书/语雀文档，默认状态为「待核验（unverified）」，
  仅供人工检索、按真实修改时间排序、人工勾选后送入 AI 理解/多版本对比，严禁被小卡或产品助手自动召回。
- 顶层（enterprise_sources）：只有当人工将文档标定为「现行有效（verified）」并由管理员显式晋升后，
  才会同步正文进入顶层权威企业知识库，供小卡自动查证与产品知识助手引用。
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import asc, case, desc, func, or_
from sqlalchemy.orm import Session, defer, undefer

from ..ai_platform import gateway
from . import object_storage, visual_review, design_graph
from ..ai_platform.spaces import bind as bind_space
from ..config import settings
from ..domain.product_catalog import (
    OFFICIAL_PRODUCT_CATALOG,
    OFFICIAL_PRODUCT_MODULES,
    PRODUCT_CATEGORY,
    canonical_product,
    exact_product_aliases,
    infer_doc_classification,
    infer_modules_for_doc,
)
from ..models import ArchiveDocument, EnterpriseSource, FeatureSpec, Library, Module
from ..models.knowledge import PrdFile
from . import doc_parser, enterprise as ek, external_docs as ext, llm
from .audit import record
from .uploads import max_upload_bytes
from ..ai_platform.credentials import Credentials
from .zentao import ZentaoClient, ZentaoError, parse_story_url, redact_snapshot

log = logging.getLogger(__name__)

ARCHIVE_STATUSES = ("unverified", "verified", "partial_deprecated", "deprecated")
RETIRED_PRD_REASON = "原归档已被评审通过的 PRD 取代，仅供历史查阅"
STATUS_LABELS = {
    "unverified": "待核验",
    "verified": "现行有效",
    "partial_deprecated": "部分废弃",
    "deprecated": "已废弃",
}

_YUQUE_URL_RE = re.compile(r"https?://(?:www\.)?yuque\.com/(?:g/)?([^/\s?#]+)/([^/\s?#]+)/([^/\s?#]+)")
_MD_IMG_REF_RE = re.compile(r"!\[([^\]]*)\]\(([^)\s]+)(?:\s+[\"'][^\"']*[\"'])?\)")
_HTML_IMG_REF_RE = re.compile(r"""(?<!\\)<img\b[^>]+src=["']([^"']+)["']""", re.I)
_YUQUE_BIN = re.compile(r"(?:\./)?(img/[\w-]{16}/[a-f0-9]{24}-\d{6}\.bin)", re.ASCII)
_ALLOWED_IMG_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp"}
_MD_NOISE_RE = re.compile(r"!\[[^\]]*\]\([^)]+\)|<[^>]+>|```[\s\S]*?```")
_CUSTOM_PROJECT_HINTS = (
    ("西九", ("西九", "WestK", "westk", "HKPM", "MPlus", "M+")),
    ("HKJC香港赛马会", ("HKJC", "马会", "赛马会")),
    ("西岸生活", ("西岸生活", "西岸梦中心", "西岸片区", "Westbund")),
    ("上海大剧院", ("上海大剧院",)),
    ("上海大歌剧院", ("大歌剧院", "大歌官网")),
    ("世博文化公园", ("世博文化公园", "世博")),
    ("浙江演艺", ("浙江演艺", "浙艺")),
    ("浦东美术馆", ("浦东美术馆", "浦美")),
    ("前滩31", ("前滩31",)),
    ("上海音乐厅", ("上海音乐厅",)),
    ("深圳A馆", ("深圳A馆",)),
    ("深圳音乐厅", ("深圳音乐厅",)),
    ("久事演出", ("久事",)),
    ("成都中演", ("成都中演",)),
    ("陕西大剧院", ("陕西大剧院",)),
)
_STD_PRODUCT_HINTS = (
    "高级票务管理", "选座票务系统", "门票票务系统", "线下服务中心", "国际票务官网",
    "微信小程序", "会员卡", "会员系统", "营销百宝箱", "营销优惠系统", "商品系统",
    "订单管理", "报表", "核销", "Kiosk", "B2B", "预约管理", "表单系统",
    "活动管理系统", "场地预订系统", "工作台", "基础配置", "多语言翻译", "SSO",
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _check_archive_url(url: str) -> None:
    # Local source names are assigned by the server, never supplied by an importer.
    try:
        parsed = urlsplit(url.strip())
    except ValueError:
        raise HTTPException(422, "请核对原始文档链接") from None
    if (parsed.hostname in ("yuque.com", "www.yuque.com")
            and parsed.path.lower().startswith(("/feature-spec/", "/archive/doc/"))):
        raise HTTPException(422, "不能使用内部 PRD 或归档地址，请填写原始文档链接")


def retired_origin_ids(db: Session, library_id: int, ids: list[int]) -> set[int]:
    """A reserved retirement note only applies to the same library's actual PRD copy.

    Do not trust the generic QA status, which older bulk importers may have overwritten.
    """
    if not ids:
        return set()
    rows = (db.query(ArchiveDocument.id)
            .join(PrdFile, PrdFile.archive_id == ArchiveDocument.id)
            .join(FeatureSpec, FeatureSpec.id == PrdFile.feature_id)
            .filter(ArchiveDocument.library_id == library_id, FeatureSpec.library_id == library_id,
                    ArchiveDocument.id.in_(ids), ArchiveDocument.deprecation_note.startswith(RETIRED_PRD_REASON)))
    return {doc_id for doc_id, in rows}


def is_retired_prd_origin(db: Session, doc: ArchiveDocument) -> bool:
    return bool(retired_origin_ids(db, doc.library_id, [doc.id]))


def _check_status_input(status: str, note: str | None) -> None:
    if status not in ARCHIVE_STATUSES:
        raise HTTPException(422, "不支持的纯化状态")
    if (note or "").strip().startswith(RETIRED_PRD_REASON):
        raise HTTPException(422, "PRD 评审归档标记由系统自动生成，请填写其他批注")


def _require_current_archive(db: Session, doc: ArchiveDocument) -> None:
    if doc.deprecation_note.startswith(RETIRED_PRD_REASON) and is_retired_prd_origin(db, doc):
        raise HTTPException(409, RETIRED_PRD_REASON)


def _locked_archive(db: Session, library_id: int, doc_id: int) -> ArchiveDocument:
    query = db.query(ArchiveDocument).filter_by(library_id=library_id, id=doc_id)
    if db.get_bind().dialect.name == "sqlite":
        query.update({ArchiveDocument.status: ArchiveDocument.status}, synchronize_session=False)
    doc = query.populate_existing().with_for_update().first()
    if doc is None:
        raise HTTPException(404, "找不到该历史文档")
    return doc


def _archive_url(doc: ArchiveDocument) -> str:
    if doc.url:
        _check_archive_url(doc.url)
        if doc.source_type in ("zentao", "figma") and doc.url.startswith("https://"):
            return doc.url[:1024]
        try:
            return ek.canonical_url(doc.url)
        except ValueError:
            pass
    return f"https://www.yuque.com/archive/doc/{doc.id}"


def _archive_source(db: Session, doc: ArchiveDocument) -> EnterpriseSource:
    """A stale archive pointer must never grant authority to rewrite a PRD or another library."""
    source = (db.query(EnterpriseSource).filter_by(id=doc.promoted_source_id, library_id=doc.library_id)
              .populate_existing().with_for_update().first())
    if (not source or source.url not in (_archive_url(doc), f"https://www.yuque.com/archive/doc/{doc.id}")
            or db.query(FeatureSpec.id).filter_by(promoted_source_id=source.id).first()):
        raise HTTPException(409, "原知识来源与该归档不一致，请管理员核对")
    return source


def retire_prd_origin(db: Session, feat: FeatureSpec, actor: str) -> None:
    """Retire only the original copied into this PRD, in the caller's approval transaction."""
    file = db.get(PrdFile, feat.id)
    if not file or not file.archive_id:
        return
    try:
        doc = _locked_archive(db, feat.library_id, file.archive_id)
    except HTTPException as exc:
        raise HTTPException(409, "PRD 原归档与当前资料库不一致，请先核对来源") from exc
    sid = doc.promoted_source_id
    if sid:
        source = _archive_source(db, doc)
        if (sid == feat.promoted_source_id
                or db.query(ArchiveDocument.id).filter(ArchiveDocument.promoted_source_id == sid,
                                                       ArchiveDocument.id != doc.id).first()):
            raise HTTPException(409, "原归档的知识来源归属不明或由多篇文档共用，请管理员核对后重试")
        if source.status != "revoked":
            ek.revoke(db, source, actor)
        source.reason = RETIRED_PRD_REASON
        doc.promoted_source_id = None
    marked = doc.deprecation_note.startswith(RETIRED_PRD_REASON)
    if doc.status == "deprecated" and marked and not sid:
        return
    doc.status, doc.suspect_deprecated = "deprecated", False
    if not marked:
        doc.deprecation_note = f"{RETIRED_PRD_REASON}。\n{doc.deprecation_note}".strip()
    doc.reviewed_by, doc.reviewed_at = actor, _utc_now()
    record(db, actor, "PRD 评审归档原文", f"归档 #{doc.id}", f"PRD #{feat.id}")
    db.flush()


def _same_dt(a: datetime | None, b: datetime | None) -> bool:
    if a is None or b is None:
        return a is b
    na = a.astimezone(timezone.utc).replace(tzinfo=None) if a.tzinfo else a
    nb = b.astimezone(timezone.utc).replace(tzinfo=None) if b.tzinfo else b
    return abs((na - nb).total_seconds()) < 1.0


def _parse_iso(value: str | None) -> datetime | None:
    raw = (value or "").strip()
    if not raw:
        return None
    try:
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        dt = datetime.fromisoformat(raw)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _clean_excerpt(body: str, limit: int = 240) -> str:
    text = _MD_NOISE_RE.sub(" ", body or "")
    text = re.sub(r"[#>*`|\[\]]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def _make_snippet(body: str, excerpt: str, terms: list[str], window: int = 220) -> str:
    if not terms or not body:
        return (excerpt or _clean_excerpt(body, window))[:window]
    plain = _clean_excerpt(body, 20000)
    lower = plain.casefold()
    pos = -1
    for term in terms:
        idx = lower.find(term.casefold())
        if idx != -1 and (pos == -1 or idx < pos):
            pos = idx
    if pos == -1:
        return (excerpt or plain[:window])[:window]
    start = max(0, pos - 60)
    end = min(len(plain), start + window)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(plain) else ""
    return prefix + plain[start:end].strip() + suffix


def _split_terms(query: str) -> list[str]:
    return [t for t in re.split(r"\s+", (query or "").strip()) if t][:8]


def _infer_doc_meta(repo: str, folder_path: str, title: str) -> tuple[str, bool, str, str]:
    joined = f"{repo} / {folder_path} / {title}"
    is_release_log = ("发版日志" in joined) or ("发布日志" in joined)
    if is_release_log:
        doc_type = "发版日志"
    elif "接口文档" in repo or "API" in title.upper():
        doc_type = "接口文档"
    elif "测试相关" in folder_path or "测试方案" in title or "测试用例" in title:
        doc_type = "测试文档"
    elif "操作说明书" in folder_path or "操作手册" in title or "用户手册" in title:
        doc_type = "操作手册"
    elif "运维与验收" in repo or "部署" in title or "验收" in title:
        doc_type = "运维验收"
    elif "技术管理" in repo or "规范" in title or "架构" in title:
        doc_type = "技术规范"
    elif "PRD" in joined.upper() or "需求" in title or "产品文档" in repo:
        doc_type = "PRD"
    else:
        doc_type = "其他"

    project = ""
    for proj_name, hints in _CUSTOM_PROJECT_HINTS:
        if any(h.casefold() in joined.casefold() for h in hints):
            project = proj_name
            break

    product = ""
    for prod_name in _STD_PRODUCT_HINTS:
        if prod_name.casefold() in joined.casefold():
            product = prod_name
            break

    return doc_type, is_release_log, product, project


def _doc_modules(module_name: str | None, module_names: list | None) -> list[str]:
    out: list[str] = []
    for item in (module_names or []):
        s = str(item or "").strip()
        if s and s not in out:
            out.append(s)
    primary = (module_name or "").strip()
    if primary and primary not in out:
        out.insert(0, primary)
    return out


def _summary(doc: ArchiveDocument, snippet: str = "", *, retired: bool) -> dict:
    mods = _doc_modules(doc.module_name, doc.module_names)
    return {
        "id": doc.id,
        "library_id": doc.library_id,
        "source_key": doc.source_key,
        "source_type": doc.source_type,
        "repo": doc.repo,
        "doc_type": doc.doc_type,
        "is_release_log": doc.is_release_log,
        "title": doc.title,
        "folder_path": doc.folder_path,
        "slug": doc.slug,
        "url": doc.url,
        "product": doc.product,
        "module_name": mods[0] if mods else "",
        "module_names": mods,
        "project": doc.project,
        "doc_updated_at": doc.doc_updated_at.isoformat() if doc.doc_updated_at else None,
        "doc_created_at": doc.doc_created_at.isoformat() if doc.doc_created_at else None,
        "status": doc.status,
        "status_label": STATUS_LABELS.get(doc.status, doc.status),
        "retired_by_prd": retired,
        "deprecation_note": doc.deprecation_note,
        "replaced_by_id": doc.replaced_by_id,
        "promoted_source_id": doc.promoted_source_id,
        "linked_stories": doc.linked_stories or [],
        "suspect_deprecated": bool(doc.suspect_deprecated),
        "snippet": snippet or doc.excerpt,
        "char_count": doc.char_count,
        "has_image_notes": bool(doc.image_notes),
        "reviewed_by": doc.reviewed_by,
        "reviewed_at": doc.reviewed_at.isoformat() if doc.reviewed_at else None,
        "imported_at": doc.imported_at.isoformat() if doc.imported_at else None,
    }


def product_options(db: Session, library_id: int) -> dict:
    """归档和 PRD 共用的产品主字典及当前库模块，不包含文档或统计。"""
    product_modules: dict[str, list[str]] = {}
    product_groups: dict[str, list[str]] = {"标准产品": [], "定制": [], "其他": []}
    for name, cat, _ in OFFICIAL_PRODUCT_CATALOG:
        product_modules[name] = list(OFFICIAL_PRODUCT_MODULES.get(name, ()))
        product_groups.setdefault(cat, []).append(name)

    mods = db.query(Module).filter_by(library_id=library_id).order_by(Module.sort, Module.id).all()
    mod_by_id = {m.id: m for m in mods}
    for m in mods:
        if m.parent_id is None:
            cp = canonical_product(m.name)
            product_modules.setdefault(cp, list(OFFICIAL_PRODUCT_MODULES.get(cp, ())))
        elif m.parent_id in mod_by_id and mod_by_id[m.parent_id].parent_id is None:
            cp = canonical_product(mod_by_id[m.parent_id].name)
            arr = product_modules.setdefault(cp, list(OFFICIAL_PRODUCT_MODULES.get(cp, ())))
            if m.name not in arr:
                arr.append(m.name)
    for name in product_modules:
        if name not in PRODUCT_CATEGORY:
            product_groups["其他"].append(name)
    return {"product_groups": product_groups, "product_modules": dict(sorted(product_modules.items()))}


def archive_stats(db: Session, library_id: int) -> dict:
    base = db.query(ArchiveDocument).filter(ArchiveDocument.library_id == library_id)
    total = base.count()
    status_rows = (
        db.query(ArchiveDocument.status, func.count(ArchiveDocument.id))
        .filter(ArchiveDocument.library_id == library_id)
        .group_by(ArchiveDocument.status)
        .all()
    )
    by_status = {s: 0 for s in ARCHIVE_STATUSES}
    for st, cnt in status_rows:
        by_status[st] = cnt
    release_logs = base.filter(ArchiveDocument.is_release_log.is_(True)).count()
    suspect = base.filter(ArchiveDocument.suspect_deprecated.is_(True)).count()
    promoted = base.filter(ArchiveDocument.promoted_source_id.isnot(None)).count()
    repos = [
        {"name": name, "count": cnt}
        for name, cnt in (
            db.query(ArchiveDocument.repo, func.count(ArchiveDocument.id))
            .filter(ArchiveDocument.library_id == library_id, ArchiveDocument.repo != "")
            .group_by(ArchiveDocument.repo)
            .order_by(desc(func.count(ArchiveDocument.id)))
            .all()
        )
    ]
    doc_types = [
        {"name": name, "count": cnt}
        for name, cnt in (
            db.query(ArchiveDocument.doc_type, func.count(ArchiveDocument.id))
            .filter(ArchiveDocument.library_id == library_id, ArchiveDocument.doc_type != "")
            .group_by(ArchiveDocument.doc_type)
            .order_by(desc(func.count(ArchiveDocument.id)))
            .all()
        )
    ]
    products = [
        name for (name,) in (
            db.query(ArchiveDocument.product)
            .filter(ArchiveDocument.library_id == library_id, ArchiveDocument.product != "")
            .distinct()
            .order_by(ArchiveDocument.product)
            .all()
        )
    ]
    projects = [
        name for (name,) in (
            db.query(ArchiveDocument.project)
            .filter(ArchiveDocument.library_id == library_id, ArchiveDocument.project != "")
            .distinct()
            .order_by(ArchiveDocument.project)
            .all()
        )
    ]
    products_set = {canonical_product(p) for p in products if p}
    options = product_options(db, library_id)
    products_set.update(options["product_modules"])
    return {
        "total": total,
        "by_status": by_status,
        "release_logs": release_logs,
        "suspect_deprecated": suspect,
        "promoted": promoted,
        "repos": repos,
        "doc_types": doc_types,
        "products": sorted(products_set),
        **options,
        "projects": projects,
    }


def search_archive(
    db: Session,
    *,
    library_id: int = 1,
    q: str = "",
    repo: str = "",
    doc_type: str = "",
    product: str = "",
    module_name: str = "",
    project: str = "",
    status: str = "",
    include_deprecated: bool = False,
    include_release_logs: bool = False,
    only_suspect: bool = False,
    only_linked: bool = False,
    sort: str = "updated_desc",
    boost_verified: bool = True,
    page: int = 1,
    size: int = 20,
) -> dict:
    terms = _split_terms(q)
    query = db.query(ArchiveDocument).filter(ArchiveDocument.library_id == library_id)

    if repo:
        query = query.filter(ArchiveDocument.repo == repo)
    if doc_type:
        query = query.filter(ArchiveDocument.doc_type == doc_type)
    if product:
        p_aliases = exact_product_aliases(product)
        query = query.filter(
            or_(
                ArchiveDocument.product.in_(p_aliases),
                ArchiveDocument.project.in_(p_aliases),
            )
        )
    if module_name:
        clean_mod = module_name.strip()
        cand_rows = query.with_entities(
            ArchiveDocument.id, ArchiveDocument.module_name, ArchiveDocument.module_names
        ).all()
        matched_ids = [
            did for did, mn, mns in cand_rows
            if clean_mod in _doc_modules(mn, mns)
        ]
        if not matched_ids:
            empty_counts = {
                "total": 0, "unverified": 0, "verified": 0,
                "partial_deprecated": 0, "deprecated": 0, "suspect_deprecated": 0,
            }
            return {"items": [], "total": 0, "page": page, "size": size, "status_counts": empty_counts}
        query = query.filter(ArchiveDocument.id.in_(matched_ids))
    if project:
        query = query.filter(ArchiveDocument.project == project)
    if not include_release_logs and doc_type != "发版日志":
        query = query.filter(ArchiveDocument.is_release_log.is_(False))

    for term in terms:
        pattern = f"%{term}%"
        query = query.filter(
            or_(
                ArchiveDocument.title.ilike(pattern),
                ArchiveDocument.folder_path.ilike(pattern),
                ArchiveDocument.product.ilike(pattern),
                ArchiveDocument.project.ilike(pattern),
                ArchiveDocument.slug.ilike(pattern),
                ArchiveDocument.body_text.ilike(pattern),
            )
        )

    if only_linked:
        # Cross-dialect safe check for non-empty JSON list: evaluate on filtered ids
        scoped_all = query.options(defer(ArchiveDocument.body_text)).all()
        scoped_linked = [d for d in scoped_all if d.linked_stories]
        by_st = {s: 0 for s in ARCHIVE_STATUSES}
        suspect_cnt = 0
        for d in scoped_linked:
            by_st[d.status] = by_st.get(d.status, 0) + 1
            if d.suspect_deprecated:
                suspect_cnt += 1
        active_total = sum(by_st[s] for s in ARCHIVE_STATUSES if include_deprecated or s != "deprecated")
        status_counts = {
            "total": active_total,
            "unverified": by_st["unverified"],
            "verified": by_st["verified"],
            "partial_deprecated": by_st["partial_deprecated"],
            "deprecated": by_st["deprecated"],
            "suspect_deprecated": suspect_cnt,
        }
        candidates = scoped_linked
        if status:
            candidates = [d for d in candidates if d.status == status]
        elif not include_deprecated:
            candidates = [d for d in candidates if d.status != "deprecated"]
        if only_suspect:
            candidates = [d for d in candidates if d.suspect_deprecated]
        total = len(candidates)
        if sort == "updated_asc":
            candidates.sort(key=lambda d: (d.doc_updated_at is None, d.doc_updated_at or datetime.max.replace(tzinfo=timezone.utc), d.id))
        else:
            candidates.sort(
                key=lambda d: (
                    0 if (boost_verified and d.status == "verified") else 1,
                    -(d.doc_updated_at.timestamp() if d.doc_updated_at else 0.0),
                    -d.id,
                )
            )
        page_docs = candidates[(page - 1) * size : page * size]
        retired = retired_origin_ids(db, library_id, [d.id for d in page_docs])
        if terms and page_docs:
            ids = [d.id for d in page_docs]
            bodies = dict(db.query(ArchiveDocument.id, ArchiveDocument.body_text).filter(ArchiveDocument.id.in_(ids)).all())
            items = [_summary(d, _make_snippet(bodies.get(d.id, ""), d.excerpt, terms),
                              retired=d.id in retired) for d in page_docs]
        else:
            items = [_summary(d, retired=d.id in retired) for d in page_docs]
        return {"items": items, "total": total, "page": page, "size": size, "status_counts": status_counts}

    # Compute live status counts within the current product/module/keyword scope (before single-status tab filter)
    scoped_rows = query.with_entities(ArchiveDocument.status, ArchiveDocument.suspect_deprecated).all()
    by_st = {s: 0 for s in ARCHIVE_STATUSES}
    suspect_cnt = 0
    for st, susp in scoped_rows:
        by_st[st] = by_st.get(st, 0) + 1
        if susp:
            suspect_cnt += 1
    active_total = sum(by_st[s] for s in ARCHIVE_STATUSES if include_deprecated or s != "deprecated")
    status_counts = {
        "total": active_total,
        "unverified": by_st["unverified"],
        "verified": by_st["verified"],
        "partial_deprecated": by_st["partial_deprecated"],
        "deprecated": by_st["deprecated"],
        "suspect_deprecated": suspect_cnt,
    }

    if status:
        query = query.filter(ArchiveDocument.status == status)
    elif not include_deprecated:
        query = query.filter(ArchiveDocument.status != "deprecated")
    if only_suspect:
        query = query.filter(ArchiveDocument.suspect_deprecated.is_(True))

    total = query.count()

    order_cols = []
    if boost_verified and sort != "updated_asc":
        order_cols.append(case((ArchiveDocument.status == "verified", 0), else_=1))
    if sort == "relevance" and terms:
        # Boost title and folder hits above pure body hits
        title_hit = case(
            (or_(*[ArchiveDocument.title.ilike(f"%{t}%") for t in terms]), 0),
            (or_(*[ArchiveDocument.folder_path.ilike(f"%{t}%") for t in terms]), 1),
            else_=2,
        )
        order_cols.append(title_hit)
    if sort == "updated_asc":
        order_cols.append(case((ArchiveDocument.doc_updated_at.is_(None), 1), else_=0))
        order_cols.append(asc(ArchiveDocument.doc_updated_at))
        order_cols.append(asc(ArchiveDocument.id))
    else:
        order_cols.append(case((ArchiveDocument.doc_updated_at.is_(None), 1), else_=0))
        order_cols.append(desc(ArchiveDocument.doc_updated_at))
        order_cols.append(desc(ArchiveDocument.id))

    page_query = query.order_by(*order_cols).offset((page - 1) * size).limit(size)
    if not terms:
        page_query = page_query.options(defer(ArchiveDocument.body_text))
    docs = page_query.all()
    retired = retired_origin_ids(db, library_id, [d.id for d in docs])
    items = [
        _summary(d, _make_snippet(d.body_text, d.excerpt, terms) if terms else d.excerpt, retired=d.id in retired)
        for d in docs
    ]
    return {"items": items, "total": total, "page": page, "size": size, "status_counts": status_counts}


def asset_name(ref: str) -> str:
    """Canonical manifest name for a document-relative image, never an arbitrary object key."""
    clean = unquote((ref or "").split("#")[0].split("?")[0]).strip()
    if not clean or clean.startswith(("/", "~")) or "\\" in clean or "\x00" in clean:
        raise HTTPException(400, "非法图片路径")
    path = PurePosixPath(clean)
    if path.suffix.lower() not in _ALLOWED_IMG_EXTS or ".." in path.parts or ":" in path.parts[0]:
        raise HTTPException(403, "仅允许访问文档目录内的图片资源")
    return path.as_posix()


def exported_bin_name(doc: ArchiveDocument, ref: str) -> str | None:
    """Only the original Yuque exporter layout is eligible for offline PNG recovery."""
    match = _YUQUE_BIN.fullmatch(ref) if doc.source_type == "yuque" else None
    return match[1] if match else None


def manifest_name(doc: ArchiveDocument, ref: str) -> str:
    name = exported_bin_name(doc, ref)
    if name and (doc.object_manifest or {}).get(name, {}).get("mime") == "image/png":
        return name
    return asset_name(ref)


def local_asset(doc: ArchiveDocument | None, ref: str) -> Path:
    """Only a verified file under the original directory may be ingested from disk."""
    if not doc or not doc.local_path:
        raise HTTPException(404, "文档不存在或无本地图片资源")
    return _asset_path(doc, asset_name(ref))


def _asset_path(doc: ArchiveDocument, name: str) -> Path:
    try:
        base_dir = Path(doc.local_path).parent.resolve()
        target = (base_dir / name).resolve()
        target.relative_to(base_dir)
        if name.endswith(".bin") and target != base_dir / name:
            raise HTTPException(403, "不允许通过链接修复图片")
    except (ValueError, OSError, RuntimeError):
        raise HTTPException(403, "无权访问文档目录之外的文件") from None
    if not target.is_file():
        raise HTTPException(404, "本地图片文件不存在")
    return target


@dataclass(frozen=True)
class ArchiveAsset:
    name: str
    size: int
    mtime_ns: int
    path: Path | None = None
    key: str | None = None

    def open(self):
        if self.path is not None:
            return self.path.open("rb")
        return BytesIO(object_storage.read_file(self.key))


def archive_asset(doc: ArchiveDocument | None, ref: str) -> ArchiveAsset:
    """Resolve metadata without reading remote bytes or consulting the old file for a migrated key."""
    if not doc:
        raise HTTPException(404, "文档不存在或无本地图片资源")
    name = manifest_name(doc, ref)
    entry = (doc.object_manifest or {}).get(name)
    if entry is not None:
        filename = PurePosixPath(name)
        if name.endswith(".bin"):
            filename = filename.with_suffix(".png")
        return ArchiveAsset(filename.name, entry["size"], entry["mtime_ns"], key=entry["key"])
    path = local_asset(doc, ref)
    stat = path.stat()
    return ArchiveAsset(path.name, stat.st_size, stat.st_mtime_ns, path=path)


def extract_local_images(doc: ArchiveDocument) -> list[dict]:
    """Return the same relative references for local and migrated documents."""
    body = doc.body_text or ""
    seen: set[str] = set()
    refs = _MD_IMG_REF_RE.findall(body)
    # Template expressions may contain nested quotes and have no local backing file.
    refs.extend(("", raw) for raw in _HTML_IMG_REF_RE.findall(body) if not raw.lstrip().startswith("{{"))
    out = []
    for alt, raw in refs:
        ref = raw.strip()
        if not ref or ref in seen or ref.lower().startswith(("http://", "https://", "data:")):
            continue
        seen.add(ref)
        try:
            exists = archive_asset(doc, ref).size > 0
        except (HTTPException, OSError):
            exists = False
        out.append({"ref": ref, "alt": alt.strip()[:120], "exists": exists})
    return out


def resolve_asset(db: Session, library_id: int, doc_id: int, ref: str) -> ArchiveAsset:
    doc = db.query(ArchiveDocument).options(
        defer(ArchiveDocument.body_text), undefer(ArchiveDocument.object_manifest)
    ).filter_by(library_id=library_id, id=doc_id).first()
    return archive_asset(doc, ref)


def parse_archive_images(db: Session, *, library_id: int, doc_id: int, actor: str, limit: int = 6) -> dict:
    """Compatibility preview for previous clients. Only the reading API can approve notes."""
    doc = _locked_archive(db, library_id, doc_id)
    _require_current_archive(db, doc)
    count = max(1, min(10, limit))
    result = visual_review.enqueue(db, [doc], actor, budget=count, limit=count, force=True)
    record(db, actor, "历史文档视觉解析图片", f"#{doc.id}", f"调用上限 {count} 次，待核对")
    db.commit()
    if not result["batch"]:
        raise HTTPException(422, "当前文档没有可解析的图片，或图片已在队列中")
    for _ in range(result["queued"]):
        if not visual_review.run_one(db, batch_filter=result["batch"]):
            break
    rows = db.query(visual_review.Reading).filter_by(batch_id=result["batch"], status="ready").all()
    preview = "\n\n".join(r.extraction["text"] for r in rows if r.extraction)
    if not preview:
        raise HTTPException(502, "未能提取文字或流程，请在「图文与影响」中查看状态并重试")
    detail = get_archive_doc(db, library_id, doc_id)
    return dict(detail, image_notes="【待核对，请在图文与影响中确认】\n" + preview, pending_review=True)


def get_archive_doc(db: Session, library_id: int, doc_id: int) -> dict:
    doc = db.query(ArchiveDocument).filter_by(library_id=library_id, id=doc_id).first()
    if not doc:
        raise HTTPException(404, "找不到该历史文档")
    data = _summary(doc, retired=is_retired_prd_origin(db, doc))
    data["body_text"] = doc.body_text
    data["image_notes"] = combined_notes(db, doc)
    data["local_images"] = extract_local_images(doc)
    data["local_path"] = doc.local_path
    data["replaced_by"] = None
    if doc.replaced_by_id:
        rep = db.query(ArchiveDocument).options(defer(ArchiveDocument.body_text)).filter_by(
            library_id=library_id, id=doc.replaced_by_id
        ).first()
        if rep:
            data["replaced_by"] = {
                "id": rep.id,
                "title": rep.title,
                "status": rep.status,
                "doc_updated_at": rep.doc_updated_at.isoformat() if rep.doc_updated_at else None,
            }
    data["promoted_source"] = None
    if doc.promoted_source_id:
        src = db.get(EnterpriseSource, doc.promoted_source_id)
        if src:
            data["promoted_source"] = {
                "id": src.id,
                "title": src.title,
                "status": src.status,
                "revision": src.revision,
                "allow_ai": src.allow_ai,
                "allow_product": src.allow_product,
                "folder": src.folder,
            }
    return data


def create_archive_doc(
    db: Session,
    *,
    library_id: int,
    actor: str,
    title: str,
    body_text: str,
    source_type: str = "manual",
    repo: str = "人工补录",
    doc_type: str = "PRD",
    folder_path: str = "",
    url: str = "",
    product: str = "",
    module_name: str = "",
    module_names: list[str] | None = None,
    project: str = "",
    doc_updated_at: str = "",
    status: str = "unverified",
    deprecation_note: str = "",
) -> dict:
    if not db.get(Library, library_id):
        raise HTTPException(404, "资料库不存在")
    _check_status_input(status, deprecation_note)
    _check_archive_url(url)
    clean_body = (body_text or "").replace("\x00", "").strip()
    if not clean_body:
        raise HTTPException(422, "文档正文不能为空")
    parsed_dt = _parse_iso(doc_updated_at) or _utc_now()
    digest = hashlib.sha256((title.strip() + "\n" + clean_body).encode("utf-8")).hexdigest()
    slug = ""
    if url:
        m = _YUQUE_URL_RE.search(url)
        if m:
            slug = m.group(3)
    source_key = f"manual:{uuid4().hex}"
    inferred_prod, inferred_proj = infer_doc_classification(repo, folder_path, title)
    clean_prod = canonical_product(product) if product.strip() else inferred_prod
    clean_proj = canonical_product(project) if project.strip() else inferred_proj
    explicit_mods = _doc_modules(module_name, module_names)
    clean_mods = explicit_mods or infer_modules_for_doc(clean_prod, folder_path, title, clean_body[:280])
    doc = ArchiveDocument(
        library_id=library_id,
        source_key=source_key,
        source_type=source_type if source_type in ("yuque", "feishu", "zentao", "manual") else "manual",
        repo=repo.strip() or "人工补录",
        doc_type=doc_type.strip() or "PRD",
        is_release_log=(doc_type.strip() == "发版日志"),
        title=title.strip()[:512],
        folder_path=folder_path.strip()[:512],
        slug=slug[:128],
        url=url.strip()[:1024],
        product=clean_prod[:128],
        module_name=(clean_mods[0][:128] if clean_mods else ""),
        module_names=clean_mods,
        project=clean_proj[:128],
        doc_updated_at=parsed_dt,
        doc_created_at=parsed_dt,
        status=status,
        deprecation_note=deprecation_note.strip(),
        body_text=clean_body,
        excerpt=_clean_excerpt(clean_body, 280),
        char_count=len(clean_body),
        content_hash=digest,
        reviewed_by=actor if status != "unverified" else "",
        reviewed_at=_utc_now() if status != "unverified" else None,
        imported_at=_utc_now(),
    )
    db.add(doc)
    db.flush()
    record(db, actor, "历史文档补录", f"#{doc.id} · {doc.title[:48]}", f"{doc.source_type} / {STATUS_LABELS.get(status, status)}")
    db.commit()
    return get_archive_doc(db, library_id, doc.id)


def update_status(
    db: Session,
    *,
    library_id: int,
    doc_id: int,
    actor: str,
    status: str,
    deprecation_note: str | None = None,
    replaced_by_id: int | None = None,
    clear_replaced_by: bool = False,
    product: str | None = None,
    module_name: str | None = None,
    module_names: list[str] | None = None,
    project: str | None = None,
    doc_type: str | None = None,
) -> dict:
    doc = _locked_archive(db, library_id, doc_id)
    _require_current_archive(db, doc)
    _check_status_input(status, deprecation_note)
    src = _archive_source(db, doc) if status == "deprecated" and doc.promoted_source_id else None
    if replaced_by_id is not None:
        if replaced_by_id == doc.id:
            raise HTTPException(422, "替代文档不能指向文档自身")
        target = db.query(ArchiveDocument.id).filter_by(library_id=library_id, id=replaced_by_id).first()
        if not target:
            raise HTTPException(404, "指定的替代文档不存在")
        doc.replaced_by_id = replaced_by_id
    elif clear_replaced_by:
        doc.replaced_by_id = None

    old_status = doc.status
    doc.status = status
    if deprecation_note is not None:
        doc.deprecation_note = deprecation_note.strip()
    if status == "verified":
        doc.suspect_deprecated = False
    if src is not None:
        if src.status != "revoked":
            ek.revoke(db, src, actor)
        doc.promoted_source_id = None
    if product is not None:
        doc.product = canonical_product(product)[:128] if product.strip() else ""
    if module_names is not None:
        clean_mods = _doc_modules("", module_names)
        doc.module_names = clean_mods
        doc.module_name = clean_mods[0][:128] if clean_mods else ""
    elif module_name is not None:
        m = module_name.strip()[:128]
        doc.module_name = m
        doc.module_names = [m] if m else []
    if project is not None:
        doc.project = project.strip()[:128]
    if doc_type is not None and doc_type.strip():
        doc.doc_type = doc_type.strip()[:32]
        doc.is_release_log = (doc.doc_type == "发版日志")
    doc.reviewed_by = actor
    doc.reviewed_at = _utc_now()
    record(
        db,
        actor,
        "历史文档纯化标定",
        f"#{doc.id} · {doc.title[:48]}",
        f"{STATUS_LABELS.get(old_status, old_status)} → {STATUS_LABELS.get(status, status)}",
    )
    db.commit()
    return get_archive_doc(db, library_id, doc.id)


def combined_notes(db, doc):
    return "\n\n".join(v for v in (doc.image_notes, visual_review.notes(db,doc)) if v)


def promoted_text(db, doc):
    text = doc.body_text
    if notes := combined_notes(db, doc):
        text += "\n\n## 图片与流程图解析补充\n\n" + notes
    if doc.status == "partial_deprecated" and doc.deprecation_note:
        text = f"【部分废弃批注】{doc.deprecation_note}\n\n{text}"
    return text


def promote_to_enterprise(
    db: Session,
    *,
    library_id: int,
    doc_id: int,
    actor: str,
    folder: str,
    product: str = "",
    module: str = "",
    project: str = "",
    version: str = "",
    domain: str = "",
    knowledge_type: str = "PRD",
    allow_ai: bool = True,
    allow_product: bool = False,
    team_confirmed: bool = False,
) -> dict:
    if not team_confirmed:
        raise HTTPException(422, "需确认该文档正文可在团队权威知识库共享")
    if allow_product and not allow_ai:
        raise HTTPException(422, "产品助手引用需同时允许模型使用")
    if not (folder or "").strip():
        raise HTTPException(422, "请填写权威知识库目录名称")
    doc = _locked_archive(db, library_id, doc_id)
    _require_current_archive(db, doc)
    if doc.status == "deprecated":
        raise HTTPException(409, "已废弃文档不能晋升至权威知识库，请先确认其为现行有效")

    canonical = _archive_url(doc)
    src_kind = doc.source_type if doc.source_type in ("feishu", "zentao", "figma") else "yuque"
    if doc.promoted_source_id:
        source = _archive_source(db, doc)
    else:
        source = (db.query(EnterpriseSource).filter_by(library_id=library_id, url=canonical)
                  .populate_existing().with_for_update().first())
    if source is not None and source.reason == RETIRED_PRD_REASON:
        raise HTTPException(409, RETIRED_PRD_REASON)
    if source is None:
        source = EnterpriseSource(
            library_id=library_id,
            source=src_kind,
            url=canonical,
            folder=folder.strip()[:128],
            product=(product or doc.product).strip()[:128],
            module=module.strip()[:128],
            project=(project or doc.project).strip()[:128],
            version=version.strip()[:128],
            domain=domain.strip()[:128],
            knowledge_type=(knowledge_type or doc.doc_type or "PRD").strip()[:128],
            allow_ai=allow_ai,
            allow_product=allow_product,
            status="pending",
            updated_by=actor,
            checked_at=_utc_now(),
        )
    else:
        source.folder = folder.strip()[:128]
        source.product = (product or doc.product).strip()[:128]
        source.module = module.strip()[:128]
        source.project = (project or doc.project).strip()[:128]
        source.version = version.strip()[:128]
        source.domain = domain.strip()[:128]
        source.knowledge_type = (knowledge_type or doc.doc_type or "PRD").strip()[:128]
        source.allow_ai = allow_ai
        source.allow_product = allow_product

    source.space_id = bind_space(db, library_id).id
    promoted_body = promoted_text(db, doc)

    result = ek.promote_text(db, source, doc.title, promoted_body, actor)
    if doc.source_type == "figma":
        # One canonical node has one approved version. Revoking an older archive
        # must not accidentally revoke the version the admin just selected.
        db.query(ArchiveDocument).filter_by(
            library_id=library_id, source_type="figma", promoted_source_id=source.id,
        ).filter(ArchiveDocument.id != doc.id).update({ArchiveDocument.promoted_source_id: None})
    if doc.status == "unverified":
        doc.status = "verified"
    doc.suspect_deprecated = False
    doc.promoted_source_id = source.id
    from .knowledge_acl import Policy, pin_archive_policy
    if db.get(Policy, source.id):
        db.flush()
        pin_archive_policy(db, source.id)
    doc.reviewed_by = actor
    doc.reviewed_at = _utc_now()
    record(
        db,
        actor,
        "历史文档晋升权威库",
        f"归档 #{doc.id} → 权威 #{source.id}",
        f"{result} · allow_ai={allow_ai} · allow_product={allow_product}",
    )
    db.commit()
    return {
        "result": result,
        "document": get_archive_doc(db, library_id, doc.id),
        "source": {
            "id": source.id,
            "title": source.title,
            "status": source.status,
            "revision": source.revision,
            "parts": source.parts,
            "allow_ai": source.allow_ai,
            "allow_product": source.allow_product,
            "folder": source.folder,
        },
    }


def demote_from_enterprise(
    db: Session,
    *,
    library_id: int,
    doc_id: int,
    actor: str,
) -> dict:
    """将归档文档从顶层 AI 知识库移出（撤回授权、清空分段与缓存，不删除归档原文）。"""
    doc = _locked_archive(db, library_id, doc_id)
    if not doc.promoted_source_id:
        raise HTTPException(409, "该文档当前不在 AI 知识库中")
    source = _archive_source(db, doc)
    revoked_id = doc.promoted_source_id
    if source.status != "revoked":
        ek.revoke(db, source, actor)
    doc.promoted_source_id = None
    doc.reviewed_by = actor
    doc.reviewed_at = _utc_now()
    record(
        db,
        actor,
        "移出AI知识库",
        f"归档 #{doc.id} · 撤回 #{revoked_id}",
        doc.title[:80],
    )
    db.commit()
    return {
        "revoked_source_id": revoked_id,
        "document": get_archive_doc(db, library_id, doc.id),
    }


def analyze_archive_docs(
    db: Session,
    *,
    library_id: int,
    actor: str,
    doc_ids: list[int],
    mode: str = "compare",
    question: str = "",
) -> dict:
    unique_ids = list(dict.fromkeys(doc_ids))
    if not unique_ids or len(unique_ids) > 5:
        raise HTTPException(422, "请人工勾选 1 至 5 篇历史文档再送入 AI 分析")
    docs = (
        db.query(ArchiveDocument)
        .filter(ArchiveDocument.library_id == library_id, ArchiveDocument.id.in_(unique_ids))
        .populate_existing()
        .all()
    )
    if len(docs) != len(unique_ids):
        raise HTTPException(404, "部分勾选的文档不存在或不属于当前资料库")
    from . import knowledge_acl as acl
    acl.require_model_docs(db, acl.actor(db, actor), ArchiveDocument, unique_ids)
    if retired_origin_ids(db, library_id, unique_ids):
        raise HTTPException(409, RETIRED_PRD_REASON)

    # Sort chronologically (oldest → newest) so version evolution is explicit.
    docs.sort(
        key=lambda d: (
            d.doc_updated_at is None,
            d.doc_updated_at or datetime.max.replace(tzinfo=timezone.utc),
            d.id,
        )
    )

    per_doc_budget = min(12000, max(4000, 36000 // len(docs)))
    warnings: list[str] = []
    blocks: list[str] = []
    doc_meta: list[dict] = []

    for idx, doc in enumerate(docs, 1):
        updated = doc.doc_updated_at.strftime("%Y-%m-%d %H:%M") if doc.doc_updated_at else "时间未知"
        status_label = STATUS_LABELS.get(doc.status, doc.status)
        header_lines = [
            f"=== [文档{idx}] {doc.title} ===",
            f"文档ID: #{doc.id} | 来源库: {doc.repo} | 目录: {doc.folder_path or '根目录'} | 类型: {doc.doc_type}",
            f"产品: {doc.product or '未标注'} | 项目: {doc.project or '标准/未标注'} | 真实更新时间: {updated} | 纯化状态: {status_label}",
        ]
        if doc.linked_stories:
            stories_str = "、".join(f"#{s.get('id')}({s.get('status_label') or s.get('status') or ''})" for s in doc.linked_stories[:5])
            header_lines.append(f"关联禅道需求: {stories_str}")
        if doc.status == "partial_deprecated":
            note = doc.deprecation_note or "该文档存在部分已废弃条款，请结合更新的文档谨慎判断"
            header_lines.append(f"【重要废弃批注 — 请忽略已废弃部分】{note}")
            warnings.append(f"[文档{idx}]《{doc.title}》标记为部分废弃，已自动注入废弃批注")
        elif doc.status == "deprecated":
            note = doc.deprecation_note or "该文档已整体废弃"
            header_lines.append(f"【警告：该文档已标记为已废弃，仅作历史演进参照，不可当作现行口径】{note}")
            warnings.append(f"[文档{idx}]《{doc.title}》已标记废弃，仅用于历史演进对比")

        body, truncated = visual_review.prompt_excerpt(
            (doc.body_text or "").strip(), combined_notes(db, doc), per_doc_budget)
        if truncated:
            body += "\n\n[...正文或配图内容已截断...]"
            warnings.append(f"[文档{idx}]《{doc.title}》正文超过 {per_doc_budget} 字，已按预算截断")
        blocks.append("\n".join(header_lines) + "\n\n" + body)
        doc_meta.append({
            "index": idx,
            "id": doc.id,
            "title": doc.title,
            "doc_updated_at": doc.doc_updated_at.isoformat() if doc.doc_updated_at else None,
            "status": doc.status,
            "status_label": status_label,
            "deprecation_note": doc.deprecation_note,
            "truncated": truncated,
        })

    if mode == "summarize":
        task_instruction = (
            "请提炼所选文档的核心业务规则、适用范围（标准产品 vs 定制项目）、关键边界条件与约束，"
            "按条目清晰输出，并在每条结论后用 [文档N] 标注出处。"
        )
    elif mode == "qa" and question.strip():
        task_instruction = (
            f"请严格基于以下人工挑选的历史文档回答用户问题：{question.strip()}\n"
            "若多篇文档存在口径变化或冲突，按真实更新时间从早到晚指出演进差异，严禁脑补文档未提及的规则，并在结论后用 [文档N] 标注出处。"
        )
    else:
        task_instruction = (
            "以下是按真实更新时间从早到晚排列的多篇历史文档。请输出：\n"
            "1. **版本演进与口径差异对照**：列出哪些规则被新增、修改、放宽/收紧或废弃（标注 [文档N] 及更新时间）；\n"
            "2. **疑似冲突与待核验点**：指出文档间互相矛盾或未交代清楚的边界；\n"
            "3. **纯化标定建议**：建议哪篇可标为「现行有效」、哪篇适合标为「部分废弃」或「已废弃」以及建议填写的废弃批注。"
        )
        if question.strip():
            task_instruction += f"\n\n用户补充关注点：{question.strip()}"

    system_prompt = (
        "你是 AnTank 资深产品与测试知识分析助手。用户正在对历史文档做人工核验与纯化。\n"
        "硬性原则：\n"
        "1. 严格以提供的文档内容为依据，每个结论必须用 [文档1]..[文档N] 标注来源；\n"
        "2. 若某文档带有【重要废弃批注】，必须严格忽略其中指明的已废弃条款；若标记为【已废弃】，只能作为历史对照，不能当作现行规则；\n"
        "3. 多篇文档按真实更新时间从早到晚排列，若存在冲突请明确指出时间先后与差异，不要擅自合并抹平。"
    )
    user_prompt = task_instruction + "\n\n" + "\n\n".join(blocks)

    from ..ai_platform.activity_sources import archive_pin
    pins = [archive_pin(d) for d in docs]
    record(
        db,
        actor,
        "历史文档人工喂AI分析",
        ",".join(f"#{d.id}" for d in docs),
        f"mode={mode} · {len(docs)} 篇",
    )
    db.commit()  # release DB transaction before calling LLM

    client = llm.scene_client(llm.chat_client(), "kasiqa.analyze")
    if client is None:
        raise HTTPException(503, "当前未配置可用对话模型，请先在「平台管理 → 模型设置」检查配置")

    trace = f"archive-{uuid4().hex[:12]}"
    try:
        from ..ai_platform.data_safety import local_only
        with local_only(), gateway.track(actor, trace):
            response = gateway.complete(
                client,
                "kasiqa.analyze",
                citations=pins,
                temperature=0.1,
                max_tokens=2000,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            )
        answer = (response.choices[0].message.content or "").strip()
    except Exception as exc:
        log.warning("Archive AI analysis failed: %s", exc)
        raise HTTPException(502, f"AI 分析调用失败：{exc}") from None

    acl.require_model_docs(db, acl.actor(db, actor), ArchiveDocument, unique_ids)
    if retired_origin_ids(db, library_id, unique_ids):
        raise HTTPException(409, RETIRED_PRD_REASON)
    return {
        "mode": mode,
        "question": question.strip(),
        "answer": answer,
        "docs": doc_meta,
        "warnings": warnings,
    }


def _load_zentao_slug_map(zentao_json_paths: list[Path]) -> dict[str, list[dict]]:
    slug_map: dict[str, list[dict]] = {}
    for path in zentao_json_paths:
        if not path.exists():
            continue
        rows = json.loads(path.read_text(encoding="utf-8"))
        for row in rows:
            story_brief = {
                "id": str(row.get("id") or ""),
                "title": str(row.get("title") or "")[:120],
                "year": str(row.get("year_project") or ""),
                "product": str(row.get("product_name") or ""),
                "status": str(row.get("status") or ""),
                "status_label": str(row.get("status_label") or ""),
                "closed_reason": str(row.get("closed_reason") or ""),
                "url": str(row.get("url") or ""),
            }
            for link in row.get("yuque_links") or []:
                m = _YUQUE_URL_RE.search(link or "")
                if not m:
                    continue
                slug = m.group(3)
                items = slug_map.setdefault(slug, [])
                if not any(x["id"] == story_brief["id"] for x in items):
                    items.append(story_brief)
    return slug_map


def _archive_files_changed(doc: ArchiveDocument, md_file: Path) -> bool:
    """A local export may replace images while the document text stays unchanged."""
    if settings.OBJECT_STORAGE_BACKEND != "s3":
        return False
    if str(md_file) != doc.local_path or not doc.object_manifest:
        return True
    for name, path in object_storage.archive_paths(doc, lambda *_: None):
        old = doc.object_manifest.get(name)
        stat = path.stat()
        if not old or old["size"] != stat.st_size or old["mtime_ns"] != stat.st_mtime_ns:
            return True
    return False


def import_local_yuque(
    db: Session,
    *,
    library_id: int,
    root_dir: Path,
    zentao_json_paths: list[Path] | None = None,
    actor: str = "admin",
) -> dict:
    """幂等导入本地语雀目录（优先读取 progress.json 真实 contentUpdatedAt），绝不覆盖人工纯化状态。"""
    if not root_dir.exists() or not root_dir.is_dir():
        raise ValueError(f"语雀根目录不存在：{root_dir}")
    slug_stories = _load_zentao_slug_map(zentao_json_paths or [])
    existing = db.query(ArchiveDocument).filter_by(library_id=library_id)
    if settings.OBJECT_STORAGE_BACKEND == "s3":
        existing = existing.options(undefer(ArchiveDocument.object_manifest))
    existing_map = {row.source_key: row for row in existing}
    now = _utc_now()
    stats = {"imported": 0, "updated": 0, "unchanged": 0, "skipped": 0, "linked_docs": 0, "suspect_deprecated": 0}

    for repo_dir in sorted(p for p in root_dir.iterdir() if p.is_dir() and not p.name.startswith(".") and p.name != "禅道"):
        repo = repo_dir.name
        progress_file = repo_dir / "progress.json"
        meta_by_rel: dict[str, dict] = {}
        if progress_file.exists():
            try:
                raw_progress = json.loads(progress_file.read_text(encoding="utf-8"))
                entries = raw_progress if isinstance(raw_progress, list) else list(raw_progress.values())
                for item in entries:
                    if not isinstance(item, dict):
                        continue
                    rel = (item.get("path") or "").lstrip("/")
                    if rel:
                        meta_by_rel[rel] = item
            except Exception as exc:  # noqa: BLE001
                log.warning("Failed reading %s: %s", progress_file, exc)

        for md_file in sorted(repo_dir.rglob("*.md")):
            rel = md_file.relative_to(repo_dir).as_posix()
            if md_file.name.lower() == "index.md" and rel not in meta_by_rel:
                # Skip Yuque exporter auto-generated directory table-of-contents files
                stats["skipped"] += 1
                continue
            meta = meta_by_rel.get(rel) or {}
            toc = meta.get("toc") if isinstance(meta.get("toc"), dict) else {}
            try:
                body = md_file.read_text(encoding="utf-8", errors="ignore").replace("\x00", "")
            except OSError:
                stats["skipped"] += 1
                continue

            path_titles = meta.get("pathTitleList") if isinstance(meta.get("pathTitleList"), list) else []
            title = (toc.get("title") or (path_titles[-1] if path_titles else "") or md_file.stem).strip()[:512]
            folder_parts = path_titles[:-1] if len(path_titles) > 1 else list(md_file.relative_to(repo_dir).parts[:-1])
            folder_path = " / ".join(str(x).strip() for x in folder_parts if str(x).strip())[:512]
            slug = str(toc.get("url") or "").strip()[:128]
            doc_updated_at = (
                _parse_iso(meta.get("contentUpdatedAt"))
                or _parse_iso(meta.get("publishedAt"))
                or datetime.fromtimestamp(md_file.stat().st_mtime, tz=timezone.utc)
            )
            doc_created_at = _parse_iso(meta.get("createAt")) or _parse_iso(meta.get("firstPublishedAt"))

            doc_type, is_release_log, product, project = _infer_doc_meta(repo, folder_path, title)
            stories = slug_stories.get(slug, []) if slug else []
            suspect = False
            if stories:
                stats["linked_docs"] += 1
                cancelled_reasons = {"cancel", "willnotdo", "duplicate"}
                if all((s.get("closed_reason") or "").lower() in cancelled_reasons for s in stories):
                    suspect = True
                    stats["suspect_deprecated"] += 1
                # Inherit Zentao product if inferred product is blank
                if not product:
                    first_prod = next((s.get("product") or "" for s in stories if s.get("product")), "")
                    if first_prod.startswith("【标准产品】"):
                        product = first_prod.removeprefix("【标准产品】").strip()[:128]
                    elif first_prod.startswith("【定制】") and not project:
                        project = first_prod.removeprefix("【定制】").strip()[:128]

            digest = hashlib.sha256((title + "\n" + body).encode("utf-8")).hexdigest()
            source_key = f"yuque:{repo}:{rel}"[:256]
            excerpt = _clean_excerpt(body, 280)
            row = existing_map.get(source_key)

            if row is None:
                row = ArchiveDocument(
                    library_id=library_id,
                    source_key=source_key,
                    source_type="yuque",
                    repo=repo[:128],
                    doc_type=doc_type,
                    is_release_log=is_release_log,
                    title=title,
                    folder_path=folder_path,
                    slug=slug,
                    url="",
                    local_path=str(md_file)[:1024],
                    product=product[:128],
                    project=project[:128],
                    doc_updated_at=doc_updated_at,
                    doc_created_at=doc_created_at,
                    status="unverified",
                    deprecation_note="",
                    linked_stories=stories,
                    suspect_deprecated=suspect,
                    body_text=body,
                    excerpt=excerpt,
                    char_count=len(body),
                    content_hash=digest,
                    imported_at=now,
                )
                db.add(row)
                existing_map[source_key] = row
                stats["imported"] += 1
            else:
                changed = (
                    row.content_hash != digest
                    or row.slug != slug
                    or not _same_dt(row.doc_updated_at, doc_updated_at)
                    or (row.linked_stories or []) != stories
                    or row.folder_path != folder_path
                    or _archive_files_changed(row, md_file)
                )
                if changed:
                    row = _locked_archive(db, library_id, row.id)
                    if row.deprecation_note.startswith(RETIRED_PRD_REASON) and is_retired_prd_origin(db, row):
                        stats["skipped"] += 1
                        continue
                    row.title = title
                    row.folder_path = folder_path
                    row.slug = slug
                    row.local_path = str(md_file)[:1024]
                    row.doc_updated_at = doc_updated_at
                    row.doc_created_at = doc_created_at
                    row.body_text = body
                    row.excerpt = excerpt
                    row.char_count = len(body)
                    row.content_hash = digest
                    row.linked_stories = stories
                    # Preserve human purification decisions!
                    if row.status == "unverified":
                        row.suspect_deprecated = suspect
                    if not row.product and product:
                        row.product = product[:128]
                    if not row.project and project:
                        row.project = project[:128]
                    row.imported_at = now
                    stats["updated"] += 1
                else:
                    stats["unchanged"] += 1
                    continue
            object_storage.sync_archive(db, row)

        db.flush()

    record(
        db,
        actor,
        "导入本地语雀归档",
        str(root_dir.name),
        f"新增 {stats['imported']} / 更新 {stats['updated']} / 无变化 {stats['unchanged']} / 禅道命中 {stats['linked_docs']}",
    )
    db.commit()
    return stats


_ZENTAO_REQ_VIEW_RE = re.compile(r"/(?:requirement|story|projectstory)-view-(\d+)", re.I)


def _check_zentao_base(base_url: str) -> str:
    from urllib.parse import urlparse

    p = urlparse(base_url)
    if p.scheme not in ("http", "https") or not p.netloc:
        raise ZentaoError("禅道地址无效")
    if settings.ZENTAO_ACCOUNT and not settings.ZENTAO_BASE_URL:
        raise ZentaoError("请先在系统环境配置公司禅道地址 ZENTAO_BASE_URL")
    if settings.ZENTAO_BASE_URL:
        configured = urlparse(settings.ZENTAO_BASE_URL)
        allow = configured.netloc
        if (
            not allow
            or p.netloc != allow
            or p.scheme != configured.scheme
            or not p.path.rstrip("/").startswith(configured.path.rstrip("/"))
        ):
            raise ZentaoError(f"仅支持公司禅道地址：{allow}")
    return base_url


def _parse_any_zentao_story(raw: str) -> dict | None:
    """识别禅道需求号（#6004 / 6004）或禅道 Story / UR 链接，非禅道地址返回 None。"""
    from urllib.parse import urlparse

    s = (raw or "").strip()
    if not s:
        return None
    if re.fullmatch(r"#?[1-9][0-9]*", s):
        info = parse_story_url(s)
        _check_zentao_base(info["base_url"])
        return info
    parsed = urlparse(s)
    host = (parsed.hostname or "").lower()
    cfg_host = (urlparse(settings.ZENTAO_BASE_URL or "").hostname or "").lower()
    if parsed.scheme in ("http", "https") and host and (host.endswith(".chandao.net") or (cfg_host and host == cfg_host)):
        try:
            info = parse_story_url(s)
            _check_zentao_base(info["base_url"])
            return info
        except ZentaoError:
            m = _ZENTAO_REQ_VIEW_RE.search(parsed.path)
            if m:
                prefix = parsed.path.rsplit("/", 1)[0] + "/"
                base = f"{parsed.scheme}://{parsed.netloc}{prefix}"
                _check_zentao_base(base)
                return {"base_url": base, "story_id": int(m.group(1)), "execution_id": None, "url": s}
            raise
    return None


def _persist_synced_markdown(
    source_type: str, slug_hint: str, title: str, url: str, body: str,
    *, library_id: int, preview: bytes | None = None,
) -> str:
    safe = re.sub(r"[^0-9A-Za-z_\-\u4e00-\u9fff]+", "_", slug_hint or title)[:80].strip("_") or uuid4().hex[:12]
    folder = Path(settings.DATA_DIR) / "synced_prds" / source_type
    if source_type in ("manual", "figma"):
        # Local images must be scoped to this document directory.
        folder = folder / str(library_id) / safe
    folder.mkdir(parents=True, exist_ok=True)
    if preview:
        (folder / "preview.png").write_bytes(preview)
    target = folder / f"{safe}.md"
    header = f"# {title}\n\n" + (f"> 来源：{url}\n\n" if url else "")
    target.write_text(header + body, encoding="utf-8")
    return str(target)


def _link_story(row: ArchiveDocument, story: dict) -> None:
    stories = row.linked_stories or []
    if not any(str(s.get("id")) == str(story["id"]) for s in stories):
        row.linked_stories = [*stories, story]


def _upsert_and_maybe_promote(
    db: Session,
    *,
    library_id: int,
    actor: str,
    can_promote: bool,
    auto_promote: bool,
    source_key: str,
    source_type: str,
    repo: str,
    doc_type: str,
    title: str,
    url: str,
    body_text: str,
    product_override: str = "",
    module_names_override: list[str] | None = None,
    project_override: str = "",
    story_hint_product: str = "",
    story_hint_module: str = "",
    story_ref: dict | None = None,
    preview: bytes | None = None,
    assets: dict[str, bytes] | None = None,
    last_modified: str = "",
    original: tuple[str, bytes, str] | None = None,
) -> dict:
    now = _utc_now()
    clean_title = (title or "").strip()[:512] or "未命名文档"
    clean_body = (body_text or "").replace("\x00", "").strip()
    if not clean_body:
        raise ValueError("读取到的文档正文为空")
    digest = hashlib.sha256((clean_title + "\n" + clean_body).encode("utf-8")).hexdigest()

    row = db.query(ArchiveDocument).filter_by(library_id=library_id, source_key=source_key).first()
    is_figma = source_type == "figma"
    if row is None and url and not is_figma:
        row = db.query(ArchiveDocument).filter_by(library_id=library_id, url=url).order_by(ArchiveDocument.id).first()
    if row is not None:
        row = _locked_archive(db, library_id, row.id)
        _require_current_archive(db, row)

    inferred_prod, inferred_proj = infer_doc_classification(
        repo,
        story_hint_module,
        f"{story_hint_product} {clean_title}",
        [story_ref] if story_ref else None,
    )
    clean_prod = canonical_product(product_override) if product_override.strip() else (
        canonical_product(story_hint_product) if story_hint_product.strip() and canonical_product(story_hint_product) in PRODUCT_CATEGORY else inferred_prod
    )
    clean_proj = canonical_product(project_override) if project_override.strip() else inferred_proj
    if clean_proj and PRODUCT_CATEGORY.get(clean_proj) == "标准产品":
        clean_proj = ""

    explicit_mods = _doc_modules("", module_names_override) if module_names_override else []
    clean_mods = explicit_mods or infer_modules_for_doc(
        clean_prod, story_hint_module, clean_title, clean_body[:280]
    )

    slug = ""
    if source_type == "yuque" and url:
        m = _YUQUE_URL_RE.search(url)
        if m:
            slug = m.group(3)[:128]
    elif source_type == "zentao" and story_ref:
        slug = f"story-{story_ref['id']}"
    else:
        slug = hashlib.sha1(source_key.encode("utf-8")).hexdigest()[:16]

    # A second fetch of the same version may repair a missing preview. Never
    # downgrade a complete snapshot when Figma's renderer is unavailable.
    keep_snapshot = is_figma and row is not None and (not preview or any(i["exists"] for i in extract_local_images(row)))
    if keep_snapshot:
        local_md = row.local_path
        clean_title, clean_body, digest = row.title, row.body_text, row.content_hash
    else:
        local_md = _persist_synced_markdown(
            source_type, slug, clean_title, url, clean_body, library_id=library_id, preview=preview,
        )

    for name, blob in (assets or {}).items():
        target = Path(local_md).parent / name
        if not target.exists():
            target.write_bytes(blob)

    # Link batches report errors per source and commit the other items. Isolate a
    # failed upload from the rest of the batch before any knowledge promotion.
    savepoint = settings.OBJECT_STORAGE_BACKEND == "s3" and not is_figma and original is None
    with db.begin_nested() if savepoint else nullcontext():
        action = "imported"
        if row is None:
            stories = [story_ref] if story_ref else []
            row = ArchiveDocument(
                library_id=library_id,
                source_key=source_key[:256],
                source_type=source_type,
                repo=repo[:128],
                doc_type=(doc_type or "PRD")[:32],
                is_release_log=((doc_type or "PRD") == "发版日志"),
                title=clean_title,
                folder_path=repo[:512],
                slug=slug[:128],
                url=url[:1024],
                local_path=local_md[:1024],
                product=clean_prod[:128],
                module_name=(clean_mods[0][:128] if clean_mods else ""),
                module_names=clean_mods,
                project=clean_proj[:128],
                doc_updated_at=_parse_iso(last_modified) if is_figma else now,
                doc_created_at=None if is_figma else now,
                status="unverified" if is_figma else "verified",
                deprecation_note="",
                linked_stories=stories,
                suspect_deprecated=False,
                body_text=clean_body,
                excerpt=_clean_excerpt(clean_body, 280),
                char_count=len(clean_body),
                content_hash=digest,
                reviewed_by="" if is_figma else actor,
                reviewed_at=None if is_figma else now,
                imported_at=now,
            )
            db.add(row)
        else:
            action = "updated" if row.content_hash != digest else "unchanged"
            row.title = clean_title
            if url:
                row.url = url[:1024]
            row.local_path = local_md[:1024]
            row.body_text = clean_body
            row.excerpt = _clean_excerpt(clean_body, 280)
            row.char_count = len(clean_body)
            if row.content_hash != digest:
                row.content_hash = digest
                row.doc_updated_at = _parse_iso(last_modified) if is_figma else now
            if product_override.strip() or not row.product:
                row.product = clean_prod[:128]
            if explicit_mods or not _doc_modules(row.module_name, row.module_names):
                row.module_names = clean_mods
                row.module_name = clean_mods[0][:128] if clean_mods else ""
            if can_promote and (project_override.strip() or not row.project):
                row.project = clean_proj[:128]
            if story_ref:
                _link_story(row, story_ref)
            if not is_figma:
                if row.status != "deprecated":
                    row.status = "verified"
                    row.suspect_deprecated = False
                row.reviewed_by = actor
                row.reviewed_at = now
                row.imported_at = now

        if not keep_snapshot:
            object_storage.sync_archive(db, row, original=original)
        db.flush()

    kb_synced = False
    kb_result = ""
    if auto_promote and can_promote and not is_figma and row.status != "deprecated":
        folder = " / ".join(x for x in (row.product, row.module_name) if x) or row.repo or "地址导入"
        is_std = PRODUCT_CATEGORY.get(row.product) == "标准产品"
        src_proj = "" if is_std else (row.project if row.project != row.product else "")
        prom = promote_to_enterprise(
            db,
            library_id=library_id,
            doc_id=row.id,
            actor=actor,
            folder=folder,
            product=row.product,
            module=row.module_name,
            project=src_proj,
            knowledge_type=row.doc_type or "PRD",
            allow_ai=True,
            allow_product=True,
            team_confirmed=True,
        )
        kb_synced = True
        kb_result = prom["result"]

    return {
        "status": "ok",
        "action": action,
        "source_type": source_type,
        "archive_status": row.status,
        "doc_id": row.id,
        "title": row.title,
        "url": row.url,
        "product": row.product,
        "module_names": _doc_modules(row.module_name, row.module_names),
        "char_count": row.char_count,
        "kb_synced": kb_synced,
        "kb_result": kb_result,
        "promoted_source_id": row.promoted_source_id,
    }


def _figma_snapshot(design: dict) -> dict:
    """Convert a validated Figma read into a self-contained archive document."""
    url = design["source_url"]
    node = design.get("node_id") or ""
    text = (design.get("text") or "").strip()
    preview = design.get("image") if node else None
    version = design["version"]
    key = f"figma:{design['file_key']}:{node or 'file'}:{version}"
    if len(key) > 256:
        key = "figma:" + hashlib.sha256(key.encode()).hexdigest()
    lines = [f"[打开 Figma 原稿]({url})", f"版本：{version}"]
    if node:
        lines.append(f"节点：{node}")
    if design.get("fetched_at"):
        lines.append(f"读取时间：{design['fetched_at']}")
    if preview:
        lines.append("![Figma 画框预览](preview.png)")
    warning = design.get("warning") or ""
    if not preview and not warning:
        warning = ("未取得画框截图，请稍后重新导入。" if node else
                   "整份文件仅归档结构及画框链接。如需截图，请另行导入具体画框链接。")
    if warning:
        lines.append(warning)
    if text:
        # Treat user-authored layer text as plain content, never as remote images.
        lines.extend(["## 设计内容" if node else "## 文件结构", text.replace("![", "！[")])
    if design.get("frames"):
        lines.append("## 画框链接")
        for frame in design["frames"]:
            name = " ".join(frame["name"].split()).replace("[", "［").replace("]", "］") or "画框"
            lines.append(f"- [{name}]({frame['url']})")
    return {
        "source_key": key, "source_type": "figma", "repo": "Figma", "doc_type": "设计稿",
        "title": f"{design['title']} · 版本 {version}", "url": url,
        "body_text": "\n\n".join(lines), "last_modified": design.get("last_modified") or "",
        "preview": preview, "warning": warning,
    }


def import_archive_from_links(
    db: Session,
    *,
    library_id: int,
    actor: str,
    can_promote: bool,
    urls: list[str],
    product: str = "",
    module_names: list[str] | None = None,
    project: str = "",
    doc_type: str = "PRD",
    auto_promote: bool = True,
) -> dict:
    """按链接归档文档。Figma 设计稿始终由管理员另行确认是否加入 AI 知识库。"""
    if not db.get(Library, library_id):
        raise HTTPException(404, "资料库不存在")
    cleaned_lines = list(dict.fromkeys(u.strip() for u in urls if u and u.strip()))
    if not cleaned_lines:
        raise HTTPException(422, "请至少输入一条禅道、飞书、语雀或 Figma 地址")
    if len(cleaned_lines) > 20:
        raise HTTPException(422, "单次最多导入 20 条地址")

    results: list[dict] = []
    seen_doc_urls: set[str] = set()
    figma_ids: dict[str, int] = {}

    def import_figma(link: str, story: dict | None = None, module: str = "") -> None:
        origin = {"from_story": story["id"]} if story else {}
        canon = ""
        try:
            canon = ext.canonical_figma_url(link)
            if canon in figma_ids:
                if story:
                    _link_story(db.get(ArchiveDocument, figma_ids[canon]), story)
                return
            design = ext.fetch_figma(canon)
            snapshot = _figma_snapshot(design)
            warning = snapshot.pop("warning")
            with db.begin_nested():
                item = _upsert_and_maybe_promote(
                    db, library_id=library_id, actor=actor, can_promote=can_promote, auto_promote=False,
                    product_override=product, module_names_override=module_names, project_override=project,
                    story_hint_product=(story or {}).get("product", ""), story_hint_module=module,
                    story_ref=story, **snapshot,
                )
                design_graph.store_archive(db, db.get(ArchiveDocument, item["doc_id"]), design.get("graph"))
            figma_ids[canon] = item["doc_id"]
            results.append({**item, **origin, "input": canon, "warning": warning})
        except Exception as exc:  # Keep the story and the rest of the batch on a partial failure.
            message = str(exc) if isinstance(exc, ext.SourceError) else "Figma 归档失败，请稍后重试"
            log.warning("Figma archive import failed (%s)", type(exc).__name__)
            results.append({"status": "failed", "input": canon or "Figma", "source_type": "figma",
                            "message": message, **origin})

    for raw in Credentials().links(cleaned_lines):
        if not raw:
            results.append({"status": "failed", "input": "链接已隔离", "source_type": "other",
                            "message": "链接含配置值，未读取。请补充不含凭据的链接。"})
            continue
        # 1. Check if Zentao Story URL or ID (#6004 / story-view-6004.html / execution-storyView-...)
        try:
            zt_info = _parse_any_zentao_story(raw)
        except ZentaoError as exc:
            results.append({"status": "failed", "input": raw, "source_type": "zentao", "message": str(exc)})
            continue

        if zt_info is not None:
            try:
                from urllib.parse import urlparse

                with ZentaoClient(zt_info["base_url"]) as zc:
                    s = zc.get_story(zt_info["story_id"], zt_info["execution_id"])
                    spec = ext.html_to_text(s.get("spec") or "")
                    verify = ext.html_to_text(s.get("verify") or "")
                    head = [f"禅道需求 #{s['id']}：{s['title']}"]
                    for label, key in (
                        ("所属产品", "product"),
                        ("所属模块", "module"),
                        ("需求状态", "status"),
                        ("所处阶段", "stage"),
                        ("优先级", "pri"),
                    ):
                        if s.get(key) not in (None, "", "/"):
                            head.append(f"{label}：{s[key]}")
                    body = "\n".join(head) + f"\n\n## 需求描述\n{spec or '（空）'}"
                    if verify and verify not in ("（空）", "(空)"):
                        body += f"\n\n## 验收标准\n{verify}"
                    ocr = zc.ocr_inline_images((s.get("spec") or "") + (s.get("verify") or ""), attachments=s.get("files") or [])
                    embedded_links = ext.extract_links(s.get("spec") or "", s.get("verify") or "")
                    body, s, embedded_links = redact_snapshot(body, ocr, s, embedded_links)
                    story_url = zt_info["url"] or s.get("url") or f"{zt_info['base_url']}story-view-{s['id']}.html"
                    zt_host = urlparse(zc.base).netloc

                # The story itself may be promoted. Strip transient Figma sharing
                # parameters here too, including links outside the read limit.
                for link in sorted(embedded_links, key=len, reverse=True):
                    if ext.classify_link(link) == "figma":
                        try:
                            safe_link = ext.canonical_figma_url(link)
                        except ext.SourceError:
                            safe_link = "（Figma 设计链接无效）"
                        body = body.replace(link, safe_link)

                story_ref = {
                    "id": str(s["id"]),
                    "title": s["title"],
                    "product": s.get("product") or "",
                    "status": s.get("status") or "",
                    "url": story_url,
                }
                item = _upsert_and_maybe_promote(
                    db,
                    library_id=library_id,
                    actor=actor,
                    can_promote=can_promote,
                    auto_promote=auto_promote,
                    source_key=f"zentao:story:{s['id']}",
                    source_type="zentao",
                    repo="禅道需求",
                    doc_type=doc_type or "PRD",
                    title=f"【禅道 #{s['id']}】{s['title']}",
                    url=story_url,
                    body_text=body,
                    product_override=product,
                    module_names_override=module_names,
                    project_override=project,
                    story_hint_product=str(s.get("product") or ""),
                    story_hint_module=str(s.get("module") or ""),
                    story_ref=story_ref,
                )
                item["input"] = raw
                results.append(item)

                # Keep the existing limit on linked documents per story.
                for link in embedded_links[:8]:
                    if not link or urlparse(link).netloc == zt_host:
                        continue
                    ltype = ext.classify_link(link)
                    if ltype == "figma":
                        import_figma(link, story_ref, str(s.get("module") or ""))
                        continue
                    if ltype not in ("feishu", "yuque"):
                        continue
                    try:
                        canon_link = ek.canonical_url(link)
                    except ValueError:
                        continue
                    if canon_link in seen_doc_urls:
                        continue
                    seen_doc_urls.add(canon_link)
                    try:
                        _check_archive_url(canon_link)
                        fetched = ext.fetch_yuque(canon_link, actor) if ltype == "yuque" else ext.fetch_feishu(canon_link)
                        sub = _upsert_and_maybe_promote(
                            db,
                            library_id=library_id,
                            actor=actor,
                            can_promote=can_promote,
                            auto_promote=auto_promote,
                            source_key=f"link:{canon_link}",
                            source_type=ltype,
                            repo="飞书关联文档" if ltype == "feishu" else "Antank产品文档",
                            doc_type=doc_type or "PRD",
                            title=fetched["title"],
                            url=canon_link,
                            body_text=fetched["text"],
                            product_override=product,
                            module_names_override=module_names,
                            project_override=project,
                            story_hint_product=str(s.get("product") or ""),
                            story_hint_module=str(s.get("module") or ""),
                            story_ref=story_ref,
                        )
                        sub["input"] = canon_link
                        sub["from_story"] = str(s["id"])
                        results.append(sub)
                    except Exception as sub_exc:  # noqa: BLE001
                        results.append({
                            "status": "failed",
                            "input": canon_link,
                            "source_type": ltype,
                            "from_story": str(s["id"]),
                            "message": f"禅道关联文档拉取失败：{sub_exc}",
                        })
            except Exception as exc:  # noqa: BLE001
                results.append({"status": "failed", "input": raw, "source_type": "zentao", "message": str(exc)})
            continue

        # 2. Direct document or design URL
        typ = ext.classify_link(raw)
        if typ == "figma":
            import_figma(raw)
            continue
        if typ in ("feishu", "yuque"):
            try:
                canon = ek.canonical_url(raw)
                _check_archive_url(canon)
                if canon in seen_doc_urls:
                    continue
                seen_doc_urls.add(canon)
                fetched = ext.fetch_yuque(canon, actor) if typ == "yuque" else ext.fetch_feishu(canon)
                item = _upsert_and_maybe_promote(
                    db,
                    library_id=library_id,
                    actor=actor,
                    can_promote=can_promote,
                    auto_promote=auto_promote,
                    source_key=f"link:{canon}",
                    source_type=typ,
                    repo="飞书关联文档" if typ == "feishu" else "Antank产品文档",
                    doc_type=doc_type or "PRD",
                    title=fetched["title"],
                    url=canon,
                    body_text=fetched["text"],
                    product_override=product,
                    module_names_override=module_names,
                    project_override=project,
                )
                item["input"] = raw
                results.append(item)
            except Exception as exc:  # noqa: BLE001
                results.append({"status": "failed", "input": raw, "source_type": typ, "message": str(exc)})
            continue

        results.append({
            "status": "failed",
            "input": raw,
            "source_type": "other",
            "message": "不支持的地址格式：请输入禅道需求地址/编号（如 #6004）、飞书、语雀或 Figma 链接",
        })

    ok_items = [r for r in results if r.get("status") == "ok"]
    fail_items = [r for r in results if r.get("status") != "ok"]
    record(
        db,
        actor,
        "地址导入知识文档",
        f"库 #{library_id} · 输入 {len(cleaned_lines)} 条",
        f"成功 {len(ok_items)} 篇 / 失败 {len(fail_items)} 条",
    )
    db.commit()
    return {
        "items": results,
        "ok_count": len(ok_items),
        "kb_count": sum(1 for r in ok_items if r.get("kb_synced")),
        "failed_count": len(fail_items),
    }


def upload_archive_file(
    db: Session,
    *,
    library_id: int,
    actor: str,
    can_promote: bool,
    filename: str,
    mime: str,
    data: bytes,
    product: str = "",
    module_names: list[str] | None = None,
    project: str = "",
    doc_type: str = "PRD",
    auto_promote: bool = True,
) -> dict:
    """上传本地文档（Word/PDF/Markdown/TXT/Excel）解析正文进入文档库并可选同步至 AI 知识库。"""
    if not db.get(Library, library_id):
        raise HTTPException(404, "资料库不存在")
    if not data:
        raise HTTPException(422, "上传文件不能为空")
    limit = max_upload_bytes()
    if len(data) > limit:
        raise HTTPException(413, f"文件超过单文件大小上限（{limit // (1024 * 1024)} MB）")

    ext_name = Path(filename or "upload.txt").suffix.lower()
    allowed = {".md", ".txt", ".docx", ".doc", ".pdf", ".xlsx", ".csv"}
    pictures = {".png", ".jpg", ".jpeg", ".webp"}
    if ext_name not in allowed | pictures:
        raise HTTPException(422, "支持 Word、PDF、Markdown、TXT、Excel、CSV 和 PNG/JPEG/WebP 图片")

    folder = Path(settings.DATA_DIR) / "synced_prds" / "uploads"
    folder.mkdir(parents=True, exist_ok=True)
    saved_path = folder / f"{uuid4().hex}{ext_name}"
    caption, extracted = "", ""
    if ext_name not in pictures:
        saved_path.write_bytes(data)
        try:
            caption, extracted = doc_parser.parse_file(str(saved_path), filename, "", embedded_ocr=False)
        finally:
            saved_path.unlink(missing_ok=True)
    clean_text, assets = visual_review.extract_upload(data, filename, (extracted or "").replace("\x00","").strip())
    if not extracted.strip() and not assets:
        raise HTTPException(422, caption or "未能从文件中提取出有效文字或图片")

    title = Path(filename).stem.strip() or "上传文档"
    file_hash = hashlib.sha256(data).hexdigest()[:24]
    item = _upsert_and_maybe_promote(
        db,
        library_id=library_id,
        actor=actor,
        can_promote=can_promote,
        auto_promote=auto_promote and not assets,
        assets=assets,
        original=(filename, data, mime),
        source_key=f"upload:{file_hash}",
        source_type="manual",
        repo="本地上传",
        doc_type=doc_type or "PRD",
        title=title,
        url="",
        body_text=clean_text,
        product_override=product,
        module_names_override=module_names,
        project_override=project,
    )
    if assets:
        doc = db.get(ArchiveDocument, item["doc_id"])
        item["reading"] = visual_review.enqueue(db,[doc],actor)
        item["kb_result"] = "含图片，待核对后由管理员同步"
    record(db, actor, "上传本地知识文档", f"#{item['doc_id']} · {title[:48]}", f"{len(clean_text)} 字 · kb={item['kb_synced']}")
    db.commit()
    return item

