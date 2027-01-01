"""Tests for the breadth-first crawler and its client integration."""

from __future__ import annotations

import json

import pytest

from sluice.crawl import CrawlOptions, crawl_site
from sluice.errors import RobotDisallowedError


def _urls(result) -> list[str]:
    return [page.url for page in result.pages]


def test_crawl_options_validation() -> None:
    with pytest.raises(ValueError):
        CrawlOptions(max_pages=0)
    with pytest.raises(ValueError):
        CrawlOptions(max_depth=-1)
    with pytest.raises(ValueError):
        CrawlOptions(concurrency=0)
    summary = CrawlOptions(max_pages=3, include_paths=["/docs/"]).summary()
    assert summary["max_pages"] == 3 and summary["include_paths"] == ["/docs/"] and summary["respect_robots"] is True


def test_crawl_breadth_first_order_depths_and_robots(clean_site, app) -> None:
    clean_site.reset()
    result = app.crawl(clean_site.url("/"), max_pages=20, max_depth=2, concurrency=1)
    assert result.status == "completed"
    assert result.start_url == clean_site.url("/")
    assert result.errors == []
    assert _urls(result) == [
        clean_site.url("/"),
        clean_site.url("/article"),
        clean_site.url("/docs/"),
        clean_site.url("/about"),
        clean_site.url("/pricing"),
        clean_site.url("/docs/install"),
        clean_site.url("/docs/usage"),
    ]
    assert [page.depth for page in result.pages] == [0, 1, 1, 1, 1, 2, 2]
    article = result.pages[1].document
    assert "# The Sluice Article" in article.markdown
    assert "Sidebar noise" not in article.markdown
    assert result.completed == 7 and result.failed == 0 and result.total == 7
    assert result.duration_ms >= 0
    # robots.txt was consulted for the crawl; private pages never requested.
    assert not any(path.startswith("/private/") for _, path in clean_site.state.requests)
    payload = result.to_dict()
    assert payload["status"] == "completed" and len(payload["data"]) == 7
    assert payload["data"][0]["url"] == clean_site.url("/") and payload["data"][0]["depth"] == 0


def test_crawl_max_pages_and_max_depth(clean_site, app) -> None:
    one = app.crawl(clean_site.url("/"), max_pages=1)
    assert _urls(one) == [clean_site.url("/")]
    two = app.crawl(clean_site.url("/"), max_pages=2, concurrency=1)
    assert _urls(two) == [clean_site.url("/"), clean_site.url("/article")]
    shallow = app.crawl(clean_site.url("/"), max_depth=0)
    assert _urls(shallow) == [clean_site.url("/")]
    level_one = app.crawl(clean_site.url("/"), max_depth=1, concurrency=1)
    assert _urls(level_one) == [
        clean_site.url("/"),
        clean_site.url("/article"),
        clean_site.url("/docs/"),
        clean_site.url("/about"),
        clean_site.url("/pricing"),
    ]


def test_crawl_include_and_exclude_patterns(clean_site, app) -> None:
    only_docs = app.crawl(clean_site.url("/"), include_paths=[r"/docs/"], max_depth=2)
    assert _urls(only_docs) == [
        clean_site.url("/"),
        clean_site.url("/docs/"),
        clean_site.url("/docs/install"),
        clean_site.url("/docs/usage"),
    ]
    without = app.crawl(clean_site.url("/"), exclude_paths=[r"/article", r"/pricing"], max_depth=1, concurrency=1)
    assert _urls(without) == [clean_site.url("/"), clean_site.url("/docs/"), clean_site.url("/about")]


def test_crawl_sitemap_seeding_filters_robots_and_binaries(clean_site, app) -> None:
    clean_site.reset()
    result = app.crawl(clean_site.url("/"), use_sitemap=True, max_pages=3, concurrency=1)
    # Start URL first, then sitemap entries in document order, capped by max_pages.
    assert _urls(result) == [clean_site.url("/"), clean_site.url("/article"), clean_site.url("/docs/")]
    big = app.crawl(clean_site.url("/"), use_sitemap=True, max_pages=50, max_depth=0, concurrency=1)
    urls = _urls(big)
    assert clean_site.url("/private/secret") not in urls
    assert clean_site.url("/file.bin") not in urls
    assert set(urls) == {
        clean_site.url("/"),
        clean_site.url("/article"),
        clean_site.url("/docs/"),
        clean_site.url("/docs/install"),
        clean_site.url("/about"),
    }
    assert any(path == "/sitemap.xml" for _, path in clean_site.state.requests)


def test_crawl_start_blocked_by_robots(clean_site, app) -> None:
    with pytest.raises(RobotDisallowedError) as excinfo:
        app.crawl(clean_site.url("/private/secret"))
    assert excinfo.value.url == clean_site.url("/private/secret")
    allowed = app.crawl(clean_site.url("/private/secret"), respect_robots=False, max_depth=0)
    assert _urls(allowed) == [clean_site.url("/private/secret")]


def test_crawl_progress_callback_and_totals(clean_site, app) -> None:
    events: list[tuple[str, int, int]] = []

    def on_progress(result, page, error) -> None:
        assert (page is None) != (error is None)
        events.append((page.url if page else error.url, result.completed, result.failed))

    result = app.crawl(clean_site.url("/"), max_depth=0, concurrency=1, on_progress=on_progress)
    assert events == [(clean_site.url("/"), 1, 0)]
    assert result.completed == 1


def test_crawl_cancellation(clean_site, app) -> None:
    processed = 0

    def on_progress(result, page, error) -> None:
        nonlocal processed
        processed += 1

    result = app.crawl(
        clean_site.url("/"),
        max_depth=2,
        concurrency=1,
        on_progress=on_progress,
        should_stop=lambda: processed >= 1,
    )
    assert result.status == "cancelled"
    # The in-flight start page completes; nothing further is scheduled.
    assert _urls(result) == [clean_site.url("/")]


def test_crawl_stops_immediately_when_already_cancelled(clean_site, app) -> None:
    result = app.crawl(clean_site.url("/"), max_depth=2, concurrency=1, should_stop=lambda: True)
    assert result.status == "cancelled"
    assert result.pages == []


def test_crawl_stop_via_storage_cancel_request(clean_site, app) -> None:
    job_id = "canceljob00000000000000000000001"
    app.storage.create_job("crawl", {"url": clean_site.url("/")}, job_id=job_id)
    app.storage.request_cancel(job_id)
    result = app.crawl(clean_site.url("/"), job_id=job_id, concurrency=1)
    assert result.status == "cancelled"
    job = app.storage.get_job(job_id)
    assert job["status"] == "cancelled"


def test_crawl_job_storage_chunks_and_indexing(clean_site, app) -> None:
    job_id = "crawljob00000000000000000000001"
    result = app.crawl(
        clean_site.url("/"),
        job_id=job_id,
        max_depth=0,
        chunk=True,
        index=True,
        max_chars=200,
        overlap=20,
    )
    assert result.id == job_id
    assert result.pages[0].document.chunks
    assert all(chunk.url == clean_site.url("/") for chunk in result.pages[0].document.chunks)
    assert app.storage.kb_stats()["documents"] == 1
    job = app.storage.get_job(job_id)
    assert job is not None
    assert job["kind"] == "crawl" and job["status"] == "completed"
    assert job["total"] == 1 and job["completed"] == 1 and job["failed"] == 0
    assert job["params"]["url"] == clean_site.url("/") and job["params"]["chunk"] is True
    assert job["params"]["index"] is True
    stored = job["result"]
    assert stored["id"] == job_id and stored["status"] == "completed"
    assert stored["data"][0]["chunks"][0]["heading_path"] == ["Welcome to Example"]
    json.loads(json.dumps(job))  # the stored job is plain JSON


def test_crawl_failure_records_job_error(clean_site, app) -> None:
    with pytest.raises(RobotDisallowedError):
        app.crawl(clean_site.url("/private/secret"), job_id="failedjob0000000000000000000001")
    job = app.storage.get_job("failedjob0000000000000000000001")
    assert job is not None and job["status"] == "failed"
    assert job["error"]["code"] == "robots_disallowed"
    assert job["error"]["http_status"] == 403


def test_crawl_site_direct_with_custom_options(clean_site, app) -> None:
    options = CrawlOptions(max_pages=3, max_depth=1, concurrency=1, only_main=False, cache=False)
    result = crawl_site(app.scraper, clean_site.url("/"), options)
    assert result.config["max_pages"] == 3 and result.config["only_main"] is False
    assert _urls(result) == [clean_site.url("/"), clean_site.url("/article"), clean_site.url("/docs/")]
    # only_main=False keeps comment sections in the Markdown.
    assert "Great post! First!" in result.pages[1].document.markdown
    assert result.pages[1].document.chunks is None


def test_crawl_follows_and_reports_http_errors(clean_site, app) -> None:
    # Graft a temporary page with a broken link onto the existing site by
    # crawling a 404 start URL directly: the error is recorded, not raised.
    result = app.crawl(clean_site.url("/status/404"), max_depth=0, respect_robots=False)
    assert result.status == "completed"
    assert result.pages == []
    assert result.failed == 1 and result.completed == 0
    error = result.errors[0]
    assert error.url == clean_site.url("/status/404")
    assert error.code == "http_error" and error.status == 404
    assert error.to_dict()["status"] == 404
