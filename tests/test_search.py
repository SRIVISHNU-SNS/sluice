"""Tests for web search (DuckDuckGo HTML, Brave API) and result parsing."""

from __future__ import annotations

import pytest

from sluice.config import Config
from sluice.errors import SearchError
from sluice.fetch import Fetcher, FetchOptions
from sluice.models import SearchResult
from sluice.search import (
    SearchClient,
    _clean_ddg_href,
    parse_brave_json,
    parse_ddg_html,
)


@pytest.fixture()
def searcher(clean_site, app) -> SearchClient:
    app.search_client.ddg_url = clean_site.url("/ddg")
    app.search_client.brave_url = clean_site.url("/brave")
    return app.search_client


@pytest.mark.parametrize(
    ("href", "expected"),
    [
        ("", None),
        ("   ", None),
        (
            "//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Farticle&rut=abc",
            "https://example.com/article",
        ),
        ("https://duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2F%3Fa%3D1%26b%3D2", "https://example.com/?a=1&b=2"),
        ("https://example.com/plain", "https://example.com/plain"),
        ("//example.com/protocol-relative", "https://example.com/protocol-relative"),
        ("javascript:alert(1)", None),
        ("mailto:someone@example.com", None),
        ("ftp://example.com/file", None),
        ("/relative/path", None),
        ("http://[::1", None),
    ],
)
def test_clean_ddg_href(href: str, expected: str | None) -> None:
    assert _clean_ddg_href(href) == expected


def test_parse_ddg_html_extracts_dedupes_and_limits() -> None:
    html = """
    <html><body>
      <div class="result">
        <a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fa">First &amp; Best</a>
        <a class="result__snippet" href="#">Snippet <b>one</b></a>
      </div>
      <div class="result">
        <a class="result__a" href="https://example.com/a">Duplicate</a>
        <div class="result__snippet">Dup snippet</div>
      </div>
      <div class="result">
        <a class="result__a" href="https://example.com/b"></a>
      </div>
      <div class="result">
        <a class="result__a" href="javascript:void(0)">Bad scheme</a>
      </div>
      <div class="result">
        <a class="result__a" href="/relative">Relative</a>
      </div>
      <div class="result">
        <a class="result__a" href="https://example.com/c">Nested Link</a>
        <span class="result__snippet">Third   snippet</span>
      </div>
    </body></html>
    """
    results = parse_ddg_html(html)
    assert results == [
        {"title": "First & Best", "url": "https://example.com/a", "snippet": "Snippet one"},
        {"title": "Nested Link", "url": "https://example.com/c", "snippet": "Third snippet"},
    ]
    limited = parse_ddg_html(html, limit=1)
    assert [item["title"] for item in limited] == ["First & Best"]
    assert parse_ddg_html("<html><body></body></html>") == []


def test_parse_brave_json_handles_edge_cases() -> None:
    payload = {
        "web": {
            "results": [
                {"title": "One", "url": "https://example.com/1", "description": "First  result"},
                {"title": "", "url": "https://example.com/missing-title"},
                {"title": "Missing URL"},
                "not a dict",
                {"title": "Two", "url": "https://example.com/2"},
            ]
        }
    }
    results = parse_brave_json(payload)
    assert results == [
        {"title": "One", "url": "https://example.com/1", "snippet": "First result"},
        {"title": "Two", "url": "https://example.com/2", "snippet": ""},
    ]
    assert parse_brave_json({"web": {"results": payload["web"]["results"]}}, limit=1) == results[:1]
    assert parse_brave_json({}) == []
    assert parse_brave_json({"web": {}}) == []


def test_ddg_search_end_to_end(clean_site, searcher: SearchClient) -> None:
    results = searcher.search("sluice markdown", limit=5)
    assert [r.position for r in results] == [1, 2, 3]
    assert [r.title for r in results] == ["Featured Sluice Article", "Install Guide", "External Result"]
    assert [r.url for r in results] == [
        clean_site.url("/article"),
        clean_site.url("/docs/install"),
        "https://example.invalid/external",
    ]
    assert results[0].snippet == "A great article about sluices and clean Markdown."
    assert results[1].snippet == "How to install Sluice with zero dependencies."
    assert results[0].markdown is None and results[0].metadata is None
    payload = results[0].to_dict()
    assert set(payload) == {"position", "title", "url", "snippet"}
    assert clean_site.state.requests[0][1].startswith("/ddg?q=sluice+markdown")


def test_ddg_search_limit_and_scraping(clean_site, searcher: SearchClient) -> None:
    limited = searcher.search("sluice", limit=1)
    assert len(limited) == 1
    scraped = searcher.search("sluice", limit=2, scrape=True)
    assert len(scraped) == 2
    first, second = scraped
    assert first.markdown is not None and "# The Sluice Article" in first.markdown
    assert first.metadata is not None and first.metadata.title == "The Sluice Article"
    assert second.markdown is not None and "# Installation" in second.markdown
    data = first.to_dict()
    assert data["markdown"].startswith("# The Sluice Article")
    assert data["metadata"]["title"] == "The Sluice Article"


def test_ddg_errors(clean_site, app, searcher: SearchClient) -> None:
    with pytest.raises(SearchError) as empty:
        searcher.search("   ")
    assert "empty" in empty.value.message.lower()
    with pytest.raises(SearchError) as limited:
        searcher.search("rate-limit me")
    assert "429" in limited.value.message and "brave" in limited.value.message.lower()
    with pytest.raises(SearchError) as unknown:
        searcher.search("sluice", engine="bing")
    assert "Unknown search engine" in unknown.value.message
    # Non-200 (non rate-limit) statuses and transport errors are wrapped too.
    searcher.ddg_url = clean_site.url("/status/404")
    with pytest.raises(SearchError) as not_found:
        searcher.search("sluice")
    assert "HTTP 404" in not_found.value.message
    offline = SearchClient(
        Fetcher(FetchOptions(timeout=1.0, retries=0, use_cache=False)),
        config=app.config,
        ddg_url="http://127.0.0.1:1/ddg",
    )
    with pytest.raises(SearchError) as unreachable:
        offline.search("sluice")
    assert "DuckDuckGo search failed" in unreachable.value.message


def test_brave_search_requires_key(clean_site, searcher: SearchClient) -> None:
    with pytest.raises(SearchError) as missing:
        searcher.search("sluice", engine="brave")
    assert "SLUICE_BRAVE_API_KEY" in missing.value.message


def test_brave_search_end_to_end(clean_site, searcher: SearchClient) -> None:
    searcher.config.brave_api_key = "test-brave-key"
    results = searcher.search("sluice", limit=5, engine="brave")
    assert [r.title for r in results] == ["Brave Result One", "Brave Result Two"]
    assert [r.url for r in results] == [clean_site.url("/article"), clean_site.url("/docs/install")]
    assert results[0].snippet == "From Brave."
    assert results[1].snippet == "Install from Brave."
    assert clean_site.state.last_headers["x-subscription-token"] == "test-brave-key"
    assert len(searcher.search("sluice", limit=1, engine="brave")) == 1
    # Config-selected engine is honoured when engine=None.
    searcher.config.search_engine = "brave"
    assert len(searcher.search("sluice", limit=2, engine=None)) == 2


def test_brave_search_errors(clean_site, searcher: SearchClient) -> None:
    searcher.config.brave_api_key = "wrong-key"
    with pytest.raises(SearchError) as unauthorized:
        searcher.search("sluice", engine="brave")
    assert "HTTP 401" in unauthorized.value.message
    searcher.config.brave_api_key = "test-brave-key"
    searcher.brave_url = clean_site.url("/plain.txt")
    with pytest.raises(SearchError) as bad_json:
        searcher.search("sluice", engine="brave")
    assert "invalid JSON" in bad_json.value.message
    searcher.brave_url = clean_site.url("/status/404")
    with pytest.raises(SearchError) as not_found:
        searcher.search("sluice", engine="brave")
    assert "HTTP 404" in not_found.value.message


def test_search_result_model() -> None:
    result = SearchResult(position=1, title="T", url="https://example.com", snippet="S")
    assert result.to_dict() == {"position": 1, "title": "T", "url": "https://example.com", "snippet": "S"}


def test_search_client_uses_config_engine(clean_site) -> None:
    cfg = Config(home=str(clean_site.base), search_engine="ddg", _env={})
    fetcher = Fetcher(FetchOptions(timeout=2.0, retries=0, use_cache=False))
    client = SearchClient(fetcher, config=cfg, ddg_url=clean_site.url("/ddg"))
    assert len(client.search("anything", limit=2)) == 2
