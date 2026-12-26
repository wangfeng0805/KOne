"""测试计划引用、独立执行记录与多维统计报告 API（张晶雅-1 & 张晶雅-2）。"""
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import User
from ..services import test_plans as tp
from ..services.auth import require_qa

router = APIRouter(prefix="/api/test-plans", tags=["测试计划与执行统计"])

ExecStatusLiteral = Literal["unexecuted", "passed", "failed", "blocked", "skipped"]
PlanStatusLiteral = Literal["draft", "active", "completed", "archived"]


class PlanCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    library_id: int = Field(1, ge=1)
    name: str = Field(min_length=1, max_length=256)
    version: str = Field("", max_length=64)
    product: str = Field("", max_length=128)
    customer: str = Field("", max_length=96)
    environment: str = Field("", max_length=96)
    project: str = Field("", max_length=128)
    owner: str = Field("", max_length=64)
    status: PlanStatusLiteral = "active"
    description: str = Field("", max_length=4000)
    start_date: str = Field("", max_length=16)
    end_date: str = Field("", max_length=16)
    case_ids: list[int] = Field(default_factory=list, max_length=2000)
    module_id: int | None = Field(default=None, ge=1)
    default_assignee: str = Field("", max_length=64)


class PlanUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str | None = Field(default=None, min_length=1, max_length=256)
    version: str | None = Field(default=None, max_length=64)
    product: str | None = Field(default=None, max_length=128)
    customer: str | None = Field(default=None, max_length=96)
    environment: str | None = Field(default=None, max_length=96)
    project: str | None = Field(default=None, max_length=128)
    owner: str | None = Field(default=None, max_length=64)
    status: PlanStatusLiteral | None = None
    description: str | None = Field(default=None, max_length=4000)
    start_date: str | None = Field(default=None, max_length=16)
    end_date: str | None = Field(default=None, max_length=16)


class PlanAddCases(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    case_ids: list[int] = Field(default_factory=list, max_length=2000)
    module_id: int | None = Field(default=None, ge=1)
    assignee: str = Field("", max_length=64)


class PlanRemoveCases(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case_ids: list[int] = Field(min_length=1, max_length=2000)


class ExecutionUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    exec_status: ExecStatusLiteral
    actual_result: str | None = Field(default=None, max_length=4000)
    bug_ids: str | None = Field(default=None, max_length=256)
    step_results: list[dict] | None = None
    expectation_key: str | None = Field(default=None, max_length=1024)
    assignee: str | None = Field(default=None, max_length=64)


class PlanBatchUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    case_ids: list[int] = Field(min_length=1, max_length=2000)
    exec_status: ExecStatusLiteral | None = None
    expectation_keys: dict[int, str] | None = Field(default=None, max_length=2000)
    assignee: str | None = Field(default=None, max_length=64)
    actual_result: str = Field("", max_length=4000)
    bug_ids: str = Field("", max_length=256)


@router.get("")
def list_plans(
    library_id: int = Query(1, ge=1),
    version: str = Query("", max_length=64),
    product: str = Query("", max_length=128),
    status: str = Query("", max_length=24),
    q: str = Query("", max_length=256),
    db: Session = Depends(get_db),
    _: User = Depends(require_qa),
):
    return tp.list_plans(db, library_id=library_id, version=version, product=product, status=status, q=q)


@router.get("/stats")
def stats(
    library_id: int = Query(1, ge=1),
    plan_id: int | None = Query(default=None, ge=1),
    version: str = Query("", max_length=64),
    product: str = Query("", max_length=128),
    db: Session = Depends(get_db),
    _: User = Depends(require_qa),
):
    return tp.execution_statistics(db, library_id=library_id, plan_id=plan_id, version=version, product=product)


@router.post("", status_code=201)
def create_plan(body: PlanCreate, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    return tp.create_plan(db, actor=user.username, **body.model_dump())


@router.get("/{plan_id}")
def get_plan(
    plan_id: int,
    exec_status: str = Query("", max_length=24),
    assignee: str = Query("", max_length=64),
    module_id: int | None = Query(default=None, ge=1),
    q: str = Query("", max_length=256),
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    _: User = Depends(require_qa),
):
    return tp.get_plan(
        db,
        plan_id,
        exec_status=exec_status,
        assignee=assignee,
        module_id=module_id,
        q=q,
        page=page,
        size=size,
    )


@router.patch("/{plan_id}")
def update_plan(plan_id: int, body: PlanUpdate, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    return tp.update_plan(db, plan_id=plan_id, actor=user.username, **body.model_dump(exclude_unset=True))


@router.delete("/{plan_id}")
def delete_plan(plan_id: int, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    return tp.delete_plan(db, plan_id=plan_id, actor=user.username)


@router.post("/{plan_id}/cases")
def add_cases(plan_id: int, body: PlanAddCases, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    return tp.add_cases_to_plan(db, plan_id=plan_id, actor=user.username, **body.model_dump())


@router.post("/{plan_id}/cases/remove")
def remove_cases(plan_id: int, body: PlanRemoveCases, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    return tp.remove_cases_from_plan(db, plan_id=plan_id, actor=user.username, case_ids=body.case_ids)


@router.put("/{plan_id}/cases/{case_id}/execute")
def execute_case(
    plan_id: int,
    case_id: int,
    body: ExecutionUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_qa),
):
    return tp.record_execution(
        db,
        plan_id=plan_id,
        case_id=case_id,
        actor=user.username,
        **body.model_dump(exclude_unset=True),
    )


@router.post("/{plan_id}/cases/batch")
def batch_execute(plan_id: int, body: PlanBatchUpdate, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    return tp.batch_execute_or_assign(db, plan_id=plan_id, actor=user.username, **body.model_dump())
