"""Concurrent batch scraping."""

from __future__ import annotations

import time
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from .errors import SluiceError
from .escalation import summarize_escalations
from .models import BatchResult, CrawlError, Document
from .scrape import Scraper


def scrape_batch(
    scraper: Scraper,
    urls: Iterable[str],
    *,
    concurrency: int = 4,
    scrape_kwargs: dict[str, Any] | None = None,
) -> BatchResult:
    """Scrape many URLs concurrently, keeping successful results in input order."""
    url_list = [str(url).strip() for url in urls if str(url).strip()]
    kwargs = dict(scrape_kwargs or {})
    started = time.monotonic()
    result = BatchResult()
    if not url_list:
        return result
    workers = max(1, min(int(concurrency), len(url_list)))

    def worker(target: str) -> Document | CrawlError:
        try:
            return scraper.scrape(target, **kwargs)
        except SluiceError as exc:
            return CrawlError(
                url=target, depth=0, code=exc.code, message=exc.message, status=exc.status
            )
        except Exception as exc:  # pragma: no cover - defensive
            return CrawlError(url=target, depth=0, code="error", message=str(exc))

    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="sluice-batch") as executor:
        outcomes = list(executor.map(worker, url_list))

    for outcome in outcomes:
        if isinstance(outcome, Document):
            result.results.append(outcome)
        else:
            result.errors.append(outcome)
    documents = [doc for doc in result.results if isinstance(doc, Document)]
    result.escalation = summarize_escalations(documents, kwargs.get("budget"))
    result.duration_ms = (time.monotonic() - started) * 1000.0
    return result
