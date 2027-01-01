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

## [Unreleased]

### Added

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

### Changed

- **REST landing page** — `GET /` on `sluice serve` is now a branded reference
  page with the palette, full endpoint table, quick-start request and links to
  the OpenAPI document.
- **README and docs** — new banner, palette-matched badges, terminal and
  architecture graphics, project map and brand section.

## [0.1.0] - 2027-01-01

The first public release of Sluice: a complete, local-first web knowledge
engine in a single zero-dependency Python package.

### Added

- **Scrape** — HTML → clean Markdown with main-content extraction, boilerplate
  removal, YAML frontmatter, rich metadata (Open Graph, Twitter cards, JSON-LD,
  headings, links, images), link extraction, plain text, and heading-aware
  chunks. Accepts `application/xhtml+xml`, plain text, JSON, CSV; rejects
  binaries with a typed error.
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
- **Quality** — 244 offline tests against a local fixture web server, ruff
  linting, GitHub Actions CI on Python 3.11 – 3.14, MIT license, and complete
  documentation plus runnable examples.

[Unreleased]: https://github.com/SRIVISHNU-SNS/sluice/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/SRIVISHNU-SNS/sluice/releases/tag/v0.1.0
