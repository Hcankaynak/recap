"""Shared HTTP helpers: retries with backoff for flaky GPU servers."""

from __future__ import annotations

import logging
import time
from typing import Callable

import httpx

log = logging.getLogger("recap.http")

RETRY_STATUS = {408, 409, 425, 429, 500, 502, 503, 504}


class UpstreamError(RuntimeError):
    def __init__(self, message: str, status: int | None = None, body: str = ""):
        super().__init__(message)
        self.status = status
        self.body = body


def with_retries(fn: Callable[[], httpx.Response], retries: int, what: str) -> httpx.Response:
    delay = 2.0
    last: Exception | None = None
    for attempt in range(retries + 1):
        try:
            resp = fn()
            if resp.status_code in RETRY_STATUS and attempt < retries:
                log.warning("%s: HTTP %s, retrying in %.0fs", what, resp.status_code, delay)
                time.sleep(delay)
                delay *= 2
                continue
            if resp.status_code >= 400:
                raise UpstreamError(
                    f"{what}: HTTP {resp.status_code}: {resp.text[:1000]}",
                    status=resp.status_code,
                    body=resp.text,
                )
            return resp
        except (httpx.TransportError, httpx.TimeoutException) as e:
            last = e
            if attempt < retries:
                log.warning("%s: %s, retrying in %.0fs", what, e, delay)
                time.sleep(delay)
                delay *= 2
                continue
    raise UpstreamError(f"{what}: could not connect: {last}")
