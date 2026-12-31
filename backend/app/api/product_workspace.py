"""Metadata to the device, or explicitly selected evidence for a single turn."""
from pathlib import PureWindowsPath

from fastapi import APIRouter, Depends, Path, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import User
from ..services import product_workspace as workspace, work_skills
from ..services.auth import current_user

router = APIRouter(prefix='/api/product-workspace', tags=['产品工作空间'])


class Excerpt(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    source: str = Field(min_length=1, max_length=200)
    text: str = Field(min_length=1, max_length=1200)

    @field_validator('source')
    @classmethod
    def relative_label(cls, label):
        # This is a citation label only, never a path to open on the server.
        path = PureWindowsPath(label)
        if path.anchor or '..' in path.parts or not label.isprintable() or '://' in label:
            raise ValueError('请使用相对文件名和位置引用')
        return label


class Analysis(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    library_id: int = Field(strict=True, gt=0, lt=2**31)
    skill_ids: work_skills.SkillIds = Field(default_factory=list)
    confirmed: bool = Field(strict=True)
    allow_cloud: bool = Field(default=False, strict=True)
    question: str = Field(min_length=1, max_length=1000)
    excerpts: list[Excerpt] = Field(min_length=1, max_length=5)


@router.get('/{project_id:int}')
def context(response: Response, project_id: int = Path(gt=0, lt=2**31),
            library_id: int = Query(0, ge=0, lt=2**31),
            db: Session = Depends(get_db), user: User = Depends(current_user)):
    response.headers['Cache-Control'] = 'private, no-store'
    return workspace.context(db, user, project_id, library_id)


@router.post('/{project_id:int}/ask')
def ask(body: Analysis, response: Response, project_id: int = Path(gt=0, lt=2**31),
        db: Session = Depends(get_db), user: User = Depends(current_user)):
    response.headers['Cache-Control'] = 'private, no-store'
    return workspace.ask(db, user, project_id, **body.model_dump())
