"""Read-only requirement register built from imports, personal analyses and current cases."""
from datetime import datetime
import re
from urllib.parse import urlsplit

from sqlalchemy.orm import defer

from ..models import GenerationJob, Library, TestCase
from ..services.audit import record
from ..services.jobs import card_of
from ..services.zentao import split_references
from .records import UserRequirement
from .credentials import Credentials


def _safe_links(groups, mask):
    return {kind: list(filter(None, mask.links([s for s in links if isinstance(s, str)])))
            for kind, links in groups.items() if isinstance(links, list)}


def numbers(value):
    # Keep external IDs such as "CR 88" intact, while accepting "#12 #13".
    ids = []
    for part in re.split(r"[,，、;；\n]+", value if isinstance(value, str) else ""):
        for match in re.finditer(r"(?:[a-zA-Z]+[ \t]+\d+\b|\S+)", part.strip().lstrip("#")):
            key = match[0].lstrip("#")
            if key and key not in ids:
                ids.append(key)
    return ids


def _url(value):
    try:
        url = urlsplit(value or "")
        if url.scheme in ("https", "http") and url.hostname and not url.username:
            return Credentials().links([value])[0]
    except (ValueError, TypeError):
        pass
    return ""


def _parse_dt(value: str | None) -> datetime | None:
    raw = (value or "").strip()
    if not raw or raw.startswith("0000-00-00"):
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(raw[:19], fmt)
        except ValueError:
            continue
    return None


def _inferred_kind(row: dict) -> str:
    if row.get("kind"):
        return row["kind"]
    ext = str(row.get("external") or "").strip()
    match = re.match(r"^(UR|SR)[- _]?[0-9]+$", ext, re.I)
    if match:
        return match.group(1).upper()
    return "SR" if row.get("case_count", 0) > 0 else ""


def _snapshot(job):
    card = card_of(job, "zentao_story") or card_of(job, "document_review") or {}
    story = card.get("story") or {}
    code = str(story.get("id") or "")
    decision = card_of(job, "decision_card") or {}
    meta = decision.get("meta") or {}
    ids = [code] if code else numbers(meta.get("requirement_ids")) or [""]
    tasks = {str(t["id"]): t for t in card.get("tasks", []) if t.get("id")}
    sources = [s for s in card.get("sources", []) + card.get("taskSources", [])
               if s.get("source_type") not in ("zentao_task", "zentao_story")]
    files = [f for s in card.get("sources", []) + card.get("taskSources", []) for f in s.get("files", [])]
    points = (card_of(job, "coverage") or {}).get("items", [])
    drafts = (card_of(job, "case_drafts") or {}).get("items", [])
    info = dict(
        title=story.get("title") or job.title, product=story.get("product") or
        (decision.get("hierarchy") or {}).get("product", ""), project=job.state.get("project", ""),
        story_status=story.get("status", ""), stage=story.get("stage", ""), priority=story.get("pri"),
        story_url=_url(story.get("url")), analysis=job.status, task_count=len(tasks),
        done_count=sum(t.get("status") in ("已完成", "已关闭", "done", "closed") for t in tasks.values()),
        doc_count=len(sources), file_count=len(files),
        pending_files=sum(f.get("status") in ("pending", "failed") for f in files),
        points=len(points), drafts=len(drafts), accepted=sum(bool(d.get("accepted_case_id")) for d in drafts),
        analysis_at=job.updated_at,
    )
    return ids, info, tasks.values(), sources, files


def _task(t):
    person = t.get("assignedTo")
    if isinstance(person, dict):
        person = person.get("realname") or person.get("realName") or person.get("account")
    return dict(id=t["id"], name=t.get("name"), status=t.get("status"),
                owner=person if isinstance(person, str) else "", url=_url(t.get("url")))


def collect(db, owner, library_id, detail_key=None, *, projection=None):
    """Group by exact ID, keeping multiple reads separate in the detail history."""
    rows = {}

    def entry(key, external, when):
        if detail_key is not None and key != detail_key:
            return None
        if key not in rows:
            rows[key] = dict(key=key, external=external, title="", product="", product_line="", project="",
                             executions="", story_status="", stage="", closed_reason="",
                             analysis="", case_count=0, job_count=0, task_count=0, done_count=0,
                             doc_count=0, file_count=0, pending_files=0, doc_link_count=0, updated_at=when)
            if detail_key is not None:
                rows[key].update(jobs=[], tasks=[], sources=[], files=[], cases=[], external_links={})
        row = rows[key]
        row["updated_at"] = max(row["updated_at"], when)
        return row

    # Early story previews predate library selection. The workbench uses the first library.
    first = db.query(Library.id).order_by(Library.sort, Library.id).first()
    default = first.id if first else None
    query = db.query(GenerationJob).filter_by(owner=owner).order_by(
        GenerationJob.updated_at.desc(), GenerationJob.id.desc())
    if projection:
        query = projection.filter_jobs(query, library_id, default)
    for job in query.yield_per(25):
        if (job.state.get("library_id") or default) != library_id:
            continue
        ids, info, tasks, sources, files = _snapshot(job)
        if projection:
            ids = projection.job_ids(job, ids)
        for code in ids:
            item = entry("req:"+code if code else "job:"+job.id, code, job.updated_at)
            if item is None:
                continue
            if not item["job_count"]:
                item.update(info)
                if detail_key is not None:
                    item.update(tasks=[_task(t) for t in tasks],
                                sources=[dict(title=s.get("title"), status=s.get("status"), url=_url(s.get("url")))
                                         for s in sources],
                                files=[dict(name=f.get("name"), status=f.get("status")) for f in files])
            if projection:
                projection.add_job(item, job, info, tasks, sources)
            item["job_count"] += 1
            if detail_key is not None:
                item["jobs"].append(dict(id=job.id, status=job.status, updated_at=job.updated_at))

    # Avoid loading step text, vectors or attachments. History is not current coverage.
    c = TestCase
    fields = [c.requirement_ids, c.updated_at, c.product]
    if projection or detail_key is not None:
        fields += [c.id, c.prd_doc, c.design_doc]
    if detail_key is not None:
        fields += [c.title, c.revision, c.bug_ids]
    cases = db.query(*fields).filter(c.library_id == library_id, c.status.notin_(["deprecated", "deleted"]),
                                     c.requirement_ids != "").order_by(c.id.desc())
    if projection:
        cases = projection.filter_cases(db, cases)
    for case in cases.yield_per(500):
        ids = projection.case_ids(case) if projection else numbers(case.requirement_ids)
        for code in ids:
            item = entry("req:"+code, code, case.updated_at)
            if item is None:
                continue
            if projection:
                projection.add_case(item, case)
            item["case_count"] += 1
            if not item["product"]:
                item["product"] = case.product
            if detail_key is not None:
                item["cases"].append(dict(id=case.id, title=case.title, revision=case.revision,
                                          bug_ids=case.bug_ids, **split_references(case.prd_doc, case.design_doc)))

    # Imported URs/SRs exist before any testing activity. Merge exact IDs without inventing jobs.
    imports = db.query(UserRequirement).filter_by(library_id=library_id)
    if detail_key is not None:
        imports = imports.filter_by(external=detail_key.removeprefix("req:"))
    else:
        imports = imports.options(defer(UserRequirement.description), defer(UserRequirement.acceptance))
    for ur in imports.yield_per(500):
        when = _parse_dt(ur.last_edited_date) or _parse_dt(ur.opened_date) or ur.imported_at
        item = entry("req:" + ur.external, ur.external, when)
        if item is None:
            continue
        if projection:
            projection.add_import(item, ur)
        links = ur.external_links or {}
        link_count = sum(len(links.get(k) or []) for k in ("yuque", "feishu", "figma"))
        item.update(
            kind=(ur.kind or "UR").upper(),
            title=item["title"] or ur.title,
            product=item["product"] or ur.product,
            product_line=ur.product_line or "",
            project=item["project"] or ur.project,
            executions=ur.executions or "",
            story_status=item["story_status"] or ur.status,
            stage=item["stage"] or ur.stage,
            closed_reason=ur.closed_reason or "",
            priority=item.get("priority") or ur.priority,
            story_url=item.get("story_url") or _url(ur.url),
            opened_date=ur.opened_date or "",
            doc_link_count=link_count,
        )
        if detail_key is not None:
            mask = Credentials()
            body = mask.clean(dict(description=ur.description, acceptance=ur.acceptance))
            links = _safe_links(links, mask)
            item.update(
                **mask.echoes(body),
                title=mask.echoes(mask.clean(item["title"])),
                story_url=mask.links([item["story_url"]])[0],
                requested_date=ur.requested_date,
                opened_by=ur.opened_by or "",
                assigned_to=ur.assigned_to or "",
                last_edited_date=ur.last_edited_date or "",
                external_links=links,
                imported_at=ur.imported_at,
            )
    return rows


def page_of(db, owner, library_id, q, status, analysis, page, size, *, kind="", project="", product=""):
    rows = list(collect(db, owner, library_id).values())
    statuses = sorted({r["story_status"] or "unknown" for r in rows})
    analyses = sorted({r["analysis"] or "none" for r in rows})
    projects = sorted({r["project"] for r in rows if r.get("project")}, reverse=True)
    products = sorted({r["product"] for r in rows if r.get("product")})
    term = q.strip().lstrip("#").casefold()
    kind_filter = (kind or "").strip().upper()
    if kind_filter == "ALL":
        kind_filter = ""
    matches = [
        r for r in rows
        if (not status or status == (r["story_status"] or "unknown"))
        and (not analysis or analysis == (r["analysis"] or "none"))
        and (not project or project == (r.get("project") or ""))
        and (not product or product == (r.get("product") or ""))
        and (not kind_filter or _inferred_kind(r) == kind_filter)
        and (
            not term
            or any(term in str(r.get(k) or "").casefold() for k in ("external", "title", "product", "project", "executions"))
        )
    ]
    matches.sort(key=lambda r: (r["updated_at"], r["key"]), reverse=True)
    start = (page - 1) * size
    return dict(
        items=matches[start:start+size],
        total=len(matches),
        statuses=statuses,
        analyses=analyses,
        projects=projects,
        products=products,
    )


def import_zentao_records(db, library_id: int, records: list[dict], actor: str = "admin") -> dict:
    """幂等批量导入禅道 2025/2026 需求快照（支持 SR 与 UR）。"""
    existing = {
        row.external: row
        for row in db.query(UserRequirement).filter_by(library_id=library_id).all()
    }
    stats = {"imported": 0, "updated": 0, "skipped": 0, "total": len(records)}
    now = datetime.now()
    for raw in records:
        ext_id = str(raw.get("id") or raw.get("external") or "").strip().lstrip("#")
        # Learn credential echoes across description, acceptance and metadata
        # before truncating any one of them to its database column width.
        mask = Credentials()
        original = raw
        raw = mask.echoes(mask.clean(raw))
        title = str(raw.get("title") or "").strip()
        if not ext_id or not title:
            stats["skipped"] += 1
            continue
        raw_type = str(raw.get("kind") or raw.get("type") or "").strip().lower()
        kind = "UR" if raw_type in ("ur", "requirement") else "SR"
        pri_raw = raw.get("priority")
        try:
            priority = int(pri_raw) if str(pri_raw or "").strip() else None
        except (TypeError, ValueError):
            priority = None
        links = {
            "yuque": [u for u in (original.get("yuque_links") or []) if isinstance(u, str) and u.strip()],
            "feishu": [u for u in (original.get("feishu_links") or []) if isinstance(u, str) and u.strip()],
            "figma": [u for u in (original.get("figma_links") or []) if isinstance(u, str) and u.strip()],
            "other": [u for u in (original.get("other_links") or []) if isinstance(u, str) and u.strip()][:10],
        }
        payload = dict(
            kind=kind,
            title=title[:512],
            product=str(raw.get("product_name") or raw.get("product") or "").strip()[:256],
            product_line=str(raw.get("product_line") or "").strip()[:256],
            project=str(raw.get("year_project") or raw.get("project") or "").strip()[:256],
            executions=str(raw.get("executions") or "").strip()[:512],
            status=str(raw.get("status") or "").strip()[:32],
            stage=str(raw.get("stage") or "").strip()[:32],
            closed_reason=str(raw.get("closed_reason") or "").strip()[:64],
            priority=priority,
            url=mask.links([str(original.get("url") or "").strip()])[0][:1024],
            description=str(raw.get("spec_text") if "spec_text" in raw else raw.get("description") or "").replace("\x00", ""),
            acceptance=str(raw.get("verify_text") if "verify_text" in raw else raw.get("acceptance") or "").replace("\x00", ""),
            requested_date=str(raw.get("requested_date") or "").strip()[:10],
            opened_by=str(raw.get("opened_by") or "").strip()[:64],
            opened_date=str(raw.get("opened_date") or "").strip()[:32],
            assigned_to=str(raw.get("assigned_to") or "").strip()[:64],
            last_edited_date=str(raw.get("last_edited_date") or "").strip()[:32],
            external_links=_safe_links(links, mask),
            imported_at=now,
        )
        row = existing.get(ext_id)
        if row is None:
            row = UserRequirement(library_id=library_id, external=ext_id, **payload)
            db.add(row)
            existing[ext_id] = row
            stats["imported"] += 1
        else:
            for k, v in payload.items():
                setattr(row, k, v)
            stats["updated"] += 1
    record(
        db,
        actor,
        "批量导入禅道需求",
        f"库 #{library_id}",
        f"新增 {stats['imported']} / 更新 {stats['updated']} / 跳过 {stats['skipped']}",
    )
    db.commit()
    return stats
