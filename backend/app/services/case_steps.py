"""Step identity and file links belong to the revision's existing JSON snapshot."""
from collections import defaultdict, deque
from uuid import uuid4, uuid5, NAMESPACE_URL

from fastapi import HTTPException
from sqlalchemy.orm import selectinload

from ..models import Attachment, TestCase

# Reviews and plans share one metadata query per batch, without document bodies.
STEP_FILES = selectinload(TestCase.attachments).load_only(
    Attachment.id, Attachment.filename, Attachment.mime, Attachment.size,
)


def content(step: dict) -> tuple:
    """Spreadsheet imports have no internal IDs. Compare only business fields."""
    return (step.get("step", ""), step.get("expected", ""), step.get("level") or 0)


def read_steps(steps: list, case_id: int) -> list[dict]:
    """Provide repeatable identities for legacy rows without writing on read."""
    return [
        dict(s, step_id=s.get("step_id") or uuid5(NAMESPACE_URL, f"kasiqa/case/{case_id}/legacy/{i}").hex,
             attachment_ids=s.get("attachment_ids") or [])
        for i, s in enumerate(steps or [])
    ]


def prepare(steps: list, previous: list | tuple = ()) -> list[dict]:
    """Keep links on unchanged rows from old clients and reimports, never guess by row index."""
    existing = {s["step_id"]: s for s in previous}
    matched = defaultdict(deque)
    explicit = {s.get("step_id") for s in steps}
    for row in previous:
        if row["step_id"] not in explicit:
            matched[content(row)].append(row)
    result = []
    used = set()
    for row in steps:
        key = row.get("step_id")
        old = existing.get(key)
        if not key and matched[content(row)]:
            old = matched[content(row)].popleft()
        key = key or (old["step_id"] if old else uuid4().hex)
        if key in used:
            raise HTTPException(422, "步骤标识重复，请重新打开用例")
        used.add(key)
        # Older clients omit this field. An explicit [] removes rules.
        row = dict(row)
        rules = row.pop("expected_overrides", None)
        if rules is None and old:
            rules = old.get("expected_overrides")
        if rules:
            row["expected_overrides"] = rules
        refs = row.get("attachment_ids")
        if refs is None:
            refs = old["attachment_ids"] if old else []
        if refs and not str(row.get("step") or "").strip():
            raise HTTPException(422, "请为带有附件的步骤填写操作内容")
        result.append(dict(row, step_id=key, attachment_ids=list(dict.fromkeys(refs))))
    return result


def keep_files(steps: list, available: set[int]) -> list[dict]:
    return [dict(s, attachment_ids=[a for a in s.get("attachment_ids") or [] if a in available]) for s in steps]


def file_ids(steps: list) -> set[int]:
    return {aid for s in steps for aid in (s.get("attachment_ids") or [])}


def file_metadata(att: Attachment) -> dict:
    return {"id": att.id, "filename": att.filename, "mime": att.mime, "size": att.size}


def step_files(case: TestCase) -> list[dict]:
    linked = file_ids(case.steps)
    return [file_metadata(att) for att in case.attachments if att.id in linked]
