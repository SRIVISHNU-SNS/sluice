"""Web search (DuckDuckGo HTML and Brave Search API) with optional result scraping."""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

from .config import Config
from .dom import Element, find_all, parse_html, text_content, walk
from .errors import SearchError, SluiceError
from .fetch import Fetcher
from .links import collapse_ws
from .models import SearchResult
from .scrape import Scraper

DDG_HTML_URL = "https://html.duckduckgo.com/html/"
BRAVE_SEARCH_URL = "https://api.search.brave.com/res/v1/web/search"


def _clean_ddg_href(href: str) -> str | None:
    href = href.strip()
    if not href:
        return None
    if href.startswith("//"):
        href = "https:" + href
    try:
        parts = urlsplit(href)
    except ValueError:
        return None
    if "duckduckgo.com" in (parts.hostname or "").lower():
        params = parse_qs(parts.query)
        target = (params.get("uddg") or [None])[0]
        if target:
            href = target
    if href.startswith("//"):
        href = "https:" + href
    try:
        scheme = urlsplit(href).scheme.lower()
    except ValueError:
        return None
    return href if scheme in ("http", "https") else None


def parse_ddg_html(html: str, limit: int = 10) -> list[dict[str, Any]]:
    """Parse a DuckDuckGo HTML results page into raw result dicts."""
    root = parse_html(html)
    results: list[dict[str, Any]] = []
    seen: set[str] = set()
    for anchor in find_all(root, "a"):
        if "result__a" not in anchor.classes:
            continue
        url = _clean_ddg_href(anchor.get("href"))
        if not url or url in seen:
            continue
        title = collapse_ws(text_content(anchor))
        if not title:
            continue
        snippet = ""
        container: Element | None = None
        candidate: Element | None = anchor
        for _ in range(7):
            parent = candidate.parent if candidate is not None else None
            if not isinstance(parent, Element) or parent.tag in ("body", "html", "#document"):
                break
            candidate = parent
            has_snippet = any(
                "result__snippet" in el.classes for el in walk(candidate)
            ) or "result__snippet" in candidate.classes
            if has_snippet:
                container = candidate
                break
        if container is None:
            container = candidate
        if container is not None:
            for element in walk(container):
                if "result__snippet" in element.classes:
                    snippet = collapse_ws(text_content(element))
                    break
        seen.add(url)
        results.append({"title": title, "url": url, "snippet": snippet})
        if len(results) >= limit:
            break
    return results


class SearchClient:
    """Search the web and optionally scrape each result into Markdown."""

    def __init__(
        self,
        fetcher: Fetcher,
        *,
        config: Config | None = None,
        ddg_url: str = DDG_HTML_URL,
        brave_url: str = BRAVE_SEARCH_URL,
        scraper: Scraper | None = None,
    ) -> None:
        self.fetcher = fetcher
        self.config = config
        self.ddg_url = ddg_url
        self.brave_url = brave_url
        self.scraper = scraper or Scraper(fetcher)

    def search(
        self,
        query: str,
        *,
        limit: int = 5,
        engine: str | None = None,
        scrape: bool = False,
        scrape_options: dict[str, Any] | None = None,
    ) -> list[SearchResult]:
        query = (query or "").strip()
        if not query:
            raise SearchError("Search query is empty")
        limit = max(1, min(int(limit), 100))
        chosen = (engine or (self.config.search_engine if self.config else "ddg") or "ddg").lower()
        if chosen == "ddg":
            raw = self._search_ddg(query, limit)
        elif chosen == "brave":
            raw = self._search_brave(query, limit)
        else:
            raise SearchError(f"Unknown search engine {chosen!r} (supported: ddg, brave)")

        results = [
            SearchResult(
                position=index + 1,
                title=item["title"],
                url=item["url"],
                snippet=item.get("snippet", ""),
            )
            for index, item in enumerate(raw[:limit])
        ]
        if scrape:
            for result in results:
                try:
                    doc = self.scraper.scrape(result.url, **(scrape_options or {}))
                except SluiceError:
                    continue
                result.markdown = doc.markdown
                result.metadata = doc.metadata
                result.escalation = doc.escalation.to_dict()
                result.tokens = doc.tokens
                result.receipt = doc.receipt
        return results

    def _search_ddg(self, query: str, limit: int) -> list[dict[str, Any]]:
        url = self.ddg_url + "?" + urlencode({"q": query})
        try:
            response = self.fetcher.fetch(url, use_cache=False)
        except SluiceError as exc:
            raise SearchError(f"DuckDuckGo search failed: {exc}") from exc
        if response.status in (202, 403, 429):
            raise SearchError(
                f"DuckDuckGo returned HTTP {response.status} (rate limited or blocked). "
                "Try again later or use --engine brave with BRAVE_API_KEY."
            )
        if response.status != 200:
            raise SearchError(f"DuckDuckGo returned HTTP {response.status}")
        html = response.body.decode("utf-8", errors="replace")
        return parse_ddg_html(html, limit)

    def _search_brave(self, query: str, limit: int) -> list[dict[str, Any]]:
        api_key = self.config.brave_api_key if self.config else None
        if not api_key:
            raise SearchError(
                "Brave search requires an API key. Set SLUICE_BRAVE_API_KEY or configure [search] brave_api_key."
            )
        url = self.brave_url + "?" + urlencode({"q": query, "count": limit})
        try:
            response = self.fetcher.fetch(
                url,
                use_cache=False,
                extra_headers={"X-Subscription-Token": api_key, "Accept": "application/json"},
            )
        except SluiceError as exc:
            raise SearchError(f"Brave search failed: {exc}") from exc
        if response.status != 200:
            raise SearchError(f"Brave search returned HTTP {response.status}: {response.body[:200]!r}")
        try:
            payload = json.loads(response.body.decode("utf-8", errors="replace"))
        except ValueError as exc:
            raise SearchError("Brave search returned invalid JSON") from exc
        return parse_brave_json(payload, limit)


def parse_brave_json(payload: dict[str, Any], limit: int = 10) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    items = ((payload or {}).get("web") or {}).get("results") or []
    for item in items:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "")
        title = str(item.get("title") or "")
        if not url or not title:
            continue
        results.append(
            {
                "title": collapse_ws(title),
                "url": url,
                "snippet": collapse_ws(str(item.get("description") or "")),
            }
        )
        if len(results) >= limit:
            break
    return results
