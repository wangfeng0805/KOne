"""Read-only review by default. Human confirmation is always a distinct endpoint."""
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import User
from ..services import story_impact as impact
from ..services.auth import current_user


def _private(response: Response) -> None:
    response.headers["Cache-Control"] = "private, no-store"


router = APIRouter(prefix="/api/story-impact", tags=["需求变更复核"], dependencies=[Depends(_private)])
Id = Annotated[int, Field(gt=0, lt=2**31)]
Note = Annotated[str, Field(min_length=1, max_length=500)]
Key = Annotated[str, Field(min_length=1, max_length=64)]
Database = Annotated[Session, Depends(get_db)]
Actor = Annotated[User, Depends(current_user)]


class Revision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    revision: str = Field(pattern="^[a-f0-9]{64}$")


class Request(Revision):
    keys: list[Key] = Field(min_length=1, max_length=100)
    note: Note


class Binding(Revision):
    ordinals: list[Id] = Field(min_length=1, max_length=200)
    execution_id: int = Field(ge=0, lt=2**31)
    reference: str = Field(default='', max_length=200)
    result: str = Field(default='', max_length=500)


class Reply(Revision):
    id: Id
    key: Key
    result: Note


@router.get("/mine")
def mine(db: Database, user: Actor) -> dict:
    return impact.mine(db, user)


@router.get("/{project_id}/{story_id}")
def read(project_id: Id, story_id: Id, db: Database, user: Actor) -> dict:
    return impact.inspect(db, user, project_id, story_id)


@router.post("/{project_id}/{story_id}/review")
def review(project_id: Id, story_id: Id, body: Revision, db: Database, user: Actor) -> dict:
    return impact.model_review(db, user, project_id, story_id, body.revision)


def _write(db: Session, user: User, project_id: int, story_id: int, body: Request | Reply | Binding) -> dict:
    try:
        result = impact.inspect(db, user, project_id, story_id, command=body.model_dump())
        db.commit()
        return result
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, '复核记录已更新，请刷新后核对') from exc


@router.post("/{project_id}/{story_id}/evidence")
def bind(project_id: Id, story_id: Id, body: Binding, db: Database, user: Actor) -> dict:
    return _write(db, user, project_id, story_id, body)


@router.post("/{project_id}/{story_id}/request")
def request_review(project_id: Id, story_id: Id, body: Request, db: Database, user: Actor) -> dict:
    return _write(db, user, project_id, story_id, body)


@router.post("/{project_id}/{story_id}/reply")
def reply(project_id: Id, story_id: Id, body: Reply, db: Database, user: Actor) -> dict:
    return _write(db, user, project_id, story_id, body)
