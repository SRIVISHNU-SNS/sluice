<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="../assets/brand/sluice-fullmark-reverse.svg">
    <img src="../assets/brand/sluice-fullmark.svg" alt="Sluice" width="190">
  </picture>
</p>

# Roadmap

Sluice 0.1.0 is the first public release. This page describes where the project
is headed and how priorities are set. Dates are deliberately absent: this is a
small, quality-first project, and items ship when they are tested and documented.

## Shipped in 0.1.0

- [x] **Scrape** — HTML → clean Markdown, plain text, links, rich metadata,
      JSON-LD, frontmatter, chunks; text/JSON/XML payload support; binary guard.
- [x] **Crawl** — concurrent BFS, depth/page limits, regex include/exclude,
      robots + `Crawl-delay`, sitemap seeding, progress callbacks, cancellation,
      persistent jobs, `--output` Markdown + `index.json`.
- [x] **Map** — sitemap/index discovery, link graph, deep mode, search and path
      filters, robots awareness.
- [x] **Batch** — bounded concurrency with input ordering and per-URL errors.
- [x] **Extract** — keyless declarative schema language (CSS, attributes,
      metadata, JSON-LD, regex, transforms, nested objects) and optional
      OpenAI-compatible LLM mode.
- [x] **Search** — DuckDuckGo HTML (keyless) and Brave Search API, optional
      scraping of results.
- [x] **Knowledge base** — heading-aware chunking, SQLite FTS5 BM25 ranking,
      snippets, URL-prefix filters, file and URL indexing, re-index on update.
- [x] **Interfaces** — CLI (`sluice`), REST API (`sluice serve`) with OpenAPI,
      MCP stdio server (`sluice mcp`), typed Python SDK.
- [x] **Adaptive escalation** — stdlib fast path first; unfinished pages
      (`challenge`, `empty_app_root`, `noscript_wall`, `low_text`) can escalate
      to a local headless Chromium-based browser and then an optional
      Firecrawl-compatible cloud renderer, with per-site memory + TTL rechecks,
      shared run budgets (`max_escalations`), modes `auto|never|browser|cloud`
      and per-document `escalation` transparency across CLI/REST/MCP/Python.
- [x] **Firecrawl-compatible REST `/v2`** — `/v2/scrape`, `/v2/crawl` (status,
      errors, active, cancel), `/v2/map`, `/v2/search` and `/v2/batch/scrape`
      mirror Firecrawl request/response shapes so the official SDK can point at
      `sluice serve`; cloud-only fields are accepted leniently with warnings,
      errors use Firecrawl's envelope, jobs report `creditsUsed: 0`, and `/v1/*`
      stays unchanged.
- [x] **Quality receipts and token budgets** — every scraped document carries a
      deterministic `receipt` (grade A–F, checks, confidence, metrics, warnings)
      and approximate `tokens` from the dependency-free `sluice-token-v1`
      estimator; `max_tokens` / `maxTokens` caps Markdown and text across scrape,
      crawl, search, extract and batch while leaving raw HTML intact, with
      truncation recorded in the receipt. Chunks and KB hits also report tokens.
- [x] **Configuration** — `sluice.toml`, environment variables, flags,
      constructor overrides, masked secrets.
- [x] **PyPI distribution** — published as
      [`sluice-web`](https://pypi.org/project/sluice-web/) with Trusted
      Publishing (`pip install sluice-web`); the CLI and import name stay
      `sluice`.
- [x] **Quality** — 306 offline tests against a local fixture site, ruff, CI on
      Python 3.11–3.14, MIT license, full documentation, runnable examples,
      reproducible benchmark.

## Next: 0.2 — reach and integration

Planned and open for contribution:

- **Escalation controls and renderer extensions** — CLI/REST management for
  site memory (list/clear), custom renderer hooks beyond the built-in browser
  and Firecrawl-compatible cloud tiers, and richer escalation metrics in
  benchmark output. Core Sluice stays dependency-free and browser-free by
  default.
- **Incremental / resumable crawls** — persist the frontier queue so an
  interrupted crawl can resume without refetching, and a `--if-changed` mode
  that skips pages whose content hash has not changed.
- **PDF and document text extraction** — best-effort text extraction for PDFs
  (implemented in-tree is hard; likely an optional extra or an external-tool
  bridge) and cleaner handling of office formats.
- **More MCP affordances** — resources for cached pages, prompts for common
  workflows, and per-call timeouts.
- **Embedding-friendly chunk exports** — `--embeddings`-ready JSONL export
  (chunk id, heading path, text, URL) so users can index with their preferred
  embedding provider.

## Later: 0.3+ — retrieval and scale

- **Hybrid retrieval** — optional dense vectors alongside BM25 with reciprocal
  rank fusion; local embedding model support via an OpenAI-compatible endpoint.
- **Site rule packs** — shareable extraction rules and crawler configs for
  common documentation platforms and site generators, plus a `sluice rules test`
  harness.
- **Scheduled watch mode** — re-crawl a set of seeds on a schedule, diff content
  hashes and report changes; usable as a local daemon or cron job.
- **Search result quality** — page-level scoring (aggregate chunk scores),
  phrase boosting, title weighting for short queries, and optional stop-word
  handling while keeping FTS queries safe.
- **Streaming and large sites** — disk-backed frontier for very large crawls,
  better concurrency accounting, sitemap streaming.
- **Observability** — optional structured JSON logs, metrics counters for
  scrape/crawl/KB, and a richer OpenAPI document with request/response schemas.

## Non-goals

These are deliberate boundaries rather than backlog items:

- **Hosted service / multi-tenant SaaS.** Sluice is local-first; it has no
  accounts, billing or central orchestration.
- **Distributed crawling at web scale.** The SQLite store and single-process
  crawler target developer machines and small services. A distributed design
  would be a different project.
- **Runtime dependencies.** Core paths stay on the Python standard library. A
  feature that needs a browser, a native PDF library or an embedding model lives
  behind an explicit optional integration, never in the default install.
- **Bypassing anti-bot protections or robots.txt.** Sluice is a polite client.
  It will not add stealth fingerprinting, CAPTCHA solving or proxy rotation.
- **Vector database from scratch.** Retrieval beyond BM25 will integrate with
  embeddings and simple local indexes rather than reimplementing an ANN store.

## How priorities are decided

1. **Correctness and trust** — parser robustness, error handling, security and
   documentation accuracy come before new features.
2. **Zero-dependency promise** — features are designed to fit the standard
   library first; optional integrations must be clearly separable.
3. **Agent workflows** — improvements that make the MCP server, local knowledge
   base and structured extraction more reliable for AI agents.
4. **Community demand** — issues with clear use cases and reproducible examples
   are weighed heavily.

## How to help

- Pick an item above and open a discussion or issue describing your use case
  before writing a large patch.
- Read [CONTRIBUTING.md](../CONTRIBUTING.md) for ground rules (offline tests, no
  runtime dependencies, typed code, stable error codes).
- Docs, fixtures, edge-case tests and benchmark reports are as valuable as new
  features.
