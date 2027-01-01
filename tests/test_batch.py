"""Tests for concurrent batch scraping."""

from __future__ import annotations

from sluice.batch import scrape_batch


def test_batch_keeps_input_order_and_collects_errors(clean_site, app) -> None:
    urls = [
        clean_site.url("/docs/install"),
        clean_site.url("/status/404"),
        clean_site.url("/article"),
        clean_site.url("/file.bin"),
        clean_site.url("/plain.txt"),
    ]
    result = app.batch(urls, concurrency=3, include_html=True)
    assert result.completed == 3 and result.failed == 2 and result.total == 5
    assert [doc.url for doc in result.results] == [urls[0], urls[2], urls[4]]
    assert [err.url for err in result.errors] == [urls[1], urls[3]]
    assert result.errors[0].code == "http_error" and result.errors[0].status == 404
    assert result.errors[1].code == "unsupported_content"
    assert "application/pdf" in result.errors[1].message
    assert result.duration_ms >= 0
    payload = result.to_dict()
    assert payload["total"] == 5 and payload["completed"] == 3 and payload["failed"] == 2
    successes = [item for item in payload["results"] if item["success"]]
    failures = [item for item in payload["results"] if not item["success"]]
    assert len(successes) == 3 and len(failures) == 2
    assert "# Installation" in successes[0]["data"]["markdown"]
    assert failures[0]["error"]["status"] == 404
    assert all("html" not in item["data"] for item in successes)
    with_html = result.to_dict(include_html=True)
    html_docs = [
        item["data"]["html"] for item in with_html["results"] if item["success"] and "html" in item["data"]
    ]
    assert len(html_docs) == 3 and any("<article" in html for html in html_docs)


def test_batch_empty_and_blank_inputs(clean_site, app) -> None:
    assert app.batch([]).total == 0
    assert app.batch(["", "   "]).total == 0
    direct = scrape_batch(app.scraper, ["  ", clean_site.url("/tiny")], concurrency=0)
    assert direct.completed == 1 and direct.total == 1


def test_batch_include_html_index_and_robots(clean_site, app) -> None:
    result = app.batch(
        [clean_site.url("/article"), clean_site.url("/private/secret")],
        include_html=True,
        respect_robots=True,
        index=True,
    )
    assert result.completed == 1 and result.failed == 1
    assert result.errors[0].code == "robots_disallowed"
    assert result.results[0].raw_html is not None
    hits = app.kb_search("simplicity prerequisite reliability")
    assert hits and hits[0].url == clean_site.url("/article")


def test_batch_only_main_toggle(clean_site, app) -> None:
    main = app.batch([clean_site.url("/article")])
    full = app.batch([clean_site.url("/article")], only_main=False)
    assert "Great post! First!" not in main.results[0].markdown
    assert "Great post! First!" in full.results[0].markdown
