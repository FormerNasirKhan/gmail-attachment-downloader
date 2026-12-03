"""Application errors and translation of low-level exceptions to readable messages."""
import binascii
import errno
import json
import logging
import socket

import httplib2
from googleapiclient.errors import HttpError

logger = logging.getLogger("gad")


class AppError(Exception):
    def __init__(self, message: str, status: int = 400, code: str = "error"):
        super().__init__(message)
        self.message, self.status, self.code = message, status, code


class AuthError(AppError):
    def __init__(self, message: str):
        super().__init__(message, 401, "auth_error")


class ConfigError(AppError):
    def __init__(self, message: str):
        super().__init__(message, 400, "config_error")


class InvalidAttachment(ValueError):
    """Attachment content is empty or does not match its extension."""


def http_reason(exc: HttpError) -> str:
    try:
        err = json.loads(exc.content.decode("utf-8")).get("error", {})
        errors = err.get("errors") or []
        return errors[0].get("reason", "") if errors else str(err.get("status", ""))
    except Exception:
        return ""


def http_status(exc: HttpError):
    return getattr(exc.resp, "status", None)


def friendly_error(exc: BaseException) -> str:
    """Short, human-readable explanation. Full details go to the log, not the UI."""
    if isinstance(exc, AppError):
        return exc.message
    if isinstance(exc, InvalidAttachment):
        return str(exc)
    if isinstance(exc, HttpError):
        st, reason = http_status(exc), http_reason(exc)
        if st == 401:
            return "Gmail authorization is no longer valid. Please reconnect your account."
        if st == 429 or reason in ("rateLimitExceeded", "userRateLimitExceeded"):
            return "Gmail rate limit reached. Retries were exhausted; try again in a few minutes."
        if reason in ("dailyLimitExceeded", "quotaExceeded"):
            return "Gmail API quota exceeded. Try again later."
        if st == 403:
            return "Gmail denied access to this item."
        if st == 404:
            return "The attachment is no longer available in Gmail (the email may have been deleted)."
        if st and st >= 500:
            return "Gmail is temporarily unavailable. Please retry later."
        return f"Gmail API error (HTTP {st})."
    if isinstance(exc, PermissionError):
        return "Permission denied while saving the file. Check the destination folder permissions."
    if isinstance(exc, (ConnectionError, TimeoutError, socket.timeout, httplib2.HttpLib2Error)):
        return "Network connection problem. Check your internet connection and retry."
    if isinstance(exc, binascii.Error):
        return "The attachment data returned by Gmail was invalid."
    if isinstance(exc, OSError):
        if exc.errno == errno.ENOSPC:
            return "Not enough free disk space in the destination folder."
        return f"Could not write the file: {exc.strerror or exc}"
    return f"Unexpected error ({type(exc).__name__}). See the log file for details."
