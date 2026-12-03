"""Parse Gmail MIME trees into attachment metadata; fetch attachment bytes."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.header import decode_header, make_header
from email.utils import parseaddr, parsedate_to_datetime

from googleapiclient.errors import HttpError

from app.errors import AppError
from app.services.gmail_service import decode_b64url
from app.utils.files import get_extension, normalize_extensions


@dataclass
class AttachmentInfo:
    part_id: str
    attachment_id: str | None
    filename: str
    extension: str
    mime_type: str
    size: int
    is_inline: bool


@dataclass
class ParsedMessage:
    message_id: str
    sender_name: str
    sender_email: str
    subject: str
    received_at: datetime | None
    labels: list[str]
    attachments: list[AttachmentInfo] = field(default_factory=list)


def _walk(part: dict):
    yield part
    for p in part.get("parts") or []:
        yield from _walk(p)


def _decode(value: str) -> str:
    try:
        return str(make_header(decode_header(value)))
    except Exception:
        return value


def _received(msg: dict, headers: dict) -> datetime | None:
    try:
        return datetime.fromtimestamp(int(msg["internalDate"]) / 1000, tz=timezone.utc).replace(tzinfo=None)
    except (KeyError, ValueError, TypeError):
        try:
            return parsedate_to_datetime(headers["date"]).astimezone(timezone.utc).replace(tzinfo=None)
        except Exception:
            return None


def parse_message(msg: dict) -> ParsedMessage:
    payload = msg.get("payload", {})
    headers = {h["name"].lower(): h["value"] for h in payload.get("headers", [])}
    name, addr = parseaddr(_decode(headers.get("from", "")))
    parsed = ParsedMessage(
        message_id=msg["id"], sender_name=name or addr, sender_email=(addr or "unknown").lower(),
        subject=_decode(headers.get("subject", "")) or "(no subject)",
        received_at=_received(msg, headers), labels=msg.get("labelIds", []))
    for part in _walk(payload):
        filename, body = part.get("filename"), part.get("body", {})
        if not filename or not (body.get("attachmentId") or "data" in body):
            continue
        ph = {h["name"].lower(): h["value"] for h in part.get("headers", [])}
        disp = ph.get("content-disposition", "").strip().lower()
        mime = part.get("mimeType", "")
        # Inline = an image embedded in the body (signature logos etc). Non-image parts
        # (e.g. PDFs from Apple Mail marked "inline") are real attachments.
        inline = mime.startswith("image/") and (
            disp.startswith("inline") or ("content-id" in ph and not disp.startswith("attachment")))
        parsed.attachments.append(AttachmentInfo(
            part_id=part.get("partId", ""), attachment_id=body.get("attachmentId"), filename=filename,
            extension=get_extension(filename), mime_type=mime, size=int(body.get("size", 0) or 0),
            is_inline=inline))
    return parsed


def is_eligible(ext: str, is_inline: bool, extensions, include_inline: bool) -> bool:
    return (include_inline or not is_inline) and ext in set(normalize_extensions(extensions))


def download_attachment_bytes(gmail, message_id: str, part_id: str, attachment_id: str | None) -> bytes:
    """Fetch only the attachment content. Gmail attachment ids can change, so on 400/404
    the message is re-read to find the part's current id."""
    if attachment_id:
        try:
            return gmail.get_attachment(message_id, attachment_id)
        except HttpError as e:
            if getattr(e.resp, "status", None) not in (400, 404):
                raise
    msg = gmail.get_message(message_id)
    if "INBOX" not in msg.get("labelIds", []):
        raise AppError("The email is no longer in the Inbox, so it was not accessed.")
    for part in _walk(msg.get("payload", {})):
        if part.get("partId") == part_id:
            body = part.get("body", {})
            if body.get("attachmentId"):
                return gmail.get_attachment(message_id, body["attachmentId"])
            if "data" in body:
                return decode_b64url(body["data"])
    raise AppError("The attachment could not be found in the email anymore.", 404)
