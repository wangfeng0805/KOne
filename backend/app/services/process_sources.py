"""Source badges for real QA operations. Never derive references from generated text.

Keep revision pins outside public messages/cards. Re-authorize and project metadata in
batches on SSE, polling and replay. No tool arguments, body, excerpts or raw URLs.
"""
from hashlib import sha256
import re
from types import SimpleNamespace

from ..ai_platform.activity_sources import clean, describe, resolve
from ..models import Attachment, GenerationJob, TestCase
from . import advice

_LIMIT = 48


def document(job, sid, title="", location=""):
    """sid is a source-window key, not always an attachment ID."""
    if job and job.state.get("delivery_review"):
        # Immutable server-owned labels. Never rerun OCR just to show a past step.
        return dict(kind="review", id=sid, title=clean(title), location=location)
    if sid <= 0:
        return dict(kind="input", id=sid, title=title if title in ("确认卡", "补充要求") else "需求描述",
                    location=location)
    return dict(kind="attachment", id=sid, location=location)


def cases(items):
    return [dict(kind="case", id=i["id"], revision=i["revision"]) for i in items
            if type(i.get("id")) is int and type(i.get("revision")) is int]


def knowledge(keys):
    return [dict(kind="knowledge", id=k) for k in keys if isinstance(k, str) and k.startswith(("ek:", "br:"))]


def _attachment(row):
    if row.source_type in ("zentao_story", "zentao_task", "zentao_bug"):
        label = {"zentao_story": "禅道需求", "zentao_task": "禅道任务", "zentao_bug": "禅道缺陷"}[row.source_type]
        if number := re.search(r"#(\d{1,12})\b", row.filename):
            label += f" #{number[1]}"
        return dict(kind="story" if row.source_type == "zentao_story" else "document", title=label)
    return dict(kind="prd" if row.kind == "prd" else "document", title=clean(row.filename) or "未命名附件")


def _review(pin):
    title = pin["title"]
    if title.startswith("研发需求 SR #"):
        return dict(kind="story", title=title)
    if match := re.fullmatch(r"PRD《(.+)》修订 (\d+)(.*)", title):
        return dict(kind="prd", title=match[1] + match[3], revision=int(match[2]))
    return dict(kind="document", title=title)


def _visible(db, job, groups):
    from . import business_rules, matrix

    pins = [p for group in groups for p in group["pins"]]
    ids = {k: {p["id"] for p in pins if p["kind"] == k} for k in ("attachment", "case", "knowledge")}
    state = job.state
    visible = {}
    if ids["attachment"]:
        rows = db.query(Attachment.id, Attachment.kind, Attachment.source_type, Attachment.filename).filter(
            Attachment.uploaded_by == job.owner,
            Attachment.id.in_(ids["attachment"].intersection(state.get("attachment_ids") or [])))
        visible.update({("attachment", row.id): _attachment(row) for row in rows})
    if ids["case"] and matrix.source_allowed(job, "database"):
        rows = db.query(TestCase.id, TestCase.revision, TestCase.title, TestCase.projects).filter(
            TestCase.id.in_(ids["case"]), TestCase.library_id == state.get("library_id"),
            TestCase.status.in_(("active", "draft", "investigate")))
        for row in rows:
            if advice.allowed(row.projects or [], state.get("project", "")):
                visible["case", row.id] = dict(kind="case", id=row.id, revision=row.revision,
                                               title=clean(row.title) or "未命名用例")
    if ids["knowledge"] and state.get("library_id") and matrix.source_allowed(job, "knowledge"):
        # A question before confirmation can use a different product/version
        # than the final matrix. Keep the original selectors, not passages.
        batches = {}
        for group in groups:
            if not group.get("scope"):
                continue
            keys = batches.setdefault(tuple(group["scope"]), set())
            keys.update(pin["id"] for pin in group["pins"] if pin["kind"] == "knowledge"
                        and pin["id"].startswith("ek:"))
        for (product, version), keys in batches.items():
            if keys:
                scope = dict(library_id=state["library_id"], project=state.get("project") or "",
                             product=product, version=version)
                hits = resolve(db, job.owner, keys, qa_scope=scope)
                visible.update({("knowledge", key): item for key, item in hits.items()})
        if any(key.startswith("br:") for key in ids["knowledge"]):
            for rule, version in matrix._designs(db, job):
                row = business_rules.citation(rule, version, "approved")
                if row["id"] in ids["knowledge"]:
                    visible["knowledge", row["id"]] = describe(row)
    for pin in pins:
        if pin["kind"] == "review" and state.get("delivery_review"):
            visible["review", pin["id"]] = _review(pin)
        elif pin["kind"] == "input":
            visible["input", pin["id"]] = dict(kind="document", title=pin["title"])
    return visible


def _label_pin(item):
    """Reject a renamed or replaced label even if the same file ID is still visible."""
    return sha256((item["kind"] + "\0" + item["title"]).encode()).hexdigest()[:24] if item else ""


def _project(row, group, visible):
    items = []
    for pin in group["pins"]:
        item = visible.get((pin["kind"], pin["id"]))
        if not item or ("revision" in pin and pin["revision"] != item.get("revision")):
            continue
        if "label" in pin and pin["label"] != _label_pin(item):
            continue
        item = dict(item, usage=group["usage"])
        if pin.get("location"):
            item["location"] = pin["location"]
        items.append(item)
    row = dict(row, sources=items)
    if len(items) < len(group["pins"]):
        row["detail"] = row.get("detail", "") + " 部分来源已更新或不可见。"
    if group.get("omitted"):
        row["source_count"] = len(items) + group["omitted"]
    return row


def collect(db, job, usage, pins, *, scope=None):
    """Record a bounded list of references, deduplicating repeated matches within a step."""
    from . import design_assist, job_process

    if not job_process.capturing():
        return None
    unique = {(p["kind"], p["id"], p.get("revision"), p.get("location")): p for p in pins}
    if not unique:
        return None
    group = dict(usage=usage, pins=list(unique.values())[:_LIMIT], omitted=max(0, len(unique) - _LIMIT))
    if any(p["kind"] == "knowledge" for p in group["pins"]):
        scope = scope or design_assist._scope(job)
        group["scope"] = [scope["product"], scope["version"]]
    with db.no_autoflush:
        visible = _visible(db, job, [group])
    for pin in group["pins"]:
        if pin["kind"] in ("attachment", "case"):
            pin["label"] = _label_pin(visible.get((pin["kind"], pin["id"])))
    return group, visible


def tool(ctx, name, result):
    """Only case IDs recorded by the authorized tool are eligible, never model-supplied IDs."""
    if not ctx.database:
        return None
    if name == "propose_cases":
        ids = {key for draft in result.get("drafts", []) for key in draft.get("possible_duplicates", [])}
        refs = [s for d in ctx.drafts for s in d.get("similar", []) if s["id"] in ids]
    else:
        ids = [result.get("id")] if name == "get_case" else [r.get("id") for r in result.get("cases", [])]
        refs = [ctx.seen[key] for key in ids if key in ctx.seen]
    scope = SimpleNamespace(owner=ctx.user, state=dict(library_id=ctx.library_id, project=ctx.project))
    return collect(ctx.db, scope, "read" if name == "get_case" else "match", cases(refs))


def attach(row, captured):
    group, visible = captured
    return dict(row, _pins=group), _project(row, group, visible)


def store(job, rows, *, previous=()):
    """Move pins outside the timeline before any card, snapshot or API can copy it."""
    if not rows:
        return rows
    index = job.state.get("process_sources", {})
    for i, row in enumerate(rows):
        if "_pins" in row:
            rows[i] = dict(row)
            index[row["id"]] = rows[i].pop("_pins")
    if previous:
        retained = {row["id"] for row in rows}
        for old in previous:
            if old["id"] not in retained:
                index.pop(old["id"], None)
    if index:
        job.state["process_sources"] = index
    return rows


def replay(db, job, rows):
    index = job.state.get("process_sources", {})
    groups = [index[r["id"]] for r in rows if r.get("id") in index]
    if not groups:
        return rows
    visible = _visible(db, job, groups)
    return [_project(r, index[r["id"]], visible) if r.get("id") in index else r for r in rows]


def replay_messages(db, job, messages):
    """Resolve the entire reply history in one batch, keeping the persisted messages untouched."""
    if not job.state.get("process_sources"):
        return
    rows = [r for m in messages for r in (m.get("process") or []) if r.get("id")]
    by_id = {r["id"]: r for r in replay(db, job, rows)}
    for message in messages:
        if message.get("process"):
            message["process"] = [by_id.get(r.get("id"), r) for r in message["process"]]


def live(db, owner, job_id, rows):
    """Never deserialize the entire conversation or matrix while polling."""
    rows = [dict(r) for r in rows]
    index = {r["id"]: r.pop("_pins") for r in rows if "_pins" in r}
    if db is None or not index:
        return rows
    state = GenerationJob.state
    keys = ("attachment_ids", "delivery_review", "library_id", "project", "design_sources")
    snapshot = db.query(
        *(state[k].label(k) for k in keys),
        state["delegation"]["sources"].label("grants"), state["delegation"]["employee"].label("employee"),
        state["confirmed"]["hierarchy"].label("hierarchy"), state["confirmed"]["meta"]["version"].label("version"),
    ).filter(GenerationJob.id == job_id, GenerationJob.owner == owner).first()
    if not snapshot:
        return []
    data = {key: getattr(snapshot, key) for key in keys}
    if snapshot.employee:
        data["delegation"] = dict(employee=snapshot.employee, sources=snapshot.grants or [])
    data.update(process_sources=index, confirmed=dict(hierarchy=snapshot.hierarchy, meta=dict(version=snapshot.version)))
    return replay(db, SimpleNamespace(owner=owner, state=data), rows)
