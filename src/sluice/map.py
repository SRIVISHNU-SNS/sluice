"""Site mapping: fast URL discovery from sitemaps, links and an optional deep crawl."""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable

from .dom import decode_html, parse_html
from .errors import HTTPStatusError, InvalidURLError, RobotDisallowedError, SluiceError
from .fetch import FetchResponse
from .links import base_href, extract_links
from .metadata import extract_metadata
from .models import MapEntry
from .robots import RobotsCache
from .scrape import HTML_MIMES, Scraper, _mime
from .sitemap import discover_sitemap_urls
from .urls import (
    coerce_url,
    compile_patterns,
    normalize_url,
    same_site,
    url_allowed,
)


def _fetch_links(
    scraper: Scraper,
    url: str,
    *,
    allow_subdomains: bool,
    delay: float,
    use_cache: bool = True,
) -> tuple[list[str], str | None]:
    fetcher = scraper.fetcher
    response: FetchResponse = fetcher.fetch(url, limiter_delay=delay, use_cache=use_cache)
    if response.status >= 400:
        raise HTTPStatusError(
            f"HTTP {response.status} for {response.final_url}", url=response.final_url, status=response.status
        )
    mime = _mime(response.content_type)
    if mime and mime not in HTML_MIMES:
        return [], None
    html, _ = decode_html(response.body, response.content_type)
    root = parse_html(html)
    base = base_href(root, response.final_url)
    meta = extract_metadata(root, base)
    links = extract_links(root, base, same_site_only=True, allow_subdomains=allow_subdomains)
    return [link.url for link in links], meta.get("title")


def map_site(
    scraper: Scraper,
    url: str,
    *,
    limit: int = 100,
    use_sitemap: bool = True,
    deep: bool = False,
    search: str | None = None,
    include_paths: Iterable[str] = (),
    exclude_paths: Iterable[str] = (),
    respect_robots: bool = True,
    allow_subdomains: bool = False,
    max_fetch: int | None = None,
) -> list[MapEntry]:
    """Discover URLs on a site from its sitemap and link graph."""
    if limit < 1:
        raise ValueError("limit must be at least 1")
    start = normalize_url(coerce_url(url), strip_fragment=True)
    include = compile_patterns(include_paths)
    exclude = compile_patterns(exclude_paths)
    robots = RobotsCache(scraper.fetcher) if (respect_robots or use_sitemap) else None

    if respect_robots and robots is not None and not robots.can_fetch(start):
        raise RobotDisallowedError(f"Blocked by robots.txt: {start}", url=start)

    entries: dict[str, MapEntry] = {}
    collection_cap = max(limit * 10, 2000)

    def add(candidate: str, source: str) -> bool:
        if candidate in entries:
            return False
        if not same_site(candidate, start, allow_subdomains=allow_subdomains):
            return False
        if not url_allowed(candidate, include=include, exclude=exclude, skip_binary=True):
            return False
        if respect_robots and robots is not None and not robots.can_fetch(candidate):
            return False
        if len(entries) >= collection_cap:
            return False
        entries[candidate] = MapEntry(url=candidate, source=source)
        return True

    def delay_for(target: str) -> float:
        if robots is not None:
            crawl_delay = robots.for_url(target).crawl_delay
            if crawl_delay:
                return float(crawl_delay)
        return 0.0

    add(start, "start")

    if use_sitemap:
        sitemaps = robots.sitemaps(start) if robots is not None else []
        try:
            discovered = discover_sitemap_urls(
                scraper.fetcher,
                start,
                robots_sitemaps=sitemaps,
                max_urls=collection_cap + 500,
            )
        except Exception:
            discovered = []
        for raw_url in discovered:
            if len(entries) >= collection_cap:
                break
            try:
                candidate = normalize_url(raw_url, strip_fragment=True, strip_tracking=True)
            except (InvalidURLError, ValueError):
                continue
            add(candidate, "sitemap")

    initial_links: list[str] = []
    try:
        links, title = _fetch_links(
            scraper, start, allow_subdomains=allow_subdomains, delay=delay_for(start)
        )
        if title and start in entries:
            entries[start].title = title
        for link in links:
            if len(entries) >= collection_cap:
                break
            if add(link, "link"):
                initial_links.append(link)
    except SluiceError:
        pass

    visited: set[str] = {start}

    if deep:
        budget = max_fetch if max_fetch is not None else min(max(limit, 10), 50)
        queue: deque[str] = deque(initial_links)
        for existing in list(entries.keys()):
            if existing != start and existing not in queue:
                queue.append(existing)
            if len(queue) >= budget * 4:
                break
        fetched = 0
        while queue and fetched < budget and len(entries) < collection_cap:
            page_url = queue.popleft()
            if page_url in visited:
                continue
            visited.add(page_url)
            fetched += 1
            try:
                links, title = _fetch_links(
                    scraper, page_url, allow_subdomains=allow_subdomains, delay=delay_for(page_url)
                )
            except SluiceError:
                continue
            if title and page_url in entries:
                entries[page_url].title = title
            for link in links:
                if add(link, "crawl"):
                    queue.append(link)

    ordered = list(entries.values())
    if search and search.strip():
        tokens = search.lower().split()
        ordered = [
            entry
            for entry in ordered
            if all(token in (entry.url + " " + (entry.title or "")).lower() for token in tokens)
        ]
    return ordered[:limit]
