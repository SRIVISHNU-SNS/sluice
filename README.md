<p align="center">
  <a href="https://github.com/SRIVISHNU-SNS/sluice">
    <img src="assets/brand/readme-banner.jpg" alt="Sluice — local-first web knowledge engine for AI agents" width="860">
  </a>
</p>

<p align="center">
  <a href="https://github.com/SRIVISHNU-SNS/sluice/actions/workflows/ci.yml"><img src="https://github.com/SRIVISHNU-SNS/sluice/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI"></a>
  <a href="https://pypi.org/project/sluice-web/"><img src="https://img.shields.io/pypi/v/sluice-web?color=7A1218&amp;labelColor=1B0709" alt="PyPI"></a>
  <a href="https://github.com/SRIVISHNU-SNS/sluice/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-MIT-7A1218?style=flat&amp;labelColor=1B0709" alt="MIT License"></a>
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13%20%7C%203.14-7A1218?style=flat&amp;labelColor=1B0709" alt="Python 3.11–3.14"></a>
  <img src="https://img.shields.io/badge/dependencies-zero-7A1218?style=flat&amp;labelColor=1B0709" alt="Zero dependencies">
  <a href="docs/mcp.md"><img src="https://img.shields.io/badge/MCP-stdio%20server-7A1218?style=flat&amp;labelColor=1B0709" alt="MCP server"></a>
  <a href="docs/benchmarks.md"><img src="https://img.shields.io/badge/tests-306%20offline%20%C2%B7%20passing-7A1218?style=flat&amp;labelColor=1B0709" alt="306 tests passing"></a>
</p>

<p align="center">
  <strong>Turn the web into clean Markdown, structured data and a searchable local knowledge base —<br>
  in one zero-dependency Python engine built for AI agents.</strong>
</p>

<p align="center">
  <a href="#quickstart">Quickstart</a> ·
  <a href="#what-you-get">What you get</a> ·
  <a href="#interfaces">Interfaces</a> ·
  <a href="#benchmarks">Benchmarks</a> ·
  <a href="#how-it-compares">Comparison</a> ·
  <a href="#documentation">Docs</a>
</p>

---

**Sluice** is a local-first web knowledge engine written in pure Python (≥ 3.11,
standard library only). Point it at a URL and get back clean Markdown, plain
text, links and rich metadata. Crawl a site politely. Map its URLs. Extract
structured JSON with a declarative schema (or an LLM). Search the web. Then
index any of it into a local BM25 knowledge base backed by SQLite FTS5 and query
it in milliseconds.

No runtime dependencies. No account. No API key on the default paths. No data
leaving your machine unless you ask for it. The same engine powers a **CLI**, a
**REST API**, an **MCP server** for Claude/Cursor/Codex/agents, and a **typed
Python SDK**.

```bash
sluice scrape https://example.com --frontmatter -o page.md
sluice crawl https://docs.example.com --max-pages 25 --output ./site
sluice kb index https://example.com/docs && sluice kb search "install"
```

<p align="center">
  <img src="assets/brand/terminal.png" alt="Sluice terminal demo: scrape, kb index, kb search, mcp" width="820">
</p>

## Why Sluice?

AI agents and RAG pipelines need the web as **clean, deterministic, local
context** — not as a bill, a rate-limited API key or a data-sharing agreement.

- **Own your data.** Cached responses, crawl jobs, indexed chunks and search
  all live in one SQLite file (`~/.sluice/sluice.db`). Delete it and you're
  clean.
- **Zero dependencies, forever.** HTML parsing, CSS selectors, readability,
  Markdown, chunking, BM25, HTTP, the REST server and JSON-RPC are all in-tree.
  Your supply chain is the Python standard library.
- **Works for agents out of the box.** `sluice mcp` speaks newline-delimited
  JSON-RPC 2.0 over stdio and exposes seven tools plus browsable knowledge-base
  resources.
- **Keyless extraction.** A small, expressive schema language pulls structured
  data from HTML with CSS selectors, attributes, metadata, JSON-LD, regex and
  transforms — no model required. Bring an OpenAI-compatible endpoint when
  you want an LLM instead.
- **Polite by design.** `robots.txt` and `Crawl-delay` are honoured for crawl
  and map by default, requests are paced per host, and retries respect
  `Retry-After`.
- **Adaptive escalation.** The zero-overhead stdlib fast path always runs first.
  JavaScript shells, challenge pages and empty app roots can escalate to a
  locally installed headless browser and, only if needed, an optional
  Firecrawl-compatible cloud renderer — with per-site memory, TTL rechecks and
  per-run budgets. Nothing is added to the dependency tree.
- **Firecrawl-compatible when you want it.** Optional `/v2/*` REST routes
  mirror Firecrawl's scrape, crawl, map, search and batch-scrape shapes, so the
  official SDK can point at `sluice serve` without rewriting code — while
  unknown cloud-only options are accepted leniently with warnings. Your `/v1/*`
  API stays Sluice-native.
- **Measurable, budgeted output.** Every scraped document carries a
  deterministic `receipt` (grade, checks, confidence, warnings) and approximate
  `tokens` using the dependency-free `sluice-token-v1` estimator. Pass
  `max_tokens` / `maxTokens` to cap Markdown and text across scrape, crawl,
  search, extract and batch — without touching raw HTML — and see truncation
  recorded in the receipt.
- **Batteries included, batteries measurable.** A reproducible offline benchmark
  and 306 tests against a local fixture website ship with the repo.

## What you get

| Capability | What it does |
| --- | --- |
| **Scrape** | URL → clean Markdown (main content extracted, boilerplate removed), frontmatter, plain text, links, metadata (Open Graph, Twitter, JSON-LD, headings), chunks. Handles HTML, XHTML, text, Markdown, CSV, JSON and XML; rejects binaries with a typed error. |
| **Quality receipts & token budgets** | Deterministic `receipt` (grade A–F, checks, metrics, warnings, confidence) and approximate `tokens` on every scraped document; `max_tokens` / `maxTokens` truncates Markdown/text across scrape, crawl, search, extract and batch and records truncation in the receipt. |
| **Adaptive escalation** | Fast stdlib path first; unfinished pages (`challenge`, `empty_app_root`, `noscript_wall`, `low_text`) escalate to a local headless Chromium-based browser and then an optional cloud renderer. Modes `auto`/`never`/`browser`/`cloud`, per-run budget, site memory with TTL and always-present `escalation` transparency data. |
| **Crawl** | Concurrent breadth-first crawling with depth/page limits, regex include/exclude, subdomain control, robots + `Crawl-delay`, sitemap seeding, live progress, cancellation, persistent jobs, Markdown export and optional indexing. |
| **Map** | Fast URL discovery from `sitemap.xml` (including sitemap indexes) and link graphs, optional deep discovery, search filtering, path filters, robots awareness. |
| **Batch** | Bounded concurrent scraping that preserves input order and reports per-URL success or error. |
| **Extract** | Keyless rule schemas (CSS selectors, attributes, lists, counts, existence, metadata, JSON-LD paths, regex, transforms, nested objects) or an optional LLM mode for any OpenAI-compatible endpoint. |
| **Search** | DuckDuckGo HTML (keyless) and Brave Search API, with optional scraping of every result. |
| **Knowledge base** | Heading-aware chunking, SQLite FTS5 BM25 ranking, snippets, URL-prefix filters, URL/Markdown/crawl/batch indexing, re-index on update. |
| **Interfaces** | CLI, REST API with OpenAPI + async crawl jobs and Firecrawl-compatible `/v2/*` routes, MCP stdio server, typed Python client. |
| **Storage** | One SQLite file: TTL HTTP cache, crawl job history, knowledge base and per-site escalation memory. WAL mode, cascade deletes, atomic re-index. |

## Quickstart

Sluice requires **Python 3.11+** and nothing else. Install it from PyPI as
[`sluice-web`](https://pypi.org/project/sluice-web/) — the `sluice` distribution
name on PyPI belongs to an unrelated ZFS tool, while the CLI and import name
stay `sluice`.

```bash
# Install from PyPI
pip install sluice-web

# Or isolated CLI install
pipx install sluice-web

# Or clone and install editable for development
git clone https://github.com/SRIVISHNU-SNS/sluice.git
cd sluice
pip install -e ".[dev]"

sluice version        # sluice 0.1.0
```

`python -m sluice ...` works anywhere as a fallback if the console script is not
on your `PATH`.

### 1. Scrape a page

```bash
sluice scrape https://example.com
```

Print clean Markdown to stdout. Progress goes to stderr, so pipes stay clean.
Ask for a machine-readable envelope instead:

```bash
sluice scrape https://example.com --json
sluice scrape https://example.com --frontmatter -o page.md
sluice scrape https://example.com --format links
```

If a page is a JavaScript shell, Sluice detects it and tries a locally installed
Chromium-based browser (or an optional configured cloud renderer), remembering
that site section so repeat scrapes skip the fast path. Pass `--escalate never`
to disable it, `--escalate browser|cloud` to force a tier, or read
`data.escalation` in `--json` output for the tier, reason, signals, budget and
any renderer errors.

JSON documents also include `tokens` and a deterministic `receipt` (grade,
checks, warnings, confidence). Add `--max-tokens N` to cap Markdown and text to
an approximate token budget; truncation is reported in the receipt while raw
HTML stays intact.

### 2. Map and crawl a site

```bash
sluice map https://docs.example.com --limit 100
sluice crawl https://docs.example.com --max-pages 25 --output ./site
```

`--output ./site` writes `0001-<slug>.md` files with YAML frontmatter plus an
`index.json` manifest. Every crawl is also stored as a job:

```bash
sluice jobs list
sluice jobs show <job-id>
```

### 3. Extract structured data

```bash
sluice extract https://example.com/article \
  --schema '{"title": "h1", "links": {"selector": "article a", "type": "list", "attr": "href"}}' \
  --data-only
```

```json
{
  "title": "The Sluice Article",
  "links": ["https://example.com/docs/install"]
}
```

Use a schema file when it grows beyond a one-liner
([examples/schemas/](examples/schemas/)), pass `--full` to run against the whole
page, or add `--llm --model gpt-4o-mini` to extract with a model instead. The
bundled [extract_demo.py](examples/extract_demo.py) shows every schema feature
offline.

### 4. Build a local knowledge base

```bash
sluice kb index https://example.com/docs
sluice crawl https://example.com/docs --max-pages 20 --index
sluice kb index notes.md README.md

sluice kb search "how do I install" --limit 5
```

```text
1. Installation — Docs
   https://example.com/docs/install
   Installation > Requirements
   You need Python 3.11 or newer to install Sluice.
```

Hits carry their URL, title, heading path, highlighted snippet and BM25 score.
`sluice kb stats`, `kb list`, `kb show`, `kb delete` and `kb clear --yes`
manage the store.

### 5. Search the web

```bash
sluice search "python asyncio tutorial" --limit 5
sluice search "firecrawl alternative" --scrape --json
```

DuckDuckGo's HTML endpoint is the keyless default. For production search volume,
set `SLUICE_BRAVE_API_KEY` and use `--engine brave`.

## Interfaces

### CLI

Thirteen commands, consistent flags, `--json` everywhere, stable exit codes
(`0` ok, `1` runtime error, `2` usage error, `130` interrupted).

```text
sluice scrape | crawl | map | extract | search | batch
       serve | mcp | kb | jobs | cache | config | version
```

Global options (`--home`, `--config`, `--json`, `--timeout`, `--retries`,
`--user-agent`, `--no-cache`, `--cache-ttl`, `-q`, `-v`) come before the
subcommand. Errors carry stable machine-readable codes shared by every
interface. See the [CLI reference](docs/cli.md).

### Python SDK

```python
from sluice import Sluice

with Sluice(home="./state") as app:
    doc = app.scrape("https://example.com")
    print(doc.metadata.title, len(doc.markdown))

    app.index_document(doc)
    for hit in app.kb_search("installation", limit=3):
        print(hit.score, hit.url, hit.snippet)

    result = app.crawl("https://docs.example.com", max_pages=25, index=True)
    print(result.completed, "pages")
```

`Sluice` exposes `scrape`, `batch`, `crawl`, `map`, `extract`, `search`,
`index_url`, `index_document`, `index_markdown`, `kb_search`,
`escalation_memory` and `clear_escalation_memory`. Scrape, batch, crawl,
extract, search and index methods accept `escalate` / `max_escalations`; scrape,
batch, crawl, extract and search also accept `max_tokens`, and every `Document`
carries `escalation`, `tokens` and a `receipt`. All data models are dataclasses; all
failures derive from `SluiceError` with `code`,
`http_status`, `url`, `status`, `retryable` and `to_dict()`. The package ships
`py.typed`. Lower-level modules (`dom`, `selectors`, `readability`, `markdown`,
`metadata`, `extract`, `chunker`, `fetch`, `robots`, `sitemap`, `urls`, …) are
importable on their own. See the [Python API guide](docs/python-api.md).

### REST API

```bash
sluice serve --port 8765
```

```bash
curl -s http://127.0.0.1:8765/v1/scrape \
  -H "Content-Type: application/json" \
  -d '{"url": "https://example.com"}'
```

- `POST /v1/scrape`, `/v1/map`, `/v1/search`, `/v1/extract`, `/v1/batch`
- `POST /v1/crawl` → `202` + job id; `GET /v1/crawl/{id}` to poll;
  `DELETE /v1/crawl/{id}` to cancel
- `POST /v1/kb/index`, `/v1/kb/search`; `GET/DELETE /v1/kb/documents/{id}`;
  `GET /v1/kb/stats`, `/v1/kb/documents`
- `GET /v1/jobs`, `/v1/jobs/{id}`, `/health`, `/v1/openapi.json` (OpenAPI 3.0)
- **Firecrawl-compatible:** `POST /v2/scrape`, `/v2/crawl` (plus `/v2/crawl/{id}`,
  `/{id}/errors`, `/active`), `/v2/map`, `/v2/search`, `/v2/batch/scrape`

JSON in, `{ "success": true, "data": ... }` out, `camelCase` and `snake_case`
accepted, strict validation, 2 MiB body limit, CORS headers and optional
bearer/`X-API-Key` auth. Scrape, extract, search, batch, crawl and KB-index
requests accept `escalate` (`auto|never|browser|cloud`) and `maxEscalations`;
scraped documents report `escalation` tier, reason and budget, plus `tokens` and
a quality `receipt`. Scrape, crawl, extract, search and batch accept
`maxTokens` to cap Markdown/text output. Binds to `127.0.0.1` by default. Full
details in the [REST API guide](docs/rest-api.md).

Point the official Firecrawl SDK at the same server with
`Firecrawl(api_url="http://127.0.0.1:8765", api_key="unused")`; `/v2/*` returns
Firecrawl documents, metadata aliases, job statuses (with `creditsUsed: 0`) and
error envelopes, accepts cloud-only fields leniently with `warning`, and keeps
`/v1/*` unchanged. See
[Firecrawl-compatible `/v2`](docs/rest-api.md#firecrawl-compatible-v2).

### MCP server

```json
{
  "mcpServers": {
    "sluice": {
      "command": "sluice",
      "args": ["mcp"]
    }
  }
}
```

`sluice mcp` speaks newline-delimited JSON-RPC 2.0 over stdio (protocol
`2025-03-26`, batch requests, notifications safe) and exposes:

| Tool | Purpose |
| --- | --- |
| `sluice_scrape` | Page → clean Markdown with frontmatter, or JSON |
| `sluice_crawl` | Crawl a site and return per-page Markdown |
| `sluice_map` | Discover site URLs (sitemap + links, optional deep) |
| `sluice_extract` | Structured extraction with a schema (rules or LLM) |
| `sluice_search` | Web search, optionally scraping results |
| `sluice_kb_index` | Scrape a URL into the local knowledge base |
| `sluice_kb_search` | BM25 search over the local knowledge base |

Indexed documents are exposed as `sluice://kb/<doc_id>` resources for
`resources/list` and `resources/read`. Scraping tools accept `escalate` and
`max_escalations`, and crawl pages plus scrape JSON results report per-document
`escalation` details. `sluice_scrape`, `sluice_crawl`, `sluice_extract` and
`sluice_search` also accept `max_tokens` and return `tokens`/`receipt` fields in
JSON results. Tool failures come back as `isError: true` with a
readable `{error, code}` payload; long results are truncated at 400,000
characters. Host configuration for Claude, Cursor and Codex
is in the [MCP guide](docs/mcp.md); [mcp_stdio_client.py](examples/mcp_stdio_client.py)
is a complete standard-library client you can run offline.

## Architecture

<p align="center">
  <img src="assets/brand/architecture.png" alt="Sluice architecture: interfaces, engine, core primitives, storage" width="900">
</p>

Four interfaces — CLI, REST, MCP and Python SDK — all call one `Sluice` client,
which composes the engine (scrape, crawl, map, extract, search, batch, knowledge
base, adaptive escalation) over a set of core primitives (HTTP fetcher with
retries and cache, robots + sitemaps, tolerant DOM + CSS selectors, readability,
Markdown, metadata, chunker) and a single SQLite store.

```text
src/sluice/
  cli.py          argparse CLI: 13 commands, JSON mode, exit codes
  client.py       Sluice — the high-level client that ties it together
  server.py       REST API (ThreadingHTTPServer), OpenAPI, landing page, auth
  mcp.py          MCP stdio server: 7 tools, KB resources, JSON-RPC 2.0
  scrape.py       page → Document orchestration, fast path + escalation
  escalation.py   unfinished-page detection, browser/cloud renderers, site memory, budgets
  crawl.py        concurrent breadth-first crawler + job persistence
  map.py          sitemap/link/URL discovery
  batch.py        bounded concurrent batch scraping
  extract.py      rule-based schemas + OpenAI-compatible LLM mode
  search.py       DuckDuckGo HTML and Brave Search clients
  fetch.py        retries, backoff, gzip/deflate, redirects, host limiter, cache
  robots.py       robots.txt groups, Allow/Disallow, Crawl-delay, sitemaps
  sitemap.py      sitemap.xml and sitemap indexes
  dom.py          tolerant HTML parser and DOM helpers
  selectors.py    CSS selector parser and matcher
  readability.py  main-content scoring and boilerplate removal
  markdown.py     HTML → Markdown, plain text, YAML frontmatter
  metadata.py     title/meta/Open Graph/Twitter/JSON-LD extraction
  quality.py      extraction quality receipts, sluice-token-v1 estimator, token-budget truncation
  chunker.py      heading-aware overlapping chunking
  kb.py           indexing and BM25 search helpers
  store.py        SQLite: HTTP cache, jobs, documents, chunks, FTS5, escalation memory
  urls.py         URL coercion, normalisation, scope and regex filters
  config.py       layered TOML + environment configuration
  models.py       dataclasses shared by every interface
  errors.py       exception hierarchy with stable codes and HTTP statuses
  version.py      version string
```

No runtime dependencies. `pyproject.toml` declares `dev = ["pytest>=8", "ruff>=0.6"]`
only. See the [architecture guide](docs/architecture.md) for request flows,
storage schema, concurrency model and design decisions.

## Benchmarks

Reproducible with `python examples/benchmark.py` — a synthetic 60-page
documentation site served from a loopback `ThreadingHTTPServer`, no network
required. Measured on Windows 11, Python 3.14.7, 12 CPUs, Sluice 0.1.0:

| Stage | Result | Latency |
| --- | --- | --- |
| Scrape (sequential) | 59.9 pages/s; 703.6 KB Markdown/s | mean 16.7 ms; p50 14.2 ms; p95 29.1 ms per page |
| Crawl (8 workers, robots on) | 61 pages in 905.6 ms; 67.4 pages/s | 14.9 ms/page wall |
| Map (links only) | 61 URLs | 27.8 ms |
| KB index | 933 chunks from 60 docs; 4999.5 chunks/s | 186.6 ms total |
| KB BM25 query | 260.4 queries/s; avg 5.0 hits | mean 3.84 ms; p50 3.67 ms; p95 5.26 ms |

Loopback HTTP overhead is included; numbers vary 10–25% run to run. These are
local synthetic numbers — for internet crawling, network latency and site speed
dominate. See [docs/benchmarks.md](docs/benchmarks.md) for methodology, observed
variance and how to run your own.

## How it compares

Sluice is inspired by the developer experience of Firecrawl-style APIs, with a
different centre of gravity: **local-first, standard-library-only, and bundled
with retrieval**.

| | **Sluice** | Firecrawl (hosted API / self-host) | Plain `requests` + BeautifulSoup |
| --- | --- | --- | --- |
| Runtime | Python ≥ 3.11, **zero dependencies** | Node/TypeScript stack (self-host includes browser services) | Python + third-party packages |
| Data location | Local SQLite (`~/.sluice/sluice.db`) | Firecrawl cloud or your infrastructure | Anywhere |
| API key required | No (optional for Brave, LLM, REST auth) | Yes for hosted | No |
| JS-rendered pages | Optional adaptive escalation: local headless browser if installed, or configured cloud renderer; fast path stays browser-free | Yes | No |
| Scrape → Markdown | Yes, main-content extraction + frontmatter | Yes | Manual |
| Quality receipts & token budgets | Deterministic `receipt` (grade, checks, warnings) + `tokens`; `max_tokens` caps Markdown/text with truncation recorded | No quality receipt or token budgeting | DIY |
| Crawl / map | Yes, robots-aware, persistent jobs | Yes | Manual |
| Structured extraction | Keyless schema language + optional LLM | LLM-based extract | Manual |
| Web search | DuckDuckGo (keyless) / Brave | Search endpoint | No |
| Local BM25 knowledge base | **Yes, built in (SQLite FTS5)** | No (use a separate vector DB) | No |
| Agent integration | **MCP server** (stdio), REST, CLI, SDK | REST API, SDKs | None |
| Firecrawl API compatibility | **Yes**, `/v2/*` routes accept Firecrawl SDK shapes and cloud-only options leniently | Native | No |
| Cost | Free, MIT | Usage-based / infra cost | Free + your time |

Choose Sluice when you want clean web context locally with no dependencies and
built-in search, and keep adaptive escalation as an opt-in layer for the pages
that need a real browser or cloud renderer. See the
[FAQ](docs/faq.md#how-is-it-different-from-firecrawl-or-a-hosted-scraping-api)
for a longer discussion.

## Configuration

Configuration is layered: defaults → `sluice.toml` → environment variables →
CLI flags / constructor arguments.

```toml
[sluice]
home = ".sluice"        # state directory (default ~/.sluice)
timeout = 20.0
retries = 2
cache_ttl = 3600.0

[llm]                   # optional, only for `extract --llm`
base_url = "https://api.openai.com/v1"
model = "gpt-4o-mini"
# api_key = "sk-..."    # prefer SLUICE_LLM_API_KEY

[search]
engine = "ddg"          # or "brave"
# brave_api_key = "..." # prefer SLUICE_BRAVE_API_KEY

[server]
host = "127.0.0.1"
port = 8765
# api_key = "..."       # prefer SLUICE_API_KEY

[escalation]             # optional; fast path is always default
mode = "auto"            # auto | never | browser | cloud
max_escalations = 10     # renderer calls per run (crawl/batch/search share one budget)
memory = true            # remember domains/sections that needed JS
memory_ttl = 86400.0     # recheck remembered sites after this many seconds
# browser_command = "msedge"   # custom command; null auto-detects Chromium/Chrome/Edge
browser_timeout = 30.0
browser_wait_ms = 2000
# cloud_endpoint = "https://render.example/v1/scrape"  # Firecrawl-compatible
# cloud_api_key = "..."                                # prefer SLUICE_CLOUD_API_KEY
cloud_timeout = 60.0
```

`sluice config show` prints the effective settings as JSON with secrets masked.
Common environment variables: `SLUICE_HOME`, `SLUICE_CONFIG`,
`SLUICE_LLM_API_KEY` (or `OPENAI_API_KEY`), `SLUICE_LLM_BASE_URL`,
`SLUICE_LLM_MODEL`, `SLUICE_BRAVE_API_KEY`, `SLUICE_SEARCH_ENGINE`,
`SLUICE_API_KEY`, `SLUICE_SERVER_HOST`, `SLUICE_SERVER_PORT`, `SLUICE_TIMEOUT`,
`SLUICE_RETRIES`, `SLUICE_USER_AGENT`, `SLUICE_CACHE_TTL`,
`SLUICE_RESPECT_ROBOTS`, `SLUICE_ESCALATION_MODE`, `SLUICE_MAX_ESCALATIONS`,
`SLUICE_ESCALATION_MEMORY`, `SLUICE_ESCALATION_MEMORY_TTL`,
`SLUICE_BROWSER_COMMAND`, `SLUICE_BROWSER_TIMEOUT`, `SLUICE_BROWSER_WAIT_MS`,
`SLUICE_CLOUD_ENDPOINT`, `SLUICE_CLOUD_API_KEY`, `SLUICE_CLOUD_TIMEOUT`.
Full reference: [docs/configuration.md](docs/configuration.md).

## Repository map

```text
sluice/
├── src/sluice/          the engine (stdlib only)
├── tests/               306 offline tests + local fixture website
├── docs/                user and contributor documentation
├── examples/            runnable examples, schemas, benchmark
├── assets/brand/        logo kit, halftone plate, banner, brand sheet, terminal, architecture
├── site/                static landing page: four-colour brand, self-hosted fonts
├── .github/             CI, release workflow, Pages deploy, issue/PR templates, dependabot
├── pyproject.toml       packaging, pytest and ruff configuration
├── README.md            you are here
├── CONTRIBUTING.md      development workflow and ground rules
├── SECURITY.md          security policy and hardening notes
├── CODE_OF_CONDUCT.md   Contributor Covenant 2.1
├── CHANGELOG.md         release history
├── CITATION.cff         citation metadata
├── llms.txt             compact LLM-friendly summary
└── LICENSE              MIT
```

## Testing and quality

```bash
python -m pytest                  # 306 tests, no network, ~seconds
python -m ruff check src tests    # lint
python examples/benchmark.py      # reproducible offline benchmark
python examples/mcp_stdio_client.py
```

- Every test runs against an in-process fixture site serving HTML articles, docs,
  robots.txt, sitemaps, redirects, gzip, flaky endpoints, JSON/text/binary
  payloads, JavaScript-shell/challenge routes, DuckDuckGo- and Brave-style search
  routes, an OpenAI-compatible LLM endpoint and a Firecrawl-compatible cloud
  renderer stub. Browser escalation tests use a fake local subprocess, so no
  real browser or public network is touched.
- CI runs lint, tests and a package build on Python 3.11, 3.12, 3.13 and 3.14.
- The CLI, REST server and MCP server are exercised end to end, including error
  paths, validation limits, auth, cancellation and cache behaviour, plus quality
  receipts, token budgets and truncation across every interface.

## Documentation

| Start here | Go deeper |
| --- | --- |
| [Quickstart](docs/quickstart.md) | [CLI reference](docs/cli.md) |
| [Python API](docs/python-api.md) | [REST API](docs/rest-api.md) |
| [MCP server](docs/mcp.md) | [Extraction schemas](docs/extraction.md) |
| [Knowledge base](docs/knowledge-base.md) | [Configuration](docs/configuration.md) |
| [Architecture](docs/architecture.md) | [Benchmarks](docs/benchmarks.md) |
| [FAQ](docs/faq.md) | [Roadmap](docs/roadmap.md) |
| [Examples](examples/README.md) | [Contributing](CONTRIBUTING.md) |

## Examples

| Example | Shows |
| --- | --- |
| [`benchmark.py`](examples/benchmark.py) | Scrape, crawl, map, KB index and BM25 query timings on a generated local site (offline) |
| [`extract_demo.py`](examples/extract_demo.py) | The full rule-based extraction language (offline) |
| [`mcp_stdio_client.py`](examples/mcp_stdio_client.py) | A minimal MCP client: initialize, list tools, scrape, index, search (offline) |
| [`rag_context.py`](examples/rag_context.py) | Scrape URLs → local BM25 index → citation-ready context blocks for an LLM |
| [`crawl_to_corpus.py`](examples/crawl_to_corpus.py) | Crawl a docs site into Markdown files plus a persistent searchable corpus |
| [`schemas/`](examples/schemas/) | Ready-to-adapt `article.json` and `product.json` extraction schemas |

## Limitations (honestly)

- **No bundled browser.** The default fast path never executes JavaScript.
  Adaptive escalation can invoke a locally installed Chromium-based browser or a
  configured Firecrawl-compatible cloud endpoint when a page looks unfinished;
  neither is a runtime dependency, and `--escalate never` keeps Sluice strictly
  stdlib-fast. Pages behind CAPTCHAs or anti-bot walls may still refuse both.
- **Single-machine SQLite storage.** Built for developer machines, local agents
  and small services — not distributed crawling at web scale.
- **Lexical retrieval.** The built-in knowledge base is BM25, not semantic
  search. Chunks (text + heading paths) are clean inputs for your own
  embeddings if you need them.
- **Pure-Python parsers.** The DOM parser and readability pass handle real-world
  pages well but are not a browser engine; extremely malformed or highly
  dynamic pages may need `--full` or post-processing.
- **Pre-1.0.** APIs may still evolve before 1.0; changes are recorded in
  [CHANGELOG.md](CHANGELOG.md).

## Contributing

Contributions are welcome — bugs, docs, fixtures, edge-case tests and features.
The ground rules are simple: **no runtime dependencies**, **offline tests only**,
typed readable code, and a test for every behaviour change. Start with
[CONTRIBUTING.md](CONTRIBUTING.md) and
[CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).

Security issues: please report privately as described in
[SECURITY.md](SECURITY.md).

## Brand

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/brand/sluice-fullmark-reverse.svg">
    <img src="assets/brand/sluice-fullmark.svg" alt="Sluice" width="240">
  </picture>
</p>

One arch, one dropping stream, one halftone dot: the colonnade of the supplied
plate, filtered into clean local knowledge. Logo files, the four-colour
palette, type licences and usage rules live in
[`assets/brand/`](assets/brand/README.md).

## License

[MIT](LICENSE) © 2027 Sri Vishnu.

## Citation

If you use Sluice in research or products, please cite it — metadata is in
[CITATION.cff](CITATION.cff):

```bibtex
@software{Vishnu_Sluice_2027,
  author  = {Vishnu, Sri},
  title   = {Sluice: a local-first web knowledge engine for AI agents},
  year    = {2027},
  version = {0.1.0},
  license = {MIT},
  url     = {https://github.com/SRIVISHNU-SNS/sluice}
}
```

---

<p align="center">
  <sub>Built with the Python standard library, a local SQLite file and a preference for clean pipes over bloated dependencies.</sub>
</p>
