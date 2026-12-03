"""Inbox scanning: paginated listing, parallel message reads, metadata persisted to SQLite."""
from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import func, select

from app import database as db
from app.errors import AppError, AuthError, friendly_error
from app.models.models import Attachment, Email, ScanSession, utcnow
from app.services.attachment_service import parse_message
from app.utils.files import category_of

logger = logging.getLogger("gad")


def build_gmail_query(text: str = "", field: str = "all") -> str:
    """Always restricted to Inbox + attachments. User text is grouped so it cannot widen the scope."""
    base = "in:inbox has:attachment"
    text = (text or "").replace("(", " ").replace(")", " ").strip()
    if not text:
        return base
    if field == "subject":
        return f"{base} subject:({text})"
    if field == "sender":
        return f"{base} from:({text})"
    return f"{base} ({text})"


def scan_to_dict(scan: ScanSession | None) -> dict:
    if scan is None:
        return {"scan_id": None, "status": "idle"}
    return {"scan_id": scan.id, "status": scan.status, "phase": scan.phase, "query": scan.query,
            "search_text": scan.search_text, "search_field": scan.search_field,
            "total": scan.total_emails, "scanned": scan.scanned,
            "remaining": max(scan.total_emails - scan.scanned, 0),
            "emails_with_attachments": scan.emails_with_attachments,
            "attachments_found": scan.attachments_found, "errors": scan.errors, "error": scan.error,
            "started_at": scan.started_at, "finished_at": scan.finished_at}


def latest_scan() -> dict:
    with db.session_scope() as s:
        return scan_to_dict(s.scalar(select(ScanSession).order_by(ScanSession.id.desc()).limit(1)))


def scan_summary(scan_id: int) -> dict:
    with db.session_scope() as s:
        scan = s.get(ScanSession, scan_id)
        if not scan:
            raise AppError("Scan not found.", 404)
        rows = s.execute(
            select(Attachment.extension, Attachment.is_inline, func.count())
            .join(Email, Attachment.email_id == Email.id).where(Email.scan_id == scan_id)
            .group_by(Attachment.extension, Attachment.is_inline)).all()
        senders = s.scalar(select(func.count(func.distinct(Email.sender_email))).where(Email.scan_id == scan_id))
    by_ext, by_cat, inline = {}, {}, 0
    for ext, is_inline, n in rows:
        if is_inline:
            inline += n
            continue
        by_ext[ext or "(none)"] = by_ext.get(ext or "(none)", 0) + n
        by_cat[category_of(ext)] = by_cat.get(category_of(ext), 0) + n
    return {**scan_to_dict(scan), "inline_attachments": inline, "by_extension": by_ext,
            "by_category": by_cat, "senders": senders or 0}


class ScanManager:
    def __init__(self, gmail_provider, page_size: int = 500, workers: int = 4, chunk: int = 50):
        self._gmail_provider = gmail_provider
        self.page_size, self.workers, self.chunk = page_size, workers, chunk
        self._thread: threading.Thread | None = None
        self._cancel = threading.Event()
        self._lock = threading.Lock()

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self, text: str = "", field: str = "all") -> int:
        with self._lock:
            if self.running:
                raise AppError("A scan is already running.", 409)
            self._gmail_provider()  # fail fast on auth problems (raises AuthError if not connected)
            query = build_gmail_query(text, field)
            with db.session_scope() as s:
                scan = ScanSession(query=query, search_text=text or "", search_field=field)
                s.add(scan)
                s.flush()
                scan_id = scan.id
            self._cancel.clear()
            self._thread = threading.Thread(target=self._run, args=(scan_id, query), daemon=True, name="scan-worker")
            self._thread.start()
            return scan_id

    def cancel(self):
        self._cancel.set()

    def wait(self, timeout: float = 30):
        if self._thread:
            self._thread.join(timeout)

    def _update(self, scan_id: int, **fields):
        with db.session_scope() as s:
            scan = s.get(ScanSession, scan_id)
            for k, v in fields.items():
                setattr(scan, k, v)

    def _run(self, scan_id: int, query: str):
        try:
            gmail = self._gmail_provider()
            ids, token = [], None
            while True:  # Gmail pagination: follow nextPageToken until exhausted
                page, token = gmail.list_message_ids(query, token, self.page_size)
                ids.extend(page)
                self._update(scan_id, total_emails=len(ids))
                if not token or self._cancel.is_set():
                    break
            self._update(scan_id, phase="scanning", total_emails=len(ids))

            def fetch(mid):
                try:
                    return mid, "ok", parse_message(gmail.get_message(mid))
                except Exception as exc:  # reported per message, never silently dropped
                    return mid, "err", exc

            scanned = with_att = n_att = errors = 0
            with ThreadPoolExecutor(max_workers=self.workers) as ex:
                for i in range(0, len(ids), self.chunk):
                    if self._cancel.is_set():
                        break
                    results = list(ex.map(fetch, ids[i:i + self.chunk]))
                    for _, kind, val in results:
                        if kind == "err" and isinstance(val, AuthError):
                            raise val
                    with db.session_scope() as s:
                        for mid, kind, val in results:
                            scanned += 1
                            if kind == "err":
                                errors += 1
                                logger.warning("Could not read message %s: %s", mid, type(val).__name__)
                                continue
                            if "INBOX" not in val.labels or not val.attachments:
                                continue  # never keep anything outside the Inbox
                            em = Email(scan_id=scan_id, gmail_message_id=val.message_id,
                                       sender_name=val.sender_name, sender_email=val.sender_email,
                                       subject=val.subject, received_at=val.received_at)
                            s.add(em)
                            s.flush()
                            for a in val.attachments:
                                s.add(Attachment(email_id=em.id, part_id=a.part_id, attachment_id=a.attachment_id,
                                                 filename=a.filename, extension=a.extension, mime_type=a.mime_type,
                                                 size=a.size, is_inline=a.is_inline))
                            with_att += 1
                            n_att += len(val.attachments)
                    self._update(scan_id, scanned=scanned, emails_with_attachments=with_att,
                                 attachments_found=n_att, errors=errors)
            self._update(scan_id, status="cancelled" if self._cancel.is_set() else "completed",
                         phase="done", finished_at=utcnow())
        except Exception as exc:
            logger.exception("Scan failed")
            self._update(scan_id, status="failed", finished_at=utcnow(), error=friendly_error(exc))


def list_scan_emails(scan_id: int, extensions=None, include_inline=False, page: int = 1, size: int = 50) -> dict:
    with db.session_scope() as s:
        q = (select(Email, Attachment).join(Attachment, Attachment.email_id == Email.id)
             .where(Email.scan_id == scan_id))
        if extensions is not None:
            q = q.where(Attachment.extension.in_(list(extensions)))
        if not include_inline:
            q = q.where(Attachment.is_inline.is_(False))
        rows = s.execute(q.order_by(Email.received_at.desc(), Attachment.id)).all()
    grouped: dict[int, dict] = {}
    for em, att in rows:
        g = grouped.setdefault(em.id, {"id": em.id, "sender_name": em.sender_name, "sender_email": em.sender_email,
                                       "subject": em.subject, "received_at": em.received_at, "attachments": []})
        g["attachments"].append({"filename": att.filename, "extension": att.extension, "size": att.size,
                                 "mime_type": att.mime_type, "inline": att.is_inline})
    emails = list(grouped.values())
    return {"total_emails": len(emails), "total_attachments": len(rows),
            "items": emails[(page - 1) * size: page * size], "page": page, "size": size}


def preview_download(scan_id: int, extensions, include_inline: bool) -> dict:
    with db.session_scope() as s:
        q = (select(func.count(Attachment.id), func.coalesce(func.sum(Attachment.size), 0),
                    func.count(func.distinct(Email.id)), func.count(func.distinct(Email.sender_email)))
             .join(Email, Attachment.email_id == Email.id)
             .where(Email.scan_id == scan_id, Attachment.extension.in_(list(extensions))))
        if not include_inline:
            q = q.where(Attachment.is_inline.is_(False))
        n, size, emails, senders = s.execute(q).one()
    return {"attachments": n, "bytes": int(size), "emails": emails, "senders": senders}
