"""AnTank knowledge service. Its consumers supply a user, tenant/library and business scope.

The pilot stores only team-approved product text. Rights to consult a document and
rights to submit it to a model are separate. No task, attachment or case is created.
"""

import hashlib
import logging
import re
import threading
from collections import Counter, OrderedDict, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from math import log1p
from urllib.parse import parse_qs, urlencode, urlsplit

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..domain.product_catalog import (
    PRODUCT_FULL_LABEL, STANDARD_PRODUCTS, exact_product_aliases, search_terms_for_product,
)
from ..models import (
    ArchiveDocument,
    FeatureSpec,
    EnterpriseChange as Change,
    EnterprisePassage as Passage,
    EnterpriseSource as Source,
    Space,
)
from . import document_flow, external_docs as ext, llm, yuque_agent
from .audit import record
from .search_index import tokenize

log = logging.getLogger(__name__)

_LEARNING_PRODUCTS = frozenset(
    label for name in STANDARD_PRODUCTS for label in (*exact_product_aliases(name), PRODUCT_FULL_LABEL[name])
)


def canonical_url(value: str) -> str:
    """Allow only detail links understood by the existing readers. Never store sharing tokens."""
    try:
        parsed = urlsplit(value)
        source = ext.classify_link(value)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.port not in (443, None)
            or parsed.username is not None
            or re.search(r"[\x00-\x20\\]", value)
        ):
            raise ValueError
        host = parsed.hostname
        path = parsed.path.rstrip("/")
        if (
            source == "yuque"
            and host in ("yuque.com", "www.yuque.com")
            and re.fullmatch(r"(?:/[A-Za-z0-9_-]+){3}", path)
        ):
            return "https://www.yuque.com" + path
        if (
            source == "feishu"
            and re.fullmatch(r"[a-z0-9.-]+", host)
            and re.fullmatch(r"/(?:wiki|docx|docs|doc)/[a-zA-Z0-9]+", path)
        ):
            return f"https://{host}{path}"
    except ValueError:
        pass
    raise ValueError("请使用语雀或飞书的 HTTPS 文档详情链接，每行一个")


_ZENTAO_TITLES = {
    "story-view": "研发需求", "projectstory-view": "研发需求", "story-storyview": "研发需求",
    "execution-storyview": "研发需求", "product-storyview": "研发需求", "requirement-view": "用户需求",
    "task-view": "任务", "bug-view": "Bug", "execution-view": "迭代",
    "execution-story": "迭代需求", "execution-task": "迭代任务", "execution-bug": "迭代 Bug",
}
_ZENTAO_PAGE = re.compile(
    r"([a-z]+-[a-z]+)-([1-9][0-9]{0,9})(?:-[0-9]{1,10}){0,4}(?:-requirement|-story)?(?:\.html)?", re.I | re.ASCII,
)


def _zentao_detail(page, prefix):
    """保留详情页所需的路由和编号，去掉临时口令、跳转参数及片段。"""
    if not page.path.startswith(prefix):
        return
    path = page.path[len(prefix):]
    if path in ("", "index.php"):
        query = parse_qs(page.query, keep_blank_values=True)
        if len(query.get("m", [])) != 1 or query.get("f") != ["view"]:
            return
        module = query["m"][0]
        key = {"story": "storyID", "task": "taskID", "bug": "bugID", "requirement": "storyID"}.get(module)
        ids = query.get(key, [])
        if not key or len(ids) != 1 or not re.fullmatch(r"[1-9][0-9]{0,9}", ids[0]):
            return
        route = urlencode({"m": module, "f": "view", key: ids[0]})
        return _ZENTAO_TITLES[module + "-view"], ids[0], page.path + "?" + route
    match = _ZENTAO_PAGE.fullmatch(path)
    if match and (label := _ZENTAO_TITLES.get(match[1].lower())):
        return label, match[2], page.path


def zentao_links(source_url: str, text: str) -> list[dict]:
    """仅识别当前授权来源及脱敏正文中的真实只读链接，不按编号或语雀 slug 反推关联。"""
    try:
        base = urlsplit(settings.ZENTAO_BASE_URL.strip())
    except ValueError:
        return []
    prefix = base.path.rstrip("/") + "/"
    found = {}
    for raw in [source_url, *ext.extract_links(text.replace("|", " "))]:
        if not raw or re.search(r"[\x00-\x20\\]", raw):
            continue
        try:
            page = urlsplit(raw)
            host = page.hostname
            if page.scheme != "https" or not host or page.username is not None or page.port not in (None, 443):
                continue
        except ValueError:
            continue
        cloud = host.endswith(".chandao.net")
        if not re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)*", host):
            continue
        if settings.ZENTAO_BASE_URL and host != base.hostname:
            continue
        if not settings.ZENTAO_BASE_URL and not cloud:
            continue
        if not (detail := _zentao_detail(page, prefix)):
            continue
        label, number, route = detail
        url = f"https://{host}{route}"
        found[url] = {"title": f"禅道{label} #{number}", "url": url}
        if not cloud:
            found[url]["host"] = host
    return list(found.values())


def _split(text: str) -> list[tuple[str, str]]:
    """Bounded passages with heading hierarchy, table headers and original line positions."""
    parts, headings = [], []
    rows, start, header = [], 0, ""

    def flush() -> None:
        if rows:
            where = " / ".join(label for _, label in headings)[:285]
            parts.append((f"{where} · 第 {start} 行" if where else f"第 {start} 行", "\n".join(rows)))
            rows.clear()

    for number, raw, diagram in document_flow.index_lines(text):
        line = raw.strip()
        if not line:
            if header:
                flush()
                header = ""
            continue
        section = re.match(r"^(#{1,6})\s+(.+)", line)
        is_table = not diagram and (len(re.findall(r"(?<!\\)\|", line)) >= 2 or "\t" in line)
        if section:
            flush()
            depth = len(section[1])
            headings = [(level, label) for level, label in headings if level < depth]
            headings.append((depth, section[2]))
        if is_table != bool(header):
            flush()
            header = line[:240] if is_table else ""
        # Keep structured transitions intact, even for long node labels.
        if diagram and len(line) > 340 and len(line) <= 1000:
            flush()
            rows.append(line)
            start = number
            flush()
            continue
        # Long paragraphs are split on sentence ends where possible. Every character survives.
        while line:
            stop = 340
            if len(line) > stop:
                split = max(line.rfind(c, 150, stop) for c in "。；！？. ")
                if split != -1:
                    stop = split + 1
            piece, line = line[:stop], line[stop:]
            if rows and sum(len(t) + 1 for t in rows) + len(piece) > 400:
                flush()
                if header:
                    rows.append(header)
                    start = number
            if not rows:
                start = number
            rows.append(piece)
    flush()
    if not parts or len(parts) > 4096:
        raise ext.SourceError("未获得可用正文，或分段超过 4096 项，请先核对文档")
    return parts


def _model() -> str:
    # This layer never sends queries or documents to a remote embedding provider.
    info = llm.embed_info()
    return info["model"] if info["provider"] == "local" and info["enabled"] else ""


def _embed(texts: list[str], query: bool = False) -> np.ndarray | None:
    try:
        from ..ai_platform.data_safety import local_only
        with local_only():
            return llm.embed(texts, is_query=query)
    except Exception as exc:
        log.warning("Enterprise embedding unavailable (%s)", type(exc).__name__)
        return None


def _encode(source: Source, parts: list[tuple[str, str]], model: str) -> list[Passage]:
    labels = f"{source.title} {source.module}"
    vecs = []
    if model:
        for offset in range(0, len(parts), 32):
            vectors = _embed(
                [f"{labels[:48]}\n{where[:48]}\n{body}" for where, body in parts[offset : offset + 32]]
            )
            if vectors is None:
                vecs = []
                break
            vecs.extend(vectors)
    source.model = model if len(vecs) == len(parts) else ""
    passages = []
    labels = tokenize(labels) * 2
    for i, (where, body) in enumerate(parts):
        terms = Counter(labels + tokenize(where.split(" · ")[0] if " · " in where else "") + tokenize(body))
        passages.append(
            Passage(
                id=f"ek:{source.id}:{source.revision}:{i + 1}",
                source_id=source.id,
                location=where,
                text=body,
                terms=dict(terms),
                embedding=vecs[i].astype(np.float32).tobytes() if source.model else None,
            )
        )
    return passages


def _log_change(db: Session, source: Source, result: str) -> None:
    db.add(
        Change(
            source_id=source.id,
            revision=source.revision,
            actor=source.updated_by,
            at=source.checked_at,
            result=result,
            parts=source.parts,
            allow_ai=source.allow_ai,
        )
    )
    record(
        db,
        source.updated_by,
        "企业知识同步",
        f"#{source.id} · {source.source}",
        f"{result} · R{source.revision} · {source.parts} 段",
    )


def _remove(db: Session, source: Source) -> None:
    db.query(Passage).filter_by(source_id=source.id).delete(synchronize_session=False)
    with _lock:
        _cache.clear()
    source.parts, source.model, source.fingerprint = 0, "", ""


def revoke(db: Session, source: Source, username: str) -> None:
    source.updated_by, source.checked_at = username, datetime.now(timezone.utc)
    source.status, source.reason = "revoked", "管理员已撤回"
    source.revision += 1
    db.flush()
    _remove(db, source)
    _log_change(db, source, "revoked")


def is_local_snapshot_url(url: str) -> bool:
    """识别无真实线上源站链接的本地归档或现行 PRD 内部占位地址（禁止走线上重拉以免误清空向量）。"""
    u = (url or "").strip().lower()
    return u.startswith(("https://www.yuque.com/archive/doc/", "https://www.yuque.com/feature-spec/"))


def sync(db: Session, source: Source, username: str) -> str:
    """Refresh one explicitly approved source. Fail closed if its access cannot be verified."""
    if source.status == "revoked":
        raise ValueError("已撤回的文档需要重新授权")
    if is_local_snapshot_url(source.url) or source.source not in ("yuque", "feishu"):
        return "unchanged"
    source.updated_by, source.checked_at = username, datetime.now(timezone.utc)
    try:
        if source.source == "yuque":
            # Never borrow a different tab, account or service token for this pilot.
            if not yuque_agent.is_requested():
                raise ext.SourceError("请连接本人 Chrome 语雀助手后再同步")
            doc = ext.fetch_yuque(source.url, username)
        else:
            doc = ext.fetch_feishu(source.url)
        title, text = doc["title"].strip()[:256], doc["text"].strip()
        if not text or "\x00" in text + title or len(text) > 1_000_000:
            raise ext.SourceError(
                "正文为空、包含无效字符或超过 100 万字，未同步。仅收录文档正文，不读取附件"
            )
        digest = hashlib.sha256((title + "\n" + text).encode()).hexdigest()
        model = _model() if source.allow_ai else ""
        if source.status == "active" and digest == source.fingerprint and source.model == model:
            _log_change(db, source, "unchanged")
            return "unchanged"
        parts = _split(text)
    except Exception as exc:
        log.warning("Enterprise sync failed (%s, %s)", source.source, type(exc).__name__)
        source.status = "failed"
        source.reason = (
            str(exc)[:260].replace("\x00", "")
            if isinstance(exc, ext.SourceError)
            else "读取失败，请检查网络和来源权限后重试"
        )
        source.revision = (source.revision or 0) + 1
        db.add(source)
        db.flush()
        _remove(db, source)
        _log_change(db, source, "failed")
        return "failed"

    result = "updated" if source.revision else "imported"
    source.revision = (source.revision or 0) + 1
    source.title, source.status, source.reason = title, "active", ""
    db.add(source)
    db.flush()
    _remove(db, source)
    source.fingerprint = digest
    source.parts = len(parts)
    db.add_all(_encode(source, parts, model))
    _log_change(db, source, result)
    return result


def promote_text(db: Session, source: Source, title: str, text: str, username: str, *, refresh=False) -> str:
    """将已核验的底层归档文档正文晋升至顶层权威企业知识库，复用统一分段、向量化与审计逻辑。"""
    clean_title = (title or "").strip()[:256]
    clean_text = (text or "").strip()
    if not clean_text or "\x00" in clean_text + clean_title or len(clean_text) > 1_000_000:
        raise ext.SourceError("正文为空、包含无效字符或超过 100 万字，无法晋升至权威知识库")
    source.updated_by, source.checked_at = username, datetime.now(timezone.utc)
    digest = hashlib.sha256((clean_title + "\n" + clean_text).encode()).hexdigest()
    model = _model() if source.allow_ai else ""
    if not refresh and source.status == "active" and digest == source.fingerprint and source.model == model:
        _log_change(db, source, "unchanged")
        return "unchanged"
    parts = _split(clean_text)
    result = "updated" if source.revision else "imported"
    source.revision = (source.revision or 0) + 1
    source.title, source.status, source.reason = clean_title, "active", ""
    db.add(source)
    db.flush()
    _remove(db, source)
    source.fingerprint = digest
    source.parts = len(parts)
    db.add_all(_encode(source, parts, model))
    _log_change(db, source, result)
    return result


@dataclass
class _Catalog:
    """A scoped, versioned search index. Raw text is only loaded for shortlisted passages."""

    terms: dict[str, list[tuple[str, int]]]
    vectors: dict[str, tuple[list[str], np.ndarray]]
    size: int


_lock = threading.RLock()
_cache: OrderedDict[tuple, _Catalog] = OrderedDict()


def _scope(library_id, project, product, version, for_model, *, module="", space_id="", domain="",
           knowledge_type="", standard_only=False):
    scope = [Source.status == "active"]
    if standard_only:
        # 部分历史入库记录没有保留项目名。核对主字典，并排除从客户项目发布的文档及 PRD。
        scope.extend([Source.project == "", Source.product.in_(_LEARNING_PRODUCTS),
                      Source.knowledge_type != "已上线规则"])
        for origin in (ArchiveDocument, FeatureSpec):
            # 排除列表包含当前账号不可见的项目，仅用于否决，绝不返回其内容。
            cols = origin.__table__.c
            scope.append(Source.id.not_in(select(cols.promoted_source_id).where(
                cols.promoted_source_id.is_not(None), cols.project != "",
            )))
        space_id = space_id or "*"
    if space_id:
        # Product Q&A may span all registered spaces. Both grants are still mandatory.
        space = Source.space_id.in_(select(Space.id)) if space_id == "*" else Source.space_id == space_id
        scope.extend([space, Source.allow_product.is_(True), Source.allow_ai.is_(True)])
    else:
        scope.append(Source.library_id == library_id)
    if domain:
        scope.append(Source.domain == domain)
    if knowledge_type:
        scope.append(Source.knowledge_type == knowledge_type)
    if (module or "").strip():
        scope.append(Source.module.in_(["", module.strip()]))
    for field, value in ((Source.project, project), (Source.version, version)):
        label = (value or "").strip()
        if label:
            scope.append(field.in_(["", label]))
        elif not space_id:  # QA keeps its general-only default for each missing dimension.
            scope.append(field == "")
    prod_label = (product or "").strip()
    if prod_label:
        scope.append(Source.product.in_(["", *search_terms_for_product(prod_label)]))
    elif not space_id:
        scope.append(Source.product == "")
    if for_model and not space_id:
        scope.append(Source.allow_ai.is_(True))
    return scope


@dataclass(frozen=True, eq=False)
class SourceSnapshot:
    """The scope and its ordered revision list must come from the same read."""

    filters: tuple
    revisions: tuple[tuple[int, int, int], ...]

    @classmethod
    def read(cls, db: Session, scope: list) -> "SourceSnapshot":
        rows = db.query(Source.id, Source.revision, Source.lock_version).filter(*scope).order_by(Source.id)
        return cls(tuple(scope), tuple(tuple(row) for row in rows))


def _catalog(db: Session, scope: list | tuple, active: tuple | None = None) -> _Catalog | None:
    if active is None:
        active = tuple(db.query(Source.id, Source.revision).filter(*scope).order_by(Source.id))
    if not active:
        return None
    key = (db.get_bind(), active)
    with _lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
        index = _Catalog(defaultdict(list), {}, 0)
        groups = defaultdict(list)
        indexed = set()
        rows = (db.query(Passage.id, Passage.terms, Passage.embedding, Source.model, Source.id, Source.revision)
                .join(Source).filter(*scope))
        for pid, terms, vector, model, sid, rev in rows.yield_per(250):
            indexed.add((sid, rev))
            index.size += 1
            for term, count in terms.items():
                index.terms[term].append((pid, count))
            if vector and model:
                groups[model].append((pid, np.frombuffer(vector, dtype=np.float32)))
        for model, values in groups.items():
            ids, vectors = zip(*values)
            if len({v.size for v in vectors}) == 1:
                index.vectors[model] = (list(ids), np.stack(vectors))
        # A grant or revision may have changed between selecting the key and reading passages.
        # Never persist an incomplete or expanded index under the earlier key.
        if indexed != set(active):
            return index
        _cache[key] = index
        while len(_cache) > 4:
            _cache.popitem(last=False)
        return index


def _rank(index: _Catalog, query: str) -> dict[str, float]:
    lexical = Counter()
    for token in set(tokenize(query)):
        posting = index.terms.get(token)
        if posting:
            rarity = log1p(index.size / len(posting))
            for pid, count in posting:
                lexical[pid] += rarity * count / (count + 1)
    scale = max(lexical.values(), default=1)
    scores = Counter({pid: val / scale for pid, val in lexical.items()})
    if index.vectors:
        candidates = index.vectors.get(_model())
        vector = _embed([query], query=True) if candidates else None
        if vector is not None:
            ids, matrix = candidates
            if matrix.shape[1] == vector.shape[1]:
                similarities = matrix @ vector[0]
                for idx in np.flatnonzero(similarities >= 0.63):
                    scores[ids[idx]] += float(similarities[idx])
    return scores


def _passages(db: Session, ids: list[str], scope: list | tuple) -> list[dict]:
    if not ids:
        return []
    # Check the live grants again after scoring. A revision change cannot retarget an old citation.
    rows = (
        db.query(Passage.id, Passage.text, Passage.location, Source).join(Source)
        .filter(Passage.id.in_(ids), *scope).populate_existing().all()
    )
    by_id = {}
    for pid, text, location, doc in rows:
        by_id[pid] = dict(
            id=pid,
            source_id=doc.id, domain=doc.domain, knowledge_type=doc.knowledge_type,
            source=doc.source,
            title=doc.title,
            text=text,
            url=doc.url,
            location=location,
            version=doc.version,
            revision=doc.revision,
            project=doc.project,
            product=doc.product,
            module=doc.module,
            folder=doc.folder,
            allow_ai=doc.allow_ai,
            checked_at=doc.checked_at.isoformat(),
        )
    return [by_id[i] for i in ids if i in by_id]


def resolve(
    db: Session,
    username: str,
    library_id: int | None,
    ids: list[str],
    *,
    project: str = "",
    product: str = "",
    module: str = "",
    version: str = "",
    space_id: str = "", domain: str = "", knowledge_type: str = "", standard_only: bool = False,
) -> list[dict]:
    """Recheck current team/AI grants and exact revision before sending selected evidence."""
    from . import knowledge_acl as acl
    user = acl.reader(db, username, product=bool(space_id), learn=standard_only)
    if not ids or not user:
        return []
    keys = list(dict.fromkeys(i for i in ids if isinstance(i, str) and len(i) <= 80))
    scope = _scope(library_id, project, product, version, True, module=module, space_id=space_id,
                   domain=domain, knowledge_type=knowledge_type, standard_only=standard_only)
    scope.append(acl.source_filter(user, learn=standard_only))
    items = [item for i in range(0, len(keys), 200) for item in _passages(db, keys[i : i + 200], scope)]
    if space_id or standard_only:
        from ..ai_platform.data_safety import redact
        for item in items:
            # 问答只检查命中的片段。打开本地原文后才按用户权限提取该版本其余章节的链接。
            body = redact(item["text"]) if "https://" in item["text"].lower() else ""
            item["zentao_links"] = zentao_links(item["url"], body)
            # 旧版离线归档以语雀形式的占位地址作为内部唯一键，不能把它当成源站链接。
            try:
                link = canonical_url(item["url"])
            except ValueError:
                link = ""
            item["reference_url"] = item["url"] = "" if is_local_snapshot_url(link) else link
            item["local_url"] = f"/api/enterprise/product-citations/{item['id']}" + ("?learn=true" if standard_only else "")
    return items


def retrieve(
    db: Session,
    username: str,
    library_id: int | None,
    query: str,
    *,
    project: str = "",
    product: str = "",
    module: str = "",
    version: str = "",
    space_id: str = "", domain: str = "", knowledge_type: str = "", standard_only: bool = False,
    limit: int = 4,
    for_model: bool = True,
) -> list[dict]:
    """Retrieve from an authorized product corpus. Model consumers default to AI-approved only."""
    query = (query or "").strip()[:2000]
    from . import knowledge_acl as acl
    user = acl.reader(db, username, product=bool(space_id), learn=standard_only)
    if not query or limit < 1 or not user:
        return []
    limit = min(50, limit)
    scope = _scope(library_id, project, product, version, for_model, module=module, space_id=space_id,
                   domain=domain, knowledge_type=knowledge_type, standard_only=standard_only)
    scope.append(acl.source_filter(user, for_model=for_model, learn=standard_only))
    return ranked_passages(db, scope, query, limit)


def ranked_passages(db: Session, scope: list | SourceSnapshot, query: str, limit: int) -> list[dict]:
    """Rank only within a server-built authorization scope, then recheck it on read."""
    active = None
    if isinstance(scope, SourceSnapshot):
        # Reuse the revision list only for the index key. Passage reads still check live grants.
        active = tuple((sid, rev) for sid, rev, _ in scope.revisions)
        scope = scope.filters
    index = _catalog(db, scope, active)
    if not index:
        return []
    scores = _rank(index, query)
    keys = sorted(scores, key=lambda k: (-scores[k], k))[: max(40, limit * 4)]
    hits = _passages(db, keys, scope)
    for hit in hits:
        exact = query.lower() in (hit["title"] + "\n" + hit["text"]).lower()
        scores[hit["id"]] += (1 if exact else 0) + sum(
            0.15 for field in ("project", "product", "version") if hit[field]
        )
    hits.sort(key=lambda h: -scores[h["id"]])
    # Prefer complementary evidence, keeping all independently authorized origins in storage.
    seen, result = set(), []
    for hit in hits:
        key = (hit["text"], hit["product"], hit["project"], hit["version"], hit["allow_ai"])
        if key not in seen:
            seen.add(key)
            result.append(hit)
            if len(result) == limit:
                break
    return result
