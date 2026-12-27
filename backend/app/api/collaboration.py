"""Authenticated, user-confirmed commands for the local collaboration inbox."""
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from ..db import get_db
from ..services import collaboration as service
from ..services.auth import current_user


def no_cache(response: Response):
    # Responses contain team-specific business data.
    response.headers["Cache-Control"] = "private, no-store"


router = APIRouter(prefix="/api/home/collaboration", tags=["任务协作"], dependencies=[Depends(no_cache)])
Id = Annotated[int, Field(ge=1, lt=2**31)]
Target = Literal["stories","versions"]
NonEmpty = Annotated[str, Field(min_length=1,max_length=4000)]


class Form(BaseModel):
    model_config = ConfigDict(extra="forbid",strict=True,str_strip_whitespace=True)


class Start(Form):
    project_id: Id
    target_id: Id
    kind: Target
    revision: Id


class Command(Form):
    version: Id
    revision: Id


class Manage(Command):
    op: Literal["remind","stop"]


class Log(Command):
    op: Literal["task_log"]
    key: NonEmpty
    hours: float = Field(gt=0,le=100000)
    remaining: float = Field(ge=0,le=100000)
    note: NonEmpty


class Finish(Command):
    op: Literal["task_finish"]
    key: NonEmpty
    result: NonEmpty


class Read(Form):
    ids: list[Id] = Field(min_length=1,max_length=500)


def save(db, fn, *args, **kwargs):
    try:
        result = fn(db,*args,**kwargs)
        db.commit()
        return result
    except (IntegrityError, StaleDataError) as exc:
        db.rollback()
        raise HTTPException(409,"协作记录有更新，请刷新后重试") from exc


@router.get("")
def inbox(brief: bool = False, db=Depends(get_db), user=Depends(current_user)):
    return service.inbox(db, user, brief)


@router.get("/preview")
def preview(project_id:Id, kind:Target, target_id:Id, db=Depends(get_db), user=Depends(current_user)):
    return service.preview(db,user,project_id,kind,target_id)


@router.post("/start")
def start(body:Start, db=Depends(get_db), user=Depends(current_user)):
    return save(db,service.preview,user,**body.model_dump())


@router.post("/read")
def mark(body:Read, db=Depends(get_db), user=Depends(current_user)):
    return save(db,service.read,user,body.ids)


@router.post("/{flow_id}/act")
def action(flow_id:Id, body:Annotated[Manage | Log | Finish, Field(discriminator="op")],
           db=Depends(get_db), user=Depends(current_user)):
    return save(db,service.act,user,flow_id,body)
