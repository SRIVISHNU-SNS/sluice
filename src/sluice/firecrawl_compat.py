"""Firecrawl-compatible v2 REST helpers: parsing, conversion, jobs and search."""

from __future__ import annotations

import time
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from .chunker import chunk_markdown
from .errors import ConfigError, InvalidURLError, SluiceError
from .escalation import normalize_mode, summarize_escalations
from .models import CrawlError, Document
from .quality import estimate_tokens
from .scrape import iso_timestamp
from .urls import coerce_url, compile_patterns, normalize_url


class CompatError(Exception):
    """An error rendered as a Firecrawl-style v2 error envelope."""

    def __init__(
        self, status: int, code: str, message: str, details: dict[str, Any] | None = None
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details or {}


# ---------------------------------------------------------------------------
# Small validated field helpers
# ---------------------------------------------------------------------------


def _pick(body: dict[str, Any], *names: str, default: Any = None) -> Any:
    for name in names:
        if name in body:
            return body[name]
    return default


def _invalid(message: str) -> CompatError:
    return CompatError(400, "invalid_request", message)


def _req_str(body: dict[str, Any], *names: str) -> str:
    value = _pick(body, *names)
    if not isinstance(value, str) or not value.strip():
        raise _invalid(f"Missing or invalid required string field: {names[0]}")
    return value.strip()


def _opt_bool(body: dict[str, Any], *names: str, default: bool) -> bool:
    value = _pick(body, *names, default=default)
    if value is None:
        return default
    if not isinstance(value, bool):
        raise _invalid(f"Field {names[0]} must be a boolean")
    return value


def _opt_optional_bool(body: dict[str, Any], *names: str) -> bool | None:
    value = _pick(body, *names, default=None)
    if value is None:
        return None
    if not isinstance(value, bool):
        raise _invalid(f"Field {names[0]} must be a boolean")
    return value


def _opt_int(
    body: dict[str, Any],
    *names: str,
    default: int,
    minimum: int,
    maximum: int | None = None,
) -> int:
    value = _pick(body, *names, default=default)
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise _invalid(f"Field {names[0]} must be an integer")
    if value < minimum or (maximum is not None and value > maximum):
        bound = f"between {minimum} and {maximum}" if maximum is not None else f"at least {minimum}"
        raise _invalid(f"Field {names[0]} must be {bound}")
    return value


def _opt_number(
    body: dict[str, Any],
    *names: str,
    default: float | None = None,
    minimum: float | None = None,
) -> float | None:
    value = _pick(body, *names, default=default)
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _invalid(f"Field {names[0]} must be a number")
    number = float(value)
    if minimum is not None and number < minimum:
        raise _invalid(f"Field {names[0]} must be at least {minimum}")
    return number


def _opt_str_list(
    body: dict[str, Any], *names: str, default: list[str] | None = None
) -> list[str]:
    value = _pick(body, *names, default=default if default is not None else [])
    if value is None:
        return list(default or [])
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise _invalid(f"Field {names[0]} must be a list of strings")
    return list(value)


def _nonempty(value: Any) -> bool:
    if value is None or value is False:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple, dict, set)):
        return bool(value)
    return True


# ---------------------------------------------------------------------------
# Formats and scrape options
# ---------------------------------------------------------------------------


@dataclass
class FormatPlan:
    raw_formats: list[Any] = field(default_factory=list)
    markdown: bool = False
    html: bool = False
    raw_html: bool = False
    links: bool = False
    links_with_text: bool = False
    text: bool = False
    unsupported: list[str] = field(default_factory=list)

    @property
    def needs_html(self) -> bool:
        return self.html or self.raw_html


def parse_formats(value: Any) -> FormatPlan:
    if value is None:
        value = ["markdown"]
    if not isinstance(value, list):
        raise _invalid("Field formats must be a list")
    if not value:
        value = ["markdown"]
    plan = FormatPlan(raw_formats=list(value))
    for entry in value:
        if isinstance(entry, str):
            token = entry.strip().lower()
            if not token:
                raise _invalid("Field formats entries must be non-empty strings or objects")
            include_text = False
        elif isinstance(entry, dict):
            fmt_type = entry.get("type")
            if not isinstance(fmt_type, str) or not fmt_type.strip():
                raise _invalid("Each format object must contain a string type")
            token = fmt_type.strip().lower()
            include_text = bool(entry.get("includeText", entry.get("include_text", False)))
        else:
            raise _invalid("Field formats entries must be strings or objects")
        if token == "markdown":
            plan.markdown = True
        elif token == "html":
            plan.html = True
        elif token in ("rawhtml", "raw_html"):
            plan.raw_html = True
        elif token == "links":
            plan.links = True
            if include_text:
                plan.links_with_text = True
        elif token in ("linkswithtext", "links_with_text"):
            plan.links = True
            plan.links_with_text = True
        elif token == "text":
            plan.text = True
        else:
            if token not in plan.unsupported:
                plan.unsupported.append(token)
    return plan


@dataclass
class CompatScrapeOptions:
    plan: FormatPlan
    only_main: bool = True
    include_html: bool = False
    respect_robots: bool = False
    cache: bool | None = None
    cache_ttl: float | None = None
    frontmatter: bool = False
    index: bool = False
    chunk: bool = False
    max_chars: int = 1800
    overlap: int = 200
    escalate: str | None = None
    max_escalations: int | None = None
    max_tokens: int | None = None
    warnings: list[str] = field(default_factory=list)

    @property
    def raw_formats(self) -> list[Any]:
        return self.plan.raw_formats


def _opt_escalate(body: dict[str, Any]) -> str | None:
    value = _pick(body, "escalate", "escalationMode", "escalation_mode", default=None)
    if value is None:
        return None
    try:
        return normalize_mode(value)
    except ConfigError as exc:
        raise _invalid(str(exc)) from exc


def _opt_max_escalations(body: dict[str, Any]) -> int | None:
    value = _pick(body, "maxEscalations", "max_escalations", default=None)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise _invalid("Field maxEscalations must be an integer of at least 0")
    return value


def _opt_max_tokens(body: dict[str, Any]) -> int | None:
    value = _pick(body, "maxTokens", "max_tokens", default=None)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1 or value > 1_000_000:
        raise _invalid("Field maxTokens must be an integer between 1 and 1000000")
    return value


def parse_scrape_options(
    body: dict[str, Any], *, default_respect_robots: bool = False
) -> CompatScrapeOptions:
    if not isinstance(body, dict):
        raise _invalid("Scrape options must be an object")
    warnings: list[str] = []
    plan = parse_formats(_pick(body, "formats", default=None))
    if plan.unsupported:
        warnings.append("Unsupported format(s) ignored: " + ", ".join(plan.unsupported))

    only_main = _opt_bool(
        body, "onlyMainContent", "only_main_content", "onlyMain", "only_main", default=True
    )
    include_html_ext = _opt_bool(body, "includeHtml", "include_html", default=False)
    if include_html_ext and not plan.needs_html:
        plan.html = True
    respect_robots = _opt_bool(
        body, "respectRobots", "respect_robots", default=default_respect_robots
    )
    frontmatter = _opt_bool(body, "frontmatter", default=False)
    index = _opt_bool(body, "index", default=False)
    chunk = _opt_bool(body, "chunk", "chunks", default=False)
    cache = _opt_optional_bool(body, "cache", "useCache", "use_cache")
    cache_ttl = _opt_number(body, "cacheTtl", "cache_ttl", default=None, minimum=0.0)
    max_chars = _opt_int(
        body, "maxChars", "max_chars", "maxChunkChars", default=1800, minimum=100, maximum=20000
    )
    overlap = _opt_int(body, "overlap", default=200, minimum=0, maximum=5000)
    escalate = _opt_escalate(body)
    max_escalations = _opt_max_escalations(body)
    max_tokens = _opt_max_tokens(body)

    actions = _pick(body, "actions", default=None)
    if actions is not None:
        if not isinstance(actions, list):
            raise _invalid("Field actions must be a list")
        if actions:
            warnings.append("Scrape actions are not supported in local mode; ignored")

    wait_for = _opt_number(body, "waitFor", "wait_for", default=None, minimum=0.0)
    if wait_for and wait_for > 0:
        warnings.append("waitFor is not supported in local mode; ignored")

    include_tags = _opt_str_list(body, "includeTags", "include_tags")
    if include_tags:
        warnings.append("includeTags is not supported in local mode; ignored")
    exclude_tags = _opt_str_list(body, "excludeTags", "exclude_tags")
    if exclude_tags:
        warnings.append("excludeTags is not supported in local mode; ignored")

    only_clean = _opt_bool(body, "onlyCleanContent", "only_clean_content", default=False)
    if only_clean:
        warnings.append("onlyCleanContent is not supported in local mode; ignored")

    headers = _pick(body, "headers", default=None)
    if headers is not None:
        if not isinstance(headers, dict):
            raise _invalid("Field headers must be an object")
        if headers:
            warnings.append("Custom request headers are not supported in local mode; ignored")

    return CompatScrapeOptions(
        plan=plan,
        only_main=only_main,
        include_html=bool(include_html_ext or plan.needs_html),
        respect_robots=respect_robots,
        cache=cache,
        cache_ttl=cache_ttl,
        frontmatter=frontmatter,
        index=index,
        chunk=chunk,
        max_chars=max_chars,
        overlap=overlap,
        escalate=escalate,
        max_escalations=max_escalations,
        max_tokens=max_tokens,
        warnings=warnings,
    )


@dataclass
class CompatScrapeRequest:
    url: str
    options: CompatScrapeOptions


def parse_scrape_request(body: dict[str, Any]) -> CompatScrapeRequest:
    url = _req_str(body, "url")
    return CompatScrapeRequest(url=url, options=parse_scrape_options(body))


def _validate_url(url: str) -> str:
    try:
        return normalize_url(coerce_url(url), strip_fragment=True)
    except (InvalidURLError, ValueError, ConfigError) as exc:
        raise CompatError(400, "invalid_url", str(exc)) from exc


# ---------------------------------------------------------------------------
# Metadata and document conversion
# ---------------------------------------------------------------------------


def _meta_dict(meta: Any) -> dict[str, Any]:
    if meta is None:
        return {}
    if isinstance(meta, dict):
        return dict(meta)
    to_dict = getattr(meta, "to_dict", None)
    if callable(to_dict):
        return dict(to_dict())
    return {}


def build_firecrawl_metadata(
    meta: Any,
    *,
    source_url: str = "",
    doc_url: str = "",
    final_url: str = "",
) -> dict[str, Any]:
    md = _meta_dict(meta)
    requested = source_url or doc_url or str(md.get("url") or "")
    final = final_url or str(md.get("final_url") or md.get("url") or requested)
    out: dict[str, Any] = {
        "sourceURL": requested,
        "url": final,
        "statusCode": int(md.get("status_code") or 200),
        "cacheState": "hit" if md.get("from_cache") else "miss",
    }

    def put(key: str, value: Any) -> None:
        if value is not None and value != "" and value != []:
            out[key] = value

    put("contentType", md.get("content_type"))
    put("title", md.get("title"))
    put("description", md.get("description"))
    put("language", md.get("lang"))
    put("author", md.get("author"))
    put("keywords", md.get("keywords"))
    put("canonicalUrl", md.get("canonical"))
    put("favicon", md.get("favicon"))
    open_graph = md.get("open_graph") or {}
    if not isinstance(open_graph, dict):
        open_graph = {}
    put("ogImage", md.get("image") or open_graph.get("image"))
    put("ogTitle", open_graph.get("title"))
    put("ogDescription", open_graph.get("description"))
    put("ogUrl", open_graph.get("url"))
    put("ogSiteName", open_graph.get("site_name"))
    put("ogLocale", open_graph.get("locale"))
    put("publishedTime", md.get("published_time"))
    put("modifiedTime", md.get("modified_time"))
    put("headings", md.get("headings"))
    put("jsonLd", md.get("json_ld"))
    return out


def _saved_links(saved: dict[str, Any]) -> list[dict[str, str]]:
    links = saved.get("links") or []
    out: list[dict[str, str]] = []
    for item in links if isinstance(links, list) else []:
        if isinstance(item, dict):
            url = str(item.get("url") or "")
            if url:
                out.append({"url": url, "text": str(item.get("text") or "")})
        elif isinstance(item, str) and item:
            out.append({"url": item, "text": ""})
    return out


def _saved_frontmatter_markdown(saved: dict[str, Any], metadata: dict[str, Any]) -> str:
    from .markdown import with_frontmatter

    return with_frontmatter(str(saved.get("markdown") or ""), metadata)


def sluice_dict_to_firecrawl(
    saved: dict[str, Any],
    plan: FormatPlan,
    *,
    warnings: list[str] | None = None,
    frontmatter: bool = False,
    chunk: bool = False,
) -> dict[str, Any]:
    source_url = str(saved.get("url") or "")
    metadata = _meta_dict(saved.get("metadata"))
    if not source_url:
        source_url = str(metadata.get("url") or "")
    final_url = str(metadata.get("final_url") or metadata.get("url") or source_url)
    out: dict[str, Any] = {
        "metadata": build_firecrawl_metadata(
            metadata, source_url=source_url, doc_url=source_url, final_url=final_url
        )
    }
    raw_html = saved.get("raw_html")
    if raw_html is None:
        raw_html = saved.get("html")
    links = _saved_links(saved)
    if plan.markdown:
        markdown = str(saved.get("markdown") or "")
        if frontmatter:
            markdown = _saved_frontmatter_markdown(saved, metadata)
        out["markdown"] = markdown
    if plan.html:
        out["html"] = raw_html if isinstance(raw_html, str) else ""
    if plan.raw_html:
        out["rawHtml"] = raw_html if isinstance(raw_html, str) else ""
    if plan.links:
        out["links"] = [link["url"] for link in links]
    if plan.links_with_text:
        out["linksWithText"] = [{"url": link["url"], "text": link["text"]} for link in links]
    if plan.text:
        out["text"] = str(saved.get("text") or "")
    if chunk and isinstance(saved.get("chunks"), list):
        out["chunks"] = saved["chunks"]
    if isinstance(saved.get("escalation"), dict):
        out["escalation"] = saved["escalation"]
    if isinstance(saved.get("tokens"), int):
        out["tokens"] = saved["tokens"]
    elif isinstance(saved.get("markdown"), str):
        out["tokens"] = estimate_tokens(saved["markdown"])
    if isinstance(saved.get("receipt"), dict):
        out["receipt"] = saved["receipt"]
    if warnings:
        out["warning"] = "; ".join(warnings)
    return out


def sluice_doc_to_firecrawl(
    doc: Document,
    plan: FormatPlan,
    *,
    source_url: str = "",
    warnings: list[str] | None = None,
    frontmatter: bool = False,
    chunk: bool = False,
) -> dict[str, Any]:
    metadata = doc.metadata.to_dict()
    requested = source_url or doc.url
    final = doc.final_url or doc.url or requested
    out: dict[str, Any] = {
        "metadata": build_firecrawl_metadata(
            metadata, source_url=requested, doc_url=doc.url, final_url=final
        )
    }
    if plan.markdown:
        markdown = doc.markdown
        if frontmatter:
            from .markdown import with_frontmatter

            markdown = with_frontmatter(markdown, metadata)
        out["markdown"] = markdown
    raw_html = doc.raw_html
    if plan.html:
        out["html"] = raw_html if isinstance(raw_html, str) else ""
    if plan.raw_html:
        out["rawHtml"] = raw_html if isinstance(raw_html, str) else ""
    if plan.links:
        out["links"] = [link.url for link in doc.links]
    if plan.links_with_text:
        out["linksWithText"] = [
            {"url": link.url, "text": getattr(link, "text", "")} for link in doc.links
        ]
    if plan.text:
        out["text"] = doc.text
    if chunk and doc.chunks is not None:
        out["chunks"] = [item.to_dict() for item in doc.chunks]
    try:
        out["escalation"] = doc.escalation.to_dict()
    except Exception:  # pragma: no cover - defensive
        pass
    out["tokens"] = doc.tokens
    try:
        if doc.receipt is not None:
            out["receipt"] = doc.receipt.to_dict()
    except Exception:  # pragma: no cover - defensive
        pass
    if warnings:
        out["warning"] = "; ".join(warnings)
    return out


# ---------------------------------------------------------------------------
# Crawl request parsing
# ---------------------------------------------------------------------------


def _nested_scrape_options(body: dict[str, Any]) -> dict[str, Any]:
    nested = _pick(body, "scrapeOptions", "scrape_options", default=None)
    if nested is not None and not isinstance(nested, dict):
        raise _invalid("Field scrapeOptions must be an object")
    return dict(nested) if isinstance(nested, dict) else {}


def _parse_sitemap_mode(
    body: dict[str, Any], *, default: str = "include"
) -> tuple[bool, bool]:
    """Return (use_sitemap, sitemap_only)."""
    sitemap = _pick(body, "sitemap", default=None)
    use_value = _pick(body, "useSitemap", "use_sitemap", default=None)
    sitemap_only = False
    if sitemap is None:
        use_sitemap = default != "skip"
    elif isinstance(sitemap, bool):
        use_sitemap = sitemap
    elif isinstance(sitemap, str):
        mode = sitemap.strip().lower()
        if mode not in ("include", "skip", "only"):
            raise _invalid("Field sitemap must be one of: include, skip, only")
        use_sitemap = mode != "skip"
        sitemap_only = mode == "only"
    else:
        raise _invalid("Field sitemap must be one of: include, skip, only")
    if use_value is not None:
        if not isinstance(use_value, bool):
            raise _invalid("Field useSitemap must be a boolean")
        use_sitemap = use_value
        if not use_value:
            sitemap_only = False
    return use_sitemap, sitemap_only


@dataclass
class CompatCrawlRequest:
    url: str
    options: CompatScrapeOptions
    crawl_kwargs: dict[str, Any]
    warnings: list[str] = field(default_factory=list)


def parse_crawl_request(body: dict[str, Any]) -> CompatCrawlRequest:
    url = _req_str(body, "url")
    _validate_url(url)
    nested = _nested_scrape_options(body)
    options = parse_scrape_options(
        {**nested, **body}, default_respect_robots=True
    )
    warnings = list(options.warnings)

    max_pages = _opt_int(
        body, "limit", "maxPages", "max_pages", default=100, minimum=1, maximum=500
    )
    max_depth = _opt_int(
        body, "maxDiscoveryDepth", "maxDepth", "max_depth", "depth",
        default=2, minimum=0, maximum=10,
    )
    concurrency = _opt_int(
        body, "concurrency", "maxConcurrency", "max_concurrency",
        default=4, minimum=1, maximum=16,
    )
    delay = _opt_number(body, "delay", default=0.0, minimum=0.0) or 0.0
    include_paths = _opt_str_list(body, "includePaths", "include_paths")
    exclude_paths = _opt_str_list(body, "excludePaths", "exclude_paths")
    try:
        compile_patterns(include_paths)
        compile_patterns(exclude_paths)
    except ConfigError as exc:
        raise _invalid(str(exc)) from exc
    allow_subdomains = _opt_bool(
        body,
        "allowSubdomains",
        "allow_subdomains",
        "includeSubdomains",
        "include_subdomains",
        default=False,
    )
    use_sitemap, sitemap_only = _parse_sitemap_mode(body, default="include")
    if sitemap_only:
        warnings.append(
            "sitemap mode 'only' is not supported for local crawls; "
            "sitemap URLs are included alongside discovered links"
        )
    cache = options.cache
    crawl_kwargs: dict[str, Any] = {
        "max_pages": max_pages,
        "max_depth": max_depth,
        "concurrency": concurrency,
        "delay": delay,
        "include_paths": include_paths,
        "exclude_paths": exclude_paths,
        "allow_subdomains": allow_subdomains,
        "respect_robots": options.respect_robots,
        "use_sitemap": use_sitemap,
        "only_main": options.only_main,
        "cache": True if cache is None else cache,
        "cache_ttl": options.cache_ttl,
        "include_html": options.include_html,
        "index": options.index,
        "chunk": options.chunk,
        "max_chars": options.max_chars,
        "overlap": options.overlap,
        "escalate": options.escalate,
        "max_escalations": options.max_escalations,
        "max_tokens": options.max_tokens,
    }
    return CompatCrawlRequest(
        url=url, options=options, crawl_kwargs=crawl_kwargs, warnings=warnings
    )


# ---------------------------------------------------------------------------
# Batch request parsing and background execution
# ---------------------------------------------------------------------------


@dataclass
class CompatBatchRequest:
    urls: list[str]
    invalid_urls: list[str]
    options: CompatScrapeOptions
    batch_kwargs: dict[str, Any]
    warnings: list[str] = field(default_factory=list)


def parse_batch_request(body: dict[str, Any]) -> CompatBatchRequest:
    raw_urls = body.get("urls")
    if (
        not isinstance(raw_urls, list)
        or not raw_urls
        or not all(isinstance(item, str) for item in raw_urls)
    ):
        raise _invalid("Field urls must be a non-empty list of URL strings")
    if len(raw_urls) > 200:
        raise _invalid("At most 200 URLs are allowed per batch request")
    ignore_invalid = _opt_bool(
        body, "ignoreInvalidURLs", "ignore_invalid_urls", default=False
    )
    valid: list[str] = []
    invalid: list[str] = []
    for raw in raw_urls:
        stripped = raw.strip()
        try:
            if not stripped:
                raise InvalidURLError("URL is empty")
            normalize_url(coerce_url(stripped), strip_fragment=True)
        except (InvalidURLError, ValueError, ConfigError):
            invalid.append(raw)
            continue
        valid.append(stripped)
    if invalid and not ignore_invalid:
        raise CompatError(
            400,
            "invalid_url",
            "Invalid URL(s) in urls: " + ", ".join(invalid),
            {"invalidURLs": invalid},
        )
    if ignore_invalid and not valid:
        raise CompatError(
            400,
            "invalid_url",
            "No valid URLs were provided",
            {"invalidURLs": invalid},
        )

    concurrency = _opt_int(
        body, "maxConcurrency", "max_concurrency", "concurrency",
        default=4, minimum=1, maximum=16,
    )
    nested = _nested_scrape_options(body)
    options = parse_scrape_options({**nested, **body})
    batch_kwargs: dict[str, Any] = {
        "concurrency": concurrency,
        "only_main": options.only_main,
        "respect_robots": options.respect_robots,
        "include_html": options.include_html,
        "cache": options.cache,
        "cache_ttl": options.cache_ttl,
        "index": options.index,
        "chunk": options.chunk,
        "max_chars": options.max_chars,
        "overlap": options.overlap,
        "escalate": options.escalate,
        "max_escalations": options.max_escalations,
        "max_tokens": options.max_tokens,
    }
    return CompatBatchRequest(
        urls=valid,
        invalid_urls=invalid,
        options=options,
        batch_kwargs=batch_kwargs,
        warnings=list(options.warnings),
    )


def execute_batch_job(app: Any, job_id: str, params: dict[str, Any]) -> None:
    """Scrape a batch asynchronously, storing progress, results and cancellation."""
    urls = [str(url) for url in (params.get("urls") or [])]
    concurrency = int(params.get("concurrency") or 4)
    include_html = bool(params.get("include_html", False))
    chunk = bool(params.get("chunk", False))
    index = bool(params.get("index", False))
    max_chars = int(params.get("max_chars") or 1800)
    overlap = int(params.get("overlap") or 200)
    only_main = bool(params.get("only_main", True))
    respect_robots = bool(params.get("respect_robots", False))
    cache = params.get("cache")
    cache_ttl = params.get("cache_ttl")
    escalate = params.get("escalate")
    max_escalations = params.get("max_escalations")
    max_tokens = params.get("max_tokens")
    try:
        mode = app.escalation.resolve_mode(escalate) if escalate is not None else None
        budget = app.escalation.make_budget(max_escalations)
        scrape_kwargs: dict[str, Any] = {
            "only_main": only_main,
            "respect_robots": respect_robots,
            "include_html": include_html,
            "use_cache": app.cache_enabled if cache is None else cache,
            "cache_ttl": cache_ttl,
            "escalate": mode,
            "budget": budget,
            "max_tokens": max_tokens,
        }
        outcomes: dict[int, Document | CrawlError] = {}
        cancelled = False

        def worker(target: str) -> Document | CrawlError:
            try:
                return app.scraper.scrape(target, **scrape_kwargs)
            except SluiceError as exc:
                return CrawlError(
                    url=target, depth=0, code=exc.code, message=exc.message, status=exc.status
                )
            except Exception as exc:  # pragma: no cover - defensive
                return CrawlError(url=target, depth=0, code="error", message=str(exc))

        if app.storage.is_cancel_requested(job_id):
            cancelled = True
        elif urls:
            workers = max(1, min(concurrency, len(urls)))
            next_index = 0
            pending: dict[Future[Document | CrawlError], tuple[int, str]] = {}
            executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="sluice-batch")
            try:
                while next_index < len(urls) and len(pending) < workers:
                    target = urls[next_index]
                    pending[executor.submit(worker, target)] = (next_index, target)
                    next_index += 1
                while pending:
                    if app.storage.is_cancel_requested(job_id):
                        cancelled = True
                        for future in list(pending):
                            future.cancel()
                    done, _ = wait(list(pending.keys()), return_when=FIRST_COMPLETED)
                    for future in done:
                        index_no, target = pending.pop(future)
                        if future.cancelled():
                            continue
                        try:
                            outcomes[index_no] = future.result()
                        except Exception as exc:  # pragma: no cover - defensive
                            outcomes[index_no] = CrawlError(
                                url=target, depth=0, code="error", message=str(exc)
                            )
                        if cancelled:
                            continue
                        while (
                            next_index < len(urls)
                            and len(pending) < workers
                            and not cancelled
                        ):
                            nxt = urls[next_index]
                            pending[executor.submit(worker, nxt)] = (next_index, nxt)
                            next_index += 1
                        successes = sum(
                            1 for item in outcomes.values() if isinstance(item, Document)
                        )
                        failures = len(outcomes) - successes
                        app.storage.update_job(
                            job_id,
                            total=len(urls),
                            completed=successes,
                            failed=failures,
                        )
                    if cancelled:
                        break
            finally:
                executor.shutdown(wait=True, cancel_futures=True)

        documents: list[Document] = []
        errors: list[CrawlError] = []
        data_items: list[dict[str, Any]] = []
        for key in sorted(outcomes):
            outcome = outcomes[key]
            if isinstance(outcome, Document):
                if chunk:
                    outcome.chunks = chunk_markdown(
                        outcome.markdown,
                        url=outcome.final_url or outcome.url,
                        title=outcome.metadata.title or "",
                        max_chars=max_chars,
                        overlap=overlap,
                    )
                if index:
                    app.index_document(outcome, max_chars=max_chars, overlap=overlap)
                documents.append(outcome)
                data_items.append(
                    outcome.to_dict(include_html=include_html, include_chunks=chunk)
                )
            else:
                errors.append(outcome)
        result: dict[str, Any] = {
            "data": data_items,
            "errors": [error.to_dict() for error in errors],
            "escalation": summarize_escalations(documents, budget),
        }
        status = "cancelled" if cancelled else "completed"
        app.storage.update_job(
            job_id,
            status=status,
            total=len(urls),
            completed=len(data_items),
            failed=len(errors),
            result=result,
        )
    except Exception as exc:  # noqa: BLE001
        app.storage.update_job(job_id, status="failed", error=app._error_payload(exc))


# ---------------------------------------------------------------------------
# Search request parsing and execution
# ---------------------------------------------------------------------------


@dataclass
class CompatSearchRequest:
    query: str
    limit: int
    sources: list[str]
    scrape: bool
    scrape_options: CompatScrapeOptions
    warnings: list[str]
    engine: str | None
    include_domains: list[str]
    exclude_domains: list[str]


def _parse_sources(body: dict[str, Any]) -> list[str]:
    raw = _pick(body, "sources", default=None)
    if raw is None or raw == []:
        return ["web"]
    if not isinstance(raw, list):
        raise _invalid("Field sources must be a list")
    sources: list[str] = []
    for item in raw:
        if isinstance(item, str) and item.strip():
            name = item.strip().lower()
        elif (
            isinstance(item, dict)
            and isinstance(item.get("type"), str)
            and item["type"].strip()
        ):
            name = item["type"].strip().lower()
        else:
            raise _invalid("Field sources must be a list of source names or objects with a type")
        if name not in sources:
            sources.append(name)
    return sources or ["web"]


def parse_search_request(body: dict[str, Any]) -> CompatSearchRequest:
    query = _req_str(body, "query")
    if len(query) > 500:
        raise _invalid("Field query must be at most 500 characters")
    limit = _opt_int(body, "limit", default=10, minimum=1, maximum=100)
    sources = _parse_sources(body)
    include_domains = _opt_str_list(body, "includeDomains", "include_domains")
    exclude_domains = _opt_str_list(body, "excludeDomains", "exclude_domains")
    if any(value.strip() for value in include_domains) and any(
        value.strip() for value in exclude_domains
    ):
        raise _invalid("Cannot specify both includeDomains and excludeDomains")
    nested = _nested_scrape_options(body)
    engine = _pick(body, "engine", default=None)
    if engine is not None and not isinstance(engine, str):
        raise _invalid("Field engine must be a string")
    scrape_flag = _opt_bool(body, "scrape", default=False)
    should_scrape = scrape_flag or ("formats" in nested)
    options = parse_scrape_options({**nested, **body})
    _opt_bool(body, "ignoreInvalidURLs", "ignore_invalid_urls", default=True)
    warnings: list[str] = []
    unsupported_sources = [source for source in sources if source != "web"]
    if unsupported_sources:
        warnings.append(
            "Search source(s) not supported in local mode: "
            + ", ".join(unsupported_sources)
        )
    for field_name in ("tbs", "location", "country", "categories"):
        if _nonempty(body.get(field_name)):
            warnings.append(
                f"Search option '{field_name}' is not supported in local mode; ignored"
            )
    if should_scrape:
        warnings.extend(options.warnings)
    return CompatSearchRequest(
        query=query,
        limit=limit,
        sources=sources,
        scrape=should_scrape,
        scrape_options=options,
        warnings=warnings,
        engine=engine,
        include_domains=[d.strip() for d in include_domains if d.strip()],
        exclude_domains=[d.strip() for d in exclude_domains if d.strip()],
    )


def _valid_result_url(url: str) -> bool:
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return parts.scheme.lower() in ("http", "https") and bool(parts.hostname)


def _normalize_domain(domain: str) -> str:
    value = domain.strip().lower()
    if "://" in value:
        try:
            value = (urlsplit(value).hostname or value).lower()
        except ValueError:
            pass
    value = value.split("/", 1)[0].lstrip(".")
    return value[4:] if value.startswith("www.") else value


def _domain_matches(host: str, pattern: str) -> bool:
    host = host.lower().rstrip(".")
    domain = _normalize_domain(pattern)
    if not domain:
        return False
    return host == domain or host.endswith("." + domain)


def run_compat_search(app: Any, req: CompatSearchRequest) -> dict[str, Any]:
    warnings = list(req.warnings)
    if "web" not in req.sources:
        payload: dict[str, Any] = {
            "success": True,
            "data": {source: [] for source in req.sources},
        }
        if warnings:
            payload["warning"] = "; ".join(warnings)
        return payload

    results = app.search(req.query, limit=req.limit, engine=req.engine, scrape=False)
    filtered: list[Any] = []
    for result in results:
        url = str(result.url or "").strip()
        if not _valid_result_url(url):
            warnings.append(f"Skipped invalid search result URL: {url!r}")
            continue
        host = (urlsplit(url).hostname or "").lower()
        if req.include_domains and not any(
            _domain_matches(host, domain) for domain in req.include_domains
        ):
            continue
        if req.exclude_domains and any(
            _domain_matches(host, domain) for domain in req.exclude_domains
        ):
            continue
        filtered.append((result, url))

    options = req.scrape_options
    mode = app.escalation.resolve_mode(options.escalate) if options.escalate is not None else None
    budget = None
    if req.scrape:
        budget = app.escalation.make_budget(options.max_escalations)
    web_items: list[dict[str, Any]] = []
    for position, (result, url) in enumerate(filtered, start=1):
        base: dict[str, Any] = {
            "title": result.title or "",
            "url": url,
            "position": position,
        }
        description = result.snippet or ""
        if description:
            base["description"] = description
        if not req.scrape:
            web_items.append(base)
            continue
        try:
            doc = app.scraper.scrape(
                url,
                only_main=options.only_main,
                respect_robots=options.respect_robots,
                include_html=options.include_html,
                use_cache=app.cache_enabled if options.cache is None else options.cache,
                cache_ttl=options.cache_ttl,
                escalate=mode,
                budget=budget,
                max_tokens=options.max_tokens,
            )
        except SluiceError as exc:
            warnings.append(f"Failed to scrape {url}: {exc.message}")
            web_items.append(base)
            continue
        if options.chunk:
            doc.chunks = chunk_markdown(
                doc.markdown,
                url=doc.final_url or doc.url,
                title=doc.metadata.title or "",
                max_chars=options.max_chars,
                overlap=options.overlap,
            )
        if options.index:
            app.index_document(doc, max_chars=options.max_chars, overlap=options.overlap)
        item = sluice_doc_to_firecrawl(
            doc,
            options.plan,
            source_url=url,
            warnings=None,
            frontmatter=options.frontmatter,
            chunk=options.chunk,
        )
        item["title"] = doc.metadata.title or result.title or ""
        item_description = doc.metadata.description or result.snippet or ""
        if item_description:
            item["description"] = item_description
        item["url"] = doc.final_url or url
        item["position"] = position
        web_items.append(item)

    data: dict[str, Any] = {}
    for source in req.sources:
        data[source] = web_items if source == "web" else []
    payload = {"success": True, "data": data}
    if warnings:
        payload["warning"] = "; ".join(warnings)
    return payload


# ---------------------------------------------------------------------------
# Map request parsing
# ---------------------------------------------------------------------------


@dataclass
class CompatMapRequest:
    url: str
    map_kwargs: dict[str, Any]
    sitemap_only: bool
    ignore_query_parameters: bool


def parse_map_request(body: dict[str, Any]) -> CompatMapRequest:
    url = _req_str(body, "url")
    _validate_url(url)
    limit = _opt_int(body, "limit", default=100, minimum=1, maximum=10000)
    search = _pick(body, "search", default=None)
    if search is not None and not isinstance(search, str):
        raise _invalid("Field search must be a string")
    use_sitemap, sitemap_only = _parse_sitemap_mode(body, default="include")
    include_subdomains = _opt_bool(
        body, "includeSubdomains", "include_subdomains", default=False
    )
    allow_subdomains_ext = _opt_optional_bool(
        body, "allowSubdomains", "allow_subdomains"
    )
    allow_subdomains = (
        allow_subdomains_ext if allow_subdomains_ext is not None else include_subdomains
    )
    if include_subdomains:
        allow_subdomains = True
    ignore_query = _opt_bool(
        body, "ignoreQueryParameters", "ignore_query_parameters", default=False
    )
    if _pick(body, "timeout", default=None) is not None:
        _opt_number(body, "timeout", default=None, minimum=0.0)
    deep = _opt_bool(body, "deep", default=False)
    include_paths = _opt_str_list(body, "includePaths", "include_paths")
    exclude_paths = _opt_str_list(body, "excludePaths", "exclude_paths")
    try:
        compile_patterns(include_paths)
        compile_patterns(exclude_paths)
    except ConfigError as exc:
        raise _invalid(str(exc)) from exc
    respect_robots = _opt_bool(
        body, "respectRobots", "respect_robots", default=True
    )
    max_fetch = _pick(body, "maxFetch", "max_fetch", default=None)
    if max_fetch is not None and (
        isinstance(max_fetch, bool) or not isinstance(max_fetch, int) or max_fetch < 1
    ):
        raise _invalid("Field maxFetch must be a positive integer")
    map_kwargs: dict[str, Any] = {
        "limit": limit,
        "use_sitemap": use_sitemap,
        "deep": deep,
        "search": search,
        "include_paths": include_paths,
        "exclude_paths": exclude_paths,
        "respect_robots": respect_robots,
        "allow_subdomains": allow_subdomains,
        "max_fetch": max_fetch,
    }
    return CompatMapRequest(
        url=url,
        map_kwargs=map_kwargs,
        sitemap_only=sitemap_only,
        ignore_query_parameters=ignore_query,
    )


def build_map_payload(entries: list[Any], req: CompatMapRequest) -> dict[str, Any]:
    all_entries = list(entries)
    sitemap_found = any(getattr(entry, "source", "") == "sitemap" for entry in all_entries)
    filtered = all_entries
    if req.sitemap_only:
        filtered = [entry for entry in filtered if getattr(entry, "source", "") == "sitemap"]
    if req.ignore_query_parameters:
        seen: set[str] = set()
        deduped: list[Any] = []
        for entry in filtered:
            parts = urlsplit(entry.url)
            key = urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
            if key in seen:
                continue
            seen.add(key)
            deduped.append(entry)
        filtered = deduped
    links: list[dict[str, Any]] = []
    for entry in filtered[: req.map_kwargs["limit"]]:
        item: dict[str, Any] = {"url": entry.url}
        title = getattr(entry, "title", None)
        if title:
            item["title"] = title
        links.append(item)
    return {"success": True, "links": links, "sitemapFound": sitemap_found}


# ---------------------------------------------------------------------------
# Job status and error payloads
# ---------------------------------------------------------------------------


def _plan_from_params(params: dict[str, Any]) -> FormatPlan:
    try:
        plan = parse_formats(params.get("formats"))
    except CompatError:
        plan = FormatPlan(raw_formats=["markdown"], markdown=True)
    if params.get("include_html") and not plan.needs_html:
        plan.html = True
    return plan


def _warnings_from_params(params: dict[str, Any]) -> list[str]:
    raw = params.get("compat_warnings") or []
    if isinstance(raw, list):
        return [str(item) for item in raw if item]
    if isinstance(raw, str) and raw:
        return [raw]
    return []


def map_job_status(status: str) -> str:
    if status in ("pending", "running", "scraping"):
        return "scraping"
    return status


def _is_terminal(status: str) -> bool:
    return status in ("completed", "failed", "cancelled")


def _error_message(error: Any) -> str:
    if isinstance(error, dict):
        message = error.get("message")
        if message:
            return str(message)
        return str(error)
    if error is None:
        return ""
    return str(error)


def _job_status_payload(job: dict[str, Any], *, batch: bool) -> dict[str, Any]:
    params = job.get("params") if isinstance(job.get("params"), dict) else {}
    status = map_job_status(str(job.get("status") or ""))
    terminal = _is_terminal(status) or _is_terminal(str(job.get("status") or ""))
    created_at = float(job.get("created_at") or time.time())
    updated_at = float(job.get("updated_at") or created_at)
    plan = _plan_from_params(params)
    frontmatter = bool(params.get("frontmatter", False))
    chunk = bool(params.get("chunk", False))
    warnings = _warnings_from_params(params)
    result = job.get("result") if isinstance(job.get("result"), dict) else {}
    documents: list[dict[str, Any]] = []
    for saved in result.get("data") or []:
        if isinstance(saved, dict):
            documents.append(
                sluice_dict_to_firecrawl(
                    saved,
                    plan,
                    warnings=None,
                    frontmatter=frontmatter,
                    chunk=chunk,
                )
            )
    payload: dict[str, Any] = {
        "success": True,
        "id": job.get("id", ""),
        "status": status,
        "total": int(job.get("total") or 0),
        "completed": int(job.get("completed") or 0),
        "creditsUsed": 0,
        "createdAt": iso_timestamp(created_at),
    }
    if batch:
        payload["failed"] = int(job.get("failed") or 0)
    if terminal:
        payload["completedAt"] = iso_timestamp(updated_at)
        payload["expiresAt"] = iso_timestamp(updated_at + 86400)
        payload["duration"] = round(max(0.0, updated_at - created_at), 3)
    else:
        payload["expiresAt"] = iso_timestamp(created_at + 86400)
        payload["duration"] = round(max(0.0, time.time() - created_at), 3)
    payload["next"] = None
    payload["data"] = documents
    if warnings:
        payload["warning"] = "; ".join(warnings)
    if status == "failed":
        message = _error_message(job.get("error"))
        if message:
            payload["error"] = message
    if "escalation" in result:
        payload["escalation"] = result["escalation"]
    return payload


def build_crawl_status(job: dict[str, Any]) -> dict[str, Any]:
    return _job_status_payload(job, batch=False)


def build_batch_status(job: dict[str, Any]) -> dict[str, Any]:
    return _job_status_payload(job, batch=True)


def _error_entry(identifier: str, raw: Any, index: int, timestamp: str) -> tuple[dict[str, Any], str]:
    if isinstance(raw, dict):
        url = str(raw.get("url") or "")
        code = raw.get("code")
        message = str(raw.get("message") or raw.get("error") or "")
    else:
        url = ""
        code = None
        message = str(raw)
    entry: dict[str, Any] = {
        "id": f"{identifier}:{index}",
        "url": url,
        "error": message,
        "timestamp": timestamp,
    }
    if code:
        entry["code"] = str(code)
    return entry, url if code == "robots_disallowed" else ""


def build_errors_payload(job: dict[str, Any]) -> dict[str, Any]:
    params = job.get("params") if isinstance(job.get("params"), dict) else {}
    result = job.get("result") if isinstance(job.get("result"), dict) else {}
    timestamp = iso_timestamp(float(job.get("updated_at") or time.time()))
    errors: list[dict[str, Any]] = []
    robots_blocked: list[str] = []
    raw_errors = result.get("errors") or []
    if isinstance(raw_errors, list):
        for index, raw in enumerate(raw_errors):
            entry, blocked = _error_entry(str(job.get("id") or ""), raw, index, timestamp)
            errors.append(entry)
            if blocked and blocked not in robots_blocked:
                robots_blocked.append(blocked)
    if not errors and job.get("status") == "failed" and job.get("error"):
        error = job.get("error")
        url = str(params.get("url") or "")
        if not url:
            urls = params.get("urls")
            if isinstance(urls, list) and urls:
                url = str(urls[0] or "")
        code = error.get("code") if isinstance(error, dict) else None
        entry = {
            "id": f"{job.get('id')}:0",
            "url": url,
            "error": _error_message(error),
            "timestamp": timestamp,
        }
        if code:
            entry["code"] = str(code)
        errors.append(entry)
        if code == "robots_disallowed" and url and url not in robots_blocked:
            robots_blocked.append(url)
    return {"success": True, "errors": errors, "robotsBlocked": robots_blocked}
