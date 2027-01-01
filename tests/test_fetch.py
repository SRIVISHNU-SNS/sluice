"""Tests for HTTP fetching, retries, decompression, caching and politeness."""

from __future__ import annotations

import gzip
import zlib
from email.utils import formatdate
from time import time as now_time

import pytest

from sluice.errors import FetchError
from sluice.fetch import (
    Fetcher,
    FetchOptions,
    FetchResponse,
    HostLimiter,
    _decode_body,
    _retry_after_seconds,
)
from sluice.store import Storage


def test_basic_fetch_and_headers(clean_site, app) -> None:
    response = app.fetcher.fetch(clean_site.url("/article"), use_cache=False)
    assert response.status == 200
    assert response.url == clean_site.url("/article")
    assert response.final_url == clean_site.url("/article")
    assert response.from_cache is False
    assert "text/html" in response.content_type
    assert b"The Sluice Article" in response.body
    assert response.elapsed_ms >= 0
    assert clean_site.state.last_headers["user-agent"].startswith("Sluice/")
    assert "gzip" in clean_site.state.last_headers["accept-encoding"]
    assert response.header("Content-Type") == response.header("content-type")
    assert response.header("missing", "fallback") == "fallback"


def test_custom_headers_cookies_ua_and_extra(clean_site) -> None:
    fetcher = Fetcher(
        FetchOptions(
            timeout=5,
            retries=0,
            user_agent="CustomUA/9",
            headers={"X-Test": "base", "Accept-Language": "de"},
            cookies={"session": "abc", "theme": "dark"},
            use_cache=False,
        )
    )
    fetcher.fetch(clean_site.url("/plain.txt"), extra_headers={"X-Test": "override", "X-Extra": "yes"})
    headers = clean_site.state.last_headers
    assert headers["user-agent"] == "CustomUA/9"
    assert headers["x-test"] == "override"
    assert headers["x-extra"] == "yes"
    assert headers["accept-language"] == "de"
    assert headers["cookie"] == "session=abc; theme=dark"


def test_gzip_is_decoded_transparently(clean_site) -> None:
    fetcher = Fetcher(FetchOptions(use_cache=False, retries=0))
    response = fetcher.fetch(clean_site.url("/gzip"))
    assert response.status == 200
    assert "Compressed Page" in response.body.decode("utf-8")
    assert "content-encoding" not in {k.lower() for k in response.headers}
    assert int(response.header("content-length")) == len(response.body)


def test_decode_body_variants() -> None:
    raw = b"hello world" * 20
    assert _decode_body(gzip.compress(raw), "gzip") == raw
    assert _decode_body(zlib.compress(raw), "deflate") == raw
    assert _decode_body(zlib.compress(raw)[2:-4], "deflate") == raw
    assert _decode_body(raw, "identity") == raw
    assert _decode_body(raw, "br") == raw


def test_redirects_are_followed_and_recorded(clean_site) -> None:
    fetcher = Fetcher(FetchOptions(use_cache=False, retries=0))
    response = fetcher.fetch(clean_site.url("/redirect"))
    assert response.status == 200
    assert response.final_url == clean_site.url("/article")
    assert response.redirects == [clean_site.url("/article")]
    assert b"The Sluice Article" in response.body


def test_http_errors_return_responses(clean_site) -> None:
    fetcher = Fetcher(FetchOptions(use_cache=False, retries=0))
    not_found = fetcher.fetch(clean_site.url("/status/404"))
    assert not_found.status == 404
    assert b"Not Found" in not_found.body
    forbidden = fetcher.fetch(clean_site.url("/status/403"))
    assert forbidden.status == 403


def test_retry_on_retryable_status_then_success(clean_site) -> None:
    clean_site.reset()
    sleeps: list[float] = []
    fetcher = Fetcher(
        FetchOptions(use_cache=False, retries=2, backoff=0.0),
        sleep=sleeps.append,
    )
    response = fetcher.fetch(clean_site.url("/flaky"))
    assert response.status == 200
    assert b"Flaky" in response.body
    assert clean_site.state.flaky_hits == 3
    assert sleeps == [0.0, 0.0]


def test_retries_exhausted_returns_last_retryable_response(clean_site) -> None:
    clean_site.reset()
    sleeps: list[float] = []
    fetcher = Fetcher(FetchOptions(use_cache=False, retries=1, backoff=0.0), sleep=sleeps.append)
    response = fetcher.fetch(clean_site.url("/status/500"))
    assert response.status == 500
    assert len(sleeps) == 1


def test_connection_errors_are_wrapped_and_retried() -> None:
    sleeps: list[float] = []
    fetcher = Fetcher(
        FetchOptions(timeout=1.0, retries=1, backoff=0.0, use_cache=False),
        sleep=sleeps.append,
    )
    with pytest.raises(FetchError) as excinfo:
        fetcher.fetch("http://127.0.0.1:1/unreachable")
    assert excinfo.value.retryable is True
    assert len(sleeps) == 1


def test_max_bytes_truncates(clean_site) -> None:
    fetcher = Fetcher(FetchOptions(use_cache=False, retries=0, max_bytes=40))
    response = fetcher.fetch(clean_site.url("/article"))
    assert response.truncated is True
    assert len(response.body) == 40
    assert response.header("content-length") == "40"


def test_cache_hit_miss_bypass_and_ttl(clean_site) -> None:
    clean_site.reset()
    storage = Storage(":memory:")
    try:
        fetcher = Fetcher(FetchOptions(use_cache=True, cache_ttl=3600, retries=0), cache=storage)
        first = fetcher.fetch(clean_site.url("/article"))
        second = fetcher.fetch(clean_site.url("/article"))
        assert first.from_cache is False
        assert second.from_cache is True
        assert second.body == first.body
        assert [path for _, path in clean_site.state.requests].count("/article") == 1

        # Bypass the cache for one request and refresh the stored entry.
        third = fetcher.fetch(clean_site.url("/article"), use_cache=False)
        assert third.from_cache is False
        assert [path for _, path in clean_site.state.requests].count("/article") == 2

        # TTL of zero disables cache reads and writes.
        no_ttl = fetcher.fetch(clean_site.url("/article"), cache_ttl=0)
        assert no_ttl.from_cache is False
        assert fetcher.fetch(clean_site.url("/article"), cache_ttl=0).from_cache is False

        # Non-cacheable (binary) responses are not stored.
        binary = fetcher.fetch(clean_site.url("/file.bin"))
        assert binary.status == 200
        assert storage.cache_stats()["entries"] == 1

        # Expire everything and confirm a refetch happens.
        storage.cache_purge()
        fourth = fetcher.fetch(clean_site.url("/article"))
        assert fourth.from_cache is False
    finally:
        storage.close()


def test_cache_errors_404_are_not_stored(clean_site) -> None:
    storage = Storage(":memory:")
    try:
        fetcher = Fetcher(FetchOptions(use_cache=True, cache_ttl=3600, retries=0), cache=storage)
        response = fetcher.fetch(clean_site.url("/status/404"))
        assert response.status == 404
        assert storage.cache_stats()["entries"] == 0
    finally:
        storage.close()


def test_host_limiter_enforces_delay_per_host() -> None:
    now = [0.0]
    slept: list[float] = []

    def clock() -> float:
        return now[0]

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        now[0] += seconds

    limiter = HostLimiter(delay=1.0, clock=clock, sleep=sleep)
    limiter.wait("https://a.test/1")
    assert slept == []
    limiter.wait("https://a.test/2")
    assert slept == [1.0]
    limiter.wait("https://b.test/1")
    assert slept == [1.0]
    limiter.wait("https://a.test/3")
    assert slept == [1.0, 1.0]
    override = HostLimiter(delay=0.0, clock=clock, sleep=sleep)
    override.wait("https://c.test/1", delay_override=2.0)
    override.wait("https://c.test/2", delay_override=2.0)
    assert slept[-1] == 2.0
    zero = HostLimiter(delay=0.0, clock=clock, sleep=sleep)
    zero.wait("https://d.test/")
    zero.wait("https://d.test/")
    assert len(slept) == 3


def test_retry_after_header_parsing() -> None:
    response = FetchResponse(url="u", final_url="u", status=503, headers={"Retry-After": "3"}, body=b"")
    assert _retry_after_seconds(response) == 3.0
    future = formatdate(now_time() + 60, usegmt=True)
    response_date = FetchResponse(url="u", final_url="u", status=429, headers={"Retry-After": future}, body=b"")
    seconds = _retry_after_seconds(response_date)
    assert seconds is not None and 0 <= seconds <= 61
    none_response = FetchResponse(url="u", final_url="u", status=503, headers={"Retry-After": "bogus"}, body=b"")
    assert _retry_after_seconds(none_response) is None
    assert _retry_after_seconds(FetchResponse(url="u", final_url="u", status=503, headers={}, body=b"")) is None


def test_fetch_uses_limiter_with_injected_sleep(clean_site) -> None:
    slept: list[float] = []
    fetcher = Fetcher(FetchOptions(use_cache=False, retries=0), sleep=slept.append)
    fetcher.fetch(clean_site.url("/plain.txt"), limiter_delay=0.25)
    fetcher.fetch(clean_site.url("/plain.txt"), limiter_delay=0.25)
    assert slept and slept[0] > 0
