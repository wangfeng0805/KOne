"""Read-only projection of the QA register for the unified requirement panorama."""
from ipaddress import ip_address
import re
from urllib.parse import parse_qsl, urlsplit

from sqlalchemy import case, func

from ..ai_platform import pool, work_report
from ..ai_platform.records import Feedback
from ..domain.cards import card_of
from ..models import DraftReceipt, GenerationJob, Library, Operation, TestCase
from . import delivery, zentao


RUNNING = frozenset((*work_report.RUNNING, "queued"))
PENDING = frozenset(work_report.PENDING)

_RELEASED = {"released", "launched", "已发布", "已发版", "已上线"}
_CLOSED = {"closed", "cancel", "canceled", "已关闭", "已取消"}
_ACTIVE = {"active", "reviewing", "changing", "developing", "developed", "testing", "tested",
           "verified", "激活", "激活中", "评审中", "变更中", "开发中", "开发完毕", "测试中", "测试完毕", "已验收"}


def _url(value):
    """Only display navigable web links. Never forward credentials or signed media."""
    if not isinstance(value, str) or not value or re.search(r"[\s\\\x00-\x1f]", value):
        return ""
    try:
        link = urlsplit(value)
        host = (link.hostname or "").rstrip(".")
        if (link.scheme not in ("http", "https") or not host or link.username is not None or
                host == "localhost" or host.endswith((".localhost", ".local", ".internal"))):
            return ""
        if any(re.search("token|secret|signature|password|api[_-]?key", key, re.I)
               for key, _ in parse_qsl(link.query)):
            return ""
        if link.port == 0:
            return ""
    except ValueError:
        return ""
    try:
        if not ip_address(host).is_global:
            return ""
    except ValueError:
        pass  # DNS hostname. This read model never fetches the URL.
    return value


def _doc(item, kind, title="", url=""):
    title = str(title or "").strip()
    if url and (not _url(url) or zentao.work_item(url)):
        return
    if not url and (not title or re.match(r"^(?:\w+:|[/\\])", title)):
        return
    docs = item.setdefault("_docs", {})
    key = url or (kind, title)
    doc = docs.setdefault(key, dict(kind=kind, title=title or url, url=url))
    if doc["kind"] == "相关资料":
        doc["kind"] = kind
    if title and doc["title"] == url:
        doc["title"] = title


def _references(item, prd, design):
    refs = zentao.split_references(prd, design)
    for field, kind in (("prd_doc", "PRD"), ("design_doc", "设计文档")):
        for value in refs[field].split("；"):
            if value:
                if "://" in value:
                    _doc(item, kind, url=value)
                else:
                    _doc(item, kind, title=value)


class _Projection:
    """Collect all references in the pool's scoped scans, with no per-row SQL."""

    @staticmethod
    def filter_jobs(query, library_id, default):
        state = GenerationJob.state
        scope = state["library_id"].as_integer()
        library = scope == library_id
        if library_id == default:
            library = library | scope.is_(None)
        return query.filter(library, state["delivery_review"].as_string().is_(None))

    @staticmethod
    def job_ids(job, ids):
        state = job.state
        options = state.get("personal_story") or state.get("delegation") or {}
        if ("delivery_review" in state or options.get("delivery") or state.get("bug_id")
                or "bug_file_ids" in state):
            return []
        if card_of(job, "zentao_story") or card_of(job, "document_review"):
            return ids
        # The dispatch queue records the validated input before it can read a story.
        raw = str(options.get("url") or "").strip()
        if raw:
            if re.fullmatch(r"#?[1-9][0-9]*", raw):
                return [raw.lstrip("#")]
            ref = zentao.work_item(raw)
            return [ref[1]] if ref and ref[0] == "story" else [""]
        if card_of(job, "local_prd"):
            # Uploaded documents have only an AI guess until the user confirms the decision.
            meta = (state.get("confirmed") or {}).get("meta") or {}
            return pool.numbers(meta.get("requirement_ids")) or [""]
        if card_of(job, "decision_card"):
            return ids
        return []

    @staticmethod
    def add_job(item, job, info, tasks, sources):
        item.setdefault("_statuses", set()).add(job.status)
        story = card_of(job, "zentao_story") or card_of(job, "document_review") or {}
        upload = card_of(job, "local_prd") or {}
        if story and "_read_at" not in item:
            # A fresh queued run is the newest analysis, but it has no story snapshot yet.
            item["_read_at"] = job.updated_at
            if item["job_count"]:
                for key in ("title", "story_status", "stage", "product", "story_url", "task_count", "done_count"):
                    item[key] = info[key]
                if "tasks" in item:
                    item["tasks"] = [pool._task(task) for task in tasks]
        if story or (not upload and item["external"]):
            item["_story"] = True
        if upload:
            _doc(item, "PRD", upload.get("filename"))
        decision = job.state.get("confirmed") or card_of(job, "decision_card") or {}
        for card in (story, decision):
            meta = card.get("meta") or {}
            _references(item, meta.get("prd_doc"), meta.get("design_doc"))
        for source in sources:
            kind = {"prd": "PRD", "design": "设计文档"}.get(source.get("kind"), "相关资料")
            _doc(item, kind, source.get("title"), source.get("url") or "")

    @staticmethod
    def filter_cases(db, query):
        # Removing a conversation also removes its receipt. The admission feedback and
        # dispatch audit survive, even if the reviewer renamed the design reference.
        native = Operation.detail.regexp_match(r"^SR-[1-9][0-9]* · 第 [1-9][0-9]* 轮$")
        origin = (db.query(Feedback.case_id, func.max(case((native, 1), else_=0)).label("native"))
                  .join(Operation, (Operation.target == Feedback.job_id) & (Operation.actor == Feedback.actor))
                  .filter(Operation.action == "委派测试任务", Feedback.case_id.isnot(None))
                  .group_by(Feedback.case_id).subquery())
        return (query.outerjoin(DraftReceipt, DraftReceipt.case_id == TestCase.id)
                .outerjoin(GenerationJob, GenerationJob.id == DraftReceipt.job_id)
                .outerjoin(origin, origin.c.case_id == TestCase.id)
                .filter(GenerationJob.state["delivery_review"].as_string().is_(None),
                        func.coalesce(origin.c.native, 0) == 0)
                .add_columns(TestCase.source, DraftReceipt.job_id, origin.c.native))

    @staticmethod
    def case_ids(row):
        ids = pool.numbers(row.requirement_ids)
        if row.source == "ai" and not row.job_id and row.native is None:
            # Legacy orphans only. Match the exact label produced by delivery_analysis.
            label = re.fullmatch(r"研发需求 SR #([1-9][0-9]*) · 第 [1-9][0-9]* 轮 技术设计", row.design_doc)
            if label:
                ids = [code for code in ids if code != "SR-" + label[1]]
        return ids

    @staticmethod
    def add_case(item, case):
        item.setdefault("_case_ids", []).append(case.id)
        _references(item, case.prd_doc, case.design_doc)

    @staticmethod
    def add_import(item, record):
        read = item.get("_read_at")
        edited = pool._parse_dt(record.last_edited_date)
        if not read or (edited and edited > read):
            item.update(title=record.title or item["title"], story_status=record.status or item["story_status"],
                        stage=record.stage or item["stage"], story_url=_url(record.url) or item.get("story_url"))
        for source, links in (record.external_links or {}).items():
            for link in links or []:
                _doc(item, "设计文档" if source == "figma" else "相关资料", url=link)


def _project(item, detail):
    statuses = item.get("_statuses", set())
    docs = item.get("_docs", {})
    progress = {str(item[key] or "").strip().lower() for key in ("story_status", "stage")}
    released = bool(progress & _RELEASED)
    active = bool(progress & _ACTIVE and not progress & _CLOSED and not released)
    result = {key: item[key] for key in (
        "key", "external", "title", "product", "project", "story_status", "stage", "updated_at",
        "job_count", "case_count", "analysis", "task_count", "done_count",
    )}
    result.update(
        kind=pool._inferred_kind(item) or ("SR" if item.get("_story") else ""),
        shared=bool(item.get("kind") or item["case_count"]),
        mine=bool(statuses), pending=not statuses.isdisjoint(PENDING),
        active=active or not statuses.isdisjoint(RUNNING),
        released=released, doc_count=len(docs),
        _case_ids=item.get("_case_ids", []), _job_statuses=sorted(statuses),
        _doc_urls=[doc["url"] for doc in docs.values() if doc["url"]],
    )
    if detail:
        result.update(
            jobs=item["jobs"], documents=list(docs.values()),
            tasks=[dict(task, url=_url(task["url"])) for task in item["tasks"]],
            cases=[{k: case[k] for k in ("id", "title", "revision")} for case in item["cases"]],
            description=item.get("description", ""), acceptance=item.get("acceptance", ""),
            story_url=_url(item.get("story_url")),
        )
    return result


def rows(db, user, library_id, detail_key=None):
    """No live tracker calls. Only shared records and this user's jobs in one library."""
    if not delivery.can_qa(db, user) or not db.get(Library, library_id):
        return {}
    data = pool.collect(db, user.username, library_id, detail_key, projection=_Projection)
    return {key: _project(item, detail_key is not None) for key, item in data.items()}
