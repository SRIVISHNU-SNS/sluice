<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="../assets/brand/sluice-fullmark-reverse.svg">
    <img src="../assets/brand/sluice-fullmark.svg" alt="Sluice" width="190">
  </picture>
</p>

# CLI reference

The `sluice` command is a thin, scriptable layer over the Python client. Human
output is optimized for terminals; `--json` gives machines a stable envelope on
stdout. Progress and diagnostics always go to stderr.

```bash
sluice --help
sluice <command> --help
```

## Conventions

### Output streams

- **stdout** — results only (Markdown, URL lists, JSON, tables).
- **stderr** — progress lines, `wrote …` notices, and error messages.
- `--quiet` / `-q` suppresses progress on stderr.

### JSON envelope

Commands that return data emit one of these shapes:

```json
{ "success": true, "data": { } }
```

```json
{ "success": false, "error": { "code": "http_error", "message": "HTTP 404 …", "status": 404, "url": "…" } }
```

With `--json`, failures are printed as the JSON error envelope **and** as a
one-line `sluice: error [code]: message` on stderr.

A few commands use their own envelope (`map`, `extract`, `crawl`, `batch`,
`kb list`, `jobs list`); the shapes are shown below.

### Exit codes

| Code | Meaning |
| --- | --- |
| `0` | Success |
| `1` | Runtime error (network failure, HTTP error, robots block, missing document, LLM failure, …) |
| `2` | Usage error (bad flags, missing arguments, invalid schema, refusing `kb clear` without `--yes`) |
| `130` | Interrupted with Ctrl+C |

### Global options

Every command accepts these before the subcommand:

| Option | Description |
| --- | --- |
| `--json` | Emit machine-readable JSON |
| `--home DIR` | State directory (default `~/.sluice`; overrides `SLUICE_HOME`) |
| `--config FILE` | Path to `sluice.toml` (default: `./sluice.toml` if present) |
| `--timeout SECONDS` | HTTP timeout per request (default 20) |
| `--retries N` | Retries for transient failures (default 2) |
| `--user-agent UA` | Override the `User-Agent` header |
| `--no-cache` | Bypass the HTTP cache and do not populate it |
| `--cache-ttl SECONDS` | Override the response cache TTL (default 3600) |
| `-q`, `--quiet` | Suppress progress output on stderr |
| `-v`, `--verbose` | Verbose diagnostics (request logging for `serve`) |
| `--version` | Print the version and exit |

### Error codes

Failures carry a stable `code` shared by CLI, REST API, MCP server and the
Python API:

| `code` | Exception | Typical cause |
| --- | --- | --- |
| `invalid_url` | `InvalidURLError` | Unsupported scheme, empty host, malformed URL |
| `fetch_error` | `FetchError` | DNS failure, timeout, connection reset |
| `http_error` | `HTTPStatusError` | Upstream returned 4xx/5xx after retries |
| `robots_disallowed` | `RobotDisallowedError` | `robots.txt` forbids the URL |
| `config_error` | `ConfigError` | Invalid `sluice.toml` or environment value |
| `extraction_error` | `ExtractionError` | Bad schema, missing required field, non-HTML source |
| `unsupported_content` | `UnsupportedContentError` | Binary response (PDF, image, octet-stream, …) |
| `search_error` | `SearchError` | Empty query, rate limit, engine misconfiguration |
| `llm_error` | `LLMError` | Missing API key, provider HTTP error, unparseable model output |
| `escalation_error` | `EscalationError` | Forced browser/cloud render failed, timed out or returned unusable output |
| `escalation_unavailable` | `EscalationUnavailableError` | Forced tier is not configured or no browser executable was found |
| `not_found` | `NotFoundError` | Unknown KB document or job id |
| `storage_error` | `StorageError` | SQLite failure |
| `sluice_error` | `SluiceError` | Base class for anything else |

### Adaptive escalation options

`scrape`, `crawl`, `extract`, `search`, `batch` and `kb index` accept:

| Option | Description |
| --- | --- |
| `--escalate {auto,never,browser,cloud}` | Escalation mode. `auto` (default) uses the fast path first and escalates only on unfinished-page signals; `never` disables detection/renderers; `browser` and `cloud` force that tier for every page |
| `--max-escalations N` | Maximum renderer attempts per run (`≥ 0`, default from config, 10). `crawl`, `batch` and `search --scrape` share one budget across their pages |

In `auto` mode a successful render is remembered per host and path section in
SQLite, so repeat scrapes skip the fast path until the memory TTL expires.
`scrape` prints a one-line `escalation: tier=… reason=…` note to stderr when it
escalates or attempts a renderer (suppress with `-q`); JSON output always
contains the full `escalation` object. `config show` prints the effective
`escalation_*`, `browser_*` and `cloud_*` settings with `cloud_api_key` masked.
See [configuration.md](configuration.md#adaptive-escalation) for renderer
details and site memory.

### Token budgets and quality receipts

`scrape`, `crawl`, `extract`, `search` and `batch` accept `--max-tokens N`
(integer `1`–`1,000,000`; invalid values exit with code `2`):

- JSON documents include `tokens` and a deterministic `receipt` with `grade`
  (`A`–`F`), `confidence`, `checks` (`content`, HTML `main_content` /
  `boilerplate` / `structure`, `encoding`, `json_valid` for JSON and
  `token_budget`), `metrics`, `warnings`, `token_estimator`, `tokens`,
  `original_tokens`, `max_tokens` and `truncated`.
- Token counts use the approximate `sluice-token-v1` heuristic: empty or
  whitespace text is `0`, CJK characters count as one token each, and other
  characters are estimated at four per token. It is not a model tokenizer.
- With `--max-tokens`, Markdown and text are truncated independently to fit the
  budget (preferring whitespace boundaries); raw HTML is left untouched,
  `metadata.word_count` is recomputed, chunks are built from the truncated
  Markdown, and the receipt records `original_tokens`, the final `tokens`,
  `max_tokens`, `truncated: true` and a `token_budget` warning.
- Chunks and knowledge-base hits also carry `tokens` for their text.

---

## `sluice scrape`

Fetch one URL and turn it into clean Markdown, text, links or metadata.

```text
sluice scrape URL [--format {markdown,text,links,metadata,json}] [--full]
                  [--respect-robots] [--include-html] [--frontmatter] [--index]
                  [--chunk] [--max-chars N] [--overlap N] [--max-tokens N] [-o FILE]
                  [--escalate {auto,never,browser,cloud}] [--max-escalations N]
```

| Option | Description |
| --- | --- |
| `--format` | `markdown` (default), `text`, `links` (Markdown link list), `metadata` (JSON), `json` (full envelope) |
| `--full` | Convert the whole page instead of extracting main content |
| `--respect-robots` | Refuse to fetch when `robots.txt` disallows the URL (default off for single pages, matching common scraper behavior) |
| `--include-html` | Include `data.html` in JSON output |
| `--frontmatter` | Prepend YAML frontmatter (title, url, description, author, dates, canonical, site name, language, image) to Markdown |
| `--index` | Also index the result into the local knowledge base |
| `--chunk` | Attach heading-aware chunks (present in JSON output under `data.chunks`) |
| `--max-chars` | Maximum characters per chunk, `≥ 100` (default 1800) |
| `--overlap` | Chunk overlap in characters, `≥ 0` (default 200; clamped to half of `--max-chars`) |
| `--max-tokens N` | Truncate Markdown and text to approximately `N` tokens (`1`–`1,000,000`) and record truncation in the receipt |
| `-o`, `--output FILE` | Write the output to `FILE` (creates parent directories); prints `wrote FILE` to stderr |
| `--escalate` | Adaptive escalation mode: `auto` (default), `never`, `browser` or `cloud` |
| `--max-escalations` | Maximum renderer attempts for this scrape (`≥ 0`) |

`--json` is shorthand for `--format json`.

```bash
sluice scrape https://example.com/article
sluice scrape example.com --json --include-html
sluice scrape https://example.com --frontmatter -o page.md
sluice scrape https://example.com --format links
sluice scrape https://example.com --index --chunk --json
sluice scrape https://example.com --max-tokens 500 --json
```

JSON output (`--json`) looks like:

```json
{
  "success": true,
  "data": {
    "markdown": "# The Sluice Article\n\n…",
    "text": "The Sluice Article …",
    "links": [{ "url": "https://example.com/docs/install", "text": "installation guides", "rel": "" }],
    "metadata": {
      "url": "https://example.com/article",
      "final_url": "https://example.com/article",
      "status_code": 200,
      "title": "The Sluice Article",
      "author": "Grace Hopper",
      "published_time": "2024-01-02T03:04:05Z",
      "keywords": ["water", "web", "testing"],
      "open_graph": { "image": "https://example.com/images/cover.png" },
      "twitter": { "card": "summary_large_image" },
      "json_ld": [ { "@context": "https://schema.org", "@type": "Article", "…": "…" } ],
      "headings": [{ "level": 1, "text": "The Sluice Article" }],
      "links_count": 3,
      "images_count": 1,
      "word_count": 48,
      "fetched_at": "2027-01-01T12:00:00Z",
      "elapsed_ms": 12.4,
      "from_cache": false,
      "charset": "utf-8",
      "source": "html"
    },
    "escalation": {
      "mode": "auto",
      "tier": "fast",
      "escalated": false,
      "reason": "fast path (content looks complete)",
      "signals": [],
      "tried": [],
      "memory": "miss",
      "budget": { "limit": 10, "used": 0, "remaining": 10 },
      "errors": [],
      "elapsed_ms": 12.4
    },
    "tokens": 256,
    "receipt": {
      "grade": "A",
      "confidence": 0.99,
      "checks": [ { "name": "content", "status": "pass", "detail": "48 word(s) of readable text" }, { "…": "…" } ],
      "metrics": { "words": 48, "tokens": 256, "original_tokens": 256, "max_tokens": null, "truncated": false, "…": "…" },
      "warnings": [],
      "token_estimator": "sluice-token-v1",
      "tokens": 256,
      "original_tokens": 256,
      "max_tokens": null,
      "truncated": false
    },
    "chunks": []
  }
}
```

`metadata.source` is `html`, `text`, `json` or `csv`, depending on the
response content type. `data.escalation` is always present: `tier` is `fast`,
`browser` or `cloud`, `signals` lists detected unfinished-page signals in order
(`challenge`, `empty_app_root`, `noscript_wall`, `low_text`), `tried` lists
renderers attempted, `memory` reports `off`/`disabled`/`miss`/`fresh`/`stale`/
`hit`/`stored`/`refreshed`/`cleared`, `budget` shows the shared run budget and
`errors` records per-tier renderer failures. `tokens` is the approximate
`sluice-token-v1` count of Markdown, and `receipt` explains extraction quality
(grade, checks, metrics, warnings, truncation) as described above.

---

## `sluice crawl`

Crawl a site breadth-first, honouring `robots.txt` by default. Prints a JSON
result to stdout; progress lines (`[1] ok https://…`) go to stderr.

```text
sluice crawl URL [--max-pages N] [--max-depth N] [--concurrency N]
                 [--delay SECONDS] [--include REGEX]... [--exclude REGEX]...
                 [--allow-subdomains] [--no-robots] [--sitemap] [--full]
                 [--include-html] [--index] [--chunk] [--max-chars N]
                 [--overlap N] [--max-tokens N] [--output DIR]
                 [--escalate {auto,never,browser,cloud}] [--max-escalations N]
```

| Option | Default | Description |
| --- | --- | --- |
| `--max-pages N` | 20 | Maximum pages to fetch |
| `--max-depth N` | 2 | Maximum link depth from the start URL (start page is depth 0) |
| `--concurrency N` | 4 | Concurrent fetches |
| `--delay SECONDS` | 0 | Minimum delay between requests to the same host; `robots.txt` `Crawl-delay` is honoured when larger |
| `--include REGEX` | — | Only crawl URLs whose path/URL matches (repeatable) |
| `--exclude REGEX` | — | Skip matching URLs (repeatable) |
| `--allow-subdomains` | off | Follow links to subdomains of the start host |
| `--no-robots` | — | Disable `robots.txt` enforcement (use responsibly) |
| `--sitemap` | off | Seed the crawl queue from `sitemap.xml` |
| `--full` | — | Convert whole pages instead of main content |
| `--include-html` | off | Include `html` in each page's JSON |
| `--index` | off | Index every crawled page into the local knowledge base |
| `--chunk` | off | Attach chunks to each page |
| `--output DIR` | — | Write `NNNN-<slug>.md` files (with frontmatter) plus `index.json` |
| `--max-tokens N` | — | Truncate each page's Markdown and text to approximately `N` tokens (`1`–`1,000,000`) |
| `--escalate` | config (`auto`) | Adaptive escalation mode (`auto`, `never`, `browser`, `cloud`) |
| `--max-escalations N` | config (`10`) | Maximum renderer attempts shared by every page in this crawl |

Result shape:

```json
{
  "success": true,
  "id": "f0c1…",
  "status": "completed",
  "start_url": "https://docs.example.com/",
  "total": 7,
  "completed": 7,
  "failed": 0,
  "duration_ms": 412.5,
  "created_at": "2027-01-01T12:00:00Z",
  "config": { "max_pages": 20, "max_depth": 2, "respect_robots": true, "…": "…" },
  "errors": [],
  "escalation": {
    "escalated": 0,
    "tiers": { "fast": 7 },
    "memory_hits": 0,
    "signals": {},
    "budget": { "limit": 10, "used": 0, "remaining": 10 }
  },
  "data": [
    { "url": "https://docs.example.com/", "depth": 0, "markdown": "# Docs\n…", "text": "…", "links": [], "metadata": {}, "escalation": { "tier": "fast", "…": "…" }, "tokens": 128, "receipt": { "grade": "A", "…": "…" } }
  ],
  "files": [{ "url": "https://docs.example.com/", "depth": 0, "file": "0001-index.md" }]
}
```

- `status` is `completed`, `cancelled` or `running` (only when read from a job).
- Page-level failures (404, robots-disallowed links, unsupported content) are
  recorded in `errors` rather than aborting the crawl. A failure on the start
  URL is raised as an error instead.
- `files` and `index.json` are written only with `--output`.
- Every crawl is persisted as a job in SQLite; inspect it later with
  `sluice jobs list` / `sluice jobs show <id>`.
- Each page carries its own `escalation`, `tokens` and `receipt` info; the
  top-level `escalation` is a run summary with per-tier counts, memory hits,
  signal counts and the shared budget snapshot.
- With `--output` and no `--json`, stdout is a one-line summary instead of JSON.
  Add `--json` to get both the files and the JSON payload.

```bash
sluice crawl https://docs.example.com --max-pages 25 --output ./site
sluice crawl https://docs.example.com --include "/docs/" --exclude "/blog/" --max-depth 3
sluice crawl https://docs.example.com --sitemap --index --chunk --json
```

---

## `sluice map`

Discover URLs on a site from `sitemap.xml` (default) and the link graph, without
scraping page bodies.

```text
sluice map URL [--limit N] [--no-sitemap] [--deep] [--search QUERY]
               [--include REGEX]... [--exclude REGEX]... [--allow-subdomains]
               [--no-robots] [--max-fetch N]
```

| Option | Default | Description |
| --- | --- | --- |
| `--limit N` | 100 | Maximum URLs returned |
| `--no-sitemap` | — | Skip sitemap discovery, use links only |
| `--deep` | off | Fetch pages to discover additional links (bounded by `--max-fetch`) |
| `--search QUERY` | — | Keep URLs where every whitespace-separated term matches the URL path or page title (case-insensitive) |
| `--include` / `--exclude` | — | Regex path filters (repeatable); the start URL is also filtered |
| `--allow-subdomains` | off | Include subdomains of the start host |
| `--no-robots` | — | Do not honour `robots.txt` |
| `--max-fetch N` | derived from `--limit` | Page-fetch budget for `--deep` |

Plain output is one URL per line. `--json` returns entries with `url`, `source`
(`start`, `sitemap`, `link` or `crawl`) and, when known, `title`:

```json
{
  "success": true,
  "count": 2,
  "links": [
    { "url": "https://example.com/", "source": "start", "title": "Example — Home" },
    { "url": "https://example.com/pricing", "source": "link" }
  ]
}
```

```bash
sluice map https://example.com
sluice map https://example.com --limit 500 --json
sluice map https://example.com --search pricing --include "/products/"
sluice map https://example.com --deep --no-sitemap
```

---

## `sluice extract`

Extract structured JSON from a page using a declarative schema (keyless) or an
OpenAI-compatible LLM with `--llm`.

```text
sluice extract URL --schema JSON_OR_FILE [--llm] [--model MODEL]
                   [--llm-key KEY] [--llm-base-url URL] [--full]
                   [--respect-robots] [--data-only] [--max-tokens N]
                   [--escalate {auto,never,browser,cloud}] [--max-escalations N]
```

| Option | Description |
| --- | --- |
| `--schema` | Inline JSON object **or** path to a JSON file (required). Errors here exit with code 2 |
| `--llm` | Use an LLM instead of CSS/JSON-LD rules. Requires `SLUICE_LLM_API_KEY` (or `OPENAI_API_KEY`), or `--llm-key` |
| `--model` | Model name (default from config, `gpt-4o-mini`) |
| `--llm-key` | API key for this call |
| `--llm-base-url` | Base URL of an OpenAI-compatible API (default `https://api.openai.com/v1`) |
| `--full` | Rule mode: extract from the whole page instead of main content |
| `--respect-robots` | Honour `robots.txt` |
| `--data-only` | Print only the extracted data object |
| `--max-tokens N` | Cap the source document's Markdown/text to approximately `N` tokens (`1`–`1,000,000`): LLM mode sees the truncated Markdown, while rule mode still parses the untouched raw HTML; the returned `tokens`/`receipt` describe the budgeted document |
| `--escalate` | Adaptive escalation mode (`auto`, `never`, `browser`, `cloud`) |
| `--max-escalations` | Maximum renderer attempts for this extraction (`≥ 0`) |

Default output:

```json
{
  "success": true,
  "url": "https://example.com/article",
  "extraction": "rules",
  "data": { "title": "The Sluice Article", "links": ["https://example.com/docs/install"] },
  "metadata": { "title": "The Sluice Article", "…": "…" },
  "escalation": { "tier": "fast", "reason": "fast path (content looks complete)", "…": "…" },
  "tokens": 256,
  "receipt": { "grade": "A", "confidence": 0.99, "tokens": 256, "truncated": false, "…": "…" }
}
```

LLM mode adds `"model": "gpt-4o-mini"` and sets `"extraction": "llm"`. The
schema language is documented in [extraction.md](extraction.md).

```bash
sluice extract https://example.com/article --schema examples/schemas/article.json --data-only
sluice extract https://example.com/article \
  --schema '{"title": "h1", "links": {"selector": "article a", "type": "list", "attr": "href"}}'
sluice extract https://example.com/article --schema ./schema.json --llm --model gpt-4o-mini --data-only
```

---

## `sluice search`

Search the web with DuckDuckGo HTML (keyless) or Brave Search, optionally
scraping each result.

```text
sluice search QUERY [--limit N] [--engine {ddg,brave}] [--scrape] [--full] [--respect-robots]
                    [--max-tokens N] [--escalate {auto,never,browser,cloud}] [--max-escalations N]
```

| Option | Default | Description |
| --- | --- | --- |
| `--limit`, `-n` | 5 | Number of results |
| `--engine` | config (`ddg`) | `ddg` or `brave` (Brave needs `SLUICE_BRAVE_API_KEY`) |
| `--scrape` | off | Scrape every result. When used, output is **always** JSON |
| `--full` | — | With `--scrape`, convert whole pages instead of main content |
| `--respect-robots` | — | With `--scrape`, honour `robots.txt` |
| `--max-tokens N` | — | With `--scrape`, truncate each result's Markdown/text to approximately `N` tokens (`1`–`1,000,000`) |
| `--escalate` | config (`auto`) | With `--scrape`, adaptive escalation mode for result pages |
| `--max-escalations` | config (`10`) | With `--scrape`, renderer attempts shared by all scraped results |

Human output:

```text
1. Featured Sluice Article
   https://example.com/article
   A great article about sluices and clean Markdown.
```

JSON output:

```json
{
  "success": true,
  "query": "sluice",
  "data": [
    { "position": 1, "title": "Featured Sluice Article", "url": "https://example.com/article", "snippet": "A great article…" }
  ]
}
```

With `--scrape`, each item also includes `markdown`, `metadata`, `escalation`,
`tokens` and `receipt`. DuckDuckGo rate limits (HTTP 202/403/429) surface as `search_error` with a hint
to use Brave; individual scrape failures inside `--scrape` are skipped, and
those results simply have no `markdown` or `metadata` fields.

```bash
sluice search "python asyncio tutorial"
sluice search "python asyncio tutorial" --limit 3 --json
sluice search "firecrawl alternative" --scrape --json
sluice search "site:docs.python.org typing" --engine brave
```

---

## `sluice batch`

Scrape many URLs concurrently and print a JSON result. Each item in `results`
is either `{ "success": true, "data": { … } }` or
`{ "success": false, "error": { "code": "…", "message": "…" } }`; successes
keep their input order, and failures are collected separately.

```text
sluice batch [URL ...] [--file PATH] [--concurrency N] [--full]
             [--respect-robots] [--include-html] [--index] [--output DIR]
             [--max-tokens N] [--escalate {auto,never,browser,cloud}] [--max-escalations N]
```

| Option | Description |
| --- | --- |
| `URL ...` | URLs to scrape |
| `--file PATH` | Read URLs from a file, one per line (`#` comments and blank lines ignored); `-` reads stdin |
| `--concurrency N` | Workers (default 4) |
| `--full` | Convert whole pages |
| `--respect-robots` | Honour `robots.txt` |
| `--include-html` | Include raw HTML in JSON output |
| `--index` | Index successful results into the knowledge base |
| `--output DIR` | Write each successful page as `NNNN-<slug>.md` with frontmatter; adds `files` to the JSON |
| `--max-tokens N` | Truncate each successful document's Markdown/text to approximately `N` tokens (`1`–`1,000,000`) |
| `--escalate` | Adaptive escalation mode (`auto`, `never`, `browser`, `cloud`) |
| `--max-escalations` | Maximum renderer attempts shared across the batch |

The batch payload adds a top-level `escalation` summary alongside `total`,
`completed`, `failed`, `duration_ms`, `results` and `errors`; each successful
`data` object also carries its own `escalation`, `tokens` and `receipt` info.

```bash
sluice batch https://example.com https://example.org
sluice batch --file examples/urls.txt --concurrency 8 --json
cat urls.txt | sluice batch --file - --output ./pages
```

---

## `sluice kb`

A local BM25 knowledge base stored in SQLite (FTS5). See
[knowledge-base.md](knowledge-base.md) for how chunking, ranking, indexing and
filters work.

```bash
sluice kb index URL [URL ...] [--file PATH]... [--full] [--respect-robots]
                    [--max-chars N] [--overlap N]
                    [--escalate {auto,never,browser,cloud}] [--max-escalations N]
sluice kb search QUERY... [--limit N] [--url-filter PREFIX]
sluice kb list [--limit N] [--offset N]
sluice kb stats
sluice kb show IDENTIFIER
sluice kb delete IDENTIFIER
sluice kb clear --yes
```

- `kb index` accepts URLs and/or local Markdown/text files (`--file` is
  repeatable). Local files are stored under a `file://` URL derived from their
  absolute path; the title is the first `# Heading`, falling back to the file
  name. Re-indexing the same URL replaces the document's chunks. URL indexing
  accepts `--escalate` and `--max-escalations`.
- `kb search` joins all query words, ranks chunks with BM25, and supports
  `--url-filter` (prefix match). Query terms are always treated as plain words,
  never as FTS syntax. Human output shows rank, score, title, URL, heading path
  and a snippet with query terms highlighted as `**bold**`. Hits and stored
  document chunks include `tokens` for their chunk text.
- `kb list` prints `id`, chunk count, URL and title (`--json` returns full rows).
- `kb show IDENTIFIER` accepts a document id or the document's URL and prints
  its stored Markdown.
- `kb delete` / `kb clear --yes` remove documents and their chunks.
- `kb stats` prints `documents`, `chunks` and `chars`.

```bash
sluice kb index https://example.com/docs
sluice kb index notes.md README.md
sluice kb search "installation instructions" --limit 5
sluice kb list
sluice kb show https://example.com/docs
sluice kb delete https://example.com/docs
sluice kb clear --yes
```

JSON shapes: `kb index` → `{ "success": true, "indexed": [{ "document_id", "url", "chunks", "chars" }] }`;
`kb search` → `{ "success": true, "query", "data": [KBHit…] }`; `kb list` →
`{ "success": true, "documents": [...] }`; `kb stats` → `{ "success": true, "stats": {...} }`;
`kb show` → `{ "success": true, "document": {...} }`; `kb delete` / `kb clear`
→ `{ "success": true, "deleted": n }` / `{ "success": true, "cleared": n }`.

---

## `sluice jobs`

```bash
sluice jobs list [--limit N]
sluice jobs show JOB_ID
```

`jobs list` prints recent jobs (`id kind status completed/total url`) or
`{ "success": true, "jobs": [...] }` with `--json`. `jobs show` prints the full
job as JSON, including parameters, progress counters, timestamps, any recorded
`error` object and (for finished crawls) the stored result. `JOB_ID` may be an
id prefix or index as accepted by the storage layer; unknown ids exit with code
1 (`not_found`).

---

## `sluice cache`

```bash
sluice cache stats
sluice cache clear [--expired]
```

`stats` reports `entries`, `bytes` and `expired` responses in the HTTP cache;
`clear` purges every entry (`--expired` purges only expired ones). Both accept
`--json` (`{ "success": true, "stats": {...} }` / `{ "success": true, "purged": n }`).

---

## `sluice config`

```bash
sluice config show [--json]
```

Always prints JSON (also without `--json`): the effective configuration after
merging defaults, `sluice.toml`, environment variables and flags. Secrets
(`llm_api_key`, `brave_api_key`, `server_api_key`, `cloud_api_key`) are shown as
`"***"` when set and `null` when unset. Escalation settings appear under
`escalation_mode`, `max_escalations`, `escalation_memory`,
`escalation_memory_ttl`, `browser_command`, `browser_timeout`,
`browser_wait_ms`, `cloud_endpoint`, `cloud_api_key` and `cloud_timeout`.

---

## `sluice serve`

```bash
sluice serve [--host HOST] [--port PORT] [--api-key KEY]
```

Starts the REST API (default `127.0.0.1:8765`). `--host` / `--port` fall back
to config (`server_host`, `server_port`); `--api-key` falls back to
`SLUICE_API_KEY` / `server.api_key`. With an API key set, every `/v1/*` and
`/v2/*` route requires `Authorization: Bearer <key>` or `X-API-Key: <key>`. `-v` logs each
request to stderr. See [rest-api.md](rest-api.md).

---

## `sluice mcp`

```bash
sluice mcp
```

Starts the Model Context Protocol server on stdin/stdout (newline-delimited
JSON-RPC 2.0). All human logs, if any, go to stderr so the protocol stream
stays clean. See [mcp.md](mcp.md).

---

## `sluice version`

Prints `sluice <version>`. `sluice --version` prints the same and exits.
