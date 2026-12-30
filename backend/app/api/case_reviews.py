"""用例在线评审（魏梦-2）与用例活性复核提醒（代保络-2）API。"""
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import User
from ..services import case_reviews as cr, test_plans as tp
from ..services.auth import require_qa

router = APIRouter(prefix="/api", tags=["用例在线评审与活性治理"])

ReviewStatusLiteral = Literal["open", "in_progress", "completed", "closed"]
ReviewItemStatusLiteral = Literal["pending", "approved", "changes_requested", "modified", "rejected"]
ResolutionLiteral = Literal["open", "fixed", "verified", "wontfix"]
TargetFieldLiteral = Literal["general", "title", "precondition", "step", "expected"]


class ReviewCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    library_id: int = Field(1, ge=1)
    title: str = Field(min_length=1, max_length=256)
    description: str = Field("", max_length=4000)
    case_ids: list[int] = Field(min_length=1, max_length=500)
    reviewers: list[str] = Field(min_length=1, max_length=32)
    due_date: str = Field("", max_length=16)


class ReviewUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str | None = Field(default=None, min_length=1, max_length=256)
    description: str | None = Field(default=None, max_length=4000)
    reviewers: list[str] | None = Field(default=None, min_length=1, max_length=32)
    status: ReviewStatusLiteral | None = None
    due_date: str | None = Field(default=None, max_length=16)
    add_case_ids: list[int] | None = Field(default=None, max_length=500)


class CommentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    content: str = Field(min_length=1, max_length=4000)
    target_field: TargetFieldLiteral = "general"
    step_index: int | None = Field(default=None, ge=0, le=500)
    parent_id: int | None = Field(default=None, ge=1)


class CommentResolutionUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    resolution: ResolutionLiteral


class ItemDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    review_status: ReviewItemStatusLiteral
    conclusion: str = Field("", max_length=500)


class FreshnessAck(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    library_id: int = Field(1, ge=1)
    case_ids: list[int] = Field(min_length=1, max_length=1000)
    action: Literal["keep", "deprecate"] = "keep"
    note: str = Field("", max_length=240)


@router.get("/case-reviews")
def list_reviews(
    library_id: int = Query(1, ge=1),
    status: str = Query("", max_length=24),
    reviewer: str = Query("", max_length=64),
    created_by: str = Query("", max_length=64),
    q: str = Query("", max_length=256),
    db: Session = Depends(get_db),
    _: User = Depends(require_qa),
):
    return cr.list_reviews(db, library_id=library_id, status=status, reviewer=reviewer, created_by=created_by, q=q)


@router.post("/case-reviews", status_code=201)
def create_review(body: ReviewCreate, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    return cr.create_review(db, actor=user.username, **body.model_dump())


@router.get("/case-reviews/{review_id}")
def get_review(review_id: int, db: Session = Depends(get_db), _: User = Depends(require_qa)):
    return cr.get_review(db, review_id)


@router.patch("/case-reviews/{review_id}")
def update_review(review_id: int, body: ReviewUpdate, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    return cr.update_review(db, review_id=review_id, actor=user.username, **body.model_dump(exclude_unset=True))


@router.post("/case-reviews/{review_id}/cases/{case_id}/comments", status_code=201)
def add_comment(
    review_id: int,
    case_id: int,
    body: CommentCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_qa),
):
    return cr.add_comment(db, review_id=review_id, case_id=case_id, actor=user.username, **body.model_dump())


@router.patch("/case-reviews/comments/{comment_id}")
def resolve_comment(
    comment_id: int,
    body: CommentResolutionUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_qa),
):
    return cr.update_comment_resolution(db, comment_id=comment_id, actor=user.username, resolution=body.resolution)


@router.put("/case-reviews/{review_id}/cases/{case_id}/decision")
def decide_item(
    review_id: int,
    case_id: int,
    body: ItemDecision,
    db: Session = Depends(get_db),
    user: User = Depends(require_qa),
):
    return cr.decide_review_item(
        db,
        review_id=review_id,
        case_id=case_id,
        actor=user.username,
        review_status=body.review_status,
        conclusion=body.conclusion,
    )


@router.get("/cases/{case_id}/governance")
def case_governance_detail(case_id: int, db: Session = Depends(get_db), _: User = Depends(require_qa)):
    """聚合单条用例的在线评审记录与各测试计划独立执行记录（供用例抽屉展示）。"""
    return {
        **cr.case_review_history(db, case_id),
        **tp.case_execution_history(db, case_id),
    }


@router.get("/case-governance/stale")
def list_stale_cases(
    library_id: int = Query(1, ge=1),
    inactive_days: int = Query(90, ge=1, le=1095),
    min_executions: int = Query(1, ge=0, le=100),
    check_requirements: bool = True,
    mine: bool = False,
    reason_filter: str = Query("", max_length=32),
    module_id: int | None = Query(default=None, ge=1),
    q: str = Query("", max_length=256),
    page: int = Query(1, ge=1),
    size: int = Query(30, ge=1, le=200),
    db: Session = Depends(get_db),
    user: User = Depends(require_qa),
):
    return cr.inspect_stale_cases(
        db,
        library_id=library_id,
        owner=user.username if mine else None,
        inactive_days=inactive_days,
        min_executions=min_executions,
        check_requirements=check_requirements,
        reason_filter=reason_filter,
        module_id=module_id,
        q=q,
        page=page,
        size=size,
    )


@router.post("/case-governance/acknowledge")
def acknowledge_stale(body: FreshnessAck, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    return cr.acknowledge_freshness(
        db,
        library_id=body.library_id,
        actor=user.username,
        display_actor=user.display_name or user.username,
        case_ids=body.case_ids,
        action=body.action,
        note=body.note,
    )
