<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/brand/sluice-fullmark-reverse.svg">
    <img src="assets/brand/sluice-fullmark.svg" alt="Sluice" width="200">
  </picture>
</p>

# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.0] - 2027-01-02

The first public release of Sluice: a complete, local-first web knowledge
engine in a single zero-dependency Python package. Distributed on PyPI as
[`sluice-web`](https://pypi.org/project/sluice-web/) (`pip install sluice-web`);
the CLI and import name are `sluice`.

### Added

- **PyPI distribution** — published as `sluice-web` via Trusted Publishing. The
  `sluice` distribution name on PyPI belongs to an unrelated ZFS tool, while
  the installed command (`sluice`) and Python import (`import sluice`) stay the
  same.
- **Scrape** — HTML → clean Markdown with main-content extraction, boilerplate
  removal, YAML frontmatter, rich metadata (Open Graph, Twitter cards, JSON-LD,
  headings, links, images), link extraction, plain text, and heading-aware
  chunks. Accepts `application/xhtml+xml`, plain text, JSON, CSV; rejects
  binaries with a typed error.
- **Quality receipts and token budgets** — every scraped document carries a
  deterministic `receipt` (grade `A`–`F`, confidence, checks, metrics,
  warnings) and an approximate `tokens` count from the dependency-free
  `sluice-token-v1` estimator. Receipts surface empty/tiny content, main-content
  fallbacks, full-page conversion, missing structure, encoding replacement
  characters, invalid JSON and truncation. `max_tokens` / `maxTokens` (`1` to
  `1,000,000`) caps Markdown and text independently across scrape, crawl,
  search, extract and batch (CLI `--max-tokens`, Python, `/v1/*`, `/v2/*` and
  MCP), leaving raw HTML untouched and recording `original_tokens`, `tokens` and
  `truncated` in the receipt. Chunks, KB search hits and stored document chunks
  include token counts; OpenAPI documents the `QualityReceipt` and `TokenBudget`
  schemas.
- **Adaptive escalation** — the stdlib fast path still runs first and returns
  complete HTML pages with zero renderer overhead. Unfinished pages are detected
  with ordered signals (`challenge`, `empty_app_root`, `noscript_wall`,
  `low_text`) and can escalate to a locally installed headless Chromium-based
  browser and then an optional Firecrawl-compatible cloud renderer. Includes
  modes `auto|never|browser|cloud` (`--escalate`), per-run renderer budgets
  (`--max-escalations`, shared across crawl/batch/search), per-host/section site
  memory with TTL rechecks and fast-path clearing, and always-present
  `escalation` transparency info on documents plus crawl/batch summaries. Wired
  through the Python client, CLI, REST API (OpenAPI), MCP server and config/env
  (`[escalation]`, `SLUICE_ESCALATION_*`, `SLUICE_BROWSER_*`, `SLUICE_CLOUD_*`);
  new `EscalationError` / `EscalationUnavailableError` with codes
  `escalation_error` / `escalation_unavailable`.
- **Firecrawl-compatible v2 REST mode** — `/v2/scrape`, `/v2/crawl`,
  `/v2/map`, `/v2/search` and `/v2/batch/scrape` mirror Firecrawl's v2 request
  and response shapes so the official SDK can point at `sluice serve`
  (`Firecrawl(api_url="http://127.0.0.1:8765")`) without code changes. Includes
  Firecrawl document/metadata aliases (`sourceURL`, `rawHtml`, `linksWithText`,
  `cacheState`, Open Graph fields, `headings`, `jsonLd`), `formats` planning,
  crawl status/active/errors/cancel and batch status/errors/cancel endpoints,
  `sitemap`, domain filters, background jobs with `creditsUsed: 0`, Firecrawl
  error envelopes, lenient acceptance of cloud-only options with `warning`s,
  and shared auth when `--api-key` is configured. `/v1/*` routes and behavior
  are unchanged. Documented with a migration guide in `docs/rest-api.md`.
- **Crawl** — concurrent breadth-first crawler with depth and page limits,
  regex include/exclude filters, subdomain control, robots.txt and
  `Crawl-delay` support, optional sitemap seeding, progress callbacks,
  persistent jobs, cancellation, streaming Markdown output, and optional
  knowledge-base indexing.
- **Map** — fast URL discovery from sitemaps (including sitemap indexes) and
  link graphs, optional deep discovery, search filtering, path filters and
  robots awareness.
- **Batch** — bounded concurrent scraping that keeps input order and reports
  per-URL success or error.
- **Extract** — keyless declarative schemas (CSS selectors, attributes, lists,
  counts, existence checks, metadata, JSON-LD paths, regex, transforms, nested
  objects) and an optional LLM mode for any OpenAI-compatible chat completions
  endpoint, returning strict JSON.
- **Search** — DuckDuckGo HTML (keyless) and Brave Search API, with optional
  scraping of every result.
- **Knowledge base** — local BM25-style full-text search over SQLite FTS5 with
  heading-aware chunking, snippet generation, URL-prefix filtering and stable
  document ids. Index URLs, Markdown files, crawl results or batch results.
- **HTTP client** — retries with exponential backoff and `Retry-After`,
  redirect handling, gzip/deflate, content-type and size guards, timeouts,
  custom headers/cookies/proxy, and a TTL response cache in SQLite.
- **CLI** — `sluice scrape | crawl | map | extract | search | batch | serve |
  mcp | kb | jobs | cache | config | version` with human-friendly defaults,
  `--json` everywhere, consistent exit codes, and a `--output` mode that writes
  per-page Markdown and an `index.json`.
- **REST API** — `sluice serve` with JSON envelopes, an OpenAPI 3.0 document at
  `/v1/openapi.json`, CORS headers, optional bearer/`X-API-Key` auth, async
  crawl jobs with polling and cancellation, knowledge-base endpoints, strict
  request validation and request-size limits.
- **MCP server** — `sluice mcp` speaks newline-delimited JSON-RPC 2.0 over
  stdio (batch requests included), exposing seven tools (`sluice_scrape`,
  `sluice_crawl`, `sluice_map`, `sluice_extract`, `sluice_search`,
  `sluice_kb_index`, `sluice_kb_search`) and indexed documents as
  `sluice://kb/<doc_id>` resources.
- **Python SDK** — a single typed `Sluice` client with context-manager
  lifecycle, plus the full exception hierarchy with stable machine-readable
  codes.
- **Configuration** — `sluice.toml` (project or `SLUICE_CONFIG`), environment
  variables, and constructor/flag overrides; secrets are masked in
  `sluice config show`.
- **Brand identity** — a complete visual kit under `assets/brand/`: the arch mark
  and outlined lowercase wordmark (fullmark, mark and wordmark in light and
  reverse), favicon set, GitHub/social avatar, the supplied crimson halftone
  plate, README banner, social preview card, brand sheet, terminal demo and
  architecture diagram, with a brand guide in `assets/brand/README.md`.
- **Static landing page** — `site/` is a self-contained product page with
  capabilities, interface tabs (CLI, Python SDK, REST, MCP), benchmark figures,
  architecture and quickstart, using the four-colour palette and self-hosted
  Geist / Geist Mono subsets under the SIL Open Font License 1.1. Deployed to
  GitHub Pages by `.github/workflows/pages.yml`.
- **Documentation headers** — every guide, the README, contributing, security,
  code of conduct, changelog and examples index opens with the Sluice fullmark.
- **Quality** — 306 offline tests against a local fixture web server, ruff
  linting, GitHub Actions CI on Python 3.11 – 3.14, MIT license, and complete
  documentation plus runnable examples.

### Changed

- **REST landing page** — `GET /` on `sluice serve` is now a branded reference
  page with the palette, full endpoint table, quick-start request, adaptive
  escalation overview and links to the OpenAPI document.
- **README and docs** — new banner, palette-matched badges, terminal and
  architecture graphics, project map, adaptive escalation guides, quality
  receipt and token-budget reference, PyPI installation instructions, and brand
  section.
- **Test suite** — expanded from 244 to 306 offline tests, adding escalation,
  Firecrawl-compatible `/v2` REST, quality receipts and token budgets,
  configuration, CLI, REST and robots coverage against the local fixture site
  (including a fake browser subprocess and a cloud-renderer stub).

### Fixed

- **RFC 9309 robots matching** — `robots.txt` parsing now applies the
  longest-match rule, wildcard and end-anchor semantics, `Allow`/`Disallow`
  precedence and percent-encoding normalization correctly for crawl and map
  enforcement.

[0.1.0]: https://github.com/SRIVISHNU-SNS/sluice/releases/tag/v0.1.0
