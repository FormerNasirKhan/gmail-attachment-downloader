from __future__ import annotations

import hashlib
from pathlib import Path

from sqlalchemy import func, select

from app.models.models import OK, SKIPPED, DownloadHistory as DH


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def find_duplicate(session, sha: str):
    """An earlier successful download with identical content whose file still exists."""
    for row in session.scalars(select(DH).where(DH.sha256 == sha, DH.status == OK).order_by(DH.id)):
        if row.dest_path and Path(row.dest_path).exists():
            return row
    return None


def duplicate_stats(session, limit: int = 50) -> dict:
    total = session.scalar(select(func.count()).select_from(DH).where(DH.status == SKIPPED)) or 0
    rows = session.scalars(select(DH).where(DH.status == SKIPPED).order_by(DH.id.desc()).limit(limit)).all()
    return {"total_duplicates": total, "files_skipped": total,
            "items": [{"filename": r.filename, "sender_email": r.sender_email,
                       "original_location": r.duplicate_of} for r in rows]}
