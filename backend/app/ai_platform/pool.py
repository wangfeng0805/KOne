"""Read-only requirement register built from imports, personal analyses and current cases."""
import re
from urllib.parse import urlsplit

from sqlalchemy.orm import defer

from ..models import GenerationJob, Library, TestCase
from ..services.jobs import card_of
from ..services.zentao import split_references
from .records import UserRequirement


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
            return value
    except (ValueError, TypeError):
        pass
    return ""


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


def collect(db, owner, library_id, detail_key=None):
    """Group by exact ID, keeping multiple reads separate in the detail history."""
    rows = {}

    def entry(key, external, when):
        if detail_key is not None and key != detail_key:
            return None
        if key not in rows:
            rows[key] = dict(key=key, external=external, title="", product="", project="", story_status="",
                             analysis="", case_count=0, job_count=0, task_count=0, done_count=0,
                             doc_count=0, file_count=0, pending_files=0, updated_at=when)
            if detail_key is not None:
                rows[key].update(jobs=[], tasks=[], sources=[], files=[], cases=[])
        row = rows[key]
        row["updated_at"] = max(row["updated_at"], when)
        return row

    # Early story previews predate library selection. The workbench uses the first library.
    first = db.query(Library.id).order_by(Library.sort, Library.id).first()
    default = first.id if first else None
    query = db.query(GenerationJob).filter_by(owner=owner).order_by(
        GenerationJob.updated_at.desc(), GenerationJob.id.desc())
    for job in query.yield_per(25):
        if (job.state.get("library_id") or default) != library_id:
            continue
        ids, info, tasks, sources, files = _snapshot(job)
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
            item["job_count"] += 1
            if detail_key is not None:
                item["jobs"].append(dict(id=job.id, status=job.status, updated_at=job.updated_at))

    # Avoid loading step text, vectors or attachments. History is not current coverage.
    c = TestCase
    fields = [c.requirement_ids, c.updated_at, c.product]
    if detail_key is not None:
        fields += [c.id, c.title, c.revision, c.bug_ids, c.prd_doc, c.design_doc]
    cases = db.query(*fields).filter(c.library_id == library_id, c.status.notin_(["deprecated", "deleted"]),
                                     c.requirement_ids != "").order_by(c.id.desc())
    for case in cases.yield_per(500):
        for code in numbers(case.requirement_ids):
            item = entry("req:"+code, code, case.updated_at)
            if item is None:
                continue
            item["case_count"] += 1
            if not item["product"]:
                item["product"] = case.product
            if detail_key is not None:
                item["cases"].append(dict(id=case.id, title=case.title, revision=case.revision,
                                          bug_ids=case.bug_ids, **split_references(case.prd_doc, case.design_doc)))
    # Imported URs exist before any testing activity. Merge exact IDs without inventing jobs.
    imports = db.query(UserRequirement).filter_by(library_id=library_id)
    if detail_key is not None:
        imports = imports.filter_by(external=detail_key.removeprefix("req:"))
    else:
        imports = imports.options(defer(UserRequirement.description), defer(UserRequirement.acceptance))
    for ur in imports:
        item = entry("req:" + ur.external, ur.external, ur.imported_at)
        if item is None:
            continue
        item.update(kind="UR", title=ur.title, product=ur.product, project=ur.project,
                    story_status=ur.status, stage=ur.stage, priority=ur.priority, story_url=_url(ur.url))
        if detail_key is not None:
            item.update(description=ur.description, acceptance=ur.acceptance,
                        requested_date=ur.requested_date, imported_at=ur.imported_at)
    return rows


def page_of(db, owner, library_id, q, status, analysis, page, size):
    rows = collect(db, owner, library_id).values()
    statuses = sorted({r["story_status"] or "unknown" for r in rows})
    analyses = sorted({r["analysis"] or "none" for r in rows})
    term = q.strip().lstrip("#").casefold()
    matches = [
        r for r in rows
        if (not status or status == (r["story_status"] or "unknown"))
        and (not analysis or analysis == (r["analysis"] or "none"))
        and (not term or any(term in str(r[k]).casefold() for k in ("external", "title", "product", "project")))
    ]
    matches.sort(key=lambda r: (r["updated_at"], r["key"]), reverse=True)
    start = (page - 1) * size
    return dict(items=matches[start:start+size], total=len(matches), statuses=statuses, analyses=analyses)
