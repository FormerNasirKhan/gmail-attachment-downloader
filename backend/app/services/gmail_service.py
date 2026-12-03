"""Thin read-only wrapper over the Gmail API with retries. Only list/get calls are used."""
from __future__ import annotations

import base64
import threading

from googleapiclient.discovery import build

from app.utils.retry import with_retry


def decode_b64url(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


class GmailService:
    def __init__(self, credentials_provider):
        self._credentials_provider = credentials_provider
        self._local = threading.local()  # httplib2 is not thread-safe: one client per thread

    def _service(self):
        creds = self._credentials_provider()
        if getattr(self._local, "creds", None) is not creds or getattr(self._local, "svc", None) is None:
            self._local.svc = build("gmail", "v1", credentials=creds, cache_discovery=False)
            self._local.creds = creds
        return self._local.svc

    def profile(self) -> dict:
        return with_retry(lambda: self._service().users().getProfile(userId="me").execute())

    def list_message_ids(self, query: str, page_token: str | None = None, page_size: int = 500):
        def call():
            return self._service().users().messages().list(
                userId="me", q=query, labelIds=["INBOX"], pageToken=page_token,
                maxResults=page_size, includeSpamTrash=False).execute()
        r = with_retry(call)
        return [m["id"] for m in r.get("messages", [])], r.get("nextPageToken")

    def get_message(self, message_id: str) -> dict:
        return with_retry(lambda: self._service().users().messages().get(
            userId="me", id=message_id, format="full").execute())

    def get_attachment(self, message_id: str, attachment_id: str) -> bytes:
        r = with_retry(lambda: self._service().users().messages().attachments().get(
            userId="me", messageId=message_id, id=attachment_id).execute())
        return decode_b64url(r.get("data", ""))
