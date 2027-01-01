from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response, Request, Path, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from ..ai_platform import interactive
from ..db import get_db
from . import home_context
from ..services.ai_safety import check_request
from ..models import User
from ..services.work_skills import CATALOG, SkillIds
from ..services import panorama, story_desk, workspace_assistant as desk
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
    history: home_context.Ref | None = None
    context: Scope = Field(default_factory=Scope)
    use_model: bool = False
    local_match: bool = Field(False, strict=True)
    skill_ids: SkillIds = Field(default_factory=list)
    skill_mode: Literal["auto", "manual", "direct"] = "auto"


@router.get("/skills")
def work_methods(response: Response, user: User = Depends(current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    return {"items": CATALOG}


@router.post("/assistant")
def ask(body: Question, request: Request, response: Response, db: Session = Depends(get_db), user: User = Depends(current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    if body.skill_mode == "direct" and body.skill_ids:
        raise HTTPException(422, "直接处理时请先移除所选工作方法")
    if any(key and key not in desk.TOOLS for key in (body.choice, body.context.intent)):
        raise HTTPException(422, "请选择可用的工作台操作")
    check_request(user.username, "home", body.question)
    if body.local_match and (not body.history or not body.history.folder_id):
        raise HTTPException(422, "本地资料仅限当前个人项目")
    if "text/event-stream" in request.headers.get("accept", ""):
        def produce(conn, actor, step):
            step("scope", "正在核对任务范围和权限")
            return _answer(conn, actor, body)
        return interactive.stream_response(db, user, request.state, produce)
    return _answer(db, user, body)


def _answer(db, user, body):
    if body.history is not None:
        return home_context.respond(db, user, body)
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


class PanoramaChange(BaseModel):
    model_config = ConfigDict(extra='forbid')
    library_id: int = Field(gt=0,lt=2**31)
    key: str = Field(min_length=1,max_length=64)
    external_key: str = Field(pattern=r'^req:.+',max_length=600)
    action: Literal['link','unlink']


@router.get('/panorama')
def panorama_list(response: Response, library_id: int = Query(0,ge=0,lt=2**31),
                  project_id: int = Query(0,ge=0,lt=2**31), q: str = Query('',max_length=160),
                  offset: int = Query(0,ge=0,lt=2**31),
                  quick: Literal['all','mine','active','pending','released']='all',
                  source: Literal['all','local','zentao','ai','linked']='all',
                  kind: Literal['all','UR','SR']='all',
                  db: Session=Depends(get_db), user: User=Depends(current_user)):
    response.headers['Cache-Control']='private, no-store'
    return panorama.catalog(db,user,library_id,project_id,q,offset,quick,source,kind)


@router.get('/panorama/detail')
def panorama_view(response: Response, key: str=Query(min_length=1,max_length=600),
                  library_id: int=Query(0,ge=0,lt=2**31),
                  db: Session=Depends(get_db), user: User=Depends(current_user)):
    response.headers['Cache-Control']='private, no-store'
    return panorama.detail(db,user,library_id,key)


@router.get('/panorama/candidates')
def panorama_candidates(response: Response, library_id: int=Query(gt=0,lt=2**31),
                        key: str=Query(min_length=1,max_length=64), q: str=Query('',max_length=160),
                        offset: int=Query(0,ge=0,lt=2**31),
                        db: Session=Depends(get_db), user: User=Depends(current_user)):
    response.headers['Cache-Control']='private, no-store'
    return panorama.candidates(db,user,library_id,key,q,offset)


@router.post('/panorama/link')
def panorama_change(response: Response, body: PanoramaChange,
                    db: Session=Depends(get_db), user: User=Depends(current_user)):
    response.headers['Cache-Control']='private, no-store'
    return panorama.change(db,user,body)
