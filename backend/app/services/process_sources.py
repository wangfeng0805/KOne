"""Source badges for real QA operations. Never derive references from generated text.

Keep revision pins outside public messages/cards. Re-authorize and project metadata in
batches on SSE, polling and replay. No tool arguments, body, excerpts or raw URLs.
"""
from hashlib import sha256
import re
from types import SimpleNamespace

from ..ai_platform.activity_sources import clean, describe, resolve
from ..domain.text_rules import image_addresses
from ..models import Attachment, GenerationJob, TestCase
from . import advice, matrix_recovery, source_reader, source_windows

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


def _project(row, group, visible, job=None):
    items = []
    for index, pin in enumerate(group["pins"]):
        item = visible.get((pin["kind"], pin["id"]))
        if not item or ("revision" in pin and pin["revision"] != item.get("revision")):
            continue
        if "label" in pin and pin["label"] != _label_pin(item):
            continue
        item = dict(item, usage=group["usage"])
        if pin.get("location"):
            item["location"] = pin["location"]
        if getattr(job, "id", None) and pin["kind"] != "case":
            # Link to an original position, not the filtered order or a client-supplied document ID.
            file_version = pin.get("snapshot") or group.get("input_version") or job.state.get("input_version")
            if ((pin["kind"] == "attachment" and not file_version) or
                    (pin["kind"] == "input" and not group.get("input_stamp"))):
                item["unavailable"] = "未记录原版本"
            elif pin["kind"] != "knowledge" or item.get("id"):
                item["reader"] = f"/api/jobs/{job.id}/process/{row['id']}/sources/{index}"
        items.append(item)
    row = dict(row, sources=items)
    if len(items) < len(group["pins"]):
        row["detail"] = row.get("detail", "") + " 部分来源已更新或不可见。"
    if group.get("omitted"):
        row["source_count"] = len(items) + group["omitted"]
    return row


def _file_stamp(row):
    return matrix_recovery.digest([row.filename, row.caption, row.extracted_text, row.source_type, row.mime])


def _input_stamp(state):
    return matrix_recovery.digest([state.get(k) for k in ("attachment_ids", "confirmed", "message")])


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
    stamps = {}
    with db.no_autoflush:
        visible = _visible(db, job, [group])
        ids = [sid for kind, sid in visible if kind == "attachment"]
        if ids:
            if version := job.state.get("input_version"):
                group["input_version"] = version
            else:
                # Before confirmation, only the already parsed preview is pinned. No file/OCR access.
                rows = db.query(Attachment).filter(Attachment.id.in_(ids), Attachment.uploaded_by == job.owner)
                stamps = {row.id: _file_stamp(row) for row in rows}
    for pin in group["pins"]:
        if pin["kind"] in ("attachment", "case"):
            pin["label"] = _label_pin(visible.get((pin["kind"], pin["id"])))
        if pin["kind"] == "attachment" and pin["id"] in stamps:
            pin["snapshot"] = stamps.get(pin["id"])
        if pin["kind"] == "review" and (source := getattr(job, "_review_sources", {}).get(pin["id"])):
            pin["snapshot"] = matrix_recovery.digest(source)
        if pin["kind"] == "input" and "input_stamp" not in group:
            group["input_stamp"] = _input_stamp(job.state)
    return group, visible, job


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
    group, visible, job = captured
    return dict(row, _pins=group), _project(row, group, visible, job)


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
    return [_project(r, index[r["id"]], visible, job) if r.get("id") in index else r for r in rows]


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
    keys = ("attachment_ids", "delivery_review", "library_id", "project", "design_sources", "input_version")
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
    return replay(db, SimpleNamespace(owner=owner, state=data, id=job_id), rows)


def _documents(db, job, group, pin):
    from . import coverage, credential_guard, delivery_analysis, task_materials

    sid, state = pin["id"], job.state
    if pin["kind"] == "review":
        docs = delivery_analysis.sources(db, job, allow_ocr=False)
        if not docs.get(sid) or clean(docs[sid][0]) != pin["title"]:
            raise source_reader.unavailable()
        if pin.get("snapshot"):
            if matrix_recovery.digest(docs[sid]) != pin["snapshot"]:
                raise source_reader.unavailable()
        else:
            # Older rounds have one version for the whole approved matrix.
            from ..domain.cards import card_of
            card = card_of(job, "coverage") or {}
            windows = [w for i, (name, body) in docs.items() for w in source_windows.split(i, name, body)]
            if card.get("_source_version") != matrix_recovery.source_version(job, windows):
                raise source_reader.unavailable()
        return docs, False
    if pin["kind"] == "input":
        if group.get("input_stamp") != _input_stamp(state):
            raise source_reader.unavailable()
        return coverage.job_sources(db, job), False
    files = task_materials.files_for(db, job.owner, state["attachment_ids"])
    if pin.get("snapshot"):
        credential_guard.check_files(files)
        docs = {}
        for row in files:
            if row.id == sid and _file_stamp(row) != pin["snapshot"]:
                raise source_reader.unavailable()
            text = row.extracted_text or (row.caption if (row.mime or "").startswith("image/") else "")
            docs[row.id] = row.filename, text or ""
        return docs, True
    version = group.get("input_version") or state.get("input_version")
    if not version:
        raise source_reader.unavailable()
    materials = task_materials.read(db, files)
    if task_materials.revision(materials) != version:
        raise source_reader.unavailable()
    partial = any(d.id == sid and d.info["status"] == "partial" for d in materials)
    return {d.id: (d.title, d.text) for d in materials}, partial


def read(db, job, event_id, index):
    """A pin identifies evidence. It does not confer permission to open it."""
    from . import job_process

    group = (job.state.get("process_sources", {}).get(event_id) or
             job_process.source_group(job.owner, job.id, event_id))
    if not group or not 0 <= index < len(group["pins"]):
        raise source_reader.unavailable()
    pin = group["pins"][index]
    selected = dict(group, pins=[pin])
    rows = _project({"id": event_id}, selected, _visible(db, job, [selected]), job)["sources"]
    if not rows or "reader" not in rows[0]:
        raise source_reader.unavailable()
    item = rows[0]
    if pin["kind"] == "knowledge":
        return source_reader.reference(db, pin["id"], item)
    docs, partial = _documents(db, job, group, pin)
    if pin["id"] not in docs:
        raise source_reader.unavailable()
    title, text = docs[pin["id"]]
    body = source_windows.mask_ocr(text, title, addresses=image_addresses(docs))
    match = re.search(r"字符 (\d+)–", pin.get("location", ""))
    return source_reader.preview(item, body, start=int(match[1]) - 1 if match else 0, partial=partial)
