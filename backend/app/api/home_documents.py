"""工作台文件预览与独立的 PRD 测试任务入口。"""
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from pydantic import Json
from sqlalchemy.orm import Session

from ..ai_platform import registry
from ..db import get_db
from ..services.ai_safety import check_request
from ..models import Library, User
from ..services import home_documents as documents
from ..services import external_docs, job_process, jobs, object_storage, process_sources, work_skills
from ..services.audit import record
from ..services.auth import current_user, require_qa

router = APIRouter(prefix="/api/home/documents", tags=["home"])


def form_skills(
    skill_ids: list[Json[work_skills.SkillIds]] = Form(default_factory=list, max_length=1,
                                                       description="仅传一个 JSON 数组字符串"),
) -> list[str]:
    # 收集同名表单项，防止重复字段或空串静默覆盖所选技能。
    return skill_ids[0] if skill_ids else []


@router.post("/analyze")
def analyze(response: Response, file: UploadFile = File(...),
            kind: Literal["auto", "prd", "design", "cases"] = Form("auto"),
            question: str = Form("", max_length=2000), answers: str = Form("", max_length=6000),
            use_model: bool = Form(False), skill_ids: list[str] = Depends(form_skills),
            db: Session = Depends(get_db), user: User = Depends(current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    enabled = {code for code, spec in registry.visible(db, user).items() if not spec["planned"]}
    if not enabled.intersection({"kasiqa", "product"}):
        raise HTTPException(403, "当前账号未开放产品或测试对话能力。")
    actor = user.username
    db.commit()
    check_request(user.username, "document", question)
    confirmed = documents.confirmations(answers)
    name, lines, warnings = documents.extract(file)
    result = documents.analyze(name, lines, kind, question.strip(), confirmed, warnings, "kasiqa" in enabled)
    if use_model and result["kind"] != "unknown":
        key = "product.answer" if "product" in enabled else "kasiqa.analyze"
        documents.enrich(result, lines, question, confirmed, actor, key, skill_ids=skill_ids)
    if skill_ids:
        result["methods"] = work_skills.receipt(skill_ids, "model" if result["mode"] == "model" else "local")
    return result


@router.post("/test-job", status_code=201)
def create_prd_job(response: Response, file: UploadFile = File(...),
                   library_id: int = Form(1, ge=1, lt=2**31), skill_ids: list[str] = Depends(form_skills),
                   db: Session = Depends(get_db), user: User = Depends(require_qa)):
    """仅建立本人待确认任务。点击确认后才由通用调度器发起分析。"""
    response.headers["Cache-Control"] = "private, no-store"
    if not db.get(Library, library_id):
        raise HTTPException(404, "用例库不存在")
    name, data, text = documents.read_document(file)
    if len(name) > 250 or any(ord(ch) < 32 for ch in name):
        raise HTTPException(422, "请缩短文件名或移除特殊字符")
    attachment = external_docs.save_source(
        db, user.username, source_type="upload", title=name, filename=name, url="", kind="prd",
        data=data, text=text, mime=object_storage.file_mime(name),
    )
    job = jobs.create(db, user.username, f"PRD · {name}", "tasks", [attachment.id])
    job.state.update(library_id=library_id, skill_ids=skill_ids)
    card = dict(type="local_prd", filename=name, characters=len(text), preview=text[:500],
                library_id=library_id, attachment_ids=[attachment.id], _phase="confirm")
    # The tester can verify the uploaded text before granting permission to analyze.
    with job_process.capture(lambda _: None):
        job_process.mark("读取上传的 PRD", f"已读取 {len(text)} 字。",
                         sources=process_sources.collect(db, job, "read", [process_sources.document(job, attachment.id)]))
        jobs.append(job, "已读取上传的 PRD，请核对分析资料。", [card],
                    process=job_process.finish("需求已读取，请确认资料"))
    record(db, user.username, "上传 PRD 编写用例", job.id)
    db.commit()
    return dict(job_id=job.id, status=job.status)
