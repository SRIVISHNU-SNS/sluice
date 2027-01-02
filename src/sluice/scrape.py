"""Single-page scraping: fetch -> clean -> Markdown/text/links + metadata.

The fast path is the stdlib-only HTML pipeline. Adaptive escalation (see
:mod:`sluice.escalation`) takes over only when detection signals an unfinished
page or when a caller explicitly asks for browser/cloud rendering.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from .config import Config
from .dom import decode_html, parse_html
from .errors import EscalationError, HTTPStatusError, RobotDisallowedError, UnsupportedContentError
from .escalation import (
    EscalationBudget,
    EscalationManager,
    RenderedPage,
    detect_escalation_signals,
    memory_key,
)
from .fetch import Fetcher
from .links import base_href, extract_links
from .markdown import MarkdownRenderer, plain_text
from .metadata import extract_metadata
from .models import Document, EscalationInfo, Link, Metadata
from .quality import QualityContext, finalize_document, validate_max_tokens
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
    escalate: str | None = None
    max_tokens: int | None = None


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


def _parse_html_document(
    html_text: str,
    base_metadata: dict[str, Any],
    final_url: str,
    only_main: bool,
    include_html: bool,
    *,
    charset: str = "utf-8",
) -> Document:
    """Turn an HTML string into a :class:`Document` using the shared pipeline."""
    root = parse_html(html_text)
    base = base_href(root, final_url)
    meta = extract_metadata(root, base)
    links = extract_links(root, base)
    full_text_chars = len(plain_text(root))
    used_fallback = False
    if only_main:
        main = extract_main(root)
        node = main.node
        used_fallback = main.used_fallback
    else:
        node = root
    renderer = MarkdownRenderer(base)
    markdown = renderer.render(node)
    content_fallback = False
    if not markdown.strip():
        # Extremely defensive: fall back to whole-document conversion.
        node = root
        markdown = renderer.render(node)
        content_fallback = True
        if only_main:
            used_fallback = True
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
    document = Document(
        url=base_metadata["url"],
        final_url=final_url,
        markdown=markdown,
        metadata=metadata,
        text=text,
        links=links,
        raw_html=html_text if include_html else None,
    )
    document._quality_context = QualityContext(  # type: ignore[attr-defined]
        source="html",
        only_main=only_main,
        used_fallback=used_fallback,
        content_fallback=content_fallback,
        full_text_chars=full_text_chars,
        main_text_chars=len(text),
        title=meta["title"],
        headings=len(meta["headings"]),
    )
    return document


class Scraper:
    """Fetches URLs and turns them into :class:`Document` objects."""

    def __init__(
        self,
        fetcher: Fetcher,
        robots: RobotsCache | None = None,
        *,
        escalation: EscalationManager | None = None,
        config: Config | None = None,
    ) -> None:
        self.fetcher = fetcher
        self.robots = robots or RobotsCache(fetcher)
        self.config = config or Config()
        self.escalation = escalation or EscalationManager(self.config, storage=None)

    # -- fast path --------------------------------------------------------
    def _fast_document(
        self,
        normalized: str,
        *,
        only_main: bool,
        include_html: bool,
        raise_for_status: bool,
        use_cache: bool | None,
        cache_ttl: float | None,
        limiter_delay: float | None,
    ) -> tuple[Document, str | None]:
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
            document = _parse_html_document(
                html_text,
                base_metadata,
                final_url,
                only_main,
                include_html,
                charset=charset,
            )
            return document, html_text

        # Non-HTML textual payloads (plain text, JSON, XML).
        if kind == "text" and charset_missing(content_type):
            text, charset = _decode_plain(response.body)
        else:
            text, charset = decode_html(response.body, content_type)
        text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
        links: list[Link] = []
        json_valid: bool | None = None
        if kind == "text":
            markdown = text
        elif kind == "json":
            try:
                parsed = json.loads(text)
                pretty = json.dumps(parsed, indent=2, ensure_ascii=False)
                json_valid = True
            except (ValueError, TypeError):
                pretty = text
                json_valid = False
            markdown = _fenced("json", pretty)
        else:
            markdown = _fenced("xml", text)
        metadata = Metadata(
            **base_metadata,
            word_count=len(_WORD_RE.findall(text)),
            charset=charset,
            source=kind,
        )
        document = Document(
            url=normalized,
            final_url=final_url,
            markdown=markdown,
            metadata=metadata,
            text=text,
            links=links,
            raw_html=text if include_html else None,
        )
        document._quality_context = QualityContext(  # type: ignore[attr-defined]
            source=kind,
            only_main=False,
            full_text_chars=len(text),
            main_text_chars=len(text),
            json_valid=json_valid,
        )
        return document, None

    # -- rendered documents ----------------------------------------------
    def _rendered_document(
        self,
        rendered: RenderedPage,
        normalized: str,
        *,
        only_main: bool,
        include_html: bool,
    ) -> Document:
        final_url = rendered.final_url or normalized
        base_metadata: dict[str, Any] = {
            "url": normalized,
            "final_url": final_url,
            "status_code": 200,
            "content_type": "text/html" if rendered.html.strip() else "text/markdown",
            "fetched_at": iso_timestamp(),
            "elapsed_ms": 0.0,
            "from_cache": False,
        }
        if rendered.html.strip():
            return _parse_html_document(
                rendered.html,
                base_metadata,
                final_url,
                only_main,
                include_html,
                charset="utf-8",
            )
        markdown = rendered.markdown.strip()
        metadata = Metadata(
            **base_metadata,
            word_count=len(_WORD_RE.findall(markdown)),
            charset="utf-8",
            source="text",
        )
        document = Document(
            url=normalized,
            final_url=final_url,
            markdown=markdown,
            metadata=metadata,
            text=markdown,
            links=[],
            raw_html=None,
        )
        document._quality_context = QualityContext(  # type: ignore[attr-defined]
            source="text",
            only_main=False,
            full_text_chars=len(markdown),
            main_text_chars=len(markdown),
        )
        return document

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
        escalate: str | None = None,
        max_escalations: int | None = None,
        budget: EscalationBudget | None = None,
        max_tokens: int | None = None,
    ) -> Document:
        if options is not None:
            only_main = options.only_main
            respect_robots = options.respect_robots
            include_html = options.include_html
            use_cache = options.use_cache
            cache_ttl = options.cache_ttl
            if options.escalate is not None:
                escalate = options.escalate
            if options.max_tokens is not None:
                max_tokens = options.max_tokens
        max_tokens = validate_max_tokens(max_tokens)
        normalized = normalize_url(coerce_url(url), strip_fragment=True)

        if respect_robots and not self.robots.can_fetch(normalized):
            raise RobotDisallowedError(f"Blocked by robots.txt: {normalized}", url=normalized)

        manager = self.escalation
        mode = manager.resolve_mode(escalate)
        budget_obj = budget if budget is not None else manager.make_budget(max_escalations)
        started = time.monotonic()
        info = EscalationInfo(mode=mode, budget=budget_obj.snapshot(), memory=manager.memory_state())

        def finish(document: Document, *, tier: str, reason: str) -> Document:
            info.tier = tier
            info.reason = reason
            info.budget = budget_obj.snapshot()
            info.elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
            document.escalation = info
            finalize_document(document, max_tokens=max_tokens)
            return document

        def fast() -> tuple[Document, str | None]:
            return self._fast_document(
                normalized,
                only_main=only_main,
                include_html=include_html,
                raise_for_status=raise_for_status,
                use_cache=use_cache,
                cache_ttl=cache_ttl,
                limiter_delay=limiter_delay,
            )

        def render_tier(tier: str) -> RenderedPage:
            if tier == "browser":
                return manager.browser.render(normalized)
            return manager.cloud.render(normalized)

        if mode == "never":
            document, _ = fast()
            return finish(document, tier="fast", reason="escalation disabled (mode=never)")

        if mode in ("browser", "cloud"):
            if not budget_obj.try_consume():
                document, _ = fast()
                return finish(
                    document,
                    tier="fast",
                    reason=(
                        f"escalation budget exhausted ({budget_obj.limit} per run); "
                        "returned fast-path result"
                    ),
                )
            info.tried.append(mode)
            rendered = render_tier(mode)
            document = self._rendered_document(
                rendered, normalized, only_main=only_main, include_html=include_html
            )
            info.escalated = True
            return finish(document, tier=mode, reason=f"forced {mode} rendering")

        # auto mode
        _, memory_status, memory_row = manager.lookup_memory(normalized)
        info.memory = memory_status
        remembered_tier = memory_row.get("tier") if memory_row else None
        if memory_status == "fresh" and remembered_tier in ("browser", "cloud"):
            host, section, key = memory_key(normalized)
            tiers = ["browser", "cloud"] if remembered_tier == "browser" else ["cloud"]
            for tier in tiers:
                if not budget_obj.try_consume():
                    info.errors.append(
                        f"{tier}: escalation budget exhausted ({budget_obj.limit} per run)"
                    )
                    break
                info.tried.append(tier)
                try:
                    rendered = render_tier(tier)
                except EscalationError as exc:
                    info.errors.append(f"{tier}: {exc.message}")
                    continue
                if rendered.html.strip() and detect_escalation_signals(rendered.html):
                    info.errors.append(f"{tier}: rendered page still appears incomplete")
                    continue
                document = self._rendered_document(
                    rendered, normalized, only_main=only_main, include_html=include_html
                )
                info.escalated = True
                info.memory = "hit"
                manager.touch_memory(normalized)
                return finish(
                    document,
                    tier=tier,
                    reason=(
                        f"site memory hit ({remembered_tier} for {key}); "
                        f"{tier} rendered content"
                    ),
                )
            document, _ = fast()
            if info.tried:
                reason = (
                    f"site memory hit ({remembered_tier} for {host}|{section}); "
                    f"escalation failed; returned fast-path result"
                )
            else:
                reason = (
                    f"site memory hit ({remembered_tier} for {host}|{section}); "
                    f"escalation budget exhausted ({budget_obj.limit} per run); "
                    "returned fast-path result"
                )
            return finish(document, tier="fast", reason=reason)

        # Normal auto path (no fresh memory): run the fast path first.
        document, html_text = fast()
        if document.metadata.source != "html":
            return finish(document, tier="fast", reason="fast path (non-HTML content)")
        signals = detect_escalation_signals(html_text or "")
        if not signals:
            if memory_status == "stale":
                info.memory = manager.forget(normalized)
            return finish(document, tier="fast", reason="fast path (content looks complete)")
        info.signals = signals

        accepted: tuple[str, RenderedPage] | None = None
        for tier in ("browser", "cloud"):
            if not budget_obj.try_consume():
                info.errors.append(
                    f"{tier}: escalation budget exhausted ({budget_obj.limit} per run)"
                )
                break
            info.tried.append(tier)
            try:
                rendered = render_tier(tier)
            except EscalationError as exc:
                info.errors.append(f"{tier}: {exc.message}")
                continue
            if rendered.html.strip():
                remaining = detect_escalation_signals(rendered.html)
                if remaining:
                    info.errors.append(
                        f"{tier}: page still appears incomplete ({', '.join(remaining)})"
                    )
                    continue
            accepted = (tier, rendered)
            break

        if accepted is None:
            signal_text = ", ".join(signals)
            if not info.tried:
                reason = (
                    f"signals detected ({signal_text}); escalation budget exhausted "
                    f"({budget_obj.limit} per run); returned fast-path result"
                )
            else:
                reason = (
                    f"signals detected ({signal_text}); escalation did not improve the page; "
                    "returned fast-path result"
                )
            return finish(document, tier="fast", reason=reason)

        tier, rendered = accepted
        rendered_document = self._rendered_document(
            rendered, normalized, only_main=only_main, include_html=include_html
        )
        info.escalated = True
        info.memory = manager.remember(normalized, tier, f"signals detected ({', '.join(signals)})")
        return finish(
            rendered_document,
            tier=tier,
            reason=f"signals detected ({', '.join(signals)}); {tier} rendered content",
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
