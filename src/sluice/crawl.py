"""Breadth-first, polite, concurrent website crawler."""

from __future__ import annotations

import itertools
import time
import uuid
from collections import deque
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import asdict, dataclass, field
from typing import Any

from .errors import InvalidURLError, RobotDisallowedError, SluiceError
from .escalation import normalize_mode, summarize_escalations
from .models import CrawlError, CrawlPage, CrawlResult
from .quality import validate_max_tokens
from .robots import RobotsCache
from .scrape import Scraper, iso_timestamp
from .sitemap import discover_sitemap_urls
from .urls import (
    coerce_url,
    compile_patterns,
    normalize_url,
    same_site,
    url_allowed,
)


@dataclass
class CrawlOptions:
    max_pages: int = 20
    max_depth: int = 2
    concurrency: int = 4
    delay: float = 0.0
    include_paths: list[str] = field(default_factory=list)
    exclude_paths: list[str] = field(default_factory=list)
    allow_subdomains: bool = False
    respect_robots: bool = True
    use_sitemap: bool = False
    only_main: bool = True
    cache: bool = True
    cache_ttl: float = 3600.0
    include_html: bool = False
    escalate: str | None = None
    max_escalations: int | None = None
    max_tokens: int | None = None

    def __post_init__(self) -> None:
        if self.max_pages < 1:
            raise ValueError("max_pages must be at least 1")
        if self.max_depth < 0:
            raise ValueError("max_depth must be zero or greater")
        if self.concurrency < 1:
            raise ValueError("concurrency must be at least 1")
        if self.escalate is not None:
            self.escalate = normalize_mode(self.escalate)
        if self.max_escalations is not None and (
            isinstance(self.max_escalations, bool)
            or not isinstance(self.max_escalations, int)
            or self.max_escalations < 0
        ):
            raise ValueError("max_escalations must be zero or greater")
        if self.max_tokens is not None:
            self.max_tokens = validate_max_tokens(self.max_tokens)

    def summary(self) -> dict[str, Any]:
        data = asdict(self)
        return data


ProgressCallback = Callable[[CrawlResult, CrawlPage | None, CrawlError | None], None]


def crawl_site(
    scraper: Scraper,
    start_url: str,
    options: CrawlOptions | None = None,
    *,
    job_id: str | None = None,
    on_progress: ProgressCallback | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> CrawlResult:
    """Crawl a site breadth-first, respecting robots.txt and path filters."""
    options = options or CrawlOptions()
    start = normalize_url(coerce_url(start_url), strip_fragment=True)
    include = compile_patterns(options.include_paths)
    exclude = compile_patterns(options.exclude_paths)
    robots = RobotsCache(scraper.fetcher) if (options.respect_robots or options.use_sitemap) else None

    if options.respect_robots and robots is not None and not robots.can_fetch(start):
        raise RobotDisallowedError(f"Blocked by robots.txt: {start}", url=start)

    seen: dict[str, int] = {}
    counter = itertools.count()
    queue: deque[tuple[str, int]] = deque()

    def enqueue(candidate: str, depth: int) -> bool:
        if candidate in seen:
            return False
        if not same_site(candidate, start, allow_subdomains=options.allow_subdomains):
            return False
        if not url_allowed(candidate, include=include, exclude=exclude, skip_binary=True):
            return False
        if robots is not None and options.respect_robots and not robots.can_fetch(candidate):
            return False
        if len(seen) >= options.max_pages:
            return False
        seen[candidate] = next(counter)
        queue.append((candidate, depth))
        return True

    seen[start] = next(counter)
    queue.append((start, 0))

    if options.use_sitemap and robots is not None:
        try:
            sitemap_urls = discover_sitemap_urls(
                scraper.fetcher,
                start,
                robots_sitemaps=robots.sitemaps(start),
                max_urls=max(options.max_pages * 5, 500),
                use_cache=options.cache,
            )
        except Exception:
            sitemap_urls = []
        for entry in sitemap_urls:
            if len(seen) >= options.max_pages:
                break
            try:
                candidate = normalize_url(entry, strip_fragment=True, strip_tracking=True)
            except (InvalidURLError, ValueError):
                continue
            enqueue(candidate, 0)

    started_at = iso_timestamp()
    started = time.monotonic()
    budget = scraper.escalation.make_budget(options.max_escalations)
    result = CrawlResult(
        id=job_id or uuid.uuid4().hex,
        status="running",
        start_url=start,
        created_at=started_at,
        config=options.summary(),
    )

    def delay_for(url: str) -> float:
        delay = max(0.0, options.delay)
        if robots is not None:
            crawl_delay = robots.for_url(url).crawl_delay
            if crawl_delay:
                delay = max(delay, float(crawl_delay))
        return delay

    def process(url: str, depth: int):
        return scraper.scrape(
            url,
            only_main=options.only_main,
            respect_robots=False,  # already enforced when the URL was enqueued
            include_html=options.include_html,
            use_cache=options.cache,
            cache_ttl=options.cache_ttl,
            limiter_delay=delay_for(url),
            escalate=options.escalate,
            budget=budget,
            max_tokens=options.max_tokens,
        )

    pending: dict[Future, tuple[str, int]] = {}
    cancelled = False

    def stop_requested() -> bool:
        if should_stop is None:
            return False
        try:
            return bool(should_stop())
        except Exception:  # pragma: no cover - defensive
            return False

    with ThreadPoolExecutor(max_workers=options.concurrency, thread_name_prefix="sluice-crawl") as executor:
        while True:
            if stop_requested():
                cancelled = True
            while queue and len(pending) < options.concurrency and not cancelled:
                url, depth = queue.popleft()
                future = executor.submit(process, url, depth)
                pending[future] = (url, depth)
            if not pending:
                break
            if cancelled:
                for future in list(pending):
                    future.cancel()
            done, _ = wait(list(pending.keys()), return_when=FIRST_COMPLETED)
            for future in done:
                url, depth = pending.pop(future)
                if future.cancelled():
                    continue
                exception = future.exception()
                if exception is not None:
                    if isinstance(exception, SluiceError):
                        error = CrawlError(
                            url=url,
                            depth=depth,
                            code=exception.code,
                            message=exception.message,
                            status=exception.status,
                        )
                    else:
                        error = CrawlError(url=url, depth=depth, code="error", message=str(exception))
                    result.errors.append(error)
                    if on_progress is not None:
                        on_progress(result, None, error)
                    continue
                document = future.result()
                page = CrawlPage(url=url, depth=depth, document=document)
                result.pages.append(page)
                if on_progress is not None:
                    on_progress(result, page, None)
                if depth < options.max_depth and not cancelled and not stop_requested():
                    for link in document.links:
                        if len(seen) >= options.max_pages:
                            break
                        try:
                            candidate = normalize_url(link.url, strip_fragment=True, strip_tracking=True)
                        except (InvalidURLError, ValueError):
                            continue
                        enqueue(candidate, depth + 1)
            if cancelled:
                # Let in-flight requests finish, but never schedule more work.
                continue

    result.pages.sort(key=lambda page: seen.get(page.url, 10**9))
    result.errors.sort(key=lambda error: seen.get(error.url, 10**9))
    result.escalation = summarize_escalations(
        [page.document for page in result.pages], budget
    )
    result.status = "cancelled" if cancelled else "completed"
    result.duration_ms = (time.monotonic() - started) * 1000.0
    return result
