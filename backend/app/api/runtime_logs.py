"""Operational metadata only. Never serialize request/response bodies, query strings or exceptions."""
import asyncio
import json
import logging
from collections import deque
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from threading import Lock
from time import monotonic
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from ..config import settings
from ..services.auth import current_user, require_admin

BASE = "/api/platform/runtime-logs"
router = APIRouter(prefix=BASE)
ROOT = Path(settings.DATA_DIR) / "runtime-logs"
STATIC = Path(__file__).resolve().parents[3] / "frontend"
ASSETS = {p.name for p in STATIC.rglob("*") if p.suffix in (".js", ".css")}
TZ = timezone(timedelta(hours=8))
SLOW_MS = 3000
lock = Lock()
log = logging.getLogger(__name__)


def cleanup():
    cutoff = datetime.now(TZ).date() - timedelta(days=29)
    try:
        for path in ROOT.glob("????-??-??.jsonl"):
            if path.stem < cutoff.isoformat():
                path.unlink(missing_ok=True)
    except OSError:
        log.warning("Runtime log retention failed")


def write(item):
    now = datetime.now(TZ)
    item["time"] = now.isoformat(timespec="milliseconds")
    try:
        with lock:
            ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
            with (ROOT / f"{now.date()}.jsonl").open("a", encoding="utf8") as stream:
                stream.write(json.dumps(item, ensure_ascii=False) + "\n")
    except OSError:
        log.warning("Runtime log write failed")


def context(scope):
    state = scope.get("state", {})
    return dict(actor=state.get("metrics_actor", ""), ip=(scope.get("client") or [""])[0],
                mode=state.get("runtime_mode", ""), rid=state.get("rid", ""))


class Monitor:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"].startswith(BASE):
            return await self.app(scope, receive, send)
        started = monotonic()
        rid = uuid4().hex
        scope.setdefault("state", {})["rid"] = rid
        status, error, location = 500, "", ""

        async def respond(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                message.setdefault("headers", []).append((b"x-request-id", rid.encode()))
            await send(message)

        try:
            await self.app(scope, receive, respond)
        except BaseException as exc:
            error = type(exc).__name__
            tb = exc.__traceback__
            while tb:
                filename = Path(tb.tb_frame.f_code.co_filename)
                if filename.is_relative_to(Path(__file__).resolve().parents[1]):
                    location = f"{filename.name}:{tb.tb_lineno}"
                tb = tb.tb_next
            raise
        finally:
            elapsed = int((monotonic() - started) * 1000)
            path = getattr(scope.get("route"), "path", "未匹配路由")
            if scope["path"].startswith("/static/"):
                name = scope["path"].rsplit("/", 1)[-1]
                path = "/static/" + (name if name in ASSETS else "*")
            method = scope["method"]
            await asyncio.to_thread(write, dict(context(scope), kind="http", path=path,
                method=method if method in ("GET","POST","PUT","PATCH","DELETE","OPTIONS","HEAD") else "OTHER",
                status=status, error=error, location=location, ms=elapsed, slow=elapsed > SLOW_MS))


class BrowserEvent(BaseModel, extra="forbid"):
    kind: Literal["script", "resource", "promise", "network", "vue", "slow", "http"]
    source: str = Field("", max_length=100)
    line: int = Field(0, ge=0, le=10000000)
    ms: int = Field(0, ge=0, le=86400000)
    status: int = Field(0, ge=0, le=599)
    rid: str = Field("", pattern="^([a-f0-9]{32})?$")
    error: Literal["", "TypeError", "SyntaxError", "ReferenceError", "RangeError", "Error", "NetworkError"] = ""


@router.post("/browser", status_code=204)
def report(event: BrowserEvent, request: Request, user=Depends(current_user)):
    data = context(request.scope)
    source = event.source if event.source in ASSETS or event.source in (
        "/api/jobs", "/api/guide", "/api/guide/ask", "/api/jobs/{id}", "/api/chat", "/api/*", "/") else "其他资源"
    write(dict(data, kind="browser", category=event.kind, path=source, line=event.line,
               rid=event.rid or data["rid"], ms=event.ms, slow=event.ms > SLOW_MS,
               error=event.error, status=event.status))


@router.get("")
def search(response: Response, actor: str = Query("", max_length=64), q: str = Query("", max_length=128),
           kind: Literal["all","business","browser","http","slow","error","resource","network","script"]="all",
           start: date | None=None, end: date | None=None, page: int=Query(1, ge=1, le=100000),
           admin=Depends(require_admin)):
    response.headers["Cache-Control"] = "no-store"
    today = datetime.now(TZ).date()
    start, end = start or today-timedelta(days=29), end or today
    if start > end:
        raise HTTPException(422, "请检查日期范围")
    total, slow, errors = 0, 0, 0
    rows = []
    for path in sorted(ROOT.glob("????-??-??.jsonl"), reverse=True):
        if not max(start, today-timedelta(days=29)).isoformat() <= path.stem <= end.isoformat():
            continue
        # Keep only the requested newest rows, even for a busy day.
        day = deque(maxlen=max(0, page*50-total))
        before = total
        try:
            with path.open(encoding="utf8") as stream:
                for line in stream:
                    try:
                        item = json.loads(line)
                    except ValueError:
                        continue
                    bad = bool(item["error"] or item["status"] >= 400 or
                               (item["kind"]=="browser" and item["category"]!="slow"))
                    if actor and actor.lower() not in item["actor"].lower():
                        continue
                    if q and not any(q.lower() in str(item.get(k,"")).lower() for k in ("path","rid","ip","status","error","location")):
                        continue
                    if kind=="slow" and not item["slow"] or kind=="error" and not bad:
                        continue
                    if kind in ("http","browser","business") and item["kind"]!=kind:
                        continue
                    if kind in ("resource","network","script") and item.get("category")!=kind:
                        continue
                    total += 1
                    slow += int(item["slow"])
                    errors += int(bad)
                    day.append(item)
        except FileNotFoundError:
            continue
        rows.extend(list(reversed(day))[max(0,(page-1)*50-before):])
    return dict(items=rows, total=total, slow=slow, errors=errors, page=page)
