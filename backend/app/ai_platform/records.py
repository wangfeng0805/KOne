"""Cross-agent records. Only the legacy binding knows about test libraries."""
import re

from ..models import (
    Feedback,
    Profile,
    RequirementLink,
    Run,
    Space,
    UserRequirement,
    WorkEvent,
)


def link_case(db, case):
    for key in set(re.split(r"[,，、;；\s]+", case.requirement_ids or "")):
        key = key.lstrip("#")
        if key:
            db.add(RequirementLink(case_id=case.id, revision=case.revision, external=key,
                                   requirement=f"library:{case.library_id}:{key}",
                                   library_id=case.library_id,
                                   refs={"prd": bool(case.prd_doc), "design": bool(case.design_doc)}))


def feedback(db, job, draft, submitted=None, case_id=None):
    fields = []
    if submitted is not None:
        for key in ("title","steps","precondition","priority","keywords","case_type","stage",
                    "version","requirement_ids","product","module_name","menu_l1","menu_l2",
                    "projects","tags","prd_doc","design_doc","attachment_ids","module_path"):
            if key not in submitted:
                continue
            old, new = draft.get(key), submitted[key]
            if key == "steps":
                def normalize(rows):
                    return [(r.get("step"),r.get("expected"),int(r.get("level") or 0)) for r in rows or []]
                old, new = normalize(old), normalize(new)
            if (old or None) != (new or None):
                fields.append(key)
    from . import tracing
    tracing.snapshot(db, job, "丢弃草稿" if submitted is None else "修改采纳" if fields else "采纳草稿",
                     {"draft_id":draft["draft_id"], "case_id":case_id, "fields":fields},
                     kind="action", summary=f"用例 #{case_id}" if case_id else "未采纳")
    db.add(Feedback(job_id=job.id, actor=job.owner, draft_id=draft["draft_id"],
                    decision="rejected" if submitted is None else "edited" if fields else "accepted",
                    fields=fields, case_id=case_id))
