"""Sitemap discovery and parsing (urlset, sitemapindex and gzip)."""

from __future__ import annotations

import gzip
import re
import zlib
from collections import deque
from html import unescape
from urllib.parse import urlsplit

from .errors import InvalidURLError
from .fetch import Fetcher
from .urls import normalize_url

_LOC_RE = re.compile(r"<loc\b[^>]*>\s*(.*?)\s*</loc>", re.I | re.S)
_INDEX_RE = re.compile(r"<sitemapindex\b", re.I)


def parse_sitemap(text: str) -> tuple[str, list[str]]:
    """Return ``(kind, locations)`` where kind is ``urlset`` or ``sitemapindex``."""
    kind = "sitemapindex" if _INDEX_RE.search(text) else "urlset"
    locations = [unescape(match.strip()) for match in _LOC_RE.findall(text)]
    return kind, [loc for loc in locations if loc]


def _maybe_gunzip(data: bytes) -> bytes:
    if data[:2] == b"\x1f\x8b":
        try:
            return gzip.decompress(data)
        except (OSError, EOFError, zlib.error):
            return data
    return data


def _origin(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


def discover_sitemap_urls(
    fetcher: Fetcher,
    start_url: str,
    *,
    robots_sitemaps: list[str] | None = None,
    max_sitemaps: int = 20,
    max_urls: int = 10000,
    use_cache: bool = True,
) -> list[str]:
    """Fetch sitemap(s) for a site and return discovered page URLs in order."""
    origin = _origin(start_url)
    queue: deque[str] = deque()
    seen_maps: set[str] = set()
    for entry in robots_sitemaps or []:
        if entry not in seen_maps:
            seen_maps.add(entry)
            queue.append(entry)
    default_map = origin + "/sitemap.xml"
    if default_map not in seen_maps:
        seen_maps.add(default_map)
        queue.append(default_map)

    results: list[str] = []
    seen_urls: set[str] = set()
    fetched_maps = 0
    while queue and fetched_maps < max_sitemaps and len(results) < max_urls:
        sitemap_url = queue.popleft()
        try:
            response = fetcher.fetch(sitemap_url, use_cache=use_cache)
        except Exception:
            continue
        fetched_maps += 1
        if response.status != 200 or not response.body:
            continue
        raw = _maybe_gunzip(response.body)
        text = raw.decode("utf-8", errors="replace")
        kind, locations = parse_sitemap(text)
        if kind == "sitemapindex":
            for location in locations:
                if location not in seen_maps and len(seen_maps) < max_sitemaps * 2:
                    seen_maps.add(location)
                    queue.append(location)
            continue
        for location in locations:
            try:
                normalized = normalize_url(location)
            except (InvalidURLError, ValueError):
                continue
            if normalized not in seen_urls:
                seen_urls.add(normalized)
                results.append(normalized)
                if len(results) >= max_urls:
                    break
    return results
