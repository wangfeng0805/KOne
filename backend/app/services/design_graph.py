"""Figma snapshots, explicit module assignments and evidence-backed regression candidates.

The caller must authorize the primary resource exactly as for reading its body. No
other user's draft or attachment participates in cross-resource discovery.
"""
from collections import defaultdict

from fastapi import HTTPException
from sqlalchemy import CheckConstraint, ForeignKey, Index, JSON, String, or_
from sqlalchemy.orm import Mapped, mapped_column, Session

from ..db import Base
from ..models import ArchiveDocument, EnterpriseSource, FeaturePrdImage, FeatureSpec
from . import enterprise

_ROUTE = {"NAVIGATE": "跳转", "OVERLAY": "打开弹层", "SWAP": "替换画面", "LEGACY": "旧版跳转"}
_MAX_CANDIDATES = 60
_MAX_SHARED = 50


class DesignGraph(Base):
    """One bounded graph per permission-bearing snapshot, never a global file cache."""
    __tablename__ = "figma_design_graphs"
    __table_args__ = (
        CheckConstraint("(CASE WHEN archive_id IS NULL THEN 0 ELSE 1 END + "
                        "CASE WHEN image_id IS NULL THEN 0 ELSE 1 END + "
                        "CASE WHEN attachment_id IS NULL THEN 0 ELSE 1 END) = 1"),
        Index("ix_graph_history", "library_id", "file_key", "node_id", "id"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    library_id: Mapped[int | None] = mapped_column(ForeignKey("libraries.id", ondelete="CASCADE"))
    archive_id: Mapped[int | None] = mapped_column(
        ForeignKey("archive_documents.id", ondelete="CASCADE"), unique=True)
    image_id: Mapped[str | None] = mapped_column(
        ForeignKey("feature_prd_images.id", ondelete="CASCADE"), unique=True)
    attachment_id: Mapped[int | None] = mapped_column(
        ForeignKey("attachments.id", ondelete="CASCADE"), unique=True)
    feature_id: Mapped[int | None] = mapped_column(ForeignKey("feature_specs.id", ondelete="CASCADE"))
    file_key: Mapped[str] = mapped_column(String(128))
    node_id: Mapped[str] = mapped_column(String(48))
    version: Mapped[str] = mapped_column(String(128))
    graph: Mapped[dict] = mapped_column(JSON)
    bindings: Mapped[dict] = mapped_column(JSON, default=dict)
    # Pin exact PRD snapshots. Two different PNGs may have the same caption.
    published_source_id: Mapped[int | None] = mapped_column(
        ForeignKey("enterprise_sources.id", ondelete="SET NULL"), index=True)
    published_revision: Mapped[int | None]
    published_bindings: Mapped[dict | None] = mapped_column(JSON)


def _get(db: Session, library_id: int, archive_id: int | None, image_id: str | None,
         attachment_id: int | None, *, lock: bool = False) -> DesignGraph | None:
    ids = {k: v for k, v in dict(archive_id=archive_id, image_id=image_id,
                                  attachment_id=attachment_id).items() if v is not None}
    if len(ids) != 1:
        raise HTTPException(422, "请选择一份设计来源")
    scope = DesignGraph.library_id == library_id
    if attachment_id is not None:
        # ZenTao files may be imported before the job chooses its library. The job
        # must own the attachment; only the job's library can supply related sources.
        scope = or_(scope, DesignGraph.library_id.is_(None))
    query = db.query(DesignGraph).filter_by(**ids).filter(scope)
    if lock:
        query = query.populate_existing().with_for_update()
    return query.one_or_none()


def _previous(db: Session, current: DesignGraph) -> DesignGraph | None:
    query = db.query(DesignGraph).filter_by(library_id=current.library_id, file_key=current.file_key,
                                             node_id=current.node_id).filter(
        DesignGraph.id < current.id, DesignGraph.version != current.version)
    if current.archive_id is not None:
        query = query.join(ArchiveDocument, ArchiveDocument.id == DesignGraph.archive_id)
    elif current.image_id is not None:
        query = query.join(FeaturePrdImage, DesignGraph.image_id == FeaturePrdImage.id).filter(
            DesignGraph.feature_id == current.feature_id, FeaturePrdImage.attached.is_(True))
    else:
        return None
    return query.order_by(DesignGraph.id.desc()).first()


def _store(db: Session, library_id: int | None, design: dict, **origin) -> None:
    graph = design.get("graph", design)
    if not graph or "edges" not in graph or not graph.get("file_key"):
        return
    db.flush()
    if db.query(DesignGraph.id).filter_by(**origin).first():
        return  # re-importing the same snapshot must not reset manual mappings
    row = DesignGraph(library_id=library_id, file_key=graph["file_key"], node_id=graph["node_id"],
                      version=graph["version"], graph=graph, **origin)
    db.add(row)
    db.flush()
    previous = _previous(db, row)
    if previous and previous.bindings:
        row.bindings = {f["id"]: previous.bindings[f["id"]] for f in graph["frames"]
                        if f["id"] in previous.bindings}
        db.flush()


def store_archive(db: Session, row: ArchiveDocument, graph: dict | None) -> None:
    if row.source_type == "figma" and graph:
        db.flush()
        _store(db, row.library_id, graph, archive_id=row.id)


def store_image(db: Session, image_id: str, library_id: int, feature_id: int, design: dict) -> None:
    _store(db, library_id, design, image_id=image_id, feature_id=feature_id)


def copy_archive_image(db: Session, doc: ArchiveDocument, image_id: str, feature_id: int) -> None:
    source = _get(db, doc.library_id, doc.id, None, None)
    if source:
        store_image(db, image_id, doc.library_id, feature_id, source.graph)
        _get(db, doc.library_id, None, image_id, None).bindings = dict(source.bindings)


def store_attachment(db: Session, attachment_id: int, library_id: int | None, design: dict) -> None:
    _store(db, library_id, design, attachment_id=attachment_id)


def bind(db: Session, library_id: int, frame_id: str, module: str, *, archive_id: int | None = None,
         image_id: str | None = None, attachment_id: int | None = None) -> None:
    row = _get(db, library_id, archive_id, image_id, attachment_id, lock=True)
    if not row or not any(f["id"] == frame_id for f in row.graph["frames"]):
        raise HTTPException(404, "找不到指定画框，请刷新设计来源")
    value = module.strip()
    if len(value) > 128 or any(ord(c) < 32 for c in value):
        raise HTTPException(422, "请填写不超过 128 个字符的模块名")
    bindings = dict(row.bindings)
    if value:
        bindings[frame_id] = value
    else:
        bindings.pop(frame_id, None)
    row.bindings = bindings
    db.flush()


def feature_changes(db: Session, feat: FeatureSpec, source: EnterpriseSource) -> bool:
    """A replaced image or edited module label requires a new publication even for identical prose."""
    from .feature_prd import referenced_images
    ids = set(referenced_images(feat.library_id, feat.id, feat.current_prd))
    rows = (db.query(DesignGraph.image_id, DesignGraph.bindings, DesignGraph.published_bindings,
                     DesignGraph.published_source_id, DesignGraph.published_revision)
            .filter_by(feature_id=feat.id, library_id=feat.library_id)
            .filter(or_(DesignGraph.image_id.in_(ids), DesignGraph.published_source_id.is_not(None))))
    for key, bindings, released, sid, rev in rows:
        if key not in ids or sid is None or sid != source.id or rev != source.revision or bindings != released:
            return True
    return False


def freeze_bindings(db: Session, feat: FeatureSpec, body: str) -> dict:
    from .feature_prd import referenced_images
    ids = set(referenced_images(feat.library_id, feat.id, body))
    return dict(db.query(DesignGraph.image_id, DesignGraph.bindings)
                .filter_by(feature_id=feat.id, library_id=feat.library_id)
                .filter(DesignGraph.image_id.in_(ids)).all()) if ids else {}


def publish_feature(db: Session, feat: FeatureSpec, source: EnterpriseSource, *, frozen=None) -> None:
    if frozen is None:
        frozen = freeze_bindings(db, feat, feat.current_prd)
    ids = set(frozen)
    rows = (db.query(DesignGraph).filter_by(feature_id=feat.id, library_id=feat.library_id)
            .filter(or_(DesignGraph.image_id.in_(ids), DesignGraph.published_source_id.is_not(None))))
    for row in rows:
        attached = row.image_id in ids
        row.published_source_id = source.id if attached else None
        row.published_revision = source.revision if attached else None
        row.published_bindings = dict(frozen[row.image_id]) if attached else None
    db.flush()


def _shared(db: Session, library_id: int, row: DesignGraph, product: str, project: str, version: str, user):
    """Read only currently released graphs; check active authorization on every report."""
    from .prd_publication import released_feature

    from .knowledge_acl import source_filter
    scope = enterprise._scope(library_id, project, product, version, True)
    scope.append(source_filter(user))
    archives = (db.query(DesignGraph, ArchiveDocument.module_name, EnterpriseSource.module,
                     EnterpriseSource.id, EnterpriseSource.revision)
            .join(ArchiveDocument, DesignGraph.archive_id == ArchiveDocument.id)
            .join(EnterpriseSource, ArchiveDocument.promoted_source_id == EnterpriseSource.id)
            .filter(*scope, DesignGraph.id != row.id, DesignGraph.library_id == library_id,
                    ArchiveDocument.library_id == library_id, ArchiveDocument.status == "verified",
                    ArchiveDocument.source_type == "figma", EnterpriseSource.source == "figma",
                    EnterpriseSource.url == ArchiveDocument.url)
            .order_by((DesignGraph.file_key == row.file_key).desc(),
                      (DesignGraph.version == row.version).desc(), DesignGraph.id.desc())
            .limit(_MAX_SHARED + 1).all())
    # Use the published module, never the current draft's product metadata or bindings.
    features = (db.query(DesignGraph, EnterpriseSource.module, EnterpriseSource.module,
                         EnterpriseSource.id, EnterpriseSource.revision)
                .join(FeatureSpec, DesignGraph.feature_id == FeatureSpec.id)
                .join(EnterpriseSource, DesignGraph.published_source_id == EnterpriseSource.id)
                .filter(*scope, DesignGraph.id != row.id, DesignGraph.library_id == library_id,
                        FeatureSpec.library_id == library_id, released_feature(db),
                        DesignGraph.published_revision == EnterpriseSource.revision)
                .order_by((DesignGraph.file_key == row.file_key).desc(),
                          (DesignGraph.version == row.version).desc(), DesignGraph.id.desc())
                .limit(_MAX_SHARED + 1).populate_existing().all())
    return sorted(archives + features, key=lambda r: (r[0].file_key == row.file_key,
                  r[0].version == row.version, r[0].id), reverse=True)


def _diff(current: DesignGraph, previous: DesignGraph | None) -> tuple[list[str], set[str]]:
    now = {f["id"]: f for f in current.graph["frames"]}
    if not previous:
        starts = set(current.graph["starts"]) & now.keys()
        return [], starts or set(now)
    old = {f["id"]: f for f in previous.graph["frames"]}
    changes, changed = [], set()
    for id_, frame in now.items():
        before = old.get(id_)
        if not before or before["digest"] != frame["digest"] or before["components"] != frame["components"]:
            changed.add(id_)
            changes.append(("调整" if before else "新增") + f"画框「{frame['name']}」({id_})")
        if before:
            old_refs, new_refs = before["components"], frame["components"]
            for label, refs, other in (("新增", new_refs, old_refs), ("本次未见", old_refs, new_refs)):
                for key in sorted(refs.keys() - other.keys()):
                    changes.append(f"画框「{frame['name']}」{label}组件引用「{refs[key]}」")
    for id_, frame in old.items():
        if id_ not in now:
            changes.append(f"本次未见画框「{frame['name']}」({id_})")
    def links(graph):
        return {(e["source"], e["kind"], e["target"], e["condition"]) for e in graph.graph["edges"]}
    prior, after = links(previous), links(current)
    for label, items in (("新增", after - prior), ("本次未见", prior - after)):
        for src, kind, dest, condition in sorted(items):
            if src in now:
                changed.add(src)
            changes.append(f"{label}{_ROUTE.get(kind, kind)} · {src} {condition} → {dest}")
    return changes, changed


def _suggest(current: DesignGraph, default_module: str, shared: list, changed: set[str],
             warnings: list[str], pins: dict | None = None) -> list[dict]:
    """Only explicit screen transitions can extend a path. A shared instance is a review hint."""
    frames, routes, refs = {}, defaultdict(list), defaultdict(list)
    for row, module in [(current, default_module), *shared]:
        selected = set()
        bindings = row.published_bindings if row is not current and row.image_id else row.bindings
        for f in row.graph["frames"]:
            uid = (row.file_key, f["id"])
            if uid in frames:
                continue
            selected.add(uid)
            frames[uid] = (row, f, (bindings or {}).get(f["id"]) or module or f["page"] or f["name"])
            for key in f["components"]:
                refs[key].append(uid)
        for e in row.graph["edges"]:
            uid = (row.file_key, e["source"])
            if uid in selected and e["kind"] in _ROUTE:
                routes[uid].append(e)
    candidates, seen = [], set()

    def add(uid, kind, reason, point, path=()):
        if (uid, kind) in seen:
            return
        seen.add((uid, kind))
        row, f, module = frames[uid]
        source = f"Figma「{f['name']}」 · 节点 {f['id']} · 版本 {row.version}"
        candidates.append(dict(module=module, source=source, reason=reason, point=point, kind=kind,
                               url=f"https://www.figma.com/design/{row.file_key}?node-id={f['id'].replace(':', '-')}"))

        if pins is not None:
            candidates[-1]["_pins"] = sorted({pins[k] for node in [*path, uid]
                                               if (k := frames[node][0].id) in pins})

    starts = [(current.file_key, f["id"]) for f in current.graph["frames"] if f["id"] in changed]
    missing = set()
    queue = [(uid, frames[uid][1]["name"], {uid}) for uid in starts]
    for _ in range(2):
        next_queue = []
        for uid, path, visited in queue:
            for edge in routes[uid]:
                dest = (uid[0], edge["target"])
                if dest in visited or (dest, "navigation") in seen:
                    continue
                if dest not in frames:
                    missing.add(dest[1])
                    continue
                row, target, _ = frames[dest]
                hop = f"{path} → {_ROUTE[edge['kind']]}「{target['name']}」"
                reason = hop + " · " + edge["condition"]
                if row.version != current.version:
                    reason += "（目标为其他已发布版本，需核对）"
                add(dest, "navigation", reason, f"沿「{hop}」核对目标画面、传入数据和返回后的状态", visited)
                next_queue.append((dest, hop, visited | {dest}))
                if len(candidates) >= _MAX_CANDIDATES:
                    warnings.append("仅展示前 60 项关联建议，请缩小至具体画框。")
                    return candidates
        queue = next_queue
    if missing:
        warnings.append(f"{len(missing)} 个跳转目标缺少可用画框，请补充同版资料或核对权限。")
    for uid in starts:
        source = frames[uid][1]
        for key, name in source["components"].items():
            for dest in refs[key]:
                if dest == uid or (dest, "component") in seen:
                    continue
                target = frames[dest][1]
                add(dest, "component", f"「{source['name']}」和「{target['name']}」引用同一组件「{name}」",
                    f"核对「{target['name']}」的「{name}」状态与交互，确认本次改动是否涉及公共组件")
                if len(candidates) >= _MAX_CANDIDATES:
                    warnings.append("仅展示前 60 项关联建议，请缩小至具体画框。")
                    return candidates
    return candidates


def report(db: Session, library_id: int, *, archive_id: int | None = None, image_id: str | None = None,
           attachment_id: int | None = None, product: str = "", project: str = "", version: str = "",
           include_shared: bool = True, for_job: bool = False, user=None) -> dict:
    current = _get(db, library_id, archive_id, image_id, attachment_id)
    if not current:
        return dict(summary="", version="", previous_version="", changes=[], frames=[], edges=[],
                    candidates=[], warnings=[])
    local = (db.get(ArchiveDocument, archive_id) if archive_id is not None else
             db.get(FeatureSpec, current.feature_id) if image_id is not None else None)
    default_module = local.module_name if local else ""
    previous = _previous(db, current) if include_shared and not for_job else None
    pins = {} if for_job else None
    warnings = list(current.graph["warnings"])
    shared = []
    if include_shared:
        if for_job:
            local = None  # jobs use their own scope, even if a dimension is empty
        records = _shared(db, library_id, current, product or (local.product if local else ""),
                          project or (local.project if local else ""), version or getattr(local, "version", ""),
                          user if for_job else db.info.get("knowledge_actor"))
        if len(records) > _MAX_SHARED:
            warnings.append(f"仅检查优先匹配的 {_MAX_SHARED} 份共享设计，关联可能不完整。")
        for row, name, published, sid, revision in records[:_MAX_SHARED]:
            if for_job:
                pins[row.id] = (sid, revision)
            if row.file_key == current.file_key and row.node_id == current.node_id:
                if not previous and row.id < current.id and row.version != current.version:
                    previous = row
                continue
            shared.append((row, published or name))
    if not previous:
        warnings.append("没有可比的历史设计，按已知原型入口或当前画框给出候选。")
    changes, changed = _diff(current, previous)
    frames = [dict(id=f["id"], name=f["name"], page=f["page"],
                   module=current.bindings.get(f["id"]) or default_module or f["page"],
                   component_count=len(f["components"])) for f in current.graph["frames"]]
    edges = current.graph["edges"]
    candidates = _suggest(current, default_module, shared, changed, warnings, pins)
    hops = sum(e["kind"] in _ROUTE for e in edges)
    summary = f"{len(frames)} 个画框 · {len(edges)} 个交互（含 {hops} 个跳转或弹层） · {len(changes)} 项差异 · {len(candidates)} 项待核对"
    if len(changes) > 150:
        warnings.append("仅列出前 150 项变化，请拆分画框核对。")
    return dict(summary=summary, version=current.version, previous_version=previous.version if previous else "",
                changes=changes[:150], frames=frames, edges=edges, candidates=candidates, warnings=warnings)
