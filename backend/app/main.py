import json
import logging
import re
from contextlib import asynccontextmanager
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit
from zipfile import ZipFile

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles

from .api import deletions, platform, enterprise, bugs, operations, knowledge, auth, cases, catalog, chat, zentao
from .api import export_templates, delegation, support
from .ai_platform import dispatch
from .config import settings
from .db import Base, SessionLocal, engine, ensure_schema
from .models import Library
from .services.auth import ensure_admin
from .services.cases import rebuild_index
from .services import field_search
from .services.modules import backfill_case_hierarchy, seed_default_tree
from .services.llm import chat_client, embed_info, embedding_enabled
from .services.search_index import index

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
STATIC = Path(__file__).resolve().parent.parent.parent / "frontend"


@asynccontextmanager
async def lifespan(_: FastAPI):
    Base.metadata.create_all(engine)
    ensure_schema()
    field_search.install(engine)
    db = SessionLocal()
    try:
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
    dispatch.pump()
    yield


app = FastAPI(title="KASI ONE · AI NATIVE WORKSPACE", version="1.2.0", lifespan=lifespan)
for r in (deletions.router, platform.router, enterprise.router, bugs.router, operations.router, auth.router, catalog.router, knowledge.router, cases.router, chat.router, zentao.router):
    app.include_router(r)
app.include_router(export_templates.router)
app.include_router(delegation.router)
app.include_router(support.router)


@app.get("/healthz")
def healthz():
    return {"ok": True, "database": "postgresql" if settings.DATABASE_URL.startswith("postgres") else "sqlite",
            "index": index.stats(), "chat_model": chat_client() is not None,
            "embedding": embedding_enabled(), "embed": embed_info()}


@app.middleware("http")
async def no_stale_frontend(request, call_next):
    """前端自有文件每次重新校验，避免升级后浏览器缓存旧 app.js/app.css 导致按钮失效、列错位。"""
    resp = await call_next(request)
    p = request.scope["path"]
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


app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
def home():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    for name in ("support.js", "support.css", "workbench.js", "workbench.css", "work-report.js", "requirement-pool.js", "platform.js", "platform.css", "app.js", "app.css", "yuque-reader.js", "matrix.js", "matrix.css",
                 "enterprise.js", "enterprise.css", "bugs.js", "bugs.css", "client-excel.js", "client-excel.css", "step-files.js"):
        ver = int((STATIC / name).stat().st_mtime)
        html = html.replace(f"/static/{name}\"", f"/static/{name}?v={ver}\"")
    return HTMLResponse(html, headers={"Cache-Control": "no-cache, must-revalidate"})
