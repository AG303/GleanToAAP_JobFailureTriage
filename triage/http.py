"""Tiny stdlib HTTP helper shared by the MCP and Glean clients."""

from __future__ import annotations

import json
import ssl
import time
import urllib.error
import urllib.request
from typing import Any, Dict, Optional, Tuple


class HttpError(Exception):
    def __init__(self, status: int, body: str, url: str):
        super().__init__(f"HTTP {status} from {url}: {body[:300]}")
        self.status = status
        self.body = body
        self.url = url

    def json(self) -> Any:
        try:
            return json.loads(self.body)
        except ValueError:
            return None


def make_ssl_context(verify: bool = True, ca_file: Optional[str] = None) -> ssl.SSLContext:
    if not verify:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx
    return ssl.create_default_context(cafile=ca_file) if ca_file else ssl.create_default_context()


def request(
    method: str,
    url: str,
    headers: Optional[Dict[str, str]] = None,
    body: Any = None,
    timeout: float = 60.0,
    ssl_context: Optional[ssl.SSLContext] = None,
    retries: int = 2,
) -> Tuple[int, Dict[str, str], str]:
    """Send a request and return (status, headers, text).

    Retries 429/502/503/504 with backoff (honours Retry-After). Raises HttpError
    for any other non-2xx response.
    """
    data = None
    hdrs = dict(headers or {})
    if body is not None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        hdrs.setdefault("Content-Type", "application/json")
    attempt = 0
    while True:
        req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=ssl_context) as resp:
                text = resp.read().decode("utf-8", errors="replace")
                return resp.status, {k.lower(): v for k, v in resp.headers.items()}, text
        except urllib.error.HTTPError as exc:
            text = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
            exc.close()
            if exc.code in (429, 502, 503, 504) and attempt < retries:
                attempt += 1
                wait = exc.headers.get("Retry-After") if exc.headers else None
                try:
                    delay = min(float(wait), 30.0) if wait else 2.0 ** attempt
                except ValueError:
                    delay = 2.0 ** attempt
                time.sleep(delay)
                continue
            raise HttpError(exc.code, text, url) from None
