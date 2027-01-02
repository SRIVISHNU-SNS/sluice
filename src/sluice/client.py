"""The high-level Sluice client — one object that ties the whole engine together."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

from .batch import scrape_batch
from .chunker import chunk_markdown
from .config import Config, load_config
from .crawl import CrawlOptions, crawl_site
from .dom import parse_html
from .errors import ConfigError, ExtractionError
from .escalation import EscalationManager
from .extract import extract_structured, llm_extract
from .fetch import Fetcher, FetchOptions
from .kb import index_document as _index_document
from .kb import index_markdown as _index_markdown
from .kb import search_kb
from .links import base_href
from .map import map_site
from .models import (
    BatchResult,
    CrawlResult,
    Document,
    IndexResult,
    KBHit,
    MapEntry,
    SearchResult,
)
from .quality import validate_max_tokens
from .robots import RobotsCache
from .scrape import Scraper
from .search import SearchClient
from .store import Storage


def _validated_max_tokens(max_tokens: int | None) -> int | None:
    try:
        return validate_max_tokens(max_tokens)
    except ValueError as exc:
        raise ConfigError(str(exc)) from exc


class Sluice:
    """Local-first web knowledge engine for AI agents.

    Example::

        from sluice import Sluice

        with Sluice() as app:
            doc = app.scrape("https://example.com")
            print(doc.markdown)
    """

    def __init__(
        self,
        *,
        home: str | Path | None = None,
        config: Config | None = None,
        config_path: str | Path | None = None,
        env: Mapping[str, str] | None = None,
        timeout: float | None = None,
        retries: int | None = None,
        user_agent: str | None = None,
        headers: Mapping[str, str] | None = None,
        cookies: Mapping[str, str] | None = None,
        proxy: str | None = None,
        cache: bool | None = None,
        cache_ttl: float | None = None,
    ) -> None:
        self.config = config or load_config(config_path, env=env)
        if home is not None:
            self.config.home = str(Path(home).expanduser())
        if timeout is not None:
            self.config.timeout = float(timeout)
        if retries is not None:
            self.config.retries = int(retries)
        if user_agent is not None:
            self.config.user_agent = user_agent
        if cache_ttl is not None:
            self.config.cache_ttl = float(cache_ttl)
        self.cache_enabled = True if cache is None else bool(cache)

        self.storage = Storage(self.config.db_path)
        options = FetchOptions(
            timeout=self.config.timeout,
            retries=self.config.retries,
            user_agent=self.config.user_agent,
            headers=dict(headers or {}),
            cookies=dict(cookies or {}),
            proxy=proxy,
            cache_ttl=self.config.cache_ttl,
            use_cache=self.cache_enabled,
        )
        self.fetcher = Fetcher(options, cache=self.storage)
        self.robots = RobotsCache(self.fetcher)
        self.escalation = EscalationManager(self.config, self.storage)
        self.scraper = Scraper(
            self.fetcher,
            self.robots,
            escalation=self.escalation,
            config=self.config,
        )
        self.search_client = SearchClient(self.fetcher, config=self.config, scraper=self.scraper)

    # -- lifecycle --------------------------------------------------------
    def close(self) -> None:
        self.storage.close()

    def __enter__(self) -> Sluice:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    # -- scraping ---------------------------------------------------------
    def scrape(
        self,
        url: str,
        *,
        formats: Iterable[str] = ("markdown",),
        only_main: bool = True,
        respect_robots: bool = False,
        include_html: bool = False,
        cache: bool | None = None,
        cache_ttl: float | None = None,
        raise_for_status: bool = True,
        index: bool = False,
        chunk: bool = False,
        max_chars: int = 1800,
        overlap: int = 200,
        escalate: str | None = None,
        max_escalations: int | None = None,
        max_tokens: int | None = None,
    ) -> Document:
        format_set = {str(fmt).lower() for fmt in formats}
        mode = self.escalation.resolve_mode(escalate) if escalate is not None else None
        if max_escalations is not None:
            self.escalation.make_budget(max_escalations)
        budget = _validated_max_tokens(max_tokens)
        document = self.scraper.scrape(
            url,
            only_main=only_main,
            respect_robots=respect_robots,
            include_html=include_html or "html" in format_set,
            use_cache=self.cache_enabled if cache is None else cache,
            cache_ttl=cache_ttl,
            raise_for_status=raise_for_status,
            escalate=mode,
            max_escalations=max_escalations,
            max_tokens=budget,
        )
        if chunk or "chunks" in format_set:
            document.chunks = chunk_markdown(
                document.markdown,
                url=document.final_url or document.url,
                title=document.metadata.title or "",
                max_chars=max_chars,
                overlap=overlap,
            )
        if index:
            self.index_document(document, max_chars=max_chars, overlap=overlap)
        return document

    def batch(
        self,
        urls: Iterable[str],
        *,
        concurrency: int = 4,
        only_main: bool = True,
        respect_robots: bool = False,
        include_html: bool = False,
        cache: bool | None = None,
        cache_ttl: float | None = None,
        index: bool = False,
        max_chars: int = 1800,
        overlap: int = 200,
        escalate: str | None = None,
        max_escalations: int | None = None,
        max_tokens: int | None = None,
    ) -> BatchResult:
        mode = self.escalation.resolve_mode(escalate) if escalate is not None else None
        budget = self.escalation.make_budget(max_escalations)
        token_budget = _validated_max_tokens(max_tokens)
        kwargs: dict[str, Any] = {
            "only_main": only_main,
            "respect_robots": respect_robots,
            "include_html": include_html,
            "use_cache": self.cache_enabled if cache is None else cache,
            "cache_ttl": cache_ttl,
            "escalate": mode,
            "budget": budget,
            "max_tokens": token_budget,
        }
        result = scrape_batch(self.scraper, urls, concurrency=concurrency, scrape_kwargs=kwargs)
        if index:
            for document in result.results:
                self.index_document(document, max_chars=max_chars, overlap=overlap)
        return result

    # -- crawling ---------------------------------------------------------
    def crawl(
        self,
        url: str,
        *,
        max_pages: int = 20,
        max_depth: int = 2,
        concurrency: int = 4,
        delay: float = 0.0,
        include_paths: Iterable[str] = (),
        exclude_paths: Iterable[str] = (),
        allow_subdomains: bool = False,
        respect_robots: bool = True,
        use_sitemap: bool = False,
        only_main: bool = True,
        cache: bool = True,
        cache_ttl: float | None = None,
        include_html: bool = False,
        index: bool = False,
        chunk: bool = False,
        max_chars: int = 1800,
        overlap: int = 200,
        job_id: str | None = None,
        on_progress: Callable[[CrawlResult, Any, Any], None] | None = None,
        should_stop: Callable[[], bool] | None = None,
        escalate: str | None = None,
        max_escalations: int | None = None,
        max_tokens: int | None = None,
    ) -> CrawlResult:
        mode = self.escalation.resolve_mode(escalate) if escalate is not None else None
        if max_escalations is not None:
            self.escalation.make_budget(max_escalations)
        token_budget = _validated_max_tokens(max_tokens)
        options = CrawlOptions(
            max_pages=max_pages,
            max_depth=max_depth,
            concurrency=concurrency,
            delay=delay,
            include_paths=list(include_paths),
            exclude_paths=list(exclude_paths),
            allow_subdomains=allow_subdomains,
            respect_robots=respect_robots,
            use_sitemap=use_sitemap,
            only_main=only_main,
            cache=cache,
            cache_ttl=self.config.cache_ttl if cache_ttl is None else cache_ttl,
            include_html=include_html,
            escalate=mode,
            max_escalations=max_escalations,
            max_tokens=token_budget,
        )
        identifier = job_id or uuid.uuid4().hex
        params = options.summary()
        params.update({"url": url, "index": index, "chunk": chunk})
        if self.storage.get_job(identifier) is None:
            self.storage.create_job("crawl", params, job_id=identifier)

        def stop_check() -> bool:
            if self.storage.is_cancel_requested(identifier):
                return True
            if should_stop is not None:
                try:
                    return bool(should_stop())
                except Exception:  # pragma: no cover - defensive
                    return False
            return False

        def progress(result: CrawlResult, page: Any, error: Any) -> None:
            self.storage.update_job(
                identifier,
                total=result.total,
                completed=result.completed,
                failed=result.failed,
            )
            if on_progress is not None:
                on_progress(result, page, error)

        try:
            result = crawl_site(
                self.scraper,
                url,
                options,
                job_id=identifier,
                on_progress=progress,
                should_stop=stop_check,
            )
        except Exception as exc:
            self.storage.update_job(identifier, status="failed", error=self._error_payload(exc))
            raise

        if chunk:
            for page in result.pages:
                doc = page.document
                doc.chunks = chunk_markdown(
                    doc.markdown,
                    url=doc.final_url or doc.url,
                    title=doc.metadata.title or "",
                    max_chars=max_chars,
                    overlap=overlap,
                )
        if index:
            for page in result.pages:
                self.index_document(page.document, max_chars=max_chars, overlap=overlap)

        self.storage.update_job(
            identifier,
            status=result.status,
            total=result.total,
            completed=result.completed,
            failed=result.failed,
            result=result.to_dict(include_html=include_html, include_chunks=chunk),
        )
        return result

    # -- mapping ----------------------------------------------------------
    def map(
        self,
        url: str,
        *,
        limit: int = 100,
        use_sitemap: bool = True,
        deep: bool = False,
        search: str | None = None,
        include_paths: Iterable[str] = (),
        exclude_paths: Iterable[str] = (),
        respect_robots: bool = True,
        allow_subdomains: bool = False,
        max_fetch: int | None = None,
    ) -> list[MapEntry]:
        return map_site(
            self.scraper,
            url,
            limit=limit,
            use_sitemap=use_sitemap,
            deep=deep,
            search=search,
            include_paths=include_paths,
            exclude_paths=exclude_paths,
            respect_robots=respect_robots,
            allow_subdomains=allow_subdomains,
            max_fetch=max_fetch,
        )

    # -- extraction -------------------------------------------------------
    def extract(
        self,
        url: str,
        schema: dict[str, Any],
        *,
        use_llm: bool = False,
        only_main: bool = True,
        respect_robots: bool = False,
        cache: bool | None = None,
        model: str | None = None,
        api_key: str | None = None,
        llm_base_url: str | None = None,
        llm_timeout: float = 60.0,
        escalate: str | None = None,
        max_escalations: int | None = None,
        max_tokens: int | None = None,
    ) -> dict[str, Any]:
        if not isinstance(schema, dict) or not schema:
            raise ExtractionError("Extraction schema must be a non-empty JSON object")
        document = self.scrape(
            url,
            only_main=only_main,
            respect_robots=respect_robots,
            cache=cache,
            include_html=not use_llm,
            escalate=escalate,
            max_escalations=max_escalations,
            max_tokens=max_tokens,
        )
        if use_llm:
            chosen_model = model or self.config.llm_model
            data = llm_extract(
                document.markdown,
                schema,
                api_key=api_key or self.config.llm_api_key,
                base_url=llm_base_url or self.config.llm_base_url,
                model=chosen_model,
                timeout=llm_timeout,
            )
            return {
                "url": document.final_url or document.url,
                "extraction": "llm",
                "model": chosen_model,
                "data": data,
                "metadata": document.metadata.to_dict(),
                "escalation": document.escalation.to_dict(),
                "tokens": document.tokens,
                "receipt": document.receipt.to_dict() if document.receipt else None,
            }
        if document.metadata.source != "html" or document.raw_html is None:
            raise ExtractionError("Rule-based extraction requires an HTML document")
        root = parse_html(document.raw_html)
        base = base_href(root, document.final_url)
        data = extract_structured(
            root, schema, base_url=base, metadata=document.metadata.to_dict()
        )
        return {
            "url": document.final_url or document.url,
            "extraction": "rules",
            "data": data,
            "metadata": document.metadata.to_dict(),
            "escalation": document.escalation.to_dict(),
            "tokens": document.tokens,
            "receipt": document.receipt.to_dict() if document.receipt else None,
        }

    # -- search -----------------------------------------------------------
    def search(
        self,
        query: str,
        *,
        limit: int = 5,
        engine: str | None = None,
        scrape: bool = False,
        only_main: bool = True,
        respect_robots: bool = False,
        escalate: str | None = None,
        max_escalations: int | None = None,
        max_tokens: int | None = None,
    ) -> list[SearchResult]:
        mode = self.escalation.resolve_mode(escalate) if escalate is not None else None
        budget = self.escalation.make_budget(max_escalations)
        token_budget = _validated_max_tokens(max_tokens)
        return self.search_client.search(
            query,
            limit=limit,
            engine=engine,
            scrape=scrape,
            scrape_options={
                "only_main": only_main,
                "respect_robots": respect_robots,
                "use_cache": self.cache_enabled,
                "escalate": mode,
                "budget": budget,
                "max_tokens": token_budget,
            },
        )

    # -- knowledge base ---------------------------------------------------
    def index_document(
        self,
        document: Document,
        *,
        max_chars: int = 1800,
        overlap: int = 200,
    ) -> IndexResult:
        return _index_document(self.storage, document, max_chars=max_chars, overlap=overlap)

    def index_markdown(
        self,
        url: str,
        markdown: str,
        *,
        title: str = "",
        max_chars: int = 1800,
        overlap: int = 200,
    ) -> IndexResult:
        return _index_markdown(
            self.storage, url=url, title=title, markdown=markdown, max_chars=max_chars, overlap=overlap
        )

    def index_url(
        self,
        url: str,
        *,
        only_main: bool = True,
        respect_robots: bool = False,
        cache: bool | None = None,
        max_chars: int = 1800,
        overlap: int = 200,
        escalate: str | None = None,
        max_escalations: int | None = None,
    ) -> IndexResult:
        document = self.scrape(
            url,
            only_main=only_main,
            respect_robots=respect_robots,
            cache=cache,
            escalate=escalate,
            max_escalations=max_escalations,
        )
        return self.index_document(document, max_chars=max_chars, overlap=overlap)

    # -- escalation memory ------------------------------------------------
    def escalation_memory(self) -> list[dict[str, Any]]:
        return self.storage.memory_list()

    def clear_escalation_memory(self) -> int:
        return self.storage.memory_clear()

    def kb_search(
        self, query: str, *, limit: int = 8, url_filter: str | None = None
    ) -> list[KBHit]:
        return search_kb(self.storage, query, limit=limit, url_filter=url_filter)

    # -- helpers ----------------------------------------------------------
    @staticmethod
    def _error_payload(exc: Exception) -> dict[str, Any]:
        from .errors import SluiceError

        if isinstance(exc, SluiceError):
            payload = exc.to_dict()
            payload["http_status"] = exc.http_status
            return payload
        return {"code": "error", "message": str(exc), "http_status": 500}


__all__ = ["Sluice", "ConfigError"]
