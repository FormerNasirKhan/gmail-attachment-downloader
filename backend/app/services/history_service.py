from __future__ import annotations

import csv
import io

from sqlalchemy import func, or_, select

from app import database as db
from app.errors import AppError
from app.models.models import (FAILED, OK, PENDING, SKIPPED, Attachment, DownloadHistory as DH, DownloadSession,
                               Email, GmailAccount, ScanSession)

COLUMNS = ["id", "session_id", "timestamp", "sender_name", "sender_email", "subject", "filename", "extension",
           "size", "dest_path", "status", "is_duplicate", "duplicate_of", "error", "retry_count", "retry_status"]


def row_dict(r: DH) -> dict:
    return {c: getattr(r, c) for c in COLUMNS}


def _filtered(f: dict):
    q = select(DH)
    if f.get("session_id"):
        q = q.where(DH.session_id == f["session_id"])
    if f.get("status"):
        q = q.where(DH.status == f["status"])
    if f.get("sender"):
        q = q.where(DH.sender_email == f["sender"].lower())
    if f.get("ext"):
        q = q.where(DH.extension == f["ext"].lower().lstrip("."))
    if f.get("q"):
        like = "%" + f["q"].replace("%", r"\%").replace("_", r"\_") + "%"
        q = q.where(or_(*(c.ilike(like, escape="\\") for c in
                          (DH.filename, DH.subject, DH.sender_email, DH.sender_name))))
    return q


def list_history(f: dict, page: int = 1, size: int = 50) -> dict:
    with db.session_scope() as s:
        q = _filtered(f)
        total = s.scalar(select(func.count()).select_from(q.subquery()))
        rows = s.scalars(q.order_by(DH.id.desc()).offset((page - 1) * size).limit(size)).all()
        senders = [r for r in s.scalars(select(DH.sender_email).distinct().order_by(DH.sender_email))]
        exts = [r for r in s.scalars(select(DH.extension).distinct().order_by(DH.extension))]
        return {"total": total, "items": [row_dict(r) for r in rows], "page": page, "size": size,
                "senders": senders, "extensions": exts}


def list_sessions() -> list[dict]:
    with db.session_scope() as s:
        out = []
        for sess in s.scalars(select(DownloadSession).order_by(DownloadSession.id.desc()).limit(100)):
            counts = dict(s.execute(select(DH.status, func.count()).where(DH.session_id == sess.id)
                                    .group_by(DH.status)).all())
            out.append({"id": sess.id, "status": sess.status, "created_at": sess.created_at,
                        "finished_at": sess.finished_at, "dest_dir": sess.dest_dir, "total": sess.total,
                        "downloaded": counts.get(OK, 0), "skipped": counts.get(SKIPPED, 0),
                        "failed": counts.get(FAILED, 0), "pending": counts.get(PENDING, 0)})
        return out


def error_report(session_id: int | None = None) -> list[dict]:
    with db.session_scope() as s:
        q = select(DH).where(DH.status == FAILED)
        if session_id:
            q = q.where(DH.session_id == session_id)
        return [{"failed_filename": r.filename, "sender_email": r.sender_email, "subject": r.subject,
                 "failure_reason": r.error, "timestamp": r.timestamp, "retry_status": r.retry_status or "Not retried",
                 "id": r.id, "session_id": r.session_id} for r in s.scalars(q.order_by(DH.id.desc()))]


def _safe_cell(v):
    v = "" if v is None else str(v)
    return "'" + v if v[:1] in ("=", "+", "-", "@", "\t", "\r") else v  # CSV-injection guard


def export_csv(f: dict) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(COLUMNS)
    with db.session_scope() as s:
        for r in s.scalars(_filtered(f).order_by(DH.id)):
            w.writerow([_safe_cell(v) for v in row_dict(r).values()])
    return buf.getvalue()


def queue_retry(session_id: int | None = None, history_id: int | None = None) -> int:
    """Put failed rows back to Pending. Returns the session id to restart."""
    with db.session_scope() as s:
        q = select(DH).where(DH.status == FAILED)
        if history_id:
            q = q.where(DH.id == history_id)
        elif session_id:
            q = q.where(DH.session_id == session_id)
        rows = s.scalars(q).all()
        if not rows:
            raise AppError("There are no failed downloads to retry.")
        if len({r.session_id for r in rows}) > 1:
            raise AppError("Retry one session at a time.")
        for r in rows:
            r.status, r.retry_count, r.retry_status = PENDING, r.retry_count + 1, "Retry queued"
        sess = s.get(DownloadSession, rows[0].session_id)
        sess.status, sess.finished_at = "paused", None
        return sess.id


def dashboard() -> dict:
    with db.session_scope() as s:
        acct = s.scalar(select(GmailAccount).order_by(GmailAccount.id.desc()).limit(1))
        scan = s.scalar(select(ScanSession).order_by(ScanSession.id.desc()).limit(1))
        counts = dict(s.execute(select(DH.status, func.count()).group_by(DH.status)).all())
        return {"account": acct.email if acct else None,
                "emails_scanned": scan.scanned if scan else 0,
                "attachments_found": scan.attachments_found if scan else 0,
                "downloaded": counts.get(OK, 0), "duplicates_skipped": counts.get(SKIPPED, 0),
                "failed": counts.get(FAILED, 0), "pending": counts.get(PENDING, 0)}
