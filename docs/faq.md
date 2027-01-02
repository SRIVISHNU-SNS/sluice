<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="../assets/brand/sluice-fullmark-reverse.svg">
    <img src="../assets/brand/sluice-fullmark.svg" alt="Sluice" width="190">
  </picture>
</p>

# FAQ

## General

### What is Sluice, in one sentence?

A local-first, zero-dependency Python engine that turns web pages into clean
Markdown and structured data, and makes them searchable through a built-in BM25
knowledge base — usable from a CLI, a REST API, an MCP server and a typed Python
SDK.

### How is it different from Firecrawl or a hosted scraping API?

- **Runs locally.** No account, no API key for scraping, crawling, mapping,
  extracting, searching (DuckDuckGo) or the knowledge base. The fast path sends
  nothing to a third party.
- **Zero runtime dependencies.** Pure Python standard library, Python ≥ 3.11.
  No Node, no bundled browser binary, no compiled extensions.
- **Adaptive escalation when a page needs it.** Unfinished pages can optionally
  render in a locally installed Chromium-based browser and, only if configured
  and still needed, a Firecrawl-compatible cloud renderer — with site memory and
  per-run budgets, while the default path stays browser-free.
- **Includes a knowledge base.** Scraped and crawled pages can be indexed into
  SQLite FTS5 and queried with BM25 immediately — no separate vector database or
  search service.
- **Speaks MCP.** `sluice mcp` plugs the whole engine into Claude, Cursor, Codex
  and other MCP hosts with seven tools and browsable resources.
- **Firecrawl-compatible shapes where it helps.** The REST API and CLI use
  `{ "success": true, "data": ... }` envelopes and `camelCase` request fields, so
  much of an existing Firecrawl-style integration maps over with small changes.
- **Measurable, budgeted output.** Every scraped document carries a deterministic
  quality receipt (grade, checks, warnings, confidence) and approximate token
  count; `max_tokens` / `maxTokens` caps Markdown and text across scrape, crawl,
  search, extract and batch without touching raw HTML.

Sluice does **not** bundle a browser. Its stdlib fast path returns complete HTML
pages immediately; only when signals suggest an unfinished page does adaptive
escalation try a local browser or configured cloud renderer. See
[JavaScript-heavy sites](#what-about-javascript-heavy-sites).

### Is it production-ready?

It is version 0.1.0. The engine is complete, tested with 306 offline tests,
lint-clean with ruff, and used end-to-end through all four interfaces. It is
aimed at developer machines, local agents, small internal services and research
pipelines. See [SECURITY.md](../SECURITY.md) for deployment hardening notes and
the [roadmap](roadmap.md) for what is planned next.

### Does it need Python installed?

Yes — Python 3.11 or newer. There are no other runtime requirements.

## Installation and setup

### Why install `sluice-web` instead of `sluice`?

The PyPI distribution name `sluice` belongs to an unrelated ZFS snapshot tool.
This project is published as
[`sluice-web`](https://pypi.org/project/sluice-web/):

```bash
pip install sluice-web
```

The installed command and Python import are still `sluice` (`sluice version`,
`from sluice import Sluice`). You can also install from Git or a clone with
`pip install "git+https://github.com/SRIVISHNU-SNS/sluice.git"` or
`pip install -e .`.

### `sluice` is not recognised / not on PATH

The console script is installed into your Python scripts directory, which may
not be on `PATH`. Use `python -m sluice ...` instead, or add the scripts
directory to `PATH`, or install with `pipx` which manages PATH for you.

### Do I need API keys?

No for: scrape, crawl, map, rule-based extract, DuckDuckGo search, batch and the
knowledge base. Optional keys:

| Feature | Key |
| --- | --- |
| LLM extraction (`--llm`) | `SLUICE_LLM_API_KEY` (or `OPENAI_API_KEY`) |
| Brave Search (`--engine brave`) | `SLUICE_BRAVE_API_KEY` |
| REST API auth (`serve --api-key`) | `SLUICE_API_KEY` |
| Cloud escalation (`cloud_endpoint` configured) | `SLUICE_CLOUD_API_KEY` (optional, some endpoints) |

Local browser escalation needs no API key — only a local Chromium-based browser.

### Where is my data stored?

In `~/.sluice/sluice.db` by default (HTTP cache, crawl jobs, knowledge base and
escalation site memory). Override with `--home DIR`, `SLUICE_HOME` or
`[sluice] home` in `sluice.toml`. Deleting that directory resets everything.

### How do I use an isolated state directory per project?

Create a `sluice.toml` in the project root:

```toml
[sluice]
home = ".sluice"
```

Relative `home` paths are resolved against the config file's directory.

## Scraping and crawling

### Why did a page come back mostly empty?

The most common cause is client-side rendering: content injected by JavaScript
after load is not visible to a non-browser scraper. Check `escalation` in the
result: `reason`, `signals` and `errors` explain whether escalation was tried and
why it did or did not improve the page. Ensure a Chromium-based browser is
installed (or configure `browser_command`), or configure a cloud renderer if you
want the second tier. `--escalate never` intentionally leaves pages on the fast
path.

Other causes:

- the page returned a non-HTML binary (PDF, image) — Sluice raises
  `UnsupportedContentError` / `unsupported_content`;
- an upstream 4xx/5xx status raised `HTTPStatusError` (check with
  `raise_for_status=False` in Python or read the error message);
- the readability pass chose an unusual main-content node. Try `--full` /
  `only_main=False` and compare.

### How do I tell whether extraction was clean?

Every scraped document includes a deterministic `receipt` and an approximate
`tokens` count. The receipt has a `grade` (`A`–`F`), `confidence`, `checks`
(`content`, HTML `main_content` / `boilerplate` / `structure`, `encoding`,
`json_valid` for JSON, and `token_budget`), `metrics`, and human-readable
`warnings`. Any failed check gives `F`; otherwise warnings lower the grade from
`A` (none) through `B` (one), `C` (two) and `D` (three or more). Inspect it with:

```bash
sluice scrape https://example.com/article --json | jq '.data.receipt'
```

Warnings are hints, not necessarily errors: a deliberately tiny page warns on
`content`, and `--full` warns on `boilerplate` because nothing was stripped.

### How do I keep output within a token budget?

Pass `max_tokens` in Python, `maxTokens` (or `max_tokens`) on REST, or
`--max-tokens N` on the CLI for scrape, crawl, search, extract and batch. The
budget must be an integer from 1 to 1,000,000. Markdown and plain text are
truncated independently to fit, preferring whitespace boundaries; raw HTML is
never truncated. The receipt records `original_tokens`, `tokens`, `max_tokens`,
`truncated: true` and a `token_budget` warning, and `metadata.word_count` is
recomputed from the truncated text.

Token counts use the deterministic, dependency-free `sluice-token-v1` heuristic
(CJK characters count as one token, other characters as four per token). It is
an approximation for budgeting, not a model tokenizer. Chunks, KB search hits
and stored document chunks also expose `tokens`.

### What about JavaScript-heavy sites?

The default path is pure stdlib and browser-free. For server-rendered sites —
most documentation, blogs, news, product pages, GitHub, Wikipedia — Sluice
returns the fast result immediately with zero renderer overhead. When a page
looks unfinished, `auto` mode detects signals in this order:

1. `challenge` — bot-challenge markers such as “Just a moment” or “Checking your
   browser”;
2. `empty_app_root` — an empty `#root`, `#__next`, `#__nuxt` or `#app` shell;
3. `noscript_wall` — a `<noscript>` fallback asking for JavaScript/cookies;
4. `low_text` — very little visible text **and** script/SPA markers (tiny plain
   pages without script markers stay on the fast path).

When signals trigger, Sluice tries a locally installed headless Chromium-based
browser (Edge, Chrome or Chromium, or a custom `browser_command`) and then an
optional Firecrawl-compatible cloud renderer if `cloud_endpoint` is configured.
Forced modes `--escalate browser` and `--escalate cloud` skip detection and force
that tier; `--escalate never` disables everything. Successful renders are
remembered per host and path section in SQLite, so repeat scrapes skip the fast
path until `escalation_memory_ttl` expires (a clean fast result then clears the
memory). `--max-escalations` caps renderer attempts per scrape or shared run
(crawl, batch, search). For SPAs whose data comes from an API, fetching the
JSON/HTML endpoint directly can still be simpler and faster.

### Does adaptive escalation send my data anywhere?

The fast path is local. Local browser escalation runs a browser executable on
your machine. A cloud renderer is only used if you configure `cloud_endpoint`
(and optionally `cloud_api_key`) and either auto-escalation selects it or you
force `--escalate cloud`; in that case the target URL is sent to that endpoint.
Set `escalate: never` or `maxEscalations: 0` on shared servers to forbid renderer
use.

### Why did escalation fail?

- In `auto` mode a failed or unconfigured renderer does not fail the scrape: you
  get the fast-path document and the reasons are recorded in `escalation.errors`.
- In forced `browser` or `cloud` modes a failure raises `escalation_error` or
  `escalation_unavailable` (REST: HTTP 502 with the same codes).
- Common causes: no Chromium-based browser found (`browser_command` unset),
  browser timeout (`browser_timeout`), a custom command that returned no HTML,
  `cloud_endpoint` unset (`escalation_unavailable`), cloud HTTP/auth errors or a
  network failure, or hitting the `max_escalations` budget.
- A page that still looks unfinished after rendering is not considered improved;
  try increasing `browser_wait_ms`, or check whether an anti-bot challenge is
  blocking the page. Sluice does not solve CAPTCHAs or bypass anti-bot walls.

### Does Sluice respect robots.txt?

- `crawl` and `map`: **yes by default**. `Crawl-delay` is honoured, and
  `Sitemap` directives are used by `map`.
- `scrape`, `extract`, `search --scrape`, `batch`, `kb index`: **no by default**
  (single-page fetches, matching common scraper behavior). Pass
  `--respect-robots` / `respect_robots=True` to enforce it.
- `--no-robots` or `respect_robots=False` disables enforcement for crawl/map.

robots.txt is an etiquette mechanism, not a security boundary. Use the tool
responsibly and obey site terms.

### How do I crawl only part of a site?

Use regex path filters and depth/page limits:

```bash
sluice crawl https://docs.example.com/ --include "/docs/" --exclude "/docs/legacy/" --max-depth 3 --max-pages 100
```

`--include` / `--exclude` are Python regexes searched against the full URL
string (scheme, host, path and query), so anchor them with `^https://...` if you
need to. They apply to discovered URLs; the start URL is always processed.
`--allow-subdomains` widens host scope. `--sitemap` seeds the queue from
`sitemap.xml`.

### Why is my crawl slow?

Crawls are polite by default: one request at a time per host is paced by
`--delay` and `Crawl-delay`, page fetches are sequential per worker, and
`concurrency` defaults to 4 (max 16 in the REST API). Increase `--concurrency`
for fast local servers, keep `--delay` low for sites that allow it, and leave
`Crawl-delay` in charge for public sites. The HTTP cache (on by default) makes
re-crawls fast.

### Can I resume an interrupted crawl?

Crawl jobs are persisted with progress, errors and results, and can be inspected
with `sluice jobs list` / `sluice jobs show`. There is no built-in queue resume
across processes yet; the HTTP cache means re-running skips fresh pages within
the cache TTL. Resume/incremental crawling is on the roadmap.

### What does `map` return vs `crawl`?

`map` discovers URLs without scraping page bodies (unless `--deep`): it returns
`url`, `source` (`start`, `sitemap`, `link`, `crawl`) and optional `title`.
`crawl` fetches and converts each page into full Markdown documents with
metadata.

## Extraction

### Rule extraction returned `null` / an empty list for my selector

Check in order:

1. Is the content inside the page's main content? Try `--full` to run against the
   whole document.
2. Does the selector actually match? Selectors follow standard CSS; the engine
   supports the selectors listed in [extraction.md](extraction.md).
3. Is the value removed by `regex` / `transform`? A failed `int`/`float`
   transform falls back to the default.
4. Is `required` set? A missing required value raises `ExtractionError` instead
   of returning null.

### Why does LLM extraction say no API key?

LLM mode requires `SLUICE_LLM_API_KEY` (or `OPENAI_API_KEY`), `--llm-key`, or
`[llm] api_key` in `sluice.toml`. Rule-based extraction does not need any key —
drop `--llm`.

### Can I use a local model for LLM extraction?

Yes. Point `--llm-base-url` (or `SLUICE_LLM_BASE_URL`) at any OpenAI-compatible
endpoint, e.g. Ollama, vLLM, LM Studio, llama.cpp server, and pass any non-empty
`--llm-key` if the server requires one.

```bash
sluice extract URL --schema ./schema.json --llm \
  --llm-base-url http://localhost:11434/v1 --model llama3.1 --llm-key local
```

### Does LLM mode send my API key anywhere else?

No. Requests go only to `<base_url>/chat/completions` with the bearer token you
configured. The scraped Markdown (up to 30,000 characters) and your schema are
sent to that endpoint. Everything else stays local.

## Search

### Why does DuckDuckGo search fail?

DuckDuckGo's HTML endpoint rate-limits automated clients (HTTP 202, 403 or 429).
Sluice reports this as `search_error` and suggests Brave. For reliable search
volume, configure `SLUICE_BRAVE_API_KEY` and use `--engine brave`. Also make
sure your `User-Agent` is set to something identifiable rather than a generic
default (`SLUICE_USER_AGENT`).

### Does search scrape results by default?

No. `--scrape` fetches every result page and adds `markdown`, `metadata`,
`escalation`, `tokens` and `receipt` to each result; individual scrape failures
are skipped silently (the item simply lacks those fields). `--escalate` and
`--max-escalations` apply to the scraped pages and share one budget per search
call, and `--max-tokens` caps each scraped result's Markdown and text.

## Knowledge base

### How are queries interpreted?

As plain words, OR-ed together and quoted for FTS5. FTS operators in your query
are treated literally. Terms in `title` weigh 2.0, headings 1.5, body text 1.0,
and URL is not ranked. See [knowledge-base.md](knowledge-base.md#searching).

### Is it semantic search?

No — it is BM25 lexical full-text search over SQLite FTS5. It is fast, exact,
dependency-free and works offline. Chunks (with heading paths and text) are
designed to be embedded if you want to add a vector index on top; semantic /
hybrid retrieval is on the roadmap.

### Why does re-indexing create a new document or update the existing one?

Document ids are `sha1(url)[:16]`. Re-indexing the same URL replaces its chunks
atomically. Different URLs are separate documents even if their content is
identical.

### How do I clear the knowledge base?

`sluice kb clear --yes` (without `--yes` it refuses and exits with code 2), or
delete one document with `sluice kb delete <id-or-url>`, or delete the whole
state directory.

## Interfaces

### MCP server starts but the host shows no tools

- Ensure the host launches `sluice` from `PATH`, or use
  `"command": "python", "args": ["-m", "sluice", "mcp"]` with `PYTHONPATH`
  pointing at `src/` or the installed package.
- Check that nothing writes to stdout except JSON-RPC (Sluice keeps stdout
  clean; don't add wrappers that print banners).
- Test the handshake manually with
  `python examples/mcp_stdio_client.py`.

### REST API returns `401 unauthorized`

An API key is configured (`--api-key`, `SLUICE_API_KEY` or `[server] api_key`).
Send `Authorization: Bearer <key>` or `X-API-Key: <key>`. `/health`,
`/v1/openapi.json` and `/` never require auth.

### REST API returns `411 length_required`

`POST` requests must include a `Content-Length` header (every normal HTTP client
does). If you are scripting raw sockets or using chunked transfer encoding,
switch to a client that sets `Content-Length`.

### REST API returns `413 payload_too_large`

Request bodies are capped at 2 MiB. Split large batches (the API also caps a
batch at 200 URLs and a crawl at 500 pages).

### A crawl via REST stays `running` forever

Large crawls take time. Poll `GET /v1/crawl/{id}`; counters update as pages
complete. If the job fails, its status becomes `failed` with an `error` object.
`DELETE /v1/crawl/{id}` requests cancellation. Closing the server or the
`Sluice` instance while a job runs stops its progress.

### Why does `--json` print an error to stderr as well as stdout?

Machine-readable error envelopes go to stdout so `| jq` pipelines still receive
structured failure details; a one-line human message goes to stderr. Exit code is
1 for runtime errors and 2 for usage errors.

## Contributing and project

### How can I contribute?

Start with [CONTRIBUTING.md](../CONTRIBUTING.md). Tests must be offline, runtime
dependencies are not accepted, and every behaviour change needs a test.

### Why "Sluice"?

A sluice is a channel that controls water flow and separates what passes through
from what doesn't — much like turning a noisy web page into clean knowledge.

### How do I report a security issue?

Privately through GitHub's security advisory form, as described in
[SECURITY.md](../SECURITY.md). Please don't open a public issue.
