"""Quarantine legacy configuration artifacts *after* authorization, before reuse.

Don't rewrite historical revisions or interpret a masked copy as approved input.
"""
from types import SimpleNamespace

from fastapi import HTTPException

from ..ai_platform.credentials import has_credentials, redact_credentials


def check_source(value):
    if has_credentials(value):
        raise HTTPException(409, "资料含未脱敏的配置值，已隔离。请从原需求重新读取脱敏资料或上传已脱敏的副本。")


def check_files(files):
    for row in files:
        check_source((row.filename, row.caption, row.extracted_text))


def check_job(job):
    if has_credentials(job.state):
        raise HTTPException(409, "历史任务含未脱敏的配置值，已隔离。请重新读取脱敏资料并新建任务。")


def fields(case):
    return {name: getattr(case, name, None) for name in (
        "title", "precondition", "steps", "keywords", "tags", "prd_doc", "design_doc", "bug_ids",
        "requirement_ids", "version", "projects", "environments",
    )}


def restricted(case):
    return has_credentials(fields(case)) or any(
        has_credentials((a.filename, a.caption, a.extracted_text)) for a in getattr(case, "attachments", ())
    )


def check_cases(rows):
    blocked = [case.id for case in rows if restricted(case)]
    if blocked:
        sample = "、".join(f"#{i}" for i in blocked[:5])
        raise HTTPException(409, f"用例 {sample} 等共 {len(blocked)} 条含未脱敏配置或附件。请排除后重试，或请负责人核对原件并重新生成。")


def display(case, data, *, include_files=True):
    # Step-only review and plan views have no authorization to read file bodies.
    sources = [fields(case)]
    if include_files:
        sources.extend(a.extracted_text for a in case.attachments)
    return redact_credentials(data, sources=sources)


def index_copy(case):
    """A quarantined case stays locatable by number, without indexing its text or old vector."""
    if not restricted(case):
        return case
    return SimpleNamespace(
        id=case.id, status=case.status, library_id=case.library_id, module_id=case.module_id,
        zentao_id=case.zentao_id, case_type=case.case_type, priority=case.priority, source=case.source,
        stage=case.stage, version="", projects=redact_credentials(case.projects), tags=[], attachments=[],
        title="配置资料已隔离", steps=[], keywords="", precondition="", prd_doc="", design_doc="",
        requirement_ids="", bug_ids="", embedding=None, embed_hash="",
    )


def check_transfer_files(db, files):
    """A preview may end before a sensitive field. Validate the authorized original."""
    from .source_reading import read_attachment

    for row in files:
        parsed = read_attachment(db, row)
        if parsed.info["status"] == "partial":
            raise HTTPException(409, "附件原文未读全，无法核对配置值。请核对原件并拆分或重新上传脱敏副本。")
