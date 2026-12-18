import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from .api import knowledge, auth, cases, catalog, chat, zentao
from .config import settings
from .db import Base, SessionLocal, engine, ensure_schema
from .models import Library
from .services.auth import ensure_admin
from .services.cases import rebuild_index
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
        backfill_case_hierarchy(db)
        rebuild_index(db)
    finally:
        db.close()
    yield


app = FastAPI(title="KasiQA · 卡司测试 Agent 平台", version="1.1.0", lifespan=lifespan)
for r in (auth.router, catalog.router, knowledge.router, cases.router, chat.router, zentao.router):
    app.include_router(r)


@app.get("/healthz")
def healthz():
    return {"ok": True, "database": "postgresql" if settings.DATABASE_URL.startswith("postgres") else "sqlite",
            "index": index.stats(), "chat_model": chat_client() is not None,
            "embedding": embedding_enabled(), "embed": embed_info()}


@app.middleware("http")
async def no_stale_frontend(request, call_next):
    """前端自有文件每次重新校验，避免升级后浏览器缓存旧 app.js/app.css 导致按钮失效、列错位。"""
    resp = await call_next(request)
    p = request.url.path
    if p == "/" or (p.startswith("/static/") and not p.startswith("/static/vendor/")):
        resp.headers["Cache-Control"] = "no-cache, must-revalidate"
    return resp


app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
def home():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    for name in ("app.js", "app.css"):
        ver = int((STATIC / name).stat().st_mtime)
        html = html.replace(f"/static/{name}\"", f"/static/{name}?v={ver}\"")
    return HTMLResponse(html, headers={"Cache-Control": "no-cache, must-revalidate"})
