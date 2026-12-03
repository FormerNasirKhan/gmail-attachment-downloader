from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from urllib.parse import quote

from fastapi import APIRouter, Query, Request
from fastapi.responses import RedirectResponse, Response, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from app import config, database as db, state
from app.errors import AppError, AuthError, friendly_error
from app.models.models import GmailAccount, utcnow
from app.services import email_scanner as scanner, history_service as history
from app.services.duplicate_service import duplicate_stats
from app.services.settings_service import get_settings, save_settings
from app.utils.files import FILE_TYPES, free_space, normalize_extensions, validate_destination

router = APIRouter(prefix="/api")


# ---------------------------------------------------------------- auth
@router.get("/auth/status")
def auth_status():
    out = {"has_client_secrets": state.oauth.has_client_secrets(), "credentials_path": str(state.oauth.credentials_file),
           "connected": False, "email": None, "message": None}
    if state.oauth.has_token():
        try:
            state.oauth.load_credentials()
            with db.session_scope() as s:
                acct = s.scalar(select(GmailAccount).order_by(GmailAccount.id.desc()).limit(1))
            out.update(connected=True, email=acct.email if acct else None)
        except AuthError as e:
            out["message"] = e.message
    return out


@router.post("/auth/login")
def auth_login():
    return {"auth_url": state.oauth.start_login(f"http://127.0.0.1:{config.PORT}/api/auth/callback")}


@router.get("/auth/callback")
def auth_callback(state_: str = Query("", alias="state"), code: str = "", error: str = ""):
    def back(msg_key, msg):
        return RedirectResponse(f"/#/connect?{msg_key}={quote(msg)}", status_code=302)
    if error:
        return back("error", "Authorization was cancelled or denied. No access was granted." if error == "access_denied"
                    else "Google reported an error during sign-in.")
    try:
        state.oauth.finish_login(state_, code)
        email = state.gmail.profile()["emailAddress"]
    except AppError as e:
        return back("error", e.message)
    except Exception as e:
        return back("error", friendly_error(e))
    with db.session_scope() as s:
        if not s.scalar(select(GmailAccount).where(GmailAccount.email == email)):
            s.add(GmailAccount(email=email, connected_at=utcnow()))
    return back("ok", f"Connected {email}")


@router.post("/auth/disconnect")
def auth_disconnect():
    state.oauth.disconnect()
    with db.session_scope() as s:
        for a in s.scalars(select(GmailAccount)):
            s.delete(a)
    return {"ok": True}


# ---------------------------------------------------------------- scanning
class ScanRequest(BaseModel):
    text: str = Field("", max_length=300)
    field: str = Field("all", pattern="^(all|subject|sender)$")


@router.post("/scans")
def start_scan(req: ScanRequest):
    return {"scan_id": state.scans.start(req.text, req.field)}


@router.post("/scans/cancel")
def cancel_scan():
    state.scans.cancel()
    return {"ok": True}


@router.get("/scans/latest")
def latest_scan():
    return scanner.latest_scan()


@router.get("/scans/{scan_id}/summary")
def scan_summary(scan_id: int):
    return scanner.scan_summary(scan_id)


@router.get("/scans/{scan_id}/emails")
def scan_emails(scan_id: int, ext: str = "", include_inline: bool = False, page: int = 1, size: int = 50):
    exts = normalize_extensions(ext.split(",")) if ext else None
    return scanner.list_scan_emails(scan_id, exts, include_inline, max(page, 1), min(max(size, 1), 200))


class PreviewRequest(BaseModel):
    extensions: list[str]
    include_inline: bool = False


@router.post("/scans/{scan_id}/preview")
def scan_preview(scan_id: int, req: PreviewRequest):
    return scanner.preview_download(scan_id, normalize_extensions(req.extensions), req.include_inline)


# ---------------------------------------------------------------- downloads
class StartDownload(BaseModel):
    scan_id: int
    extensions: list[str] | None = None
    include_inline: bool | None = None
    download_dir: str | None = None


@router.post("/downloads/start")
def start_download(req: StartDownload):
    st = get_settings()
    if state.downloads.alive:
        raise AppError("A download is already in progress.", 409)
    state.downloads._gmail_provider()  # fail early (401) if Gmail is not connected, before creating a session
    sid = state.downloads.create_session(
        req.scan_id, extensions=req.extensions if req.extensions is not None else st["extensions"],
        include_inline=st["include_inline"] if req.include_inline is None else req.include_inline,
        dest_dir=req.download_dir or st["download_dir"], organize_by_sender=st["organize_by_sender"],
        detect_duplicates=st["detect_duplicates"], validate_content=st["validate_content"],
        concurrency=st["max_concurrent"])
    state.downloads.start(sid)
    return {"session_id": sid}


@router.post("/downloads/pause")
def pause_download():
    state.downloads.pause()
    return {"ok": True}


class ResumeRequest(BaseModel):
    session_id: int | None = None


@router.post("/downloads/resume")
def resume_download(req: ResumeRequest | None = None):
    state.downloads.resume(req.session_id if req else None)
    return {"ok": True}


@router.post("/downloads/cancel")
def cancel_download(req: ResumeRequest | None = None):
    state.downloads.cancel(req.session_id if req else None)
    return {"ok": True}


@router.get("/downloads/current")
def current_download():
    return state.downloads.snapshot()


@router.post("/downloads/{session_id}/retry-failed")
def retry_session(session_id: int):
    sid = history.queue_retry(session_id=session_id)
    state.downloads.start(sid)
    return {"session_id": sid}


@router.post("/history/{history_id}/retry")
def retry_one(history_id: int):
    sid = history.queue_retry(history_id=history_id)
    state.downloads.start(sid)
    return {"session_id": sid}


# ---------------------------------------------------------------- history & reports
@router.get("/history")
def get_history(q: str = "", sender: str = "", ext: str = "", status: str = "", session_id: int | None = None,
                page: int = 1, size: int = 50):
    return history.list_history({"q": q, "sender": sender, "ext": ext, "status": status, "session_id": session_id},
                                max(page, 1), min(max(size, 1), 200))


@router.get("/history/export.csv")
def export_history(q: str = "", sender: str = "", ext: str = "", status: str = "", session_id: int | None = None):
    body = history.export_csv({"q": q, "sender": sender, "ext": ext, "status": status, "session_id": session_id})
    return Response(body, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="download_history.csv"'})


@router.get("/sessions")
def sessions():
    return history.list_sessions()


@router.get("/errors")
def errors(session_id: int | None = None):
    return history.error_report(session_id)


@router.get("/duplicates")
def duplicates():
    with db.session_scope() as s:
        return duplicate_stats(s)


@router.get("/dashboard")
def dashboard():
    return history.dashboard()


# ---------------------------------------------------------------- settings & folders
@router.get("/file-types")
def file_types():
    return FILE_TYPES


@router.get("/settings")
def settings():
    return get_settings()


@router.put("/settings")
def update_settings(patch: dict):
    from pydantic import ValidationError
    try:
        return save_settings(patch)
    except ValidationError as e:
        raise AppError("Invalid setting: " + "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()), 422)


class FolderRequest(BaseModel):
    path: str


@router.post("/folder/validate")
def folder_validate(req: FolderRequest):
    p = validate_destination(req.path)
    return {"path": str(p), "free_bytes": free_space(p)}


@router.post("/folder/pick")
def folder_pick():
    """Open the native Windows folder dialog on the machine running the backend (this one)."""
    code = ("import tkinter as tk\nfrom tkinter import filedialog\nr=tk.Tk()\nr.withdraw()\n"
            "r.attributes('-topmost',True)\nprint(filedialog.askdirectory(title='Choose download folder') or '')")
    try:
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=600)
    except subprocess.TimeoutExpired:
        raise AppError("The folder dialog timed out.")
    if out.returncode != 0:
        raise AppError("The folder dialog is unavailable. Type the folder path manually instead.")
    return {"path": out.stdout.strip().replace("/", "\\") if sys.platform == "win32" else out.stdout.strip()}


# ---------------------------------------------------------------- live updates (SSE)
def _snapshot() -> dict:
    return {"scan": scanner.latest_scan(), "download": state.downloads.snapshot()}


@router.get("/events")
async def events(request: Request):
    async def gen():
        last = None
        while not await request.is_disconnected():
            payload = json.dumps(await asyncio.to_thread(_snapshot), default=str)
            yield f"data: {payload}\n\n" if payload != last else ": keepalive\n\n"
            last = payload
            await asyncio.sleep(0.7)
    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
