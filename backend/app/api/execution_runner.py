"""次卡转赠试点。中心只接收独立执行器的证据，内置演练只运行固定本机页面。"""
from __future__ import annotations

import hashlib
import os
import secrets
import subprocess
from datetime import datetime, timedelta, timezone
from threading import BoundedSemaphore
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.orm import Session

from ..config import BACKEND_DIR
from ..db import get_db
from ..models import Library, User
from ..services import execution_center as ec
from ..services.auth import require_qa

router = APIRouter(prefix="/api/execution", tags=["执行器"])
_slots = BoundedSemaphore(2)
_INVALID = "配对码或会话无效。请在执行中心核对状态。"


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class Pair(Input):
    mode: Literal["live", "simulation"]


class Claim(Pair):
    code: str = Field(min_length=1, max_length=128, repr=False)


class Event(Input):
    event: Literal["pause", "resume", "heartbeat", "finish"]
    message: str = Field("", max_length=300)
    outcome: Literal["passed", "failed", "blocked"] | None = None
    actual: str = Field("", max_length=2000)
    evidence: list[ec.Proof] = Field(default_factory=list, max_length=12)


class Simulation(Input):
    fail: bool = False


class Demo(Simulation):
    library_id: int = Field(ge=1)


class Result(Input):
    outcome: Literal["passed", "failed", "blocked"]
    actual: str = Field(min_length=1, max_length=2000)
    evidence: list[ec.Proof] = Field(min_length=2, max_length=12)


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _digest(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def _pilot(run: ec.ExecutionRun) -> None:
    if not run.pilot:
        raise HTTPException(422, "目前只支持会员卡次卡转赠，其他用例请使用手工记录。")


def _owner(db: Session, owner_id: int | None) -> User:
    if not owner_id:
        raise HTTPException(401, _INVALID)
    user = db.get(User, owner_id, populate_existing=True)
    if not user or user.role not in ("admin", "member"):
        raise HTTPException(401, _INVALID)
    return require_qa(user, db)


def _authenticate(db: Session, secret: str, *, claiming: bool = False) -> tuple[ec.ExecutionRun, User]:
    if not secret or len(secret) > 128:
        raise HTTPException(401, _INVALID)
    column = ec.ExecutionRun.code_hash if claiming else ec.ExecutionRun.token_hash
    run = db.query(ec.ExecutionRun).filter(column == _digest(secret)).with_for_update().one_or_none()
    if not run or not run.pilot or not run.expires_at or run.expires_at <= _now():
        raise HTTPException(401, _INVALID)
    batch = db.get(ec.ExecutionBatch, run.batch_id)
    if not batch:
        raise HTTPException(401, _INVALID)
    try:
        return run, _owner(db, batch.owner_id)
    except HTTPException:
        # Do not restore a revoked execution session if QA access is granted again.
        run.code_hash = run.token_hash = run.expires_at = None
        ec.save(db)
        raise HTTPException(401, _INVALID) from None


@router.post("/runs/{run_id}/pair")
def pair(run_id: int, body: Pair, response: Response, db: Session = Depends(get_db),
         user: User = Depends(require_qa)) -> dict:
    run = ec.get_run(db, user, run_id, lock=True)
    _pilot(run)
    ec.expect(run, "ready", "pairing")
    if run.mode != body.mode and (run.state == "pairing" or run.mode == "simulation"):
        raise HTTPException(409, "已选择执行方式，请在原方式下重新配对。")
    code = secrets.token_urlsafe(24)
    run.mode, run.state = body.mode, "pairing"
    run.code_hash, run.token_hash = _digest(code), None
    run.expires_at = _now() + timedelta(minutes=10)
    ec.log(run, user.username, "已生成一次性配对码，有效期 10 分钟")
    ec.save(db)
    response.headers["Cache-Control"] = "no-store"
    return {"code": code, "expires_in": 600}


@router.post("/runner/claim")
def claim(body: Claim, response: Response, db: Session = Depends(get_db)) -> dict:
    run, user = _authenticate(db, body.code, claiming=True)
    if run.state != "pairing" or run.mode != body.mode:
        raise HTTPException(401, _INVALID)
    token = secrets.token_urlsafe(32)
    run.code_hash, run.token_hash = None, _digest(token)
    run.state = "running"
    run.expires_at = _now() + timedelta(hours=1)
    ec.log(run, user.username, "执行器已配对")
    ec.save(db)
    response.headers["Cache-Control"] = "no-store"
    return dict(token=token, case_id=run.case_id, case_title=run.case_title, version=run.version,
                environment=run.environment, batch_id=run.batch_id, run_id=run.id)


@router.post("/runner/event")
def event(request: Request, body: Event, db: Session = Depends(get_db)) -> dict:
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        raise HTTPException(401, _INVALID)
    run, user = _authenticate(db, auth[7:])
    ec.expect(run, "running", "paused")
    if body.event != "finish" and (body.outcome or body.evidence or body.actual):
        raise HTTPException(422, "请仅在结束时提交结果和证据。")
    if body.event == "heartbeat":
        return {"ok": True}
    if body.event == "finish":
        if not body.outcome or not body.actual or any(item.kind == "manual" for item in body.evidence):
            raise HTTPException(422, "请提交执行器结果和脱敏页面、接口证据。")
        if body.outcome != "blocked":
            ec.expect(run, "running")
        ec.finish(db, run, user.username, body.outcome, body.actual, body.evidence)
    else:
        pause = body.event == "pause"
        ec.expect(run, "running" if pause else "paused")
        run.state = "paused" if pause else "running"
        ec.log(run, user.username, ("等待接管 " if pause else "继续核验 ") + body.message)
    ec.save(db)
    return {"ok": True}


def _offline(fail: bool) -> Result:
    # No inherited credentials, NODE_OPTIONS, proxies, script paths or arguments from requests.
    allowed = ("PATH", "HOME", "TMPDIR", "TMP", "TEMP", "SystemRoot", "USERPROFILE", "LOCALAPPDATA",
               "PLAYWRIGHT_BROWSERS_PATH", "CHROMIUM_EXECUTABLE", "LANG")
    env = {key: os.environ[key] for key in allowed if key in os.environ}
    command = ["node", str(BACKEND_DIR / "runner" / "demo.cjs")]
    if fail:
        command.append("--fail")
    if not _slots.acquire(blocking=False):
        raise HTTPException(429, "目前演练较多，请稍后再试。")
    try:
        result = subprocess.run(command, cwd=BACKEND_DIR, env=env, timeout=45, check=True,
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        return Result.model_validate_json(result.stdout)
    except (OSError, subprocess.SubprocessError, ValidationError):
        raise HTTPException(503, "演练未完成，请检查中心的 Node.js、Playwright 和浏览器安装。") from None
    finally:
        _slots.release()


@router.post("/demo")
def demo(body: Demo, db: Session = Depends(get_db), user: User = Depends(require_qa)) -> dict:
    if not db.get(Library, body.library_id):
        raise HTTPException(404, "用例库不存在")
    owner_id = user.id
    db.rollback()  # Do not hold a database transaction while Chromium runs.
    result = _offline(body.fail)
    user = _owner(db, owner_id)
    run = ec.new_demo(db, user, body.library_id)
    ec.finish(db, run, user.username, result.outcome, result.actual, result.evidence)
    ec.save(db)
    return ec.batch_detail(db, user, run.batch_id)


@router.post("/runs/{run_id}/simulate")
def simulate(run_id: int, body: Simulation, db: Session = Depends(get_db),
             user: User = Depends(require_qa)) -> dict:
    run = ec.get_run(db, user, run_id, lock=False)
    _pilot(run)
    ec.expect(run, "ready")
    owner_id, revision = user.id, run.revision
    db.rollback()
    result = _offline(body.fail)
    user = _owner(db, owner_id)
    run = ec.get_run(db, user, run_id, lock=True)
    _pilot(run)
    ec.expect(run, "ready")
    if run.revision != revision:
        raise HTTPException(409, "演练期间记录已变化，请刷新核对。")
    run.mode, run.state = "simulation", "running"
    ec.finish(db, run, user.username, result.outcome, result.actual, result.evidence)
    ec.save(db)
    return ec.detail(db, run)
