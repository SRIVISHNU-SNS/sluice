<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="../assets/brand/sluice-fullmark-reverse.svg">
    <img src="../assets/brand/sluice-fullmark.svg" alt="Sluice" width="190">
  </picture>
</p>

# Python API

Sluice's public API is one class — `Sluice` — plus typed data models, an
exception hierarchy and a set of composable lower-level modules. Everything is
synchronous, thread-friendly for independent clients, and typed (`py.typed`
ships with the package).

```python
from sluice import Sluice

with Sluice() as app:
    doc = app.scrape("https://example.com")
    print(doc.markdown)
```

## Constructing a client

```python
Sluice(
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
)
```

| Argument | Meaning |
| --- | --- |
| `home` | State directory; overrides `SLUICE_HOME` / config. Contains `sluice.db`. |
| `config` | A pre-built `Config` object (from `load_config()`); other overrides still apply. |
| `config_path` | Explicit `sluice.toml` path. Default: `./sluice.toml` if present, else none. |
| `env` | Environment mapping used for config resolution. Pass `env={}` in tests/embedded use to ignore the process environment. |
| `timeout`, `retries`, `user_agent` | Per-client overrides for HTTP behavior. |
| `headers`, `cookies` | Extra request headers and cookies sent on every fetch. |
| `proxy` | Proxy URL (`http://…` or `https://…`). |
| `cache` | Enable the SQLite HTTP cache (default `True`). Pass `False` for deterministic, always-fresh runs. |
| `cache_ttl` | Cache lifetime in seconds (default `3600`). |

A `Sluice` instance owns a SQLite connection. Use it as a context manager, or
call `app.close()` when done. Create one client per thread or process rather
than sharing a single client across threads.

```python
app = Sluice(home="./state", cache=False, timeout=10, retries=1)
try:
    ...
finally:
    app.close()
```

Public attributes for advanced use: `app.config`, `app.storage`, `app.fetcher`,
`app.robots`, `app.scraper`, `app.search_client`.

## `app.scrape(url, ...) -> Document`

```python
doc = app.scrape(
    url: str,
    *,
    formats: Iterable[str] = ("markdown",),   # any of markdown, text, links, html, chunks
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
) -> Document
```

- `only_main=True` runs readability-style main-content extraction; `False`
  converts the whole body.
- `include_html=True` (or `"html"` in `formats`) keeps the raw HTML on
  `doc.raw_html`.
- `chunk=True` (or `"chunks"` in `formats`) fills `doc.chunks`.
- `index=True` stores the page in the local knowledge base after scraping.
- `raise_for_status=False` returns non-error statuses as documents where the
  content type allows it instead of raising `HTTPStatusError`.
- `respect_robots=True` raises `RobotDisallowedError` when `robots.txt` forbids
  the URL.
- `escalate` overrides the configured adaptive escalation mode for this call
  (`auto`, `never`, `browser` or `cloud`); `max_escalations` overrides the
  per-run renderer budget (`≥ 0`). Invalid modes raise `ConfigError`. Forced
  tiers raise `EscalationError` or `EscalationUnavailableError` on failure;
  `auto` falls back to the fast-path document and records the reason/errors.
- `max_tokens` caps Markdown and text to approximately that many tokens using
  `sluice-token-v1` (`1`–`1,000,000`; invalid values raise `ConfigError`). Raw
  HTML is untouched, `metadata.word_count` is refreshed, chunks are built from
  the truncated Markdown, and the receipt records the truncation.

`Document` fields:

| Field | Type | Notes |
| --- | --- | --- |
| `url` | `str` | Coerced/normalised input URL |
| `final_url` | `str` | URL after redirects |
| `markdown` | `str` | Clean Markdown (main content by default) |
| `text` | `str` | Plain-text rendering with Markdown syntax removed |
| `links` | `list[Link]` | `Link(url, text, rel)` for every absolute http(s) link on the page |
| `metadata` | `Metadata` | See below |
| `raw_html` | `str \| None` | Present when HTML was requested |
| `chunks` | `list[Chunk] \| None` | Present when chunking was requested |
| `escalation` | `EscalationInfo` | Always present: tier, reason, signals, memory, budget, errors and timing |
| `tokens` | `int` | Computed property: approximate Markdown tokens (`sluice-token-v1`) |
| `receipt` | `QualityReceipt \| None` | Deterministic extraction-quality report attached by the scraper |

`EscalationInfo` fields: `mode` (`auto`/`never`/`browser`/`cloud`), `tier`
(`fast`/`browser`/`cloud`), `escalated` (`bool`), `reason` (`str`), `signals`
(ordered subset of `challenge`, `empty_app_root`, `noscript_wall`, `low_text`),
`tried` (renderers attempted), `memory` (`off`/`disabled`/`miss`/`fresh`/`stale`/
`hit`/`stored`/`refreshed`/`cleared`), `budget` (`{limit, used, remaining}`),
`errors` (per-tier failure strings) and `elapsed_ms`.

`Metadata` includes: `url`, `final_url`, `status_code`, `content_type`,
`title`, `description`, `author`, `published_time`, `modified_time`,
`site_name`, `canonical`, `lang`, `favicon`, `image`, `keywords`, `open_graph`,
`twitter`, `json_ld`, `headings`, `links_count`, `images_count`, `word_count`,
`fetched_at`, `elapsed_ms`, `from_cache`, `charset`, `source` (`html`, `text`,
`json` or `csv`).

`doc.to_dict(include_html=False, include_chunks=False)` returns the JSON-ready
dictionary used by the CLI and REST API; it always includes `tokens` and, when
present, `receipt`.

### Quality receipts and token budgets

`QualityReceipt` is a dataclass with:

| Field | Meaning |
| --- | --- |
| `grade` | `A` (no warnings), `B` (one), `C` (two), `D` (three or more), or `F` if any check fails |
| `confidence` | `0.99` minus `0.13` per warning and `0.45` per failure, clamped to `0.05`–`0.99`, rounded to 2 decimals |
| `checks` | List of `{name, status, detail}` with status `pass`, `warn` or `fail` |
| `metrics` | `words`, `markdown_chars`, `text_chars`, `tokens`, `original_tokens`, `max_tokens`, `truncated`, `source`, `only_main`, `boilerplate_removed_ratio`, `title`, `headings` |
| `warnings` | Non-pass checks formatted as `"<name>: <detail>"` |
| `token_estimator` | Always `"sluice-token-v1"` |
| `tokens` | Approximate final Markdown tokens |
| `original_tokens` | Approximate Markdown tokens before truncation |
| `max_tokens` | Requested budget, or `None` |
| `truncated` | Whether Markdown or text was truncated |

Checks cover `content` (fail at zero words, warn below 20), HTML `main_content`
(warn on full-document fallback), `boilerplate` (pass with removed ratio when
main content is extracted; warn for full-page conversion), HTML `structure`
(warn without title or headings), `encoding` (warn on `U+FFFD`), `json_valid`
for JSON sources, and `token_budget` (warn when truncated).

`sluice-token-v1` is deterministic and dependency-free: empty/whitespace text
is `0`, each CJK character is one token, and other characters are estimated at
four per token (`ceil(chars / 4)`). It is a budgeting heuristic, not a model
tokenizer. Helpers are exported from `sluice` (`TOKEN_ESTIMATOR`,
`estimate_tokens`, `truncate_to_tokens`) and `sluice.quality`
(`validate_max_tokens`, `QualityContext`, `build_receipt`, `finalize_document`).

## `app.batch(urls, ...) -> BatchResult`

```python
result = app.batch(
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
) -> BatchResult
```

`BatchResult` has `results: list[Document]` (successful, in input order),
`errors: list[CrawlError]`, `duration_ms`, `escalation: dict | None`, and
properties `total`, `completed`, `failed`. All pages share one escalation budget
when `max_escalations` is set, and `max_tokens` applies to every successful
document. `to_dict(include_html=False)` returns
`{"total", "completed", "failed", "duration_ms", "results": [{"success": True, "data": …} | {"success": False, "error": …}], "escalation": …}`;
each successful `data` object also has its own `escalation`.

## `app.crawl(url, ...) -> CrawlResult`

```python
result = app.crawl(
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
    on_progress: Callable[[CrawlResult, CrawlPage | None, CrawlError | None], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
    escalate: str | None = None,
    max_escalations: int | None = None,
    max_tokens: int | None = None,
) -> CrawlResult
```

- Breadth-first, concurrent, robots-aware (`Crawl-delay` included). The start
  page is always processed even with `include_paths`; discovered URLs must pass
  the include/exclude regex filters.
- `job_id` lets you persist under a caller-chosen id; otherwise a random id is
  generated. Every crawl is recorded in `app.storage` as a job, updated on
  progress and finalized with its result (or `failed` + error payload).
- `on_progress(result, page, error)` is called once per processed URL; exactly
  one of `page`/`error` is non-`None`.
- `should_stop()` is checked before each scheduling loop; returning `True`
  stops scheduling new work and marks the result `status="cancelled"`.
  Requesting cancellation through `app.storage.request_cancel(job_id)` also
  stops the crawl.
- `chunk=True` attaches chunks per page; `index=True` indexes every page.
- `escalate` and `max_escalations` control adaptive escalation for the crawl;
  the budget is shared across all crawl workers and pages. `max_tokens` applies
  to each page's Markdown/text and is recorded in its receipt.

`CrawlResult` fields: `id`, `status`, `start_url`, `pages`, `errors`,
`duration_ms`, `config`, `created_at`, `escalation` (summary dict or `None`);
properties `total`, `completed`, `failed`. `CrawlPage` has `url`, `depth`,
`document` (with its own `escalation`). `CrawlError` has `url`,
`depth`, `code`, `message`, and optional `status`. `to_dict(include_pages=True,
include_html=False, include_chunks=False)` produces the CLI/REST payload
(`data` holds the pages, `escalation` the summary for the run).

## `app.map(url, ...) -> list[MapEntry]`

```python
entries = app.map(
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
) -> list[MapEntry]
```

`MapEntry(url, source, title)` where `source` is `start`, `sitemap`, `link` or
`crawl`. The start URL is subject to `include_paths`/`exclude_paths` (so it can
be filtered out); a failed fetch of the start page is tolerated and still
listed. `limit` must be ≥ 1. `deep=True` fetches pages to discover more links,
bounded by `max_fetch`. `search` keeps entries where every whitespace-separated
term appears in the URL or disclosed title (case-insensitive).

## `app.extract(url, schema, ...) -> dict`

```python
result = app.extract(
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
) -> dict[str, Any]
```

Returns `{"url", "extraction": "rules" | "llm", "data", "metadata",
"escalation", "tokens", "receipt"}` plus `"model"` in LLM mode. `schema` must be
a non-empty dict; otherwise `ExtractionError` is raised. Rule mode requires an
HTML source. See [extraction.md](extraction.md) for the schema language.
`escalate` and `max_escalations` control how the source page is scraped before
extraction; `max_tokens` caps the source document's Markdown/text (LLM mode sees
the truncated Markdown; rule mode still reads the untouched raw HTML) and the
returned `tokens`/`receipt` describe the budgeted document.

## `app.search(query, ...) -> list[SearchResult]`

```python
results = app.search(
    query: str,
    *,
    limit: int = 5,
    engine: str | None = None,   # "ddg" or "brave"; default from config
    scrape: bool = False,
    only_main: bool = True,
    respect_robots: bool = False,
    escalate: str | None = None,
    max_escalations: int | None = None,
    max_tokens: int | None = None,
) -> list[SearchResult]
```

`SearchResult(position, title, url, snippet, markdown, metadata, escalation,
tokens, receipt)`. `limit` is clamped to 1–50. With `scrape=True`, each result's
page is scraped; failures are skipped and leave `markdown`/`metadata` as `None`.
Scraped results carry `escalation`, `tokens` and `receipt`; unscraped
`to_dict()` keeps only `position`, `title`, `url` and `snippet`. All scraped
results in one call share the `max_escalations` budget, and `max_tokens` caps
each scraped result's Markdown/text. Missing Brave keys, rate limits and
malformed responses raise `SearchError`.

## Knowledge base

```python
app.index_url(url, *, only_main=True, respect_robots=False, cache=None,
              max_chars=1800, overlap=200, escalate=None, max_escalations=None) -> IndexResult
app.index_document(document, *, max_chars=1800, overlap=200) -> IndexResult
app.index_markdown(url, markdown, *, title="", max_chars=1800, overlap=200) -> IndexResult
app.kb_search(query, *, limit=8, url_filter=None) -> list[KBHit]
```

`IndexResult(document_id, url, chunks, chars)`. Re-indexing a URL replaces the
previous chunks atomically. `index_url` accepts `escalate` / `max_escalations`
for scraping the URL before indexing. `Chunk` and `KBHit` carry an approximate
`tokens` count for their text (also present in storage results). `KBHit` carries
`chunk_id`, `url`, `title`, `heading`, `heading_path`, `chunk_index`, `text`,
`snippet`, `score`, `tokens` and `to_dict()` rounds `score` to four decimals.
When a scrape, crawl, batch or CLI call combines `max_tokens` with indexing, the
truncated Markdown is indexed. See [knowledge-base.md](knowledge-base.md).

## Escalation memory

```python
app.escalation_memory() -> list[dict]   # rows: key, host, section, tier, reason, hits, updated_at
app.clear_escalation_memory() -> int    # number of remembered site sections removed
```

Site memory tracks host/section pairs that needed browser or cloud rendering.
Fresh entries skip the fast path; after `escalation_memory_ttl` a recheck runs
and a clean fast path clears the row. Memory is stored in the same SQLite file
and can be disabled with `[escalation] memory = false`.

Direct storage helpers are available on `app.storage` (SQLite): `kb_list`,
`kb_get_document`, `kb_delete`, `kb_clear`, `kb_stats`, `list_jobs`,
`find_job`, `get_job`, `delete_job`, `request_cancel`, `cache_stats`,
`cache_purge`, `memory_list`, `memory_get`, `memory_put`, `memory_record_hit`,
`memory_delete`, `memory_clear`.

## Exceptions

All errors derive from `SluiceError` and expose `code`, `http_status`,
`message`, `url`, `status`, `retryable`, `details` and `to_dict()`.

```text
SluiceError
├── InvalidURLError          invalid_url           400
├── ConfigError              config_error          400
├── FetchError               fetch_error           502  (retryable)
│   └── HTTPStatusError      http_error            upstream 4xx/5xx mirror, else 502
├── RobotDisallowedError     robots_disallowed     403
├── ExtractionError          extraction_error      422
│   ├── UnsupportedContentError  unsupported_content  415
│   └── LLMError             llm_error             422
├── SearchError              search_error          502
├── EscalationError          escalation_error      502
│   └── EscalationUnavailableError  escalation_unavailable  502
├── NotFoundError            not_found             404
└── StorageError             storage_error         500
```

Example:

```python
from sluice import Sluice, SluiceError

with Sluice() as app:
    try:
        app.scrape("https://example.com/missing")
    except SluiceError as exc:
        print(exc.code, exc.status, exc.retryable)   # http_error 404 False
```

## Composable building blocks

Everything the client does is assembled from modules you can use directly —
handy for custom pipelines and for writing your own tests:

```python
from sluice.dom import parse_html
from sluice.metadata import extract_metadata
from sluice.links import base_href, extract_links
from sluice.readability import extract_main
from sluice.markdown import html_to_markdown, with_frontmatter, plain_text
from sluice.extract import extract_structured, llm_extract
from sluice.chunker import chunk_markdown, split_text
from sluice.selectors import query, query_all
from sluice.escalation import detect_escalation_signals, EscalationBudget
from sluice.quality import TOKEN_ESTIMATOR, estimate_tokens, truncate_to_tokens
from sluice.robots import parse_robots
from sluice.sitemap import parse_sitemap
from sluice.urls import normalize_url, same_site, url_allowed
from sluice.fetch import Fetcher, FetchOptions
```

Offline HTML → Markdown:

```python
from sluice.markdown import html_to_markdown

markdown = html_to_markdown("<article><h1>Hi</h1><p>Hello <b>world</b>.</p></article>")
```

Custom fetch with cache and retries:

```python
from sluice.fetch import FetchOptions, Fetcher

fetcher = Fetcher(FetchOptions(timeout=10, retries=2, min_delay=0.5, use_cache=False))
response = fetcher.fetch("https://example.com/robots.txt")
print(response.status, response.text)
```

Chunking only:

```python
from sluice.chunker import chunk_markdown

chunks = chunk_markdown("# Title\n\n## Section\n\nSome text.", url="https://example.com", title="Title")
```

Token budgeting only:

```python
from sluice.quality import estimate_tokens, truncate_to_tokens

text = "Some long Markdown document …"
short, truncated = truncate_to_tokens(text, 100)
print(estimate_tokens(short), truncated)
```

## Recipes

**Crawl with live progress and indexing**

```python
from sluice import Sluice

with Sluice(home="./kb") as app:
    def show(result, page, error):
        if page:
            print(f"[{result.completed}/{result.total}] {page.url}")
        elif error:
            print(f"[failed] {error.code}: {error.url}")

    result = app.crawl(
        "https://docs.example.com/",
        max_pages=50,
        include_paths=[r"/docs/"],
        index=True,
        on_progress=show,
    )
    for hit in app.kb_search("getting started", limit=3):
        print(hit.score, hit.url)
```

**Search and read the top results**

```python
with Sluice() as app:
    for result in app.search("python sqlite fts5 tutorial", limit=3, scrape=True):
        print(result.position, result.title, result.url)
        if result.markdown:
            print(result.markdown[:400])
```

**Batch with error triage**

```python
with Sluice() as app:
    batch = app.batch(["https://example.com", "https://example.com/missing"], concurrency=4)
    print(batch.completed, batch.failed)
    for error in batch.errors:
        print(error.code, error.url, error.message)
```

**Budget output for an LLM prompt**

```python
with Sluice() as app:
    doc = app.scrape("https://example.com/article", max_tokens=1500)
    print(doc.tokens, doc.receipt.grade, doc.receipt.truncated)
    prompt = doc.markdown
```

**Run a server programmatically**

```python
import threading
from sluice import Sluice
from sluice.server import create_server

app = Sluice(home="./state")
server = create_server(app, "127.0.0.1", 8765, api_key="secret")
threading.Thread(target=server.serve_forever, daemon=True).start()
try:
    ...
finally:
    server.shutdown()
    app.close()
```

**MCP server embedded in your own transport**

```python
from sluice import Sluice
from sluice.mcp import MCPServer

with Sluice() as app:
    mcp = MCPServer(app)
    response = mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
```
