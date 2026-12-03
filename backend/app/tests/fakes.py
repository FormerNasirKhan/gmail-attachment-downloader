"""In-memory stand-in for GmailService: mocked Gmail API responses, no network."""
import base64

import httplib2
from googleapiclient.errors import HttpError

PDF = b"%PDF-1.4 fake pdf "
ZIP = b"PK\x03\x04 fake zip-based office file "


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def http_error(status, reason=""):
    body = ('{"error": {"errors": [{"reason": "%s"}]}}' % reason).encode()
    return HttpError(httplib2.Response({"status": status}), body)


def make_message(mid, sender="Alice <alice@example.com>", subject="Hello", files=(), labels=("INBOX",), date_ms=1700000000000):
    """files: (filename, data, mime) or (filename, data, mime, 'inline')"""
    parts = [{"partId": "0", "mimeType": "text/plain", "filename": "", "body": {"size": 5, "data": b64(b"hello")}}]
    contents = {}
    for i, f in enumerate(files, start=1):
        name, data, mime = f[:3]
        inline = len(f) > 3
        aid = f"att-{mid}-{i}"
        hdrs = [{"name": "Content-Disposition", "value": "inline" if inline else "attachment"}]
        if inline:
            hdrs.append({"name": "Content-ID", "value": "<logo>"})
        parts.append({"partId": str(i), "mimeType": mime, "filename": name, "headers": hdrs,
                      "body": {"attachmentId": aid, "size": len(data)}})
        contents[(mid, aid)] = data
    return {"id": mid, "labelIds": list(labels), "internalDate": str(date_ms),
            "payload": {"mimeType": "multipart/mixed", "headers": [
                {"name": "From", "value": sender}, {"name": "Subject", "value": subject}], "parts": parts}}, contents


class FakeGmail:
    def __init__(self, messages=()):
        self.messages, self.contents = {}, {}
        self.order = []
        self.queries, self.attachment_calls, self.fail_attachment = [], [], {}
        self.on_attachment = None
        for m in messages:
            self.add(*m)

    def add(self, msg, contents):
        self.messages[msg["id"]] = msg
        self.contents.update(contents)
        self.order.append(msg["id"])

    def profile(self):
        return {"emailAddress": "me@example.com"}

    def list_message_ids(self, query, page_token=None, page_size=500):
        self.queries.append((query, page_token, page_size))
        start = int(page_token or 0)
        ids = self.order[start:start + page_size]
        nxt = str(start + page_size) if start + page_size < len(self.order) else None
        return ids, nxt

    def get_message(self, mid):
        return self.messages[mid]

    def get_attachment(self, mid, aid):
        self.attachment_calls.append((mid, aid))
        if self.on_attachment:
            self.on_attachment(mid, aid)
        if aid in self.fail_attachment:
            raise self.fail_attachment[aid]
        return self.contents[(mid, aid)]
