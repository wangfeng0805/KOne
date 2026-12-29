"""Read-only, scoped regression hints. Only explicit picks may enter the matrix."""
import json
from hashlib import sha256

from fastapi import HTTPException
from sqlalchemy import or_

from ..domain.product_catalog import search_terms_for_product
from ..models import ArchiveDocument, EnterpriseSource as Source, FeaturePrdRevision, FeatureSpec, TestCase, User
from . import advice, archive_knowledge, coverage, delivery_review, design_graph, document_flow
from . import enterprise, feature_prd, matrix, visual_review
from .search_index import tokenize

_CHANGED = "回归建议或引用资料已变化，请重新查询后核对"
_MAX_BRANCHES = 100


def _grant(job, name):
    return not job.state.get("delivery_review") and matrix.source_allowed(job, name)


def _scope(db, job):
    from . import knowledge_acl as acl
    scope = enterprise._scope(job.state["library_id"], **matrix.context(job.state), for_model=True)
    return [*scope, acl.source_filter(acl.reader(db, job.owner))]


def _documents(db, job):
    from .prd_publication import released_feature

    lid = job.state["library_id"]
    features = db.query(FeatureSpec.id).filter(FeatureSpec.library_id == lid, released_feature(db))
    archives = db.query(ArchiveDocument.id).filter_by(library_id=lid, status="verified").filter(
        ArchiveDocument.promoted_source_id == Source.id)
    return db.query(Source).filter(*_scope(db, job), or_(features.exists(), archives.exists())).populate_existing()


def _publication(db, job, source_id):
    from .prd_publication import PrdPublication

    src = _documents(db, job).filter(Source.id == source_id).first()
    if not src:
        raise HTTPException(409, _CHANGED)
    pub = db.query(PrdPublication).filter_by(source_id=src.id, source_revision=src.revision).one_or_none()
    if pub:
        doc = db.get(delivery_review.ReviewDocument, (pub.review_id, pub.feature_id))
        body = db.query(FeaturePrdRevision.current_prd).filter_by(feature_id=pub.feature_id, id=pub.revision_id).scalar()
        if not doc or doc.revision_id != pub.revision_id or not body:
            raise HTTPException(409, _CHANGED)
        return src, doc.snapshot, "review", body
    criteria = dict(library_id=src.library_id, promoted_source_id=src.id, status="verified")
    feat = db.query(FeatureSpec).filter_by(**criteria).first()
    if feat is not None:
        if feature_prd.matches_publication(feat, src):
            return src, feat, "feature", feat.current_prd
    else:
        doc = db.query(ArchiveDocument).filter_by(**criteria).first()
        if doc:
            text = doc.title.strip()[:256] + "\n" + archive_knowledge.promoted_text(db, doc).strip()
            if sha256(text.encode()).hexdigest() == src.fingerprint:
                return src, doc, "archive", doc.body_text
    raise HTTPException(409, "资料已更新，请核对后重新发布到 AI 知识库")


def check(db, job, proof):
    """Recheck the grants at display, generation and acceptance, not only when picked."""
    if not proof:
        return
    if proof.get("sources"):
        if not _grant(job, "knowledge"):
            raise HTTPException(403, "本次委派未授权使用知识库")
        pins = dict(proof["sources"])
        authorized = _documents(db, job) if proof.get("published") else db.query(Source).filter(*_scope(db, job))
        rows = authorized.with_entities(Source.id, Source.revision).filter(Source.id.in_(pins)).all()
        if dict(rows) != pins:
            raise HTTPException(409, _CHANGED)
    if proof.get("case"):
        case = matrix.check_reference(db, job, proof["case"])
        ctx = matrix.context(job.state)
        if (not _grant(job, "database") or case.product not in ("", *search_terms_for_product(ctx["product"]))
                or case.version not in ("", ctx["version"])):
            raise HTTPException(409, _CHANGED)


def _cases(db, lid, ctx, query):
    stop = {"验证", "需求", "测试", "检查", "是否", "正常", "成功", "查看", "操作", "确认"}
    terms = list(dict.fromkeys(t for t in tokenize(query[:600]) if 2 <= len(t) <= 48 and t not in stop))[:16]
    if not terms:
        return []
    c = TestCase
    rows = (db.query(c.id, c.revision, c.module_name, c.title, c.projects, c.keywords)
            .filter(c.library_id == lid, c.status == "active",
                    c.product.in_(["", *search_terms_for_product(ctx["product"])]),
                    c.version.in_(["", ctx["version"]]),
                    or_(*(col.contains(t, autoescape=True) for col in (c.title, c.keywords) for t in terms)))
            .order_by(c.id.desc()).limit(200))
    matches = []
    for case in rows:
        if advice.allowed(case.projects, ctx["project"]):
            hits = [t for t in terms if t in (case.title + case.keywords).lower()]
            if hits:
                matches.append((case, hits))
    return sorted(matches, key=lambda x: -len(x[1]))[:8]


def _locked_sources(db, job):
    """Old reviews keep their text. Missing graph data must never be guessed or backfilled."""
    user = db.query(User).filter_by(username=job.owner).one()
    review = delivery_review.approved_review(db, user, **job.state["delivery_review"], historical=True)
    material = "\n".join(review.get(key) or "" for key in ("description", "criteria", "prd", "design"))
    yield "本轮评审材料", document_flow.extract(material), []
    for doc in review["documents"]:
        title = f"已评审 PRD《{doc['name']}》修订 {doc['revision_id']}"
        yield from _frozen_sources(title, doc, doc["current_prd"])


def _frozen_sources(title, doc, body):
    graph = document_flow.extract(feature_prd.for_ai(body))
    frozen = doc.get("_regression_snapshot") or {}
    graph["warnings"].extend(frozen.get("warnings", []))
    if not frozen and (doc.get("visual_evidence") or doc.get("designs")):
        graph["warnings"].append("本轮未保存结构化配图及原型建议，请按评审资料人工核对。")
    yield title, graph, frozen.get("candidates", [])
    for index, image in enumerate(frozen.get("flows", []), 1):
        yield f"{title} · 配图 {index}「{image['label']}」", image, []


def preview(db, job, card, *, source_id=None, query="", internal=False):
    if (not card or job.status != "coverage" or card.get("_submitted")
            or card.get("cursor", 0) < card.get("total_parts", 0)
            or (card.get("analysis") or {}).get("status") in ("running", "pausing")):
        raise HTTPException(409, "请完成分段分析后，在测试点确认前查询建议")
    lid = job.state["library_id"]
    ctx = matrix.context(job.state)
    knowledge = _grant(job, "knowledge") and bool(lid)
    if source_id is not None and not knowledge:
        raise HTTPException(403, "本次委派未授权补充知识库资料")
    documents, warnings, suggestions = [], [], []
    total = covered = branches = designs = 0
    seen, points = set(), []
    for row in card["items"]:
        proof = row.get("_regression")
        if proof:
            try:
                check(db, job, proof)
            except HTTPException:
                continue
            seen.add(proof["id"])
        if row.get("selected") and not row.get("exclusion") and row.get("action") != "待确认":
            points.append(row["point"])

    def add(kind, point, reason, source, module="", pins=(), case=None, url=""):
        proof = dict(sources=sorted(set(pins)), case=case, published=kind != "关联规则")
        item = dict(kind=kind, point=point[:1900], reason=reason[:500], source=source[:600], module=module)
        if url:
            item["url"] = url
        key = sha256(json.dumps([job.id, item, proof], sort_keys=True).encode()).hexdigest()[:24]
        if key in seen:
            return
        seen.add(key)
        if internal:
            item["_regression"] = dict(proof, id=key)
        suggestions.append(dict(item, id=key))

    def flow(title, graph, module="", pins=()):
        nonlocal total, covered, branches
        stats = document_flow.coverage(graph, points)
        total += stats["total"]
        covered += stats["covered"]
        warnings.extend(f"{title} · {w}" for w in stats["warnings"][:5])
        for edge in stats["uncovered"]:
            if branches == _MAX_BRANCHES:
                warnings.append("本次仅列出前 100 个待核对分支。")
                break
            add("流程分支", edge["point"], "已勾选的测试点未匹配到这条路径，请核对条件和去向", title, module, pins)
            branches += 1

    def figma(title, pins=(), **anchor):
        nonlocal designs
        if not lid:
            return
        if designs >= 10:
            warnings.append("已达到本次 10 份原型的核对上限，请分批查询。")
            return
        from . import knowledge_acl as acl
        result = design_graph.report(db, lid, **anchor, **ctx, include_shared=knowledge, for_job=True,
                                     user=acl.reader(db, job.owner))
        if not result["version"]:
            return
        designs += 1
        warnings.extend(result["warnings"])
        if len(result["candidates"]) > 16:
            warnings.append("每份原型仅列出前 16 项建议，其余请在「图文与影响」中核对。")
        for item in result["candidates"][:16]:
            add("原型跳转" if item["kind"] == "navigation" else "共享组件",
                item["point"], item["reason"], title + " · " + item["source"], item["module"],
                [*pins, *item["_pins"]], url=item["url"])

    def reviewed(rows, module="", pins=()):
        for title, graph, candidates in rows:
            flow(title, graph, module, pins)
            for item in candidates:
                add("原型跳转" if item["kind"] == "navigation" else "共享组件",
                    item["point"], item["reason"], title + " · " + item["source"], item["module"], pins)

    if job.state.get("delivery_review"):
        reviewed(_locked_sources(db, job))
    else:
        for sid, (title, body) in coverage.job_sources(db, job).items():
            flow(title, document_flow.extract(body))
            if sid > 0:
                figma(title, attachment_id=sid)

    if knowledge:
        docs = _documents(db, job)
        if query.strip():
            docs = docs.filter(or_(Source.title.contains(query.strip(), autoescape=True),
                                    Source.module.contains(query.strip(), autoescape=True)))
        documents = [dict(id=s.id, title=s.title, module=s.module, revision=s.revision)
                     for s in docs.order_by(Source.id.desc()).limit(40)]
        if source_id is not None:
            src, doc, kind, body = _publication(db, job, source_id)
            label = f"{src.title} · 知识 #{src.id} 修订 {src.revision}"
            pins = [(src.id, src.revision)]
            if kind == "review":
                reviewed(_frozen_sources(label, doc, body), src.module, pins)
            else:
                flow(label, document_flow.extract(body), src.module, pins)
                for g in visual_review.approved_graphs(db, lid, kind, doc.id, body):
                    flow(label + " · " + g.get("label", "已核对配图"), g, src.module, pins)
                if kind == "archive":
                    figma(label, pins, archive_id=doc.id)
                else:
                    for d in feature_prd.designs(db, lid, doc.id, body):
                        figma(label, pins, image_id=d["url"].split("?")[0].rsplit("/", 1)[-1])
    terms = " ".join([job.title or "", *points[:6]])[:600]
    if knowledge:
        for hit in enterprise.retrieve(db, job.owner, lid, terms, **ctx, limit=6):
            name = hit["module"] or hit["title"]
            add("关联规则", f"核对本次变更是否影响「{name}」的相关业务规则及例外路径",
                "语义关联，需核对适用性 · " + hit["text"][:160],
                f"{hit['title']} · 知识 #{hit['source_id']} 修订 {hit['revision']} · {hit['location']}",
                hit["module"], [(hit["source_id"], hit["revision"])])
    if lid and _grant(job, "database"):
        for case, hits in _cases(db, lid, ctx, terms):
            add("历史用例", f"核对本次变更后「{case.title}」原有预期是否仍成立",
                "关键词相关，需确认是否受影响 · " + "、".join(hits),
                f"用例 #{case.id} 修订 {case.revision} · {case.title}", case.module_name,
                case=dict(id=case.id, revision=case.revision))
    return dict(documents=documents, can_search=knowledge, suggestions=suggestions,
                warnings=list(dict.fromkeys(warnings))[:10], total=total, covered=covered,
                rate=round(100 * covered / total, 1) if total else 0)


def resolve(db, job, card, rows):
    """The browser submits opaque IDs. Recompute provenance, reject stale or forged picks."""
    groups, resolved, used = {}, {}, set()
    for raw in rows:
        if not isinstance(raw, dict) or not (pick := raw.get("regression_pick")):
            continue
        if not isinstance(pick, dict) or not str(raw.get("id")).startswith("new-") or raw.get("split_from"):
            raise HTTPException(409, _CHANGED)
        sid, key = pick.get("source_id"), pick.get("id")
        if (sid is not None and type(sid) is not int) or not isinstance(key, str) or key in used:
            raise HTTPException(409, _CHANGED)
        if sid not in groups:
            if len(groups) >= 4:
                raise HTTPException(422, "请分批保存来自不同资料的建议")
            result = preview(db, job, card, source_id=sid, internal=True)
            groups[sid] = {item["id"]: item for item in result["suggestions"]}
        item = groups[sid].get(key)
        if not item or item["point"] != raw.get("point") or raw["id"] in resolved:
            raise HTTPException(409, _CHANGED)
        resolved[raw["id"]] = item
        used.add(key)
    return resolved
