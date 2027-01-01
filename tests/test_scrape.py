"""Tests for single-page scraping through the high-level client."""

from __future__ import annotations

import pytest

from sluice.errors import (
    HTTPStatusError,
    InvalidURLError,
    RobotDisallowedError,
    UnsupportedContentError,
)


def test_scrape_article_produces_clean_markdown_and_metadata(clean_site, app) -> None:
    url = clean_site.url("/article")
    doc = app.scrape(url)
    assert doc.url == url
    assert doc.final_url == url
    assert doc.raw_html is None

    md = doc.markdown
    assert "# The Sluice Article" in md
    assert "## Introduction" in md
    assert "*noise*" in md
    assert f"[installation guides]({clean_site.url('/docs/install')})" in md
    assert "`clean_markdown()`" in md
    assert "- Clean\n  - Readable\n  - Deterministic" in md
    assert '```python\ndef hello():\n    print("world")\n```' in md
    assert "| Name | Score |" in md and "| --- | ---: |" in md
    assert "| Beta \\| Gamma | 20 |" in md
    assert "> Simplicity is prerequisite for reliability." in md
    assert f"![Cover image]({clean_site.url('/images/cover.png')})" in md
    for noise in ("Sidebar noise", "Footer noise", "Great post", "Home"):
        assert noise not in md

    meta = doc.metadata
    assert meta.title == "The Sluice Article"
    assert meta.description is None
    assert meta.author == "Grace Hopper"
    assert meta.published_time == "2024-01-02T03:04:05Z"
    assert meta.modified_time is None
    assert meta.image == clean_site.url("/images/cover.png")
    assert meta.keywords == ["water", "web", "testing"]
    assert meta.lang == "en"
    assert meta.open_graph == {"image": "/images/cover.png"}
    assert meta.twitter == {"card": "summary_large_image"}
    assert len(meta.json_ld) == 1
    assert [h["text"] for h in meta.headings] == ["The Sluice Article", "Introduction", "Features"]
    assert meta.images_count == 1
    assert meta.links_count == len(doc.links) == 3
    assert meta.word_count > 25
    assert meta.status_code == 200
    assert "text/html" in meta.content_type
    assert meta.source == "html"
    assert meta.charset == "utf-8"
    assert meta.fetched_at.endswith("Z")
    assert meta.from_cache is False
    assert meta.final_url == url

    assert "first" not in doc.text.lower()
    assert "Great sluices separate signal from noise" in doc.text
    assert "def hello():\n    print(\"world\")" in doc.text
    assert "Sidebar noise" not in doc.text
    assert [link.url for link in doc.links] == [
        clean_site.url("/"),
        clean_site.url("/about"),
        clean_site.url("/docs/install"),
    ]


def test_scrape_index_page_keeps_main_content_and_links(clean_site, app) -> None:
    doc = app.scrape(clean_site.url("/"))
    assert "# Welcome to Example" in doc.markdown
    assert "Copyright Example" not in doc.markdown
    assert "Site Header" not in doc.markdown
    assert [link.url for link in doc.links] == [
        clean_site.url("/"),
        clean_site.url("/article"),
        clean_site.url("/docs/"),
        clean_site.url("/about"),
        clean_site.url("/pricing"),
    ]
    assert doc.metadata.title == "Example Site — Home"
    assert doc.metadata.description == "A small site for testing."
    assert doc.metadata.site_name == "Example"
    assert doc.metadata.canonical == clean_site.url("/")
    assert doc.metadata.favicon == clean_site.url("/favicon.ico")
    assert doc.metadata.lang == "en"
    assert doc.metadata.author == "Ada Lovelace"  # from the WebSite JSON-LD author object
    assert doc.metadata.open_graph["title"] == "Example Site"


def test_scrape_full_page_keeps_non_main_sections(clean_site, app) -> None:
    doc = app.scrape(clean_site.url("/article"), only_main=False)
    assert "# The Sluice Article" in doc.markdown
    assert "Great post! First!" in doc.markdown
    # Chrome elements are still skipped by the Markdown renderer.
    assert "Sidebar noise" not in doc.markdown
    assert "Footer noise" not in doc.markdown
    assert doc.metadata.author == "Grace Hopper"


def test_scrape_include_html_and_chunks(clean_site, app) -> None:
    doc = app.scrape(clean_site.url("/article"), include_html=True, chunk=True, max_chars=300, overlap=30)
    assert doc.raw_html is not None and "<article" in doc.raw_html and "Sidebar noise" in doc.raw_html
    assert doc.chunks is not None and len(doc.chunks) >= 2
    headings = {chunk.heading for chunk in doc.chunks}
    assert "Introduction" in headings
    assert all(chunk.url == clean_site.url("/article") for chunk in doc.chunks)
    assert all(chunk.title == "The Sluice Article" for chunk in doc.chunks)
    payload = doc.to_dict(include_html=True, include_chunks=True)
    assert "html" in payload and "chunks" in payload
    assert payload["chunks"][0]["heading_path"][0] == "The Sluice Article"
    default_payload = doc.to_dict()
    assert "html" not in default_payload and "chunks" not in default_payload


def test_scrape_tiny_page_falls_back_gracefully(clean_site, app) -> None:
    doc = app.scrape(clean_site.url("/tiny"))
    assert doc.markdown.strip() == "Hi"
    assert doc.text.strip() == "Hi"
    assert doc.metadata.title == "Tiny"


def test_scrape_redirect_updates_final_url(clean_site, app) -> None:
    doc = app.scrape(clean_site.url("/redirect"))
    assert doc.url == clean_site.url("/redirect")
    assert doc.final_url == clean_site.url("/article")
    assert doc.metadata.final_url == clean_site.url("/article")
    assert "# The Sluice Article" in doc.markdown
    assert any(link.url == clean_site.url("/docs/install") for link in doc.links)


def test_scrape_gzip_response(clean_site, app) -> None:
    doc = app.scrape(clean_site.url("/gzip"))
    assert doc.metadata.title == "Compressed Page"
    assert "decoded transparently" in doc.markdown


def test_scrape_json_text_and_binary(clean_site, app) -> None:
    json_doc = app.scrape(clean_site.url("/api.json"))
    assert json_doc.metadata.source == "json"
    assert json_doc.markdown.startswith("```json\n")
    assert '"name": "sluice"' in json_doc.markdown
    assert json_doc.text.startswith("{")
    assert json_doc.metadata.title is None

    text_doc = app.scrape(clean_site.url("/plain.txt"))
    assert text_doc.metadata.source == "text"
    assert text_doc.markdown == "Hello plain text.\nSecond line."
    assert text_doc.text == "Hello plain text.\nSecond line."

    with pytest.raises(UnsupportedContentError) as excinfo:
        app.scrape(clean_site.url("/file.bin"))
    assert excinfo.value.url == clean_site.url("/file.bin")
    assert excinfo.value.http_status == 415


def test_scrape_http_errors_and_raise_for_status(clean_site, app) -> None:
    with pytest.raises(HTTPStatusError) as excinfo:
        app.scrape(clean_site.url("/status/404"))
    err = excinfo.value
    assert err.status == 404 and err.http_status == 404
    assert err.url == clean_site.url("/status/404")
    assert err.retryable is False
    with pytest.raises(HTTPStatusError) as server_err:
        app.scrape(clean_site.url("/status/500"))
    assert server_err.value.status == 500 and server_err.value.retryable is True

    doc = app.scrape(clean_site.url("/status/404"), raise_for_status=False)
    assert doc.metadata.status_code == 404
    assert "Not Found" in doc.markdown


def test_scrape_respects_robots_when_asked(clean_site, app) -> None:
    with pytest.raises(RobotDisallowedError):
        app.scrape(clean_site.url("/private/secret"), respect_robots=True)
    allowed = app.scrape(clean_site.url("/article"), respect_robots=True)
    assert "# The Sluice Article" in allowed.markdown
    # Without the flag, the same URL is fetched normally.
    assert app.scrape(clean_site.url("/private/secret")).metadata.title == "Secret"


def test_scrape_invalid_url(app) -> None:
    with pytest.raises(InvalidURLError):
        app.scrape("ftp://example.com/file")
    with pytest.raises(InvalidURLError):
        app.scrape("not a real url")


def test_scrape_coerces_scheme_less_url(clean_site, app) -> None:
    # http:// URLs without an explicit scheme are coerced to https and thus fail
    # against the plain-HTTP fixture server; this documents that behaviour.
    host = clean_site.base.removeprefix("http://")
    from sluice.errors import FetchError

    with pytest.raises((FetchError, InvalidURLError)):
        app.scrape(host)


def test_scrape_indexes_when_requested(clean_site, app) -> None:
    app.scrape(clean_site.url("/docs/install"), index=True)
    assert app.storage.kb_stats()["documents"] == 1
    hits = app.kb_search("installation requirements")
    assert hits and hits[0].url == clean_site.url("/docs/install")


def test_scrape_uses_cache_when_enabled(clean_site, cached_app) -> None:
    first = cached_app.scrape(clean_site.url("/about"))
    second = cached_app.scrape(clean_site.url("/about"))
    assert first.metadata.from_cache is False
    assert second.metadata.from_cache is True
    assert second.markdown == first.markdown
    bypass = cached_app.scrape(clean_site.url("/about"), cache=False)
    assert bypass.metadata.from_cache is False
