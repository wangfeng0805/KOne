"""Zentao defect evidence and explicit, revision-safe regression links."""

import re
from urllib.parse import parse_qs, urlsplit

from fastapi import HTTPException
from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.orm import Mapped, Session, mapped_column, lazyload

from ..config import settings
from ..db import Base
from ..models import Attachment, GenerationJob, Library, TestCase, User
from . import advice, cases, external_docs as ext, review_files, scope
from .audit import case_change
from .zentao import ZentaoClient, ZentaoError

# Accept only a detail page or number. Never pass a user URL into ZentaoClient.
_PATH = re.compile(r"bug-view-([1-9]\d{0,9})(?:-[\w-]+)?(?:\.html?)?", re.I)
_NUMBER = re.compile(r"(?:bug[\s-]*)?#?([1-9]\d{0,9})", re.I)
_REGRESSION = "线上漏测"


class BugEvidence(Base):
    """Pinned input for a single review. The model sees only the verified rule."""

    __tablename__ = "bug_evidence"
    attachment_id: Mapped[int] = mapped_column(
        ForeignKey("attachments.id", ondelete="CASCADE"), primary_key=True
    )
    library_id: Mapped[int] = mapped_column(ForeignKey("libraries.id", ondelete="CASCADE"))
    project: Mapped[str] = mapped_column(String(96))
    story_id: Mapped[str] = mapped_column(String(10))
    actual: Mapped[str] = mapped_column(Text)


def reference(raw: str) -> tuple[int, str]:
    raw = raw.strip()
    configured = settings.ZENTAO_BASE_URL.rstrip("/")
    if match := _NUMBER.fullmatch(raw):
        if not configured:
            raise HTTPException(400, "请粘贴禅道 Bug 详情链接")
        return int(match[1]), f"{configured}/bug-view-{match[1]}.html"
    try:
        parsed = urlsplit(raw)
        valid = (
            parsed.scheme in ("https", "http")
            and parsed.hostname
            and parsed.username is None
            and not re.search(r"[\s\\\x00-\x1f]", raw)
        )
    except ValueError:
        valid = False
    if not valid:
        raise HTTPException(400, "禅道 Bug 地址格式无效")
    prefix, _, page = parsed.path.rpartition("/")
    base = f"{parsed.scheme}://{parsed.netloc}{prefix}"
    if configured and base != configured:
        raise HTTPException(400, "仅支持公司禅道地址")
    if match := _PATH.fullmatch(page):
        return int(match[1]), f"{base}/{page}"
    q = {k.lower(): v for k, v in parse_qs(parsed.query).items()}
    if (
        page == "index.php"
        and q.get("m") == ["bug"]
        and q.get("f") == ["view"]
        and len(q.get("bugid", [])) == 1
        and re.fullmatch(r"[1-9]\d{0,9}", q["bugid"][0])
    ):
        return int(q["bugid"][0]), f"{base}/index.php?m=bug&f=view&bugID={q['bugid'][0]}"
    raise HTTPException(400, "请使用禅道 Bug 详情链接或编号")


def _field(value) -> str:
    if isinstance(value, dict):
        value = value.get("name") or value.get("id")
    if isinstance(value, list):
        return "、".join(map(_field, value))
    return str(value or "").strip()


# Bracketed ZenTao sections can share a paragraph. Bare labels must start a line
# so prose in the reproduction steps is not silently reclassified as a rule.
_HEADING = (
    r"(?:复现|重现)?步骤|结果|实际(?:错误|结果)?|(?:正确)?(?:期望|预期)(?:结果)?|"
    r"steps|result|(?:actual|expect(?:ed)?)(?:[ \t]+results?)?"
)
_LABEL = re.compile(
    rf"(?:[\[【]({_HEADING})[\]】][：:]?|^[ \t]*({_HEADING})[：:])[ \t]*",
    re.I | re.M,
)


def normalized_result(value: str | None) -> str:
    """Compare results even when copied with their field labels, preserving negation."""
    text = (value or "").strip()
    label = _LABEL.match(text)
    return advice.norm(text[label.end():] if label else text)


def _facts(bug: dict) -> dict:
    text = ext.html_to_text(bug.get("steps") or "")
    matches = list(_LABEL.finditer(text))
    sections = {
        "steps": text[: matches[0].start()].strip() if matches else text,
        "actual": "",
        "expected": "",
    }
    for i, match in enumerate(matches):
        name = (match[1] or match[2]).lower()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        key = (
            "expected"
            if name.startswith(("期望", "预期", "正确", "expect"))
            else "steps"
            if "步骤" in name or name == "steps"
            else "actual"
        )
        sections[key] = (sections[key] + "\n" + text[match.end() : end]).strip()
    story = bug.get("story")
    sid = _field(story.get("id") if isinstance(story, dict) else story)
    return dict(
        title=ext.html_to_text(bug.get("title") or ""),
        version=_field(bug.get("openedBuild") or bug.get("version")),
        story_id=sid if sid.isdigit() and int(sid) else "",
        precondition=ext.html_to_text(bug.get("precondition") or ""),
        steps=sections["steps"],
        actual=ext.html_to_text(bug.get("actual") or bug.get("result") or "") or sections["actual"],
        expected=ext.html_to_text(bug.get("expected") or bug.get("expect") or "") or sections["expected"],
    )


def read_bug(bug_id: int) -> tuple[dict, list[dict]]:
    if not settings.ZENTAO_BASE_URL:
        raise ZentaoError("尚未配置公司禅道地址")
    with ZentaoClient(settings.ZENTAO_BASE_URL) as client:
        raw = client._legacy(f"bug-view-{bug_id}.json") if client.mode == "legacy" else None
        row = raw.get("bug") if isinstance(raw, dict) else None
        if not row:
            raw = client._rest(f"bugs/{bug_id}")
            row = raw.get("bug", raw) if isinstance(raw, dict) else None
        if not isinstance(row, dict) or str(row.get("id")) != str(bug_id):
            raise ZentaoError("未找到对应的 Bug，或当前账号没有读取权限")
        files = row.get("files") or []
        if isinstance(files, dict):
            files = [
                dict(item, id=item.get("id") or key)
                for key, item in files.items()
                if isinstance(item, dict)
            ]
        valid = [f for f in files if isinstance(f, dict) and str(f.get("id")).isdigit()]
        return _facts(row), review_files.zentao_files(valid, set())


def _has(refs: str, bug_id: int) -> bool:
    for part in re.split(r"[,;，；、\s]+", refs or ""):
        if match := _NUMBER.fullmatch(part):
            if int(match[1]) == bug_id:
                return True
        elif part.startswith(("http://", "https://")):
            try:
                if reference(part)[0] == bug_id:
                    return True
            except HTTPException:
                pass
    return False


def linked(db: Session, library_id: int, project: str, bug_id: int) -> list[TestCase]:
    rows = (
        db.query(TestCase)
        .options(lazyload(TestCase.attachments))
        .filter(
            TestCase.library_id == library_id,
            TestCase.status == "active",
            TestCase.bug_ids.contains(str(bug_id)),
        )
        .order_by(TestCase.id)
    )
    return [c for c in rows if _has(c.bug_ids, bug_id) and advice.allowed(c.projects, project)]


def _add_id(current: str, value: str) -> str:
    result = ",".join(s for s in (current, value) if s)
    if len(result) > 512:
        raise HTTPException(422, "关联编号过多，请先整理当前用例的关联编号")
    return result


def _changes(bug_id: int, bug_ids: str, tags: list[str]) -> dict:
    ids = bug_ids if _has(bug_ids, bug_id) else _add_id(bug_ids, f"BUG-{bug_id}")
    try:
        return dict(bug_ids=ids, tags=scope.normalize([*(tags or []), _REGRESSION]))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def add_link(
    db: Session, user: User, library_id: int, project: str, url: str, case_id: int, revision: int
) -> TestCase:
    """Only the defect reference and tag are shared when reusing an existing case."""
    bug_id, url = reference(url)
    case = (
        db.query(TestCase)
        .filter_by(id=case_id, library_id=library_id, status="active")
        .populate_existing()
        .with_for_update()
        .first()
    )
    if not case or not advice.allowed(case.projects, project):
        raise HTTPException(409, "用例不在当前项目的有效范围，请重新选择")
    changes = _changes(bug_id, case.bug_ids, case.tags)
    if case.bug_ids == changes["bug_ids"] and case.tags == changes["tags"]:
        return case
    if case.revision != revision:
        raise HTTPException(409, "用例修订已变化，请重新核对并关联")
    before = cases._snapshot(case)
    note = f"关联禅道 Bug #{bug_id} {url}"
    cases.update_case(db, case, changes, user.display_name or user.username, note[:256])
    case_change(db, user.username, "缺陷回归关联", case, before, f"BUG-{bug_id}")
    return case


def _source(
    db: Session, owner: str, ids: list[int], library_id: int | None, project: str | None
) -> Attachment | None:
    if not ids:
        return None
    rows = db.query(Attachment).filter(Attachment.id.in_(ids), Attachment.source_type == "zentao_bug").all()
    if any(a.uploaded_by != owner or a.case_id is not None for a in rows):
        raise HTTPException(403, "不能引用其他任务或已关联的 Bug 原件")
    if len(rows) > 1:
        raise HTTPException(422, "请按 Bug 分别创建回归任务")
    if not rows:
        return None
    evidence = db.get(BugEvidence, rows[0].id)
    if (
        not evidence
        or (library_id is not None and evidence.library_id != library_id)
        or (project is not None and evidence.project != project)
    ):
        raise HTTPException(409, "Bug 原件与当前用例库或项目不一致，请重新核对")
    return rows[0]


def source_bug(
    db: Session, owner: str, ids: list[int], *, library_id: int | None = None, project: str | None = None
) -> int | None:
    att = _source(db, owner, ids, library_id, project)
    return reference(att.source_url)[0] if att else None


def _verified(db: Session, job: GenerationJob) -> Attachment | None:
    att = _source(
        db,
        job.owner,
        job.state.get("attachment_ids", []),
        job.state.get("library_id"),
        job.state.get("project", ""),
    )
    saved = job.state.get("bug_id")
    if saved and (not att or str(reference(att.source_url)[0]) != str(saved)):
        raise HTTPException(409, "Bug 来源不一致，请重新读取")
    return att


def link_reuse(db: Session, job: GenerationJob, case_id: int, revision: int, user: User) -> TestCase | None:
    att = _verified(db, job)
    if not att:
        return None
    return add_link(
        db, user, job.state["library_id"], job.state.get("project", ""), att.source_url, case_id, revision
    )


def _signature(precondition: str, steps: list[dict]) -> tuple:
    return (
        advice.norm(precondition),
        tuple((advice.norm(row.get("step")), advice.norm(row.get("expected"))) for row in steps),
    )


def prepare_draft(db: Session, job: GenerationJob, data: dict) -> None:
    """Serialize accepts for the same library and recheck against committed rows, even across jobs."""
    att = _verified(db, job)
    if not att:
        return
    bid = reference(att.source_url)[0]
    library = job.state["library_id"]
    project = job.state.get("project", "")
    if data["library_id"] != library or (data.get("projects") or []) != ([project] if project else []):
        raise HTTPException(409, "Bug 用例库或适用项目与任务不一致")
    evidence = db.get(BugEvidence, att.id)
    expectations = [normalized_result(row.get("expected")) for row in data["steps"]]
    if not any(expectations):
        raise HTTPException(422, "请至少填写一项可核对的回归预期后再采纳")
    if evidence.actual and evidence.actual in expectations:
        raise HTTPException(422, "请勿将 Bug 实际错误当作正确预期，请核对后再采纳")
    db.query(Library).filter_by(id=library).with_for_update().one()
    data.update(_changes(bid, data.get("bug_ids", ""), data.get("tags", [])))
    story = evidence.story_id
    req = data.get("requirement_ids", "")
    if story and not _has(req, int(story)):
        data["requirement_ids"] = _add_id(req, f"#{story}")
    signature = _signature(data.get("precondition"), data["steps"])
    for old in linked(db, library, project, bid):
        if (old.product, old.module_name, old.menu_l1, old.menu_l2, old.version) != tuple(
            data.get(k, "") for k in ("product", "module_name", "menu_l1", "menu_l2", "version")
        ):
            continue
        if advice.norm(old.title) == advice.norm(data["title"]) and signature == _signature(
            old.precondition, old.steps
        ):
            raise HTTPException(409, f"该 Bug 已由用例 #{old.id} 覆盖相同场景，请复用已有用例")
