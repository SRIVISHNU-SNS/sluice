"""Single-page scraping: fetch -> clean -> Markdown/text/links + metadata."""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from .dom import decode_html, parse_html
from .errors import HTTPStatusError, RobotDisallowedError, UnsupportedContentError
from .fetch import Fetcher
from .links import base_href, extract_links
from .markdown import MarkdownRenderer, plain_text
from .metadata import extract_metadata
from .models import Document, Link, Metadata
from .readability import extract_main
from .robots import RobotsCache
from .urls import coerce_url, normalize_url

HTML_MIMES = frozenset({"text/html", "application/xhtml+xml"})
TEXT_MIMES = frozenset({"text/plain", "text/markdown", "text/x-markdown", "text/csv"})
JSON_MIMES = frozenset({"application/json", "application/ld+json"})
_XML_MIMES = frozenset({"application/xml", "text/xml", "application/rss+xml", "application/atom+xml"})
_WORD_RE = re.compile(r"\w+", re.UNICODE)


@dataclass
class ScrapeOptions:
    """High-level options for scraping a single URL."""

    only_main: bool = True
    respect_robots: bool = False
    include_html: bool = False
    use_cache: bool | None = None
    cache_ttl: float | None = None


def iso_timestamp(timestamp: float | None = None) -> str:
    moment = datetime.fromtimestamp(time.time() if timestamp is None else timestamp, tz=UTC)
    return moment.isoformat(timespec="seconds").replace("+00:00", "Z")


def _mime(content_type: str) -> str:
    return (content_type or "").split(";", 1)[0].strip().lower()


def _classify(mime: str) -> str:
    if mime in HTML_MIMES:
        return "html"
    if mime in TEXT_MIMES or mime.startswith("text/") and "html" not in mime:
        return "text"
    if mime in JSON_MIMES or mime.endswith("+json"):
        return "json"
    if mime in _XML_MIMES or mime.endswith("+xml"):
        return "xml"
    if not mime:
        return "html"
    return "binary"


def _fenced(language: str, body: str) -> str:
    runs = [len(m.group()) for m in re.finditer(r"`{3,}", body)]
    fence = "`" * max(3, (max(runs) + 1) if runs else 3)
    return f"{fence}{language}\n{body.strip()}\n{fence}"


class Scraper:
    """Fetches URLs and turns them into :class:`Document` objects."""

    def __init__(self, fetcher: Fetcher, robots: RobotsCache | None = None) -> None:
        self.fetcher = fetcher
        self.robots = robots or RobotsCache(fetcher)

    def scrape(
        self,
        url: str,
        *,
        only_main: bool = True,
        respect_robots: bool = False,
        include_html: bool = False,
        raise_for_status: bool = True,
        use_cache: bool | None = None,
        cache_ttl: float | None = None,
        limiter_delay: float | None = None,
        options: ScrapeOptions | None = None,
    ) -> Document:
        if options is not None:
            only_main = options.only_main
            respect_robots = options.respect_robots
            include_html = options.include_html
            use_cache = options.use_cache
            cache_ttl = options.cache_ttl
        normalized = normalize_url(coerce_url(url), strip_fragment=True)

        if respect_robots and not self.robots.can_fetch(normalized):
            raise RobotDisallowedError(f"Blocked by robots.txt: {normalized}", url=normalized)

        response = self.fetcher.fetch(
            normalized,
            use_cache=use_cache,
            cache_ttl=cache_ttl,
            limiter_delay=limiter_delay,
        )
        if raise_for_status and response.status >= 400:
            raise HTTPStatusError(
                f"HTTP {response.status} for {response.final_url}", url=response.final_url, status=response.status
            )

        content_type = response.content_type
        mime = _mime(content_type)
        kind = _classify(mime)
        final_url = response.final_url
        fetched_at = iso_timestamp(response.fetched_at or time.time())

        if kind == "binary":
            raise UnsupportedContentError(
                f"Unsupported content type: {mime or 'unknown'}", url=final_url
            )

        base_metadata: dict[str, Any] = {
            "url": normalized,
            "final_url": final_url,
            "status_code": response.status,
            "content_type": content_type,
            "fetched_at": fetched_at,
            "elapsed_ms": round(response.elapsed_ms, 2),
            "from_cache": response.from_cache,
        }

        if kind == "html":
            html_text, charset = decode_html(response.body, content_type)
            root = parse_html(html_text)
            base = base_href(root, final_url)
            meta = extract_metadata(root, base)
            links = extract_links(root, base)
            node = extract_main(root).node if only_main else root
            renderer = MarkdownRenderer(base)
            markdown = renderer.render(node)
            if not markdown.strip():
                # Extremely defensive: fall back to whole-document conversion.
                node = root
                markdown = renderer.render(node)
            text = plain_text(node)
            word_count = len(_WORD_RE.findall(text))
            metadata = Metadata(
                **base_metadata,
                title=meta["title"],
                description=meta["description"],
                author=meta["author"],
                published_time=meta["published_time"],
                modified_time=meta["modified_time"],
                site_name=meta["site_name"],
                canonical=meta["canonical"],
                lang=meta["lang"],
                favicon=meta["favicon"],
                image=meta["image"],
                keywords=meta["keywords"],
                open_graph=meta["open_graph"],
                twitter=meta["twitter"],
                json_ld=meta["json_ld"],
                headings=meta["headings"],
                links_count=len(links),
                images_count=meta["images_count"],
                word_count=word_count,
                charset=charset,
                source="html",
            )
            return Document(
                url=normalized,
                final_url=final_url,
                markdown=markdown,
                metadata=metadata,
                text=text,
                links=links,
                raw_html=html_text if include_html else None,
            )

        # Non-HTML textual payloads (plain text, JSON, XML).
        if kind == "text" and charset_missing(content_type):
            text, charset = _decode_plain(response.body)
        else:
            text, charset = decode_html(response.body, content_type)
        text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
        links = []
        if kind == "text":
            markdown = text
        elif kind == "json":
            try:
                parsed = json.loads(text)
                pretty = json.dumps(parsed, indent=2, ensure_ascii=False)
            except (ValueError, TypeError):
                pretty = text
            markdown = _fenced("json", pretty)
        else:
            markdown = _fenced("xml", text)
        metadata = Metadata(
            **base_metadata,
            word_count=len(_WORD_RE.findall(text)),
            charset=charset,
            source=kind,
        )
        return Document(
            url=normalized,
            final_url=final_url,
            markdown=markdown,
            metadata=metadata,
            text=text,
            links=links,
            raw_html=text if include_html else None,
        )


def charset_missing(content_type: str) -> bool:
    return "charset=" not in (content_type or "").lower()


def _decode_plain(data: bytes) -> tuple[str, str]:
    for codec in ("utf-8", "cp1252", "latin-1"):
        try:
            return data.decode(codec), codec
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace"), "utf-8"  # pragma: no cover


def document_envelope(
    document: Document, *, include_html: bool = False, include_chunks: bool = False
) -> dict[str, Any]:
    """Firecrawl-style ``{success, data}`` envelope for a document."""
    return {
        "success": True,
        "data": document.to_dict(include_html=include_html, include_chunks=include_chunks),
    }


def links_as_text(links: list[Link]) -> str:
    return "\n".join(link.url for link in links)
