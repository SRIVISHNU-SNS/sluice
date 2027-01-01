"""Tests for robots.txt and sitemap handling."""

from __future__ import annotations

import gzip
from types import SimpleNamespace
from typing import Any

from sluice.errors import FetchError
from sluice.fetch import Fetcher, FetchOptions, FetchResponse
from sluice.robots import RobotsCache, parse_robots
from sluice.sitemap import _maybe_gunzip, discover_sitemap_urls, parse_sitemap


def test_parse_robots_rules_crawl_delay_and_sitemaps() -> None:
    text = """
    # comment
    User-agent: *
    Disallow: /private/
    Disallow: /tmp
    Allow: /private/public
    Crawl-delay: 2.5
    Sitemap: https://example.com/sitemap.xml

    User-agent: BadBot
    Disallow: /
    """
    rules = parse_robots(text, "Sluice/0.1")
    assert rules.can_fetch("https://example.com/article", "Sluice/0.1") is True
    assert rules.can_fetch("https://example.com/private/secret", "Sluice/0.1") is False
    assert rules.can_fetch("https://example.com/private/public/page", "Sluice/0.1") is True
    assert rules.can_fetch("https://example.com/tmp/x", "Sluice/0.1") is False
    assert rules.crawl_delay == 2.5
    assert rules.sitemaps == ["https://example.com/sitemap.xml"]
    assert not rules.allow_all and not rules.disallow_all
    bad_bot = parse_robots("User-agent: BadBot\nDisallow: /\n", "BadBot")
    assert bad_bot.can_fetch("https://example.com/", "BadBot") is False


def test_parse_robots_empty_and_allow_all() -> None:
    assert parse_robots("").can_fetch("https://example.com/x", "ua") is True
    assert parse_robots("   \n").allow_all is True
    empty_rules = parse_robots("User-agent: *\n")
    assert empty_rules.can_fetch("https://example.com/x", "ua") is True
    disallow = parse_robots("User-agent: *\nDisallow: /\n")
    assert disallow.can_fetch("https://example.com/x", "ua") is False
    rules = parse_robots("User-agent: *\nDisallow:\n")
    assert rules.can_fetch("https://example.com/x", "ua") is True


def test_robots_cache_against_local_site(clean_site, app) -> None:
    clean_site.reset()
    robots = RobotsCache(app.fetcher)
    assert robots.can_fetch(clean_site.url("/article")) is True
    assert robots.can_fetch(clean_site.url("/private/secret")) is False
    assert robots.crawl_delay(clean_site.url("/article")) is None
    assert robots.sitemaps(clean_site.url("/article")) == [clean_site.url("/sitemap.xml")]
    # The second call is served from the in-memory cache.
    robots.can_fetch(clean_site.url("/about"))
    robots_paths = [path for _, path in clean_site.state.requests if path == "/robots.txt"]
    assert robots_paths == ["/robots.txt"]


class _FakeFetcher:
    """Minimal stand-in for Fetcher used to exercise robots/sitemap edge cases."""

    def __init__(self, responses: dict[str, Any]) -> None:
        self.responses = responses
        self.calls: list[str] = []
        self.options = SimpleNamespace(user_agent="SluiceTest/1.0")

    def fetch(self, url: str, **kwargs: Any) -> FetchResponse:
        self.calls.append(url)
        outcome = self.responses.get(url)
        if outcome is None:
            return FetchResponse(url=url, final_url=url, status=404, headers={}, body=b"")
        if isinstance(outcome, Exception):
            raise outcome
        status, body = outcome
        if isinstance(body, str):
            body = body.encode("utf-8")
        return FetchResponse(url=url, final_url=url, status=status, headers={}, body=body)


def test_robots_cache_error_handling_strict_and_lenient() -> None:
    base = "https://example.com/robots.txt"
    # Network failure: allow by default, deny in strict mode.
    failing = _FakeFetcher({base: FetchError("boom", url=base)})
    assert RobotsCache(failing).can_fetch("https://example.com/a") is True
    assert RobotsCache(failing, strict=True).can_fetch("https://example.com/a") is False
    # 404 means no robots.txt: always allow, even in strict mode.
    missing = _FakeFetcher({})
    assert RobotsCache(missing, strict=True).can_fetch("https://example.com/a") is True
    # 5xx is an error: deny only in strict mode.
    broken = _FakeFetcher({base: (503, b"oops")})
    assert RobotsCache(broken).can_fetch("https://example.com/a") is True
    assert RobotsCache(broken, strict=True).can_fetch("https://example.com/a") is False
    # A successful robots.txt is cached by origin.
    ok = _FakeFetcher({base: (200, "User-agent: *\nDisallow: /no/\n")})
    cache = RobotsCache(ok)
    assert cache.can_fetch("https://example.com/no/x") is False
    assert cache.can_fetch("https://example.com/yes") is True
    assert ok.calls == [base]


def test_parse_sitemap_and_gunzip() -> None:
    urlset = """<?xml version="1.0"?>
    <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
      <url><loc>https://example.com/a</loc></url>
      <url><loc> https://example.com/b?x=1&amp;y=2 </loc></url>
    </urlset>"""
    kind, locs = parse_sitemap(urlset)
    assert kind == "urlset"
    assert locs == ["https://example.com/a", "https://example.com/b?x=1&y=2"]
    index = "<sitemapindex><sitemap><loc>https://example.com/s1.xml</loc></sitemap></sitemapindex>"
    assert parse_sitemap(index) == ("sitemapindex", ["https://example.com/s1.xml"])
    assert parse_sitemap("<urlset></urlset>") == ("urlset", [])
    raw = b"<urlset><url><loc>https://example.com/x</loc></url></urlset>"
    assert _maybe_gunzip(gzip.compress(raw)) == raw
    assert _maybe_gunzip(b"not gzip") == b"not gzip"
    assert _maybe_gunzip(b"\x1f\x8bbroken") == b"\x1f\x8bbroken"


def test_discover_sitemap_urls_handles_index_gzip_dedupe_and_limits() -> None:
    origin = "https://example.com"
    gz_sitemap = gzip.compress(
        b"<urlset><url><loc>https://example.com/gz1</loc></url><url><loc>https://example.com/gz2</loc></url></urlset>"
    )
    fake = _FakeFetcher(
        {
            f"{origin}/robots-sitemap.xml": (
                200,
                f"<urlset><url><loc>{origin}/robots</loc></url><url><loc>{origin}/dup</loc></url></urlset>",
            ),
            f"{origin}/sitemap.xml": (
                200,
                f"<sitemapindex><sitemap><loc>{origin}/nested.xml</loc></sitemap>"
                f"<sitemap><loc>{origin}/nested.xml</loc></sitemap></sitemapindex>",
            ),
            f"{origin}/nested.xml": (
                200,
                f"<urlset><url><loc>{origin}/dup</loc></url><url><loc>not a url</loc></url>"
                f"<url><loc>{origin}/nested</loc></url></urlset>",
            ),
            f"{origin}/gz.xml": (200, gz_sitemap),
        }
    )
    urls = discover_sitemap_urls(
        fake,  # type: ignore[arg-type]
        f"{origin}/start",
        robots_sitemaps=[f"{origin}/robots-sitemap.xml", f"{origin}/gz.xml"],
    )
    assert urls == [f"{origin}/robots", f"{origin}/dup", f"{origin}/gz1", f"{origin}/gz2", f"{origin}/nested"]
    # Duplicate sitemap URLs are fetched once.
    assert fake.calls.count(f"{origin}/nested.xml") == 1

    limited = discover_sitemap_urls(
        fake,  # type: ignore[arg-type]
        f"{origin}/start",
        robots_sitemaps=[f"{origin}/robots-sitemap.xml"],
        max_urls=1,
    )
    assert limited == [f"{origin}/robots"]

    failing = _FakeFetcher({f"{origin}/sitemap.xml": FetchError("down", url=f"{origin}/sitemap.xml")})
    assert discover_sitemap_urls(failing, f"{origin}/x") == []  # type: ignore[arg-type]
    non_200 = _FakeFetcher({f"{origin}/sitemap.xml": (500, "error"), f"{origin}/sitemap2.xml": (200, "<urlset></urlset>")})
    assert discover_sitemap_urls(non_200, f"{origin}/x", robots_sitemaps=[f"{origin}/sitemap2.xml"]) == []  # type: ignore[arg-type]


def test_discover_sitemap_urls_against_real_server(clean_site) -> None:
    fetcher = Fetcher(FetchOptions(use_cache=False, retries=0))
    urls = discover_sitemap_urls(fetcher, clean_site.url("/"))
    assert urls == [
        clean_site.url("/article"),
        clean_site.url("/docs/"),
        clean_site.url("/docs/install"),
        clean_site.url("/about"),
        clean_site.url("/private/secret"),
        clean_site.url("/file.bin"),
    ]
