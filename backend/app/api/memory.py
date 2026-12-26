"""个人长期记忆 API：仅读写当前登录账号自己的记忆与开关。"""
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import User
from ..services import user_memory
from ..services.auth import current_user

router = APIRouter(prefix="/api/memories", tags=["memories"])


class MemorySettingsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool | None = None
    auto_extract: bool | None = None


class MemoryCreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    content: str = Field(min_length=2, max_length=500)
    category: Literal["profile", "episode"] = "profile"
    product: str = Field(default="", max_length=128)
    pinned: bool | None = None


class MemoryUpdateBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    content: str | None = Field(default=None, min_length=2, max_length=500)
    category: Literal["profile", "episode"] | None = None
    product: str | None = Field(default=None, max_length=128)
    pinned: bool | None = None


@router.get("")
def list_my_memories(
    category: str = Query(default=""),
    q: str = Query(default="", max_length=120),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    return user_memory.list_memories(db, user.id, category=category, q=q)


@router.put("/settings")
def update_my_memory_settings(
    body: MemorySettingsBody,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    return user_memory.update_preferences(db, user.id, enabled=body.enabled, auto_extract=body.auto_extract)


@router.post("", status_code=201)
def create_my_memory(
    body: MemoryCreateBody,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    return user_memory.create_memory(
        db,
        user.id,
        content=body.content,
        category=body.category,
        product=body.product,
        pinned=body.pinned,
    )


@router.put("/{memory_id}")
def update_my_memory(
    memory_id: int,
    body: MemoryUpdateBody,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    return user_memory.update_memory(
        db,
        user.id,
        memory_id,
        content=body.content,
        category=body.category,
        product=body.product,
        pinned=body.pinned,
    )


@router.delete("/{memory_id}")
def delete_my_memory(
    memory_id: int,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    return user_memory.delete_memory(db, user.id, memory_id)


@router.delete("")
def clear_my_memories(
    category: str = Query(default=""),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    return user_memory.clear_memories(db, user.id, category=category)
