"""Bulk download engine: controlled concurrency, pause/resume/cancel, persisted state."""
from __future__ import annotations

import errno
import json
import logging
import os
import threading
import time
import uuid
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path

from sqlalchemy import func, select

from app import database as db
from app.errors import AppError, AuthError, InvalidAttachment, friendly_error
from app.models.models import (FAILED, OK, PENDING, SKIPPED, Attachment, DownloadHistory as DH,
                               DownloadSession, Email, ScanSession, utcnow)
from app.services.attachment_service import download_attachment_bytes
from app.services.duplicate_service import find_duplicate, sha256_bytes
from app.utils.files import (content_matches_extension, free_space, normalize_extensions,
                             plan_destination, validate_destination)

logger = logging.getLogger("gad")
MIN_FREE_MARGIN = 10 * 1024 * 1024


class DownloadManager:
    def __init__(self, gmail_provider):
        self._gmail_provider = gmail_provider
        self._lock = threading.RLock()
        self._file_lock = threading.Lock()  # serialises dedupe-check + write so races can't duplicate files
        self._thread: threading.Thread | None = None
        self._run_evt = threading.Event()   # set = running, cleared = paused
        self._run_evt.set()
        self._cancel_evt = threading.Event()
        self._session_id: int | None = None
        self._current: dict[int, tuple[str, str]] = {}
        self._reset_metrics()

    def _reset_metrics(self):
        self._t0, self._bytes, self._done_run = time.monotonic(), 0, 0

    @property
    def alive(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    # ------------------------------------------------------------------ sessions
    def create_session(self, scan_id: int, *, extensions, include_inline: bool, dest_dir: str,
                       organize_by_sender: bool = True, detect_duplicates: bool = True,
                       validate_content: bool = True, concurrency: int = 3) -> int:
        exts = normalize_extensions(extensions)
        if not exts:
            raise AppError("Select at least one file type to download.")
        dest = validate_destination(dest_dir)
        with db.session_scope() as s:
            if not s.get(ScanSession, scan_id):
                raise AppError("Scan not found. Run a scan first.", 404)
            q = (select(Attachment, Email).join(Email, Attachment.email_id == Email.id)
                 .where(Email.scan_id == scan_id, Attachment.extension.in_(exts)))
            if not include_inline:
                q = q.where(Attachment.is_inline.is_(False))
            rows = s.execute(q.order_by(Attachment.id)).all()
            if not rows:
                raise AppError("No scanned attachments match the selected file types.")
            sess = DownloadSession(scan_id=scan_id, dest_dir=str(dest), extensions=json.dumps(exts),
                                   include_inline=include_inline, organize_by_sender=organize_by_sender,
                                   detect_duplicates=detect_duplicates, validate_content=validate_content,
                                   concurrency=max(1, min(8, concurrency)), total=len(rows))
            s.add(sess)
            s.flush()
            for att, em in rows:
                s.add(DH(session_id=sess.id, attachment_id=att.id, sender_name=em.sender_name,
                         sender_email=em.sender_email, subject=em.subject, filename=att.filename,
                         extension=att.extension, size=att.size, status=PENDING))
            return sess.id

    def _count(self, s, sid: int, status: str) -> int:
        return s.scalar(select(func.count()).select_from(DH).where(DH.session_id == sid, DH.status == status)) or 0

    def _set_status(self, sid: int, status: str, error: str | None = None, finished: bool = False):
        with db.session_scope() as s:
            sess = s.get(DownloadSession, sid)
            sess.status = status
            if error is not None or status in ("running", "paused"):
                sess.error = error
            if finished:
                sess.finished_at = utcnow()

    def start(self, session_id: int):
        with self._lock:
            if self.alive:
                raise AppError("A download is already in progress.", 409)
            with db.session_scope() as s:
                if not s.get(DownloadSession, session_id):
                    raise AppError("Download session not found.", 404)
                if self._count(s, session_id, PENDING) == 0:
                    raise AppError("Nothing left to download in this session.")
            self._session_id = session_id
            self._cancel_evt.clear()
            self._run_evt.set()
            self._reset_metrics()
            self._thread = threading.Thread(target=self._run, args=(session_id,), daemon=True, name="download-worker")
            self._thread.start()

    def pause(self):
        with self._lock:
            if not self.alive:
                raise AppError("No download is running.")
            self._run_evt.clear()  # stop scheduling new files; in-flight ones finish safely
            self._set_status(self._session_id, "paused")

    def resume(self, session_id: int | None = None):
        with self._lock:
            if self.alive:
                if self._run_evt.is_set():
                    raise AppError("The download is already running.")
                self._reset_metrics()
                self._run_evt.set()
                self._set_status(self._session_id, "running")
                return
            if session_id is None:
                with db.session_scope() as s:
                    session_id = s.scalar(select(DownloadSession.id).where(DownloadSession.status == "paused")
                                          .order_by(DownloadSession.id.desc()).limit(1))
            if session_id is None:
                raise AppError("There is no paused download to resume.")
            self.start(session_id)

    def cancel(self, session_id: int | None = None):
        with self._lock:
            if self.alive:
                self._cancel_evt.set()
                self._run_evt.set()
                return
            with db.session_scope() as s:
                q = select(DownloadSession).where(DownloadSession.status.in_(("running", "paused", "created")))
                if session_id:
                    q = q.where(DownloadSession.id == session_id)
                for sess in s.scalars(q):
                    sess.status, sess.finished_at = "cancelled", utcnow()

    def wait_idle(self, timeout: float = 30):
        t = self._thread
        if t:
            t.join(timeout)

    def recover_sessions(self, auto_recover: bool = True):
        """After a restart nothing is running: interrupted sessions become 'paused' (resumable) or 'cancelled'."""
        with db.session_scope() as s:
            for sess in s.scalars(select(DownloadSession).where(DownloadSession.status == "running")):
                if auto_recover:
                    sess.status, sess.error = "paused", "Interrupted by an application restart. Click Resume to continue."
                else:
                    sess.status, sess.finished_at = "cancelled", utcnow()
            for scan in s.scalars(select(ScanSession).where(ScanSession.status == "running")):
                scan.status, scan.error = "interrupted", "Scan interrupted by an application restart."

    # ------------------------------------------------------------------ worker
    def _claim_next(self, sid: int, exclude: set[int]):
        with db.session_scope() as s:
            q = select(DH.id).where(DH.session_id == sid, DH.status == PENDING)
            if exclude:
                q = q.where(DH.id.notin_(exclude))
            return s.scalar(q.order_by(DH.id).limit(1))

    def _run(self, sid: int):
        ex = None
        try:
            with db.session_scope() as s:
                sess = s.get(DownloadSession, sid)
                sess.status, sess.error = "running", None
                sess.started_at = sess.started_at or utcnow()
                cfg = dict(dest=Path(sess.dest_dir), organize=sess.organize_by_sender, dedupe=sess.detect_duplicates,
                           validate=sess.validate_content, n=sess.concurrency)
            ex = ThreadPoolExecutor(max_workers=cfg["n"])
            inflight: dict = {}
            while True:
                cancelled = self._cancel_evt.is_set()
                while not cancelled and self._run_evt.is_set() and len(inflight) < cfg["n"]:
                    hid = self._claim_next(sid, set(inflight.values()))
                    if hid is None:
                        break
                    inflight[ex.submit(self._process, hid, cfg)] = hid
                if inflight:
                    done, _ = wait(list(inflight), timeout=0.3, return_when=FIRST_COMPLETED)
                    for f in done:
                        inflight.pop(f)
                    continue
                if cancelled:
                    break
                if not self._run_evt.is_set():
                    self._run_evt.wait(0.3)
                    continue
                break
        except Exception as exc:
            logger.exception("Download worker crashed")
            self._set_status(sid, "failed", friendly_error(exc), finished=True)
            return
        finally:
            if ex:
                ex.shutdown(wait=True)
        with db.session_scope() as s:
            sess = s.get(DownloadSession, sid)
            sess.downloaded, sess.skipped, sess.failed = (self._count(s, sid, OK), self._count(s, sid, SKIPPED),
                                                          self._count(s, sid, FAILED))
            pending = self._count(s, sid, PENDING)
            if self._cancel_evt.is_set():
                sess.status, sess.finished_at = "cancelled", utcnow()
            elif pending:
                sess.status = "paused"  # e.g. stopped by an authorization problem
            else:
                sess.status, sess.finished_at, sess.error = "completed", utcnow(), None

    def _process(self, hid: int, cfg: dict):
        with db.session_scope() as s:
            row = s.get(DH, hid)
            att = s.get(Attachment, row.attachment_id)
            em = s.get(Email, att.email_id)
            info = dict(msg=em.gmail_message_id, part=att.part_id, att=att.attachment_id, filename=att.filename,
                        ext=att.extension, sender=em.sender_email, name=em.sender_name, retry=row.retry_count)
        self._current[hid] = (info["sender"], info["filename"])
        try:
            data = download_attachment_bytes(self._gmail_provider(), info["msg"], info["part"], info["att"])
            with self._file_lock:
                self._finalize(hid, info, data, cfg)
            with self._lock:
                self._bytes += len(data)
                self._done_run += 1
        except AuthError as e:  # not the file's fault: keep it Pending and pause everything
            logger.warning("Authorization problem during download: %s", e.message)
            self._run_evt.clear()
            with db.session_scope() as s:
                sid = s.get(DH, hid).session_id
            self._set_status(sid, "paused", e.message)
        except Exception as e:
            logger.exception("Download failed for %s", info["filename"])
            self._mark_failed(hid, friendly_error(e), info["retry"])
            with self._lock:
                self._done_run += 1
        finally:
            self._current.pop(hid, None)

    def _mark_failed(self, hid: int, message: str, retry: int):
        with db.session_scope() as s:
            row = s.get(DH, hid)
            row.status, row.error, row.timestamp = FAILED, message, utcnow()
            if retry:
                row.retry_status = "Retried - failed"

    def _finalize(self, hid: int, info: dict, data: bytes, cfg: dict):
        if not data:
            raise InvalidAttachment("The attachment is empty (0 bytes).")
        if cfg["validate"] and not content_matches_extension(info["ext"], data):
            raise InvalidAttachment(f"File content does not look like a real .{info['ext']} file; skipped for safety.")
        sha = sha256_bytes(data)
        with db.session_scope() as s:
            row = s.get(DH, hid)
            row.sha256, row.size, row.timestamp = sha, len(data), utcnow()
            row.error = None
            if info["retry"]:
                row.retry_status = "Retried - succeeded"
            dup = find_duplicate(s, sha) if cfg["dedupe"] else None
            if dup:
                row.status, row.is_duplicate, row.duplicate_of = SKIPPED, True, dup.dest_path
                return
            directory, target = plan_destination(cfg["dest"], info["sender"], info["filename"], cfg["organize"])
            directory.mkdir(parents=True, exist_ok=True)
            if free_space(directory) < len(data) + MIN_FREE_MARGIN:
                raise OSError(errno.ENOSPC, "No space left on device")
            tmp = directory / f".{uuid.uuid4().hex}.part"
            try:
                tmp.write_bytes(data)
                os.replace(tmp, target)  # target is unique, so nothing is ever overwritten
            finally:
                tmp.unlink(missing_ok=True)
            row.status, row.dest_path = OK, str(target)

    # ------------------------------------------------------------------ state
    def snapshot(self, session_id: int | None = None) -> dict:
        sid = session_id or self._session_id
        with db.session_scope() as s:
            sess = s.get(DownloadSession, sid) if sid else s.scalar(
                select(DownloadSession).order_by(DownloadSession.id.desc()).limit(1))
            if not sess:
                return {"session_id": None, "status": "idle"}
            counts = dict(s.execute(select(DH.status, func.count()).where(DH.session_id == sess.id)
                                    .group_by(DH.status)).all())
            data = dict(session_id=sess.id, status=sess.status, total=sess.total, dest_dir=sess.dest_dir,
                        error=sess.error, extensions=json.loads(sess.extensions), scan_id=sess.scan_id)
        ok, sk, fl, pend = (counts.get(k, 0) for k in (OK, SKIPPED, FAILED, PENDING))
        processed = ok + sk + fl
        cur = list(self._current.values())
        elapsed = max(time.monotonic() - self._t0, 1e-6)
        running = self.alive and self._run_evt.is_set() and data["status"] == "running"
        with self._lock:
            speed = self._bytes / elapsed if running else 0
            eta = pend / (self._done_run / elapsed) if running and self._done_run else None
        data.update(downloaded=ok, skipped=sk, failed=fl, remaining=pend,
                    percent=round(100 * processed / sess.total, 1) if sess.total else 0,
                    current_sender=cur[0][0] if cur else None, current_file=cur[0][1] if cur else None,
                    current_files=[c[1] for c in cur], speed_bps=round(speed),
                    eta_seconds=round(eta) if eta is not None else None, active=self.alive,
                    pausing=bool(self.alive and not self._run_evt.is_set() and cur))
        return data
