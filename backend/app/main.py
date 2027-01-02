import asyncio
import json
import logging
import re
from contextlib import asynccontextmanager
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit
from zipfile import ZipFile

from fastapi import FastAPI, HTTPException, Request, Depends
from starlette.requests import HTTPConnection
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from .api import execution, execution_runner
from .api import workspace_device, workspace_lan
from .services import pilot_defects
from .services import execution_assets, execution_reports, report_archive
from .api import archive, case_reviews, deletions, features, platform, enterprise, bugs, operations, knowledge, auth, cases, catalog, chat, test_plans, zentao
from .services import context_policy
from .api import home_context
from .api import story_impact, collaboration, workspace_assistant, home_documents, home_shelf, delivery, delivery_delegate, export_templates, delegation, support, guide, traces, runtime_logs, memory
from .ai_platform import activity, dispatch, model_settings, tracing, gateway
from .api.model_settings import router as model_router
from .ai_platform.model_mode import MODES, use_mode
from .api import reading, business_rules, insights, ai_safety, product_workspace
from .services import object_storage, visual_review, zentao_task_read
from .config import settings, running_tests
from .db import Base, SessionLocal, engine, ensure_schema
from .models import Library
from .services.auth import ensure_admin
from .services import delivery_patrol, collaboration as team_work
from .services.cases import rebuild_index
from .services import field_search
from .services.modules import backfill_case_hierarchy, seed_default_tree
from .services.llm import chat_client, embed_info, embedding_enabled
from .services.search_index import index

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
STATIC = Path(__file__).resolve().parent.parent.parent / "frontend"


async def _trace_cleanup():
    while True:
        await asyncio.to_thread(home_context.prune_history)
        await asyncio.to_thread(object_storage.retry_deletes, engine)
        await asyncio.sleep(3600)
        await asyncio.to_thread(runtime_logs.cleanup)
        await asyncio.to_thread(tracing.maintain)


@asynccontextmanager
async def lifespan(_: FastAPI):
    Base.metadata.create_all(engine)
    ensure_schema()
    field_search.install(engine)
    db = SessionLocal()
    try:
        model_settings.load(db)
        zentao_task_read.recover(db)
        chat.recover_interrupted(db)
        ensure_admin(db)
        lib = db.query(Library).filter_by(name="测试组标准产品测试用例库").first()
        if not lib and not db.query(Library).count():
            lib = Library(name="测试组标准产品测试用例库")
            db.add(lib)
            db.flush()
        if lib:
            seed_default_tree(db, lib.id)
            db.commit()
        from .ai_platform.spaces import bootstrap
        bootstrap(db)
        backfill_case_hierarchy(db)
        rebuild_index(db)
    finally:
        db.close()
    # Pending turns may depend on the rebuilt search index.
    tracing.version()
    tracing.maintain()
    dispatch.pump()
    await asyncio.to_thread(runtime_logs.cleanup)
    cleanup = asyncio.create_task(_trace_cleanup())
    inspection = asyncio.create_task(delivery_patrol.schedule())
    handoffs = asyncio.create_task(team_work.schedule())
    readings = None if running_tests() else asyncio.create_task(visual_review.schedule())
    try:
        yield
    finally:
        if readings:
            readings.cancel()
            await asyncio.gather(readings, return_exceptions=True)
        cleanup.cancel()
        inspection.cancel()
        handoffs.cancel()
        await asyncio.gather(cleanup, inspection, handoffs, return_exceptions=True)


async def collect_model_calls(request: HTTPConnection):
    if request.scope["type"] != "http":
        yield
        return
    # Uploads and searches may call models without an explicit job trace.
    # Nested track() scopes own their own records and are never counted twice.
    with gateway.collect(request_state=request.state) as records:
        try:
            yield
        finally:
            if records:
                await asyncio.to_thread(gateway.persist, records, getattr(request.state,"metrics_actor",None))


app = FastAPI(dependencies=[Depends(collect_model_calls)], title="KASI ONE · AI NATIVE WORKSPACE", version="1.2.0", lifespan=lifespan)
app.include_router(reading.router)
app.include_router(insights.router)
app.include_router(ai_safety.router)
app.include_router(business_rules.router)
app.include_router(execution.router)
app.include_router(execution_assets.router)
app.include_router(execution_reports.router)
app.include_router(report_archive.router)
app.include_router(execution_runner.router)
app.include_router(pilot_defects.router)
for r in (deletions.router, platform.router, enterprise.router, archive.router, features.router, test_plans.router, case_reviews.router, bugs.router, operations.router, auth.router, catalog.router, knowledge.router, cases.router, chat.router, zentao.router):
    app.include_router(r)
app.include_router(export_templates.router)
app.include_router(delegation.router)
app.include_router(support.router)
app.include_router(model_router)
app.include_router(guide.router)
app.include_router(home_documents.router)
app.include_router(home_shelf.router)
app.include_router(home_context.router)
app.include_router(context_policy.router)
app.include_router(workspace_assistant.router)
app.include_router(product_workspace.router)
app.include_router(story_impact.router)
app.include_router(collaboration.router)
app.include_router(delivery.router)
app.include_router(delivery_delegate.router)
app.include_router(traces.router)
app.include_router(runtime_logs.router)
app.include_router(memory.router)
app.include_router(workspace_device.router)
app.include_router(workspace_lan.router)


@app.get("/healthz")
def healthz():
    return {"ok": True, "database": "postgresql" if settings.DATABASE_URL.startswith("postgres") else "sqlite",
            "index": index.stats(), "chat_model": chat_client() is not None,
            "embedding": embedding_enabled(), "embed": embed_info()}


@app.middleware("http")
async def no_stale_frontend(request, call_next):
    """前端自有文件每次重新校验，避免升级后浏览器缓存旧 app.js/app.css 导致按钮失效、列错位。"""
    values = request.headers.getlist("x-ai-mode")
    if values and (len(values) != 1 or values[0] not in MODES):
        return JSONResponse({"detail": "请选择本地、混合、云端或 ChatGPT 模式"}, status_code=400)
    default = model_settings.snapshot().mode
    mode = values[0] if values and default != "local" else default
    request.state.runtime_mode = mode
    with use_mode(mode):
        resp = await call_next(request)
    p = request.scope["path"]
    if p.startswith("/api/"):
        resp.headers["X-AI-Default-Mode"] = model_settings.snapshot().mode
        if resp.status_code == 200 and resp.headers.get("content-type", "").startswith("application/json"):
            summary = activity.receipt(request.state)
            if summary:
                resp.headers["X-AI-Activity"] = summary
                resp.headers["Cache-Control"] = "private, no-store"
    if p == "/" or (p.startswith("/static/") and not p.startswith("/static/vendor/")):
        resp.headers.setdefault("Cache-Control", "no-cache, must-revalidate")
    return resp


@app.get("/static/kasiqa-yuque-extension-1.3.zip", include_in_schema=False)
@app.get("/static/kasiqa-yuque-extension.zip", include_in_schema=False)
def download_yuque_extension(request: Request):
    """Suggest only the download origin. Chrome access still needs user consent."""
    scheme = request.scope["scheme"]
    host = request.headers.get("host", "")
    if scheme not in {"http", "https"} or not re.fullmatch(
        r"(?:[a-zA-Z0-9_-]+(?:\.[a-zA-Z0-9_-]+)*|\[[0-9a-fA-F:]+\])(?::[0-9]{1,5})?", host
    ):
        raise HTTPException(400, "工作台地址无效")
    origin = f"{scheme}://{host.lower()}"
    try:
        if urlsplit(origin).port == 0:
            raise ValueError
    except ValueError:
        raise HTTPException(400, "工作台地址无效") from None
    filename = "kasiqa-yuque-extension.zip"
    data = BytesIO((STATIC / filename).read_bytes())
    with ZipFile(data, "a") as package:
        package.writestr("chrome-yuque/workbench.json", json.dumps({"origin": origin}))
    return Response(data.getvalue(), media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="{filename}"',
        "Cache-Control": "private, no-store",
    })


app.add_middleware(runtime_logs.Monitor)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
def home():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    if instance := getattr(app.state, "demo_id", None):
        html = html.replace('<!-- demo-tools -->',
                            f'<script src="/static/demo.js" data-instance="{instance}"></script>')
    for name in ("ai-security.js", "ai-security.css", "ai-activity.js", "ai-activity.css", "job-process.js", "zentao-task-read.js", "job-process.css", "business-rules.css", "business-rules.js", "insights.css", "insights.js", "workspace-assistant.js", "assist-memory.js", "assist-memory.css", "next-work.css", "simple-workspace.js", "simple-workspace.css",
                 "delivery-patrol.js", "delivery-patrol.css", "delivery-overview.js", "delivery-overview.css",
                 "context-suggestions.js", "context-suggestions.css",
                 "home-context.js", "home-context.css", "context-policy.js", "context-policy.css",
                 "workspace-lan.js", "workspace-device.js", "home-local.js", "home-local.css", "product-workspace.css", "product-workspace.js", "product-links.js",
                 "home-desk.css", "home-actions.js", "home-desk.js", "product-media.js", "product-document.js", "product-answer.js", "smart-import.css", "smart-import.js",
                 "delivery-execution.css", "delivery-execution.js", "delivery-trace.js", "delivery-trace.css",
                 "delivery.js", "delivery-portfolio.js", "delivery-portfolio.css", "delivery-guide.js", "delivery-guide.css", "delivery-members.js", "delivery-members.css", "delivery-dispatch.js", "delivery-dispatch.css", "delivery-release.js", "delivery-release.css",  "delivery.css", "delivery-review.js", "delivery-work.js", "delivery-work.css", "delivery-bugs.js", "delivery-bugs.css", "delivery-reports.js", "delivery-reports.css", "runtime-logs.js", "model-settings.js", "model-settings.css", "model-modes.css", "operation-guide.js", "operation-guide.css", "support.js", "support.css", "workbench.js", "workbench.css", "work-report.js", "requirement-pool.js", "execution-trace.js", "execution-trace.css", "platform.js", "platform.css", "app.js", "app.css", "yuque-reader.js", "matrix.js", "matrix.css",
                 "execution-center.js", "execution-center.css", "execution-defect.js", "execution-defect.css",
                 "execution-assets.js", "execution-assets.css", "report-archive.js", "report-archive.css",
                 "execution-reports.js", "execution-reports.css",
                 "enterprise.js", "enterprise.css", "archive-knowledge.js", "archive-knowledge.css", "prd-templates.js", "prd-precheck.js", "prd-precheck.css", "feature-specs.js", "feature-specs.css", "prd-editor.css", "test-plans.js", "case-reviews.js", "testing-governance.css", "bugs.js", "bugs.css", "client-excel.js", "client-excel.css", "step-files.js"):
        ver = int((STATIC / name).stat().st_mtime)
        html = html.replace(f"/static/{name}\"", f"/static/{name}?v={ver}\"")
    return HTMLResponse(html, headers={"Cache-Control": "no-cache, must-revalidate"})
