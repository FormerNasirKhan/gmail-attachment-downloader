"""Exponential backoff for temporary Gmail API failures."""
import logging
import random
import socket
import time

import httplib2
from googleapiclient.errors import HttpError

from app.errors import http_reason, http_status

logger = logging.getLogger("gad")
sleep = time.sleep  # patched in tests
RETRY_STATUS = {429, 500, 502, 503, 504}
RATE_REASONS = {"rateLimitExceeded", "userRateLimitExceeded"}
NETWORK_ERRORS = (ConnectionError, TimeoutError, socket.timeout, httplib2.HttpLib2Error)


def is_retryable(exc: BaseException) -> bool:
    if isinstance(exc, HttpError):
        return http_status(exc) in RETRY_STATUS or (
            http_status(exc) == 403 and http_reason(exc) in RATE_REASONS)
    return isinstance(exc, NETWORK_ERRORS)


def with_retry(fn, *, retries: int = 5, base: float = 1.0, cap: float = 30.0):
    for attempt in range(retries + 1):
        try:
            return fn()
        except Exception as exc:
            if attempt == retries or not is_retryable(exc):
                raise
            delay = min(cap, base * 2 ** attempt) + random.uniform(0, 0.5 * base)
            logger.warning("Temporary failure (%s); retry %d/%d in %.1fs",
                           type(exc).__name__, attempt + 1, retries, delay)
            sleep(delay)
