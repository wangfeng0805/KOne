"""Administrator-only configuration. Do not pass credentials through request validation errors."""
import json

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

from ..ai_platform import model_settings as models
from ..db import get_db
from ..services import ollama
from ..services.auth import require_admin

router = APIRouter(prefix="/api/platform", tags=["AnTank AI"])


@router.get("/models")
def get_models(response: Response, user=Depends(require_admin)):
    response.headers["Cache-Control"] = "no-store"
    return models.public(models.snapshot(), ollama.installed())


async def _body(request):
    # Avoid echoing credentials or custom examples in validation errors.
    raw = await request.body()
    if len(raw) > 16384 or request.headers.get("content-type","").partition(";")[0].strip() != "application/json":
        raise HTTPException(422, "模型配置格式错误")
    try:
        return json.loads(raw)
    except (ValueError, RecursionError):
        raise HTTPException(422,"模型配置格式错误") from None


@router.post("/models/evaluate")
async def evaluate_model(request: Request, response: Response, user=Depends(require_admin)):
    from ..ai_platform.model_evaluation import evaluate
    response.headers["Cache-Control"] = "no-store"
    return await run_in_threadpool(evaluate, await _body(request), actor=user.username)


@router.put("/models")
async def set_models(request: Request, response: Response, user=Depends(require_admin), db=Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    body = await _body(request)
    secure = request.url.scheme == "https" or (request.client and request.client.host in ("127.0.0.1","::1")
               and request.url.hostname in ("localhost","127.0.0.1","::1","testserver"))
    return await run_in_threadpool(models.save,db,user.username,body,secure)
