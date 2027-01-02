<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="../assets/brand/sluice-fullmark-reverse.svg">
    <img src="../assets/brand/sluice-fullmark.svg" alt="Sluice" width="190">
  </picture>
</p>

# Architecture

Sluice is a single Python package with a small engine at its core and four thin
interfaces on top: CLI, REST API, MCP server and Python SDK. Every interface
calls the same `Sluice` client, and everything persistent goes through one
SQLite file.

![Sluice architecture](../assets/brand/architecture.png)

## Design principles

1. **Zero runtime dependencies.** Only the Python standard library (≥ 3.11) is
   used at runtime. HTML parsing, CSS selection, readability scoring, Markdown
   rendering, chunking, BM25 search, HTTP, the REST server and JSON-RPC are all
   implemented in-tree. Test and lint tools live in the `dev` extra.
2. **Local-first.** Default paths need no API key and send nothing to a hosted
   service. Cache, crawl jobs, the knowledge base and escalation site memory live
   in `~/.sluice/sluice.db`. External services (Brave Search, LLM endpoints,
   optional cloud renderer) are opt-in, and a locally installed browser is only
   invoked when a page needs rendering.
3. **One engine, many faces.** No feature exists only in the CLI or only in the
   REST API. Interfaces validate input and format output; behaviour lives in the
   client and engine modules.
4. **Stable error contract.** Every failure is a `SluiceError` subclass with a
   machine-readable `code`, an `http_status` and optional context. The CLI,
   REST, MCP and Python layers render the same errors consistently.
5. **Offline, deterministic tests.** The whole suite runs against an in-process
   fixture website. No test touches the public internet.
6. **Pure-Python, auditable parsing.** HTML is parsed with a tolerant
   tokenizer/tree builder and never executed. Script and style content is
   dropped from output.

## Layers

### Interfaces

| Module | What it is |
| --- | --- |
| `cli.py` | `argparse` CLI with 13 commands, human output plus `--json`, exit codes 0/1/2/130 |
| `server.py` | `ThreadingHTTPServer` REST API, OpenAPI 3.0 description, landing page, optional bearer auth, async crawl jobs |
| `mcp.py` | Newline-delimited JSON-RPC 2.0 MCP server over stdio: 7 tools and KB resources |
| `client.py` | `Sluice`, the typed synchronous client that wires modules together |
| `__init__.py` | Public exports |

All four interfaces are thin: they parse and validate arguments, call methods on
`Sluice` (or `app.storage` for listing jobs and KB documents), and serialise the
resulting dataclasses with `to_dict()`.

### Engine

| Module | Responsibility |
| --- | --- |
| `scrape.py` | Orchestrates fetch → decode → parse → metadata/links → readability → Markdown → `Document`; classifies HTML, text, JSON and XML; rejects binaries; runs fast-path detection and adaptive escalation |
| `escalation.py` | Unfinished-page signal detection, escalation modes, local browser and cloud renderers, site memory lookup/refresh, shared renderer budget, summary helpers |
| `crawl.py` | Concurrent BFS crawler: scope and regex filters, depth/page limits, sitemap seeding, robots and `Crawl-delay`, progress callbacks, cancellation, job persistence, per-page chunking/indexing |
| `map.py` | URL discovery from `robots.txt` sitemaps and sitemap indexes, page links, and optional deep crawling; search and path filters |
| `batch.py` | Bounded worker pool over `scraper.scrape`, preserving input order and collecting per-URL errors |
| `extract.py` | Rule-based `Extractor` over DOM + metadata + JSON-LD, and `llm_extract` for OpenAI-compatible endpoints |
| `search.py` | DuckDuckGo HTML and Brave Search clients, result parsing, optional scraping of results |
| `kb.py` | Knowledge-base facade: document ids, Markdown indexing, safe FTS query building, hit creation |
| `chunker.py` | Heading-aware section splitting and overlapping window chunking |
| `quality.py` | Deterministic extraction-quality receipts (`QualityReceipt` checks, metrics, grading), `sluice-token-v1` token estimator and truncation helpers, `finalize_document` for token budgets |
| `models.py` | Dataclasses shared by every layer: `Document`, `QualityReceipt`, `EscalationInfo`, `Metadata`, `Link`, `Chunk`, `MapEntry`, `SearchResult`, `CrawlResult`, `CrawlPage`, `CrawlError`, `BatchResult`, `IndexResult`, `KBHit` |
| `errors.py` | `SluiceError` hierarchy with codes and HTTP statuses |
| `config.py` | `Config` dataclass and layered `load_config` (defaults → TOML → env) |

### Core primitives

| Module | Responsibility |
| --- | --- |
| `fetch.py` | `Fetcher`: retries with exponential backoff and jitter, `Retry-After`, gzip/deflate, redirect tracking, size limits, custom headers/cookies/proxy, per-host `HostLimiter`, pluggable TTL cache |
| `robots.py` | `robots.txt` parsing, user-agent group matching, longest-match Allow/Disallow (RFC 9309 semantics), `Crawl-delay`, `Sitemap` directives, per-origin cache |
| `sitemap.py` | `sitemap.xml` parsing, sitemap indexes, gzip handling |
| `dom.py` | Tolerant HTML tokenizer and tree builder, `Element`, entity handling, charset decoding, `text_content` / `inner_html` helpers |
| `selectors.py` | CSS selector parser and matcher: compounds, combinators, attribute operators, structural pseudo-classes, `:not()` / `:is()` |
| `readability.py` | Content scoring, boilerplate removal (nav, aside, footer, forms, hidden elements), main-content selection with fallbacks |
| `markdown.py` | `MarkdownRenderer` (headings, paragraphs, emphasis, lists, nested lists, blockquotes, GFM tables, fenced code with language detection, links, images, horizontal rules), `plain_text`, `with_frontmatter` |
| `metadata.py` | Title, meta description/author/keywords, Open Graph, Twitter cards, canonical, favicon, language, JSON-LD parsing and flattening, headings outline |
| `links.py` | `<base href>` resolution, absolute link extraction, deduplication |
| `urls.py` | URL coercion (schemeless → `https://`), normalisation (lowercase host, default ports, fragment removal), site scope matching, regex compilation |
| `store.py` | SQLite storage: schema, WAL, HTTP cache with TTL and size accounting, crawl jobs with cancellation and prefix lookup, knowledge-base documents/chunks/FTS5 with BM25 ranking and snippet generation, per-host/section escalation memory |
| `version.py` | `__version__` |

## Request flows

### Scrape

```text
url
 └─ urls.coerce_url + normalize_url
     └─ RobotsCache.can_fetch            (only when respect_robots=True)
         └─ Fetcher.fetch                (cache lookup → HostLimiter → urllib → retries → decode → cache write)
             ├─ status >= 400 and raise_for_status → HTTPStatusError
             ├─ content-type → html | text | json | xml | binary
             ├─ html: decode → dom.parse_html → links.base_href
             │        → metadata.extract_metadata + links.extract_links
             │        → readability.extract_main (unless only_main=False)
             │        → markdown.MarkdownRenderer → text via plain_text
             │        → escalation.detect_escalation_signals
             │            ├─ no signals → fast Document (zero renderer overhead)
             │            └─ signals or fresh site memory →
             │                 budget → local browser → cloud renderer
             │                 → re-check signals → re-parse rendered HTML/markdown
             └─ text/json/xml: decode, normalise newlines, wrap JSON/XML in code fences
                 └─ quality.finalize_document
                     ├─ optional truncate_to_tokens (Markdown and text; raw HTML untouched)
                     ├─ build_receipt → QualityReceipt (checks, metrics, warnings, grade)
                     └─ models.Document (+ escalation info + tokens/receipt + optional chunks, optional KB indexing)
```

### Quality receipts and token budgets

`quality.py` is pure and deterministic: it never calls a tokenizer service or
third-party package. Scrape captures a `QualityContext` (source type, main-content
fallback, boilerplate ratio, JSON validity, title/headings) while building each
`Document`; `finalize_document` then optionally truncates Markdown and plain
text to `max_tokens` and builds the `QualityReceipt` (checks, metrics,
warnings, grade, confidence, approximate tokens). The scraper exposes both
`Document.tokens` and `Document.receipt`; chunks, KB hits and stored KB chunks
also record approximate token counts. Every interface (CLI, REST `/v1` and
`/v2`, MCP, Python) passes budgets and serialises the same fields.

### Adaptive escalation

`escalation.py` implements a tiered fallback around the fast path:

- **Detection** runs on the parsed DOM and returns signals in a stable order:
  `challenge`, `empty_app_root`, `noscript_wall`, `low_text`. `low_text` only
  fires when script/SPA markers are present, so a small complete page stays fast.
- **Modes** — `auto` (default; detect and escalate), `never` (always fast path),
  `browser` and `cloud` (force a tier for every page, still budgeted).
- **Tiers** — a local headless Chromium-based browser (auto-detected or custom
  `browser_command`; `--dump-dom` output) and then an optional Firecrawl-compatible
  cloud endpoint (`POST {url, formats}` with optional bearer key). Rendered HTML
  is re-checked for signals; an incomplete render falls through to the next tier.
- **Site memory** — successful renders are stored under `host|/section/` (first
  path segment or `/`) in `escalation_memory`. Fresh rows skip the fast path and
  call the remembered renderer; stale rows trigger a fast-path recheck that either
  clears the row (clean SSR now) or refreshes it. `memory = false` disables it.
- **Budget** — `EscalationBudget` is thread-safe and consumed per renderer
  attempt. A single scrape creates its own budget; `crawl`, `batch` and
  `search --scrape` create one budget per run and share it across worker threads.
- **Transparency** — every `Document.escalation` object records `mode`, `tier`,
  `escalated`, `reason`, ordered `signals`, `tried` tiers, `memory` status,
  budget snapshot, per-tier `errors` and `elapsed_ms`. Crawl and batch results
  add a top-level summary; failures in forced tiers raise `EscalationError` or
  `EscalationUnavailableError`, while `auto` falls back to the fast-path document
  with the reasons recorded.

### Crawl

A breadth-first queue seeded with the normalised start URL (and optional
sitemap URLs). A bounded pool of worker threads fetches and scrapes pages while
the main loop schedules newly discovered links that pass scope, depth, page-limit
and regex filters. Per-host delay is `max(delay option, robots Crawl-delay)` via
`HostLimiter`. Progress and the final result are persisted to the `jobs` table
at each step. Cancellation is cooperative: the scheduling loop checks the
`should_stop` callback and the job's cancel flag, stops scheduling new pages and
marks the result `cancelled`. `on_progress(result, page, error)` fires once per
processed URL.

Failure semantics: a failure on the start URL is recorded on the job and raised
to the caller; failures on discovered pages are appended to `errors` and the
crawl continues. In the REST API the crawl runs in a daemon thread and the
`POST` returns `202` immediately.

### Map

`robots.txt` `Sitemap` directives and `/sitemap.xml` seeds are fetched and parsed
(including sitemap indexes). Link discovery fetches the start page (and any
deep pages up to the fetch budget) with robots enforcement. URLs are normalised,
de-duplicated, filtered by host scope and include/exclude regexes, optionally
filtered by search terms against URL and title, then truncated to `limit`.
Entries carry their discovery `source` and a title when one was seen.

### Search and extract

Search clients fetch DDG's HTML endpoint or Brave's JSON API, parse results into
`SearchResult`, and optionally scrape each URL (scrape failures are skipped).
Extraction parses HTML with the same DOM, metadata and JSON-LD machinery as
scraping; LLM mode sends the Markdown and schema to an OpenAI-compatible
endpoint and parses the returned JSON object.

## Storage schema

One SQLite file, `<home>/sluice.db`:

```text
http_cache(key PK, url, final_url, status, headers json, body blob,
           elapsed_ms, fetched_at, expires_at)
jobs(id PK, kind, status, params json, total, completed, failed,
     error json, result json, created_at, updated_at)
documents(id PK, url, title, markdown, content_hash, chunks, chars,
          created_at, updated_at)
chunks(id PK, document_id FK→documents ON DELETE CASCADE, chunk_index,
       url, title, heading, heading_path json, text, chars)
chunks_fts USING fts5(chunk_id UNINDEXED, document_id UNINDEXED,
                      url, title, heading, text, tokenize='unicode61')
escalation_memory(key PK, host, section, tier, reason, hits, updated_at)
```

BM25 ranking uses `bm25(chunks_fts, 0.0, 0.0, 2.0, 1.5, 1.0)`, snippets use
`snippet(chunks_fts, 4, '**', '**', '…', 24)`, and results are filtered by
`url LIKE prefix || '%'` when a URL filter is supplied. Writes that replace a
document (re-indexing) happen in a single transaction so chunks and the FTS
index stay consistent.

## Concurrency model

- **HTTP fetcher** — `Fetcher` is safe to share across threads: `urllib` opener
  use is per-request, redirect tracking uses thread-local state, and the host
  limiter synchronises with a lock.
- **Crawler** — worker threads scrape and parse; the scheduling loop owns the
  queue and counters. SQLite access is serialised through the storage layer's
  connection lock, with WAL mode allowing concurrent readers.
- **REST server** — `ThreadingHTTPServer` handles each request in its own
  thread. Crawl jobs run on daemon threads and write results through the same
  storage layer.
- **Escalation** — `EscalationBudget` uses a lock so crawl/batch/search workers
  cannot exceed `max_escalations`; browser subprocesses and cloud requests run
  per attempt with their own timeout, and memory rows are updated through the
  thread-safe SQLite layer.
- **Public guidance** — use one `Sluice` instance per process or per request
  thread group. Don't close a client while background jobs (REST crawl jobs)
  are still running.
- **Cancellation** — REST `DELETE /v1/crawl/{id}` and `storage.request_cancel`
  set a flag; the crawl loop observes it between pages.

## Error model

```text
SluiceError(code, message, url?, status?, retryable?, details?)
├── InvalidURLError       invalid_url          400
├── ConfigError           config_error         400
├── FetchError            fetch_error          502  retryable
│   └── HTTPStatusError   http_error           upstream status or 502
├── RobotDisallowedError  robots_disallowed    403
├── ExtractionError       extraction_error     422
│   ├── UnsupportedContentError  unsupported_content  415
│   └── LLMError          llm_error            422
├── SearchError           search_error         502
├── EscalationError       escalation_error     502
│   └── EscalationUnavailableError  escalation_unavailable  502
├── NotFoundError         not_found            404
└── StorageError          storage_error        500
```

`to_dict()` produces `{code, message, url?, status?, retryable?, details?}`,
which becomes the JSON error envelope in the CLI and the `error.details` object
in the REST API. MCP tool failures return `{error, code}` text with
`isError: true`.

## Parser and renderer notes

- **DOM** — a tolerant tokenizer handles void elements, unclosed tags, raw-text
  elements (`script`, `style`, `textarea`, `title`), comments, doctypes and
  common named/numeric entities. It is intentionally not a full HTML5 tree
  construction algorithm, but it recovers sensibly from real-world malformed
  markup and never executes scripts.
- **Readability** — scores block containers by text length, comma density,
  paragraph density and tag priors (`article`, `main`, `div`, `section`), then
  strips boilerplate (navigation, sidebars, footers, forms, hidden nodes) and
  picks the best candidate, falling back to `<main>`, `<article>` or the body.
- **Markdown** — renders headings, paragraphs, emphasis, inline code, links,
  images, lists (including nesting), blockquotes, GFM tables, fenced code blocks
  with language detection from `class="language-…"`, and horizontal rules. Tables
  are rendered only when they look tabular; layout tables fall back to
  sequential content. Code fences grow when the body contains backticks.
- **Frontmatter** — `with_frontmatter` emits YAML for title, URL, description,
  author, dates, canonical, site name, language and image, escaping values
  safely.
- **Charset** — `decode_html` honours BOMs, the `charset` parameter, and
  `<meta charset>` / `http-equiv` declarations, with UTF-8, Windows-1252 and
  Latin-1 fallbacks.

## Extending Sluice

The layers are deliberately decoupled:

- Adding a **field type or transform** means extending `extract.py`; interfaces
  pass schemas through untouched.
- Adding a **search engine** means extending `SearchClient` and passing the new
  engine name through config/CLI/REST/MCP validation.
- Adding an **escalation renderer** means extending `BrowserRenderer` /
  `CloudRenderer` (or the tier loop in `Scraper.scrape`) and keeping errors as
  `EscalationError` subclasses so interfaces report the same contract.
- Adding an **endpoint** means a route in `server.py`, strict validation, an
  entry in `openapi_spec()`, and tests in `tests/test_server.py`.
- Adding a **tool** means an entry in `mcp.py` `TOOLS`, a handler in
  `MCPServer`, and tests in `tests/test_mcp.py`.
- Adding a **storage capability** lives in `store.py` and must keep schema
  creation idempotent for existing databases.

See [CONTRIBUTING.md](../CONTRIBUTING.md) for the contribution workflow.
