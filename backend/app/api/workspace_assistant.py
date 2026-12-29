from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response, Path, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from ..db import get_db
from ..services.ai_safety import check_request
from ..models import User
from ..services import story_desk, workspace_assistant as desk
from ..services.auth import current_user

router = APIRouter(prefix="/api/home", tags=["home"])


class Scope(BaseModel):
    model_config = ConfigDict(extra="forbid")
    intent: str = Field("", max_length=20)
    project_id: int = Field(0, ge=0, lt=2**31)
    kind: str = Field("", max_length=20)
    id: int = Field(0, ge=0, lt=2**31)
    filter: str = Field("", max_length=30)
    period: str = Field("", max_length=30)


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    question: str = Field(min_length=1, max_length=4000)
    choice: str = Field("", max_length=20)
    source_kind: Literal["", "story", "bug"] = ""
    library_id: int = Field(1, gt=0, lt=2**31)
    context: Scope = Field(default_factory=Scope)
    use_model: bool = False


@router.post("/assistant")
def ask(body: Question, response: Response, db: Session = Depends(get_db), user: User = Depends(current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    if any(key and key not in desk.TOOLS for key in (body.choice, body.context.intent)):
        raise HTTPException(422, "请选择可用的工作台操作")
    check_request(user.username, "home", body.question)
    return desk.respond(db, user, body)


@router.get('/stories')
def stories(response: Response, project_id: int = Query(0, ge=0, lt=2**31),
            q: str = Query('', max_length=160), offset: int = Query(0, ge=0, lt=2**31),
            db: Session = Depends(get_db), user: User = Depends(current_user)):
    response.headers['Cache-Control'] = 'private, no-store'
    return story_desk.catalog(db, user, project_id, q, offset)


@router.get('/stories/{project_id}/{story_id}')
def story(response: Response, project_id: int = Path(gt=0, lt=2**31), story_id: int = Path(gt=0, lt=2**31),
          db: Session = Depends(get_db), user: User = Depends(current_user)):
    response.headers['Cache-Control'] = 'private, no-store'
    return story_desk.overview(db, user, project_id, story_id)


@router.get('/requests')
def prd_requests(response: Response, q: str = Query('', max_length=160),
                 offset: int = Query(0, ge=0, lt=2**31), request_id: int = Query(0, ge=0, lt=2**31),
                 db: Session = Depends(get_db), user: User = Depends(current_user)):
    response.headers['Cache-Control'] = 'private, no-store'
    return desk.prd_requests(db, user, q, offset, request_id)
