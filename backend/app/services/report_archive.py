"""Signed report → explicit, single-attempt Feishu Drive upload → verified receipt."""
from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import dataclass
from hashlib import sha256

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import ForeignKey, String
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, mapped_column

from ..config import settings
from ..db import Base, get_db
from ..models import User
from . import execution_reports as er, external_docs
from .audit import record
from .auth import check_transfer, require_qa

router = APIRouter(prefix="/api/execution/reports/{report_id}/archive", tags=["飞书归档"])
_API = "https://open.feishu.cn/open-apis"
_MAX_SIZE = 20 * 1024 * 1024
_TOKEN = re.compile(r"[a-zA-Z0-9_-]{1,255}")
_UNKNOWN = "未收到有效上传回执。请在飞书按文件名核对，系统不会重复上传。"
_UNVERIFIED = "已收到上传回执，但未能读回文件。请检查飞书下载权限后重新核验。"
_MISMATCH = "飞书文件与签核版本不一致。请检查文件是否被替换，系统不会覆盖原件。"
# Drive upload_all and download do not support concurrent calls.
_drive_lock = threading.Lock()


class ReportArchive(Base):
    __tablename__ = "execution_report_archives"
    report_id: Mapped[int] = mapped_column(ForeignKey("execution_reports.id"), primary_key=True)
    revision: Mapped[int] = mapped_column(primary_key=True)
    version: Mapped[str] = mapped_column(String(128))
    folder: Mapped[str] = mapped_column(String(128))
    destination: Mapped[str] = mapped_column(String(64))
    filename: Mapped[str] = mapped_column(String(128))
    size: Mapped[int]
    sha256: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="uploading")
    file_token: Mapped[str] = mapped_column(String(255), default="")
    requested_at: Mapped[int] = mapped_column(default=lambda: int(time.time()))
    verified_at: Mapped[int | None]


class Confirm(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: int = Field(ge=1)
    version: str = Field(min_length=1, max_length=128)
    confirmed: bool
    destination: str = Field(pattern=r"^[a-f0-9]{64}$")


@dataclass(frozen=True)
class Folder:
    name: str
    token: str
    fingerprint: str


def _folder(library_id: int) -> Folder | None:
    if not (settings.FEISHU_REPORT_ARCHIVE_ENABLED and settings.FEISHU_APP_ID and settings.FEISHU_APP_SECRET):
        return None
    try:
        value = json.loads(settings.FEISHU_REPORT_FOLDERS)[str(library_id)]
        name, token = value["name"], value["token"]
    except (ValueError, TypeError, KeyError):
        return None
    if not (isinstance(name, str) and 0 < len(name.strip()) <= 128
            and isinstance(token, str) and _TOKEN.fullmatch(token)):
        return None
    key = json.dumps([library_id, settings.FEISHU_APP_ID, name, token])
    return Folder(name.strip(), token, sha256(key.encode()).hexdigest())


def _signed(db: Session, user: User, report_id: int, lock: bool = False) -> er.ExecutionReport:
    report = er.get_report(db, user, report_id, lock=lock)
    if report.status != "signed":
        raise HTTPException(409, "请先签核测试报告。")
    check_transfer(db, user, "export")
    check_transfer(db, user, "download")
    return report


def _public(report: er.ExecutionReport, folder: Folder | None, row: ReportArchive | None) -> dict:
    if not row:
        return dict(status="ready" if folder else "disabled", version=report.version, revision=report.revision,
                    folder=folder.name if folder else "", destination=folder.fingerprint if folder else "")
    status = row.status
    if status == "uploading" and time.time() - row.requested_at > 2 * settings.EXTERNAL_TIMEOUT + 60:
        status = "unknown"
    return dict(status=status, folder=row.folder, destination=row.destination, revision=row.revision,
                version=row.version, filename=row.filename, size=row.size, sha256=row.sha256,
                requested_at=row.requested_at, verified_at=row.verified_at,
                can_verify=bool(row.file_token and folder and folder.fingerprint == row.destination))


def _save(db: Session, user: User, row: ReportArchive, action: str) -> None:
    record(db, user.username, action, f"测试报告 #{row.report_id} · R{row.revision}")
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "归档状态已变化，请刷新后核对。") from None


def _json(response: httpx.Response) -> dict:
    result = response.json()
    if not isinstance(result, dict) or type(result.get("code")) is not int:
        raise ValueError
    return result


def _authenticate(client: httpx.Client, *, verify_only: bool) -> None:
    scope = "drive:file:download" if verify_only else "drive:file:upload drive:file:download"
    try:
        response = client.post("https://accounts.feishu.cn/oauth/v3/token", json=dict(
            grant_type="client_credentials", client_id=settings.FEISHU_APP_ID,
            client_secret=settings.FEISHU_APP_SECRET, scope=scope))
        data = _json(response)
        access, granted = data.get("access_token"), data.get("scope")
        if (response.status_code != 200 or data["code"] or data.get("token_type") != "Bearer"
                or not isinstance(access, str) or not access.strip() or not isinstance(granted, str)
                or set(granted.split()) != set(scope.split())):
            raise ValueError
        client.headers["Authorization"] = "Bearer " + access
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, "飞书应用认证失败，请联系管理员核对配置和上传、下载权限。") from None


def _upload(client: httpx.Client, db: Session, user: User, report: er.ExecutionReport,
            folder: Folder, data: bytes) -> ReportArchive:
    row = ReportArchive(report_id=report.id, revision=report.revision, version=report.version,
                        folder=folder.name, destination=folder.fingerprint,
                        filename=f"KOne-report-{report.id}-r{report.revision}.zip",
                        size=len(data), sha256=sha256(data).hexdigest())
    db.add(row)
    # Commit the unique reservation before sending any file bytes, including across workers/restarts.
    _save(db, user, row, "确认飞书归档")
    try:
        response = client.post(f"{_API}/drive/v1/files/upload_all",
                               data=dict(file_name=row.filename, parent_type="explorer",
                                         parent_node=folder.token, size=str(row.size)),
                               files={"file": (row.filename, data, "application/zip")})
        body = _json(response)
        if response.status_code in (400, 403, 404) and body["code"] in (
                1061002, 1061003, 1061004, 1061041, 1061043, 1061044, 1061073, 1061101):
            # Only documented, definite refusals permit a new manual submission.
            db.delete(row)
            _save(db, user, row, "飞书拒绝归档")
            raise HTTPException(502, "飞书拒绝上传。请核对文件夹、可用空间及应用权限后重新确认。")
        payload = body.get("data")
        token = payload.get("file_token") if isinstance(payload, dict) else None
        if response.status_code != 200 or body["code"] or not isinstance(token, str) or not _TOKEN.fullmatch(token):
            raise ValueError
    except (httpx.HTTPError, ValueError):
        row.status = "unknown"
        _save(db, user, row, "飞书归档待核对")
        raise HTTPException(502, _UNKNOWN) from None
    row.file_token, row.status = token, "unverified"
    _save(db, user, row, "收到飞书归档回执")
    return row


def _verify(client: httpx.Client, db: Session, user: User, row: ReportArchive) -> None:
    digest, size = sha256(), 0
    row.verified_at = None
    try:
        with client.stream("GET", f"{_API}/drive/v1/files/{row.file_token}/download") as response:
            if response.status_code != 200:
                raise ValueError
            for chunk in response.iter_bytes(chunk_size=65536):
                size += len(chunk)
                if size > row.size:
                    break
                digest.update(chunk)
    except (httpx.HTTPError, ValueError):
        row.status = "unverified"
        _save(db, user, row, "飞书归档未能读回")
        raise HTTPException(502, _UNVERIFIED) from None
    if size != row.size or digest.hexdigest() != row.sha256:
        row.status = "mismatch"
        _save(db, user, row, "飞书归档内容不符")
        raise HTTPException(409, _MISMATCH)
    row.status, row.verified_at = "verified", int(time.time())
    _save(db, user, row, "飞书归档核验通过")


@router.get("")
def status(report_id: int, db: Session = Depends(get_db), user: User = Depends(require_qa)) -> dict:
    report = _signed(db, user, report_id)
    return _public(report, _folder(report.library_id), db.get(ReportArchive, (report.id, report.revision)))


def _process(db: Session, user: User, report_id: int, body: Confirm, *, verify_only: bool) -> dict:
    report = _signed(db, user, report_id, lock=True)
    if not body.confirmed:
        raise HTTPException(422, "请核对签核版本、截图和目标文件夹后确认。")
    folder = _folder(report.library_id)
    if not folder:
        raise HTTPException(503, "当前资料库未启用飞书归档，可按原权限本地导出。")
    if (body.version, body.revision, body.destination) != (report.version, report.revision, folder.fingerprint):
        raise HTTPException(409, "报告版本或归档目标已变化，请刷新后重新确认。")
    row = db.get(ReportArchive, (report.id, report.revision))
    if row and (row.version != report.version or row.destination != folder.fingerprint):
        raise HTTPException(409, "原归档版本或目标与当前配置不符，请联系管理员核对。")
    if verify_only:
        if not row or not row.file_token:
            raise HTTPException(409, "暂无可核验的飞书回执。")
    elif row:
        if row.status == "verified":
            return _public(report, folder, row)
        raise HTTPException(409, "已有归档记录，请先核对结果，勿重复上传。")
    if not _drive_lock.acquire(blocking=False):
        raise HTTPException(429, "飞书正在处理另一份文件，请稍后重试。")
    try:
        if not verify_only:
            data = er.package(db, user, report)
            if len(data) > _MAX_SIZE:
                raise HTTPException(413, "归档包超过飞书单次上传限制 20 MiB，请先本地导出。")
        with external_docs.http_client(follow_redirects=False, trust_env=False) as client:
            _authenticate(client, verify_only=verify_only)
            if not verify_only:
                row = _upload(client, db, user, report, folder, data)
            _verify(client, db, user, row)
            return _public(report, folder, row)
    finally:
        _drive_lock.release()


@router.post("")
def archive(report_id: int, body: Confirm, db: Session = Depends(get_db), user: User = Depends(require_qa)) -> dict:
    return _process(db, user, report_id, body, verify_only=False)


@router.post("/verify")
def verify(report_id: int, body: Confirm, db: Session = Depends(get_db), user: User = Depends(require_qa)) -> dict:
    return _process(db, user, report_id, body, verify_only=True)
