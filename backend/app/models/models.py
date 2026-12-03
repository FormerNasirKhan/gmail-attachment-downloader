"""SQLAlchemy models. Only metadata is stored - never email bodies or tokens."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

OK, SKIPPED, FAILED, PENDING = "Successfully Downloaded", "Skipped Duplicate", "Failed", "Pending"


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)  # naive UTC everywhere


class Base(DeclarativeBase):
    pass


class GmailAccount(Base):
    __tablename__ = "gmail_accounts"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(320), unique=True)
    connected_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ScanSession(Base):
    __tablename__ = "scan_sessions"
    id: Mapped[int] = mapped_column(primary_key=True)
    query: Mapped[str] = mapped_column(Text)
    search_text: Mapped[str] = mapped_column(Text, default="")
    search_field: Mapped[str] = mapped_column(String(20), default="all")
    status: Mapped[str] = mapped_column(String(20), default="running")  # running/completed/cancelled/failed/interrupted
    phase: Mapped[str] = mapped_column(String(20), default="listing")
    total_emails: Mapped[int] = mapped_column(Integer, default=0)
    scanned: Mapped[int] = mapped_column(Integer, default=0)
    emails_with_attachments: Mapped[int] = mapped_column(Integer, default=0)
    attachments_found: Mapped[int] = mapped_column(Integer, default=0)
    errors: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)


class Email(Base):
    __tablename__ = "emails"
    __table_args__ = (UniqueConstraint("scan_id", "gmail_message_id"), Index("ix_emails_sender", "sender_email"))
    id: Mapped[int] = mapped_column(primary_key=True)
    scan_id: Mapped[int] = mapped_column(ForeignKey("scan_sessions.id", ondelete="CASCADE"), index=True)
    gmail_message_id: Mapped[str] = mapped_column(String(64))
    sender_name: Mapped[str] = mapped_column(String(320), default="")
    sender_email: Mapped[str] = mapped_column(String(320), default="")
    subject: Mapped[str] = mapped_column(Text, default="")
    received_at: Mapped[datetime | None] = mapped_column(DateTime)


class Attachment(Base):
    __tablename__ = "attachments"
    id: Mapped[int] = mapped_column(primary_key=True)
    email_id: Mapped[int] = mapped_column(ForeignKey("emails.id", ondelete="CASCADE"), index=True)
    part_id: Mapped[str] = mapped_column(String(32), default="")
    attachment_id: Mapped[str | None] = mapped_column(Text)
    filename: Mapped[str] = mapped_column(Text)
    extension: Mapped[str] = mapped_column(String(16), default="", index=True)
    mime_type: Mapped[str] = mapped_column(String(120), default="")
    size: Mapped[int] = mapped_column(Integer, default=0)
    is_inline: Mapped[bool] = mapped_column(Boolean, default=False)


class DownloadSession(Base):
    __tablename__ = "download_sessions"
    id: Mapped[int] = mapped_column(primary_key=True)
    scan_id: Mapped[int] = mapped_column(ForeignKey("scan_sessions.id"))
    status: Mapped[str] = mapped_column(String(20), default="created")  # created/running/paused/completed/cancelled/failed
    dest_dir: Mapped[str] = mapped_column(Text)
    extensions: Mapped[str] = mapped_column(Text, default="[]")  # JSON list
    include_inline: Mapped[bool] = mapped_column(Boolean, default=False)
    organize_by_sender: Mapped[bool] = mapped_column(Boolean, default=True)
    detect_duplicates: Mapped[bool] = mapped_column(Boolean, default=True)
    validate_content: Mapped[bool] = mapped_column(Boolean, default=True)
    concurrency: Mapped[int] = mapped_column(Integer, default=3)
    total: Mapped[int] = mapped_column(Integer, default=0)
    downloaded: Mapped[int] = mapped_column(Integer, default=0)
    skipped: Mapped[int] = mapped_column(Integer, default=0)
    failed: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)


class DownloadHistory(Base):
    __tablename__ = "download_history"
    __table_args__ = (Index("ix_hist_session_status", "session_id", "status"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("download_sessions.id", ondelete="CASCADE"))
    attachment_id: Mapped[int] = mapped_column(ForeignKey("attachments.id"))
    timestamp: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    sender_name: Mapped[str] = mapped_column(String(320), default="")
    sender_email: Mapped[str] = mapped_column(String(320), default="", index=True)
    subject: Mapped[str] = mapped_column(Text, default="")
    filename: Mapped[str] = mapped_column(Text)
    extension: Mapped[str] = mapped_column(String(16), default="", index=True)
    size: Mapped[int] = mapped_column(Integer, default=0)
    dest_path: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(30), default=PENDING, index=True)
    is_duplicate: Mapped[bool] = mapped_column(Boolean, default=False)
    duplicate_of: Mapped[str | None] = mapped_column(Text)
    sha256: Mapped[str | None] = mapped_column(String(64), index=True)
    error: Mapped[str | None] = mapped_column(Text)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    retry_status: Mapped[str] = mapped_column(String(40), default="")


class AppSetting(Base):
    __tablename__ = "application_settings"
    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[str] = mapped_column(Text)
