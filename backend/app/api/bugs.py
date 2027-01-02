"""Read a Bug without creating a shared case. Attach evidence or link only on explicit review."""

from pathlib import Path
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.orm import Session, lazyload

from ..config import settings
from ..db import get_db
from ..models import Library, TestCase, User
from ..services import advice, bugs, cases, external_docs as ext, review_files, scope
from ..services.audit import record
from ..services.auth import require_qa
from ..services.zentao import ZentaoError

router = APIRouter(prefix="/api/bugs", tags=["缺陷回归"])


class BugRef(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    url: str = Field(min_length=1, max_length=1000)
    library_id: int = Field(default=1, ge=1)
    project: str = Field(default="", max_length=96)

    @field_validator("project")
    @classmethod
    def normalize_project(cls, value: str) -> str:
        return next(iter(scope.normalize([value], projects=True)), "")


class Facts(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    title: str = Field(default="", max_length=512)
    story_id: str = Field(default="", pattern=r"^(?:[1-9][0-9]{0,9})?$")
    version: str = Field(default="", max_length=64)
    precondition: str = Field(default="", max_length=5000)
    steps: str = Field(default="", max_length=20000)
    actual: str = Field(default="", max_length=10000)
    expected: str = Field(default="", max_length=10000)


class Compare(BugRef):
    facts: Facts
    case_id: int | None = Field(default=None, ge=1)


class FileRef(BaseModel):
    file_id: int = Field(ge=1)
    name: str
    bytes: int | None = None


class Evidence(BugRef):
    facts: Facts
    files: list[FileRef] = Field(default_factory=list, max_length=12)
    confirmed: Literal[True]


class Link(BugRef):
    case_id: int = Field(ge=1)
    revision: int = Field(ge=1)
    confirmed: Literal[True]


def _ref(db: Session, body: BugRef) -> tuple[int, str]:
    if not db.get(Library, body.library_id):
        raise HTTPException(404, "用例库不存在")
    return bugs.reference(body.url)


def _card(c: TestCase) -> dict:
    from ..services.credential_guard import display
    return display(c, dict(
        id=c.id,
        title=c.title,
        revision=c.revision,
        version=c.version,
        projects=c.projects,
        precondition=c.precondition,
        steps=c.steps,
        tags=c.tags,
        module_path="/".join(filter(None, (c.product, c.module_name, c.menu_l1, c.menu_l2))),
    ))


_READ_ERRORS = (ZentaoError, ext.SourceError, httpx.HTTPError, ValueError, TypeError, KeyError)


@router.post("/preview")
def preview(body: BugRef, db: Session = Depends(get_db), _: User = Depends(require_qa)) -> dict:
    bug_id, url = _ref(db, body)
    warning = ""
    try:
        facts, files = bugs.read_bug(bug_id)
    except _READ_ERRORS:
        facts, files = Facts().model_dump(), []
        warning = "未能从禅道读取，请检查账号权限或手动补充有权使用的内容。"
    linked = [_card(c) for c in bugs.linked(db, body.library_id, body.project, bug_id)]
    return dict(bug_id=bug_id, url=url, facts=facts, files=files, linked=linked, warning=warning)


@router.post("/compare")
def compare(body: Compare, db: Session = Depends(get_db), _: User = Depends(require_qa)) -> dict:
    _ref(db, body)
    if body.case_id:
        candidates = {body.case_id: {"reason": "按用例编号查询"}}
    else:
        f = body.facts
        if not f.title:
            raise HTTPException(422, "请先填写 Bug 标题")
        data = dict(
            title=f.title,
            version=f.version,
            precondition=f.precondition,
            projects=[body.project] if body.project else [],
            steps=[dict(step=f.steps, expected=f.expected)],
        )
        found = advice.compare(db, body.library_id, data, project=body.project)
        candidates = {row["id"]: row for row in found}
    rows = (
        db.query(TestCase)
        .options(lazyload(TestCase.attachments))
        .filter(
            TestCase.id.in_(candidates.keys()),
            TestCase.library_id == body.library_id,
            TestCase.status == "active",
        )
    )
    valid = {r.id: r for r in rows if advice.allowed(r.projects, body.project)}
    return {
        "items": [
            dict(_card(valid[cid]), reason=info.get("reason", ""), action=info.get("action"))
            for cid, info in candidates.items()
            if cid in valid
        ]
    }


def _selected(db: Session, owner: str, bug_id: int, url: str, files: list[FileRef]) -> list[int]:
    if not files:
        return []
    # Re-read the server's manifest. Client-supplied IDs cannot address unrelated files.
    try:
        _, latest = bugs.read_bug(bug_id)
        items = {f["file_id"]: f for f in latest}
        if len({f.file_id for f in files}) != len(files):
            raise HTTPException(422, "勾选的附件重复")
        for f in files:
            item = items.get(f.file_id)
            if not item or (f.name, f.bytes) != (item["name"], item["bytes"]):
                raise HTTPException(409, "附件清单已变化，请重新读取 Bug 后选择")
            if item["blocked"]:
                raise HTTPException(422, item["blocked"])
        downloaded = []
        try:
            for f in files:
                att = review_files.parse_download(
                    db,
                    owner,
                    {"base_url": settings.ZENTAO_BASE_URL},
                    "sources",
                    {"source_type": "zentao_bug", "url": url},
                    items[f.file_id],
                )
                if att.kind != "image":
                    att.kind = "attachment"  # A defect log is not a requirements document.
                downloaded.append(att)
        except Exception:
            for att in downloaded:
                if not att.object_key:  # Object uploads are retired by transaction rollback.
                    Path(att.stored_path).unlink(missing_ok=True)
            raise
        return [a.id for a in downloaded]
    except _READ_ERRORS as exc:
        raise HTTPException(422, "勾选的附件无法读取或解析，请核对权限、文件内容或取消勾选后重试") from exc


@router.post("/source")
def source(body: Evidence, db: Session = Depends(get_db), user: User = Depends(require_qa)) -> dict:
    bug_id, url = _ref(db, body)
    f = body.facts
    expected = bugs.normalized_result(f.expected)
    actual = bugs.normalized_result(f.actual)
    if not (f.title and f.steps and expected):
        raise HTTPException(422, "请核对 Bug 标题、复现步骤和正确预期，未明确的业务规则请先确认")
    if actual == expected:
        raise HTTPException(422, "正确预期与实际错误相同，请核对修复后的正确行为")
    file_ids = _selected(db, user.username, bug_id, url, body.files)
    story = f"关联需求 #{f.story_id}" if f.story_id else "未关联需求"
    text = (
        f"禅道 Bug #{bug_id}\n{story}\n影响版本 {f.version or '未提供'}\n标题 {f.title}\n"
        f"## 前置条件\n{f.precondition}\n## 复现步骤\n{f.steps}\n"
        f"## 实际错误（禁止作为预期）\n{f.actual or '未提供'}\n## 正确预期（已核对）\n{f.expected}"
    )
    att = ext.save_source(
        db,
        user.username,
        source_type="zentao_bug",
        kind="attachment",
        title=f"禅道 Bug #{bug_id} {f.title}",
        url=url,
        text=text,
    )
    # Preserve the full original on disk, but never pass the observed failure as a
    # candidate expected result to either rule-based extraction or the model.
    context = "，".join(v for v in (f.precondition, f.steps) if v)
    att.extracted_text = f"复现操作 {context} → 正确预期 {f.expected}"
    db.add(
        bugs.BugEvidence(
            attachment_id=att.id,
            library_id=body.library_id,
            project=body.project,
            story_id=f.story_id,
            actual=actual,
        )
    )
    record(db, user.username, "确认缺陷回归资料", f"BUG-{bug_id}", f"已选附件 {len(file_ids)}")
    db.commit()
    return dict(
        bug_id=bug_id,
        attachment_ids=[att.id, *file_ids],
        message=(
            f"请根据已核对的禅道 Bug #{bug_id} 编写回归用例。只用正确预期作为验证依据，"
            "实际错误仅用于复现。先查已关联及相近用例，区分已知复现路径和待确认的延伸风险，仅补缺口。"
        ),
    )


@router.post("/link")
def link(body: Link, db: Session = Depends(get_db), user: User = Depends(require_qa)) -> dict:
    _ref(db, body)
    case = bugs.add_link(db, user, body.library_id, body.project, body.url, body.case_id, body.revision)
    db.commit()
    cases.sync_index(db, [case.id])
    return _card(case)
