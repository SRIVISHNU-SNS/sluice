"""HTTP fetching with retries, transparent decompression, caching and politeness."""

from __future__ import annotations

import gzip
import hashlib
import random
import threading
import time
import urllib.error
import urllib.request
import zlib
from collections.abc import Callable
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlsplit

from .config import DEFAULT_USER_AGENT
from .errors import FetchError

RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
DEFAULT_ACCEPT = "text/html,application/xhtml+xml,application/xml;q=0.9,application/json;q=0.8,text/plain;q=0.7,*/*;q=0.5"
DEFAULT_ACCEPT_LANGUAGE = "en-US,en;q=0.8"


@dataclass
class FetchOptions:
    timeout: float = 20.0
    retries: int = 2
    backoff: float = 0.5
    max_backoff: float = 10.0
    user_agent: str = DEFAULT_USER_AGENT
    headers: dict[str, str] = field(default_factory=dict)
    cookies: dict[str, str] = field(default_factory=dict)
    proxy: str | None = None
    max_bytes: int = 10 * 1024 * 1024
    min_delay: float = 0.0
    cache_ttl: float = 3600.0
    use_cache: bool = True


@dataclass
class FetchResponse:
    url: str
    final_url: str
    status: int
    headers: dict[str, str]
    body: bytes
    elapsed_ms: float = 0.0
    from_cache: bool = False
    redirects: list[str] = field(default_factory=list)
    truncated: bool = False
    fetched_at: float = 0.0

    def header(self, name: str, default: str = "") -> str:
        lowered = name.lower()
        for key, value in self.headers.items():
            if key.lower() == lowered:
                return value
        return default

    @property
    def content_type(self) -> str:
        return self.header("content-type")


class _RedirectTracker(urllib.request.HTTPRedirectHandler):
    """Records redirect hops per thread."""

    def __init__(self) -> None:
        super().__init__()
        self._local = threading.local()

    def begin(self) -> None:
        self._local.chain = []

    def chain(self) -> list[str]:
        return list(getattr(self._local, "chain", []))

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        chain = getattr(self._local, "chain", None)
        if chain is not None:
            chain.append(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class HostLimiter:
    """Enforces a minimum interval between requests to the same host."""

    def __init__(
        self,
        *,
        delay: float = 0.0,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.delay = max(0.0, delay)
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()
        self._next: dict[str, float] = {}

    def wait(self, url: str, *, delay_override: float | None = None) -> None:
        gap = max(self.delay, delay_override or 0.0)
        if gap <= 0:
            return
        host = (urlsplit(url).hostname or "").lower()
        with self._lock:
            now = self._clock()
            next_at = self._next.get(host, 0.0)
            wait_for = max(0.0, next_at - now)
            self._next[host] = max(now, next_at) + gap
        if wait_for > 0:
            self._sleep(wait_for)


def _retry_after_seconds(response: FetchResponse) -> float | None:
    raw = response.header("retry-after").strip()
    if not raw:
        return None
    try:
        return max(0.0, float(raw))
    except ValueError:
        pass
    try:
        target = parsedate_to_datetime(raw)
        return max(0.0, target.timestamp() - time.time())
    except (TypeError, ValueError, OverflowError):
        return None


def _decode_body(body: bytes, encoding: str) -> bytes:
    encoding = encoding.strip().lower()
    if encoding in ("gzip", "x-gzip"):
        return gzip.decompress(body)
    if encoding == "deflate":
        try:
            return zlib.decompress(body)
        except zlib.error:
            return zlib.decompress(body, -zlib.MAX_WBITS)
    return body


class Fetcher:
    """Synchronous, thread-safe HTTP fetcher with pluggable caching."""

    def __init__(
        self,
        options: FetchOptions | None = None,
        *,
        cache: Any | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.options = options or FetchOptions()
        self.cache = cache
        self._sleep = sleep
        self._clock = clock
        self._tracker = _RedirectTracker()
        handlers: list[Any] = [self._tracker]
        if self.options.proxy:
            handlers.append(urllib.request.ProxyHandler({"http": self.options.proxy, "https": self.options.proxy}))
        self._opener = urllib.request.build_opener(*handlers)
        self.limiter = HostLimiter(delay=self.options.min_delay, clock=clock, sleep=sleep)

    # -- public API -------------------------------------------------------
    def fetch(
        self,
        url: str,
        *,
        use_cache: bool | None = None,
        cache_ttl: float | None = None,
        limiter_delay: float | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> FetchResponse:
        use_cache = self.options.use_cache if use_cache is None else use_cache
        ttl = self.options.cache_ttl if cache_ttl is None else cache_ttl
        key = hashlib.sha256(f"GET {url}".encode()).hexdigest()

        if use_cache and self.cache is not None and ttl > 0:
            cached = self.cache.cache_get(key)
            if cached is not None:
                return FetchResponse(
                    url=cached["url"],
                    final_url=cached["final_url"],
                    status=cached["status"],
                    headers=cached["headers"],
                    body=cached["body"],
                    elapsed_ms=cached["elapsed_ms"],
                    from_cache=True,
                    fetched_at=cached["fetched_at"],
                )

        attempt = 0
        while True:
            try:
                response = self._request_once(url, limiter_delay=limiter_delay, extra_headers=extra_headers)
            except FetchError:
                if attempt >= self.options.retries:
                    raise
                self._sleep(self._backoff(attempt))
                attempt += 1
                continue

            if response.status in RETRY_STATUSES and attempt < self.options.retries:
                wait = _retry_after_seconds(response)
                if wait is None:
                    wait = self._backoff(attempt)
                self._sleep(min(wait, self.options.max_backoff))
                attempt += 1
                continue

            if (
                use_cache
                and self.cache is not None
                and ttl > 0
                and response.status == 200
                and not response.truncated
                and self._is_cacheable(response.content_type)
            ):
                self.cache.cache_put(
                    key,
                    url=response.url,
                    final_url=response.final_url,
                    status=response.status,
                    headers=response.headers,
                    body=response.body,
                    elapsed_ms=response.elapsed_ms,
                    ttl=ttl,
                    fetched_at=response.fetched_at,
                )
            return response

    # -- internals --------------------------------------------------------
    def _backoff(self, attempt: int) -> float:
        base = self.options.backoff * (2 ** attempt)
        jitter = random.uniform(0, min(0.1, self.options.backoff)) if self.options.backoff else 0.0
        return min(self.options.max_backoff, base + jitter)

    @staticmethod
    def _is_cacheable(content_type: str) -> bool:
        lowered = content_type.lower()
        return any(token in lowered for token in ("text/", "json", "xml", "javascript", "html"))

    def _build_headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers = {
            "User-Agent": self.options.user_agent,
            "Accept": DEFAULT_ACCEPT,
            "Accept-Encoding": "gzip, deflate",
            "Accept-Language": DEFAULT_ACCEPT_LANGUAGE,
        }
        for key, value in self.options.headers.items():
            headers[key] = value
        if self.options.cookies:
            headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in self.options.cookies.items())
        for key, value in (extra or {}).items():
            headers[key] = value
        return headers

    def _request_once(
        self,
        url: str,
        *,
        limiter_delay: float | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> FetchResponse:
        self.limiter.wait(url, delay_override=limiter_delay)
        request = urllib.request.Request(url, headers=self._build_headers(extra_headers), method="GET")
        self._tracker.begin()
        started = self._clock()
        try:
            raw = self._opener.open(request, timeout=self.options.timeout)
        except urllib.error.HTTPError as exc:
            status = exc.code
            final_url = exc.geturl() or url
            headers = dict(exc.headers.items()) if exc.headers else {}
            try:
                body = exc.read(self.options.max_bytes + 1)
            except Exception:  # pragma: no cover - broken error body
                body = b""
            finally:
                try:
                    exc.close()
                except Exception:  # pragma: no cover
                    pass
            elapsed_ms = (self._clock() - started) * 1000.0
            return self._finalize(
                url, final_url, status, headers, body, elapsed_ms, self._tracker.chain(), started
            )
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            reason = getattr(exc, "reason", None) or str(exc)
            raise FetchError(f"Failed to fetch {url}: {reason}", url=url, retryable=True) from exc

        try:
            status = int(getattr(raw, "status", None) or raw.getcode())
            final_url = raw.geturl() or url
            headers = dict(raw.headers.items()) if raw.headers else {}
            body = raw.read(self.options.max_bytes + 1)
        except (OSError, TimeoutError) as exc:
            raise FetchError(f"Failed to read response from {url}: {exc}", url=url, retryable=True) from exc
        finally:
            try:
                raw.close()
            except Exception:  # pragma: no cover
                pass
        elapsed_ms = (self._clock() - started) * 1000.0
        return self._finalize(url, final_url, status, headers, body, elapsed_ms, self._tracker.chain(), started)

    def _finalize(
        self,
        url: str,
        final_url: str,
        status: int,
        headers: dict[str, str],
        body: bytes,
        elapsed_ms: float,
        redirects: list[str],
        started: float,
    ) -> FetchResponse:
        truncated = len(body) > self.options.max_bytes
        if truncated:
            body = body[: self.options.max_bytes]

        encoding = ""
        for key in list(headers.keys()):
            if key.lower() == "content-encoding":
                encoding = headers.pop(key)
                break
        if encoding and not truncated:
            try:
                body = _decode_body(body, encoding)
            except (OSError, zlib.error):
                pass
            if len(body) > self.options.max_bytes:
                body = body[: self.options.max_bytes]
                truncated = True
        # Content-length no longer describes the (decoded) body; drop stale values.
        for key in list(headers.keys()):
            if key.lower() == "content-length":
                headers.pop(key)
                break
        headers["Content-Length"] = str(len(body)) if not truncated else str(len(body))

        fetched_at = time.time()
        return FetchResponse(
            url=url,
            final_url=final_url,
            status=status,
            headers=headers,
            body=body,
            elapsed_ms=elapsed_ms,
            from_cache=False,
            redirects=redirects,
            truncated=truncated,
            fetched_at=fetched_at,
        )
