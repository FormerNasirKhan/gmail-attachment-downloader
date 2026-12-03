"""FastAPI app. Local-only: loopback host check + per-run secret token on every API call."""
from __future__ import annotations

import logging
import logging.handlers
import secrets
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app import config, database as db, state
from app.api.routes import router
from app.errors import AppError
from app.services.settings_service import get_settings

APP_TOKEN = secrets.token_urlsafe(32)  # embedded in the page we serve; other websites can't read it
ALLOWED_HOSTS = {"127.0.0.1", "localhost"}
PUBLIC_API = {"/api/auth/callback"}  # Google redirects the browser here; protected by OAuth `state`
logger = logging.getLogger("gad")


def setup_logging():
    if logger.handlers:
        return
    logger.setLevel(logging.INFO)
    h = logging.handlers.RotatingFileHandler(config.LOG_FILE, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(threadName)s %(message)s"))
    logger.addHandler(h)


@asynccontextmanager
async def lifespan(_: FastAPI):
    setup_logging()
    if db.engine is None:
        db.init_db()
    state.downloads.recover_sessions(get_settings()["auto_recover"])
    yield


app = FastAPI(title="Gmail Bulk Attachment Downloader", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def local_guard(request: Request, call_next):
    host = request.headers.get("host", "").rsplit(":", 1)[0].strip("[]").lower()
    if host not in ALLOWED_HOSTS:  # blocks DNS-rebinding
        return JSONResponse({"detail": "Forbidden host"}, 403)
    path = request.url.path
    if path.startswith("/api/") and path not in PUBLIC_API:
        token = request.headers.get("x-app-token") or request.query_params.get("token") or ""
        if not secrets.compare_digest(token, APP_TOKEN):
            return JSONResponse({"detail": "Missing or invalid app token. Reload the page."}, 403)
        origin = request.headers.get("origin")
        if request.method != "GET" and origin and origin.split("://")[-1].rsplit(":", 1)[0] not in ALLOWED_HOSTS:
            return JSONResponse({"detail": "Cross-origin request blocked"}, 403)
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    return response


@app.exception_handler(AppError)
async def app_error_handler(_, exc: AppError):
    return JSONResponse({"detail": exc.message, "code": exc.code}, exc.status)


@app.exception_handler(Exception)
async def unhandled(_, exc: Exception):
    logger.exception("Unhandled error")
    return JSONResponse({"detail": "Unexpected error. Details were written to the log file."}, 500)


app.include_router(router)
app.mount("/static", StaticFiles(directory=config.FRONTEND_DIR / "static"), name="static")


@app.get("/", response_class=HTMLResponse)
def index():
    html = (config.FRONTEND_DIR / "index.html").read_text(encoding="utf-8").replace("__APP_TOKEN__", APP_TOKEN)
    return HTMLResponse(html, headers={
        "Cache-Control": "no-store",
        "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                                   "connect-src 'self'; frame-ancestors 'none'"})
