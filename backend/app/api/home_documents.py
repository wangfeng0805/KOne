"""Read-only document analysis for the AI Native homepage."""
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from sqlalchemy.orm import Session

from ..ai_platform import registry
from ..db import get_db
from ..models import User
from ..services import home_documents as documents
from ..services.auth import current_user

router = APIRouter(prefix="/api/home/documents", tags=["home"])


@router.post("/analyze")
def analyze(response: Response, file: UploadFile = File(...),
            kind: Literal["auto", "prd", "design", "cases"] = Form("auto"),
            question: str = Form("", max_length=2000), answers: str = Form("", max_length=6000),
            use_model: bool = Form(False),
            db: Session = Depends(get_db), user: User = Depends(current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    enabled = {code for code, spec in registry.visible(db, user).items() if not spec["planned"]}
    if not enabled.intersection({"kasiqa", "product"}):
        raise HTTPException(403, "当前账号未开放产品或测试对话能力。")
    actor = user.username
    db.commit()
    confirmed = documents.confirmations(answers)
    name, lines, warnings = documents.extract(file)
    result = documents.analyze(name, lines, kind, question.strip(), confirmed, warnings, "kasiqa" in enabled)
    if use_model and result["kind"] != "unknown":
        key = "product.answer" if "product" in enabled else "kasiqa.analyze"
        documents.enrich(result, lines, question, confirmed, actor, key)
    return result
