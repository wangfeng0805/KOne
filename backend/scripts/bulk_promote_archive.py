"""批量将归档池中的非发版日志、未废弃文档标为「现行有效」并全量进入「AI知识库」（含 BGE 向量索引）。

系统测试试用期使用：
- 支持断点续跑与幂等重跑（已入库且指纹未变自动跳过）；
- 同时开启 allow_ai=True 与 allow_product=True，测试小卡与产品知识问答立即可用；
- 后续任何文档均可随时在页面点「移出AI知识库」或标为「已废弃」即时剔除。
"""
from __future__ import annotations

import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.ai_platform.spaces import bind as bind_space
from app.db import SessionLocal, ensure_schema
from app.domain.product_catalog import PRODUCT_CATEGORY
from app.models import ArchiveDocument, EnterpriseSource
from app.services import archive_knowledge as archive, enterprise as ek, external_docs as ext
from app.services.audit import record


def main() -> None:
    ensure_schema()
    t0 = time.time()
    actor = "admin"
    library_id = 1

    with SessionLocal() as db:
        space_id = bind_space(db, library_id).id
        doc_ids = [
            did
            for (did,) in db.query(ArchiveDocument.id)
            .filter(
                ArchiveDocument.library_id == library_id,
                ArchiveDocument.is_release_log.is_(False),
                ArchiveDocument.status != "deprecated",
            )
            .order_by(ArchiveDocument.id)
            .all()
        ]
        # Track already-claimed canonical URLs so duplicate archive docs get unique archive URLs
        used_urls: dict[str, int] = {
            url: sid
            for sid, url in db.query(EnterpriseSource.id, EnterpriseSource.url)
            .filter_by(library_id=library_id)
            .all()
        }

    total = len(doc_ids)
    promoted = 0
    unchanged = 0
    skipped = 0
    truncated = 0
    print(f"Start bulk promote: {total} active non-release archive docs (model={ek._model() or 'lexical-only'})", flush=True)

    batch_size = 50
    for start in range(0, total, batch_size):
        chunk_ids = doc_ids[start : start + batch_size]
        with SessionLocal() as db:
            # Selection and publication run in separate sessions. A PRD may have been
            # approved in between. Recheck and lock just this batch before writing.
            query = db.query(ArchiveDocument).filter(
                ArchiveDocument.id.in_(chunk_ids), ArchiveDocument.library_id == library_id,
                ArchiveDocument.status != "deprecated", ArchiveDocument.is_release_log.is_(False),
            )
            if db.get_bind().dialect.name == "sqlite":
                query.update({ArchiveDocument.status: ArchiveDocument.status}, synchronize_session=False)
            docs = query.order_by(ArchiveDocument.id).with_for_update().all()
            skipped += len(chunk_ids) - len(docs)
            retired_ids = archive.retired_origin_ids(db, library_id, chunk_ids)
            retired_urls = {url for url, in db.query(EnterpriseSource.url).filter_by(
                library_id=library_id, reason=archive.RETIRED_PRD_REASON)}
            now = datetime.now(timezone.utc)
            for doc in docs:
                if doc.id in retired_ids:
                    skipped += 1
                    continue
                try:
                    archive._check_archive_url(doc.url)
                    source = archive._archive_source(db, doc) if doc.promoted_source_id else None
                except HTTPException:
                    skipped += 1
                    continue
                canonical = ""
                if doc.url:
                    try:
                        canonical = ek.canonical_url(doc.url)
                    except ValueError:
                        pass
                local_url = f"https://www.yuque.com/archive/doc/{doc.id}"
                if not canonical:
                    canonical = local_url
                if (canonical in retired_urls or local_url in retired_urls
                        or (source is not None and source.reason == archive.RETIRED_PRD_REASON)):
                    skipped += 1
                    continue
                # Mark as verified
                if doc.status != "verified":
                    doc.status = "verified"
                    doc.suspect_deprecated = False
                    doc.reviewed_by = actor
                    doc.reviewed_at = now

                body = (doc.body_text or "").replace("\x00", "").strip()
                if doc.image_notes:
                    body = f"{body}\n\n## 图片与流程图解析补充\n\n{doc.image_notes.strip()}"
                if not body:
                    skipped += 1
                    continue
                if len(body) > 950_000:
                    body = body[:950_000]
                    truncated += 1

                # Guard against > 4096 split passages
                try:
                    ek._split(body)
                except ext.SourceError:
                    # Trim long line-by-line logs/tables to fit within 4096 passages
                    lines = body.splitlines()
                    body = "\n".join(lines[:3500])[:600_000]
                    truncated += 1
                    try:
                        ek._split(body)
                    except ext.SourceError:
                        skipped += 1
                        continue

                if source is None:
                    existing_sid = used_urls.get(canonical)
                    if existing_sid is not None:
                        # Another archive doc already owns this URL -> use stable archive doc URL
                        canonical = local_url
                        existing_sid = used_urls.get(canonical)
                    if existing_sid is not None:
                        source = db.get(EnterpriseSource, existing_sid)

                folder = " / ".join(x for x in (doc.product, doc.module_name) if x) or doc.folder_path or doc.repo or "企业归档"
                # Keep standard product docs visible to general (project="") queries; keep project on custom docs
                is_std = PRODUCT_CATEGORY.get(doc.product) == "标准产品"
                src_project = "" if is_std else (doc.project if doc.project != doc.product else "")
                src_kind = "feishu" if doc.source_type == "feishu" else "yuque"

                if source is None:
                    source = EnterpriseSource(
                        library_id=library_id,
                        space_id=space_id,
                        source=src_kind,
                        url=canonical,
                        folder=folder[:128],
                        product=(doc.product or "")[:128],
                        module=(doc.module_name or "")[:128],
                        project=src_project[:128],
                        version="",
                        domain="",
                        knowledge_type=(doc.doc_type or "PRD")[:128],
                        allow_ai=True,
                        allow_product=True,
                        status="pending",
                        updated_by=actor,
                        checked_at=now,
                    )
                else:
                    source.space_id = space_id
                    source.folder = folder[:128]
                    source.product = (doc.product or "")[:128]
                    source.module = (doc.module_name or "")[:128]
                    source.project = src_project[:128]
                    source.knowledge_type = (doc.doc_type or "PRD")[:128]
                    source.allow_ai = True
                    source.allow_product = True

                res = ek.promote_text(db, source, doc.title, body, actor)
                doc.promoted_source_id = source.id
                used_urls[source.url] = source.id
                if res == "unchanged":
                    unchanged += 1
                else:
                    promoted += 1

            db.commit()
        done = min(start + batch_size, total)
        if done % 250 == 0 or done == total:
            elapsed = time.time() - t0
            print(
                f"  [{done}/{total}] promoted={promoted} unchanged={unchanged} skipped={skipped} truncated={truncated} ({elapsed:.1f}s)",
                flush=True,
            )

    with SessionLocal() as db:
        record(
            db,
            actor,
            "批量进入AI知识库",
            f"库 #{library_id}",
            f"入库 {promoted} · 未变 {unchanged} · 跳过 {skipped} · 截断 {truncated}",
        )
        db.commit()
    print(f"DONE in {time.time() - t0:.1f}s: promoted={promoted}, unchanged={unchanged}, skipped={skipped}, truncated={truncated}", flush=True)


if __name__ == "__main__":
    main()
