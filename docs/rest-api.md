<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="../assets/brand/sluice-fullmark-reverse.svg">
    <img src="../assets/brand/sluice-fullmark.svg" alt="Sluice" width="190">
  </picture>
</p>

# REST API

`sluice serve` exposes the engine over HTTP using only the Python standard
library (`ThreadingHTTPServer`). It is designed for a local machine or a trusted
network: JSON in, JSON out, no streaming protocols, no WebSockets, no runtime
dependencies.

```bash
sluice serve                      # http://127.0.0.1:8765
sluice serve --host 0.0.0.0 --port 9000 --api-key "$SECRET"
```

| Option | Default | Description |
| --- | --- | --- |
| `--host` | `127.0.0.1` | Bind address (falls back to `server_host` / `SLUICE_SERVER_HOST`) |
| `--port` | `8765` | Bind port (falls back to `server_port` / `SLUICE_SERVER_PORT`) |
| `--api-key` | none | Require bearer auth on `/v1/*` (falls back to `SLUICE_API_KEY` / `server.api_key`) |

When the server starts, `GET /` renders a small HTML index of endpoints and
`GET /health` is an unauthenticated liveness probe:

```json
{ "status": "ok", "service": "sluice", "version": "0.1.0", "uptime_s": 12.34 }
```

The OpenAPI 3.0 description lives at `GET /v1/openapi.json`; it is public and
lists the bearer security scheme when an API key is configured.

## Conventions

### Request bodies

- Every `POST` body must be a JSON **object** sent with `Content-Length`.
  Chunked requests without `Content-Length` receive `411 length_required`, and
  bodies larger than **2 MiB** receive `413 payload_too_large`.
- Malformed JSON returns `400 invalid_json`.
- Field names are accepted in both `camelCase` and `snake_case` (for example
  `maxPages` and `max_pages`). Some fields have aliases, noted below.
- Unknown fields are ignored.
- `POST` responses use HTTP `200` except `POST /v1/crawl`, which returns `202`
  with a job id.
- **Adaptive escalation controls** are accepted by `/v1/scrape`, `/v1/crawl`,
  `/v1/extract`, `/v1/search`, `/v1/batch` and `/v1/kb/index`:
  - `escalate` (aliases `escalationMode`, `escalation_mode`): `"auto"` (default),
    `"never"`, `"browser"` or `"cloud"`.
  - `maxEscalations` / `max_escalations`: integer `≥ 0`; caps renderer attempts
    for the request/run (crawl, batch and scraped search share one budget).
  Invalid modes or budgets return `400 invalid_request`.

### Response envelopes

Successful calls wrap payloads in an object with `"success": true`:

```json
{ "success": true, "data": { } }
```

Some endpoints add their own top-level keys instead of `data` — `/v1/map` adds
`count` and `links`; `/v1/extract` adds `url`, `extraction`, `data`, `metadata`
and `escalation`; `/v1/batch` spreads its counters, `results` and optional
`escalation`; `/v1/crawl` returns `id`, `status` and `url`; KB stats and
document listings use `stats`, `documents` or `document`. Scraped documents
always include `data.escalation` (tier, reason, signals, tried, memory, budget,
errors, elapsed_ms); finished crawl jobs and batches also carry a top-level
`escalation` summary.

Errors always look like this, with an appropriate HTTP status:

```json
{
  "success": false,
  "error": {
    "code": "http_error",
    "message": "HTTP 404 for https://example.com/missing",
    "details": { "code": "http_error", "message": "…", "url": "…", "status": 404 }
  }
}
```

The `code` values are the same stable codes used by the CLI, MCP server and
Python SDK: `invalid_request`, `invalid_json`, `invalid_url`, `unauthorized`,
`not_found`, `conflict`, `payload_too_large`, `length_required`,
`fetch_error`, `http_error`, `robots_disallowed`, `extraction_error`,
`unsupported_content`, `search_error`, `llm_error`, `escalation_error`,
`escalation_unavailable`, `config_error`, `storage_error`, `internal_error`.
Engine errors mirror the exception's
`http_status` and include `exc.to_dict()` in `error.details`.

### CORS and caching

Every response carries permissive CORS headers (`Access-Control-Allow-Origin: *`,
methods `GET, POST, DELETE, OPTIONS`, headers `Authorization, Content-Type,
X-API-Key`). `OPTIONS` returns `204` without auth. All responses set
`Cache-Control: no-store` and `X-Content-Type-Options: nosniff`.

### Authentication

When an API key is configured, every `/v1/*` route requires one of:

```http
Authorization: Bearer <key>
X-API-Key: <key>
```

Missing or wrong credentials return `401` with `code: "unauthorized"`. `/`,
`/health`, `/v1/openapi.json` and `OPTIONS` stay public. The server never
stores or logs the key; the key is compared with `secrets.compare_digest`.

### Errors from background jobs

`POST /v1/crawl` validates the URL and regex filters synchronously (bad input
returns `400` before a job is created). Failures that happen afterwards — a
robots block on the start URL, a DNS failure — are recorded on the job and
returned with the job status (`status: "failed"`, `error: { code, message, … }`)
rather than as an HTTP error from the `POST`.

---

## Endpoints

### `POST /v1/scrape`

Fetch one URL and return Markdown, text, links and metadata.

| Field | Type | Default | Notes |
| --- | --- | --- | --- |
| `url` | string | required | http(s) URL; schemeless input is coerced to `https://` |
| `formats` | string[] | `["markdown"]` | Accepted format names (`markdown`, `text`, `links`, `html`, `chunks`); the response always includes the full document |
| `onlyMain` / `only_main` | bool | `true` | Extract main content only |
| `includeHtml` / `include_html` | bool | `false` | Include `data.html` in the response |
| `respectRobots` / `respect_robots` | bool | `false` | Raise `robots_disallowed` (HTTP 403) when blocked |
| `frontmatter` | bool | `false` | Prepend YAML frontmatter to `data.markdown` |
| `index` | bool | `false` | Index the document into the local knowledge base |
| `chunk` / `chunks` | bool | `false` | Compute chunks and return them under `data.chunks` |
| `maxChars` / `max_chars` (alias `maxChunkChars`) | int | `1800` | 100–20000; used for chunking and `index` |
| `overlap` | int | `200` | 0–5000 |
| `cache` / `useCache` / `use_cache` | bool | client default | Override the HTTP cache for this call |
| `cacheTtl` / `cache_ttl` | number | client default | Override cache TTL in seconds |
| `escalate` / `escalationMode` / `escalation_mode` | string | config (`auto`) | `auto`, `never`, `browser` or `cloud` |
| `maxEscalations` / `max_escalations` | int | config (`10`) | Renderer attempt budget (`≥ 0`) |

Response:

```json
{
  "success": true,
  "data": {
    "markdown": "# Example Domain\n\n…",
    "text": "Example Domain …",
    "links": [],
    "metadata": { "url": "https://example.com", "status_code": 200, "title": "Example Domain", "…": "…" },
    "escalation": {
      "mode": "auto", "tier": "fast", "escalated": false,
      "reason": "fast path (content looks complete)", "signals": [], "tried": [],
      "memory": "miss", "budget": { "limit": 10, "used": 0, "remaining": 10 },
      "errors": [], "elapsed_ms": 12.4
    },
    "chunks": []
  }
}
```

### `POST /v1/crawl`

Start a breadth-first crawl in a background thread. Returns `202 Accepted`:

```json
{ "success": true, "id": "b2f1…", "status": "running", "url": "/v1/crawl/b2f1…" }
```

| Field | Type | Default | Notes |
| --- | --- | --- | --- |
| `url` | string | required | Start URL |
| `maxPages` / `max_pages` (alias `limit`) | int | `10` | 1–500 |
| `maxDepth` / `max_depth` (alias `depth`) | int | `2` | 0–10; start page is depth 0 |
| `concurrency` | int | `4` | 1–16 |
| `delay` | number | `0.0` | Minimum seconds between requests to the same host; `Crawl-delay` may be larger |
| `includePaths` / `include_paths` | string[] | `[]` | Regexes; only matching discovered URLs are crawled |
| `excludePaths` / `exclude_paths` | string[] | `[]` | Regexes; matching discovered URLs are skipped |
| `allowSubdomains` / `allow_subdomains` | bool | `false` | Follow links to subdomains of the start host |
| `respectRobots` / `respect_robots` | bool | `true` | Honour `robots.txt` and `Crawl-delay` |
| `useSitemap` / `use_sitemap` (alias `sitemap`) | bool | `false` | Seed the queue from `sitemap.xml` |
| `onlyMain` / `only_main` | bool | `true` | Main content only |
| `includeHtml` / `include_html` | bool | `false` | Include `html` on each page in stored results |
| `index` | bool | `false` | Index every crawled page into the local knowledge base |
| `escalate` / `escalationMode` / `escalation_mode` | string | config (`auto`) | Adaptive escalation mode for every page |
| `maxEscalations` / `max_escalations` | int | config (`10`) | Renderer attempts shared across the crawl (`≥ 0`) |

The start URL is always processed even if it does not match `includePaths`;
discovered URLs must pass the filters. Page-level failures are recorded in
`errors` and do not fail the job; a failure on the start URL does.

#### `GET /v1/crawl/{id}`

Poll a crawl job:

```json
{
  "success": true,
  "id": "b2f1…",
  "status": "running",
  "total": 12,
  "completed": 5,
  "failed": 0,
  "errors": [],
  "data": []
}
```

- `status` is `running`, `completed`, `cancelled` or `failed`.
- While running, `data` and `errors` are empty lists; counters update live.
- When finished, `data` holds the page objects (same shape as CLI crawl
  `data` entries, each with `escalation`) and `errors` holds any page failures.
- Finished crawl jobs also include a top-level `escalation` summary
  (`escalated`, `tiers`, `memory_hits`, `signals`, `budget`) copied from the
  stored job result.
- Failed jobs include an `error` object with the same structure as API errors.
- Unknown ids, or ids belonging to a non-crawl job, return `404 not_found`.

#### `DELETE /v1/crawl/{id}`

Request cancellation of a `running` or `pending` crawl. Returns `202`:

```json
{ "success": true, "id": "b2f1…", "status": "cancelling" }
```

In-flight pages are allowed to finish before the job transitions to
`cancelled`. Deleting a job that has already finished returns `409 conflict`.

### `POST /v1/map`

Discover URLs on a site from its sitemap and link graph without scraping page
bodies (unless `deep` is set).

| Field | Type | Default | Notes |
| --- | --- | --- | --- |
| `url` | string | required | Site URL |
| `limit` | int | `100` | 1–10000 maximum URLs returned |
| `useSitemap` / `use_sitemap` | bool | `true` | Include URLs from `sitemap.xml` (and sitemap indexes) |
| `deep` | bool | `false` | Fetch pages to discover additional links |
| `search` | string | none | Keep entries where every whitespace-separated term matches URL or title |
| `includePaths` / `include_paths` | string[] | `[]` | Regexes; applied to all entries including the start URL |
| `excludePaths` / `exclude_paths` | string[] | `[]` | Regexes |
| `respectRobots` / `respect_robots` | bool | `true` | Skip disallowed URLs |
| `allowSubdomains` / `allow_subdomains` | bool | `false` | Include subdomains of the start host |
| `maxFetch` / `max_fetch` | int | derived from `limit` | Positive integer fetch budget for `deep` |

Response:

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

`source` is one of `start`, `sitemap`, `link` or `crawl`. `title` is present
when known.

### `POST /v1/search`

| Field | Type | Default | Notes |
| --- | --- | --- | --- |
| `query` | string | required | Search query |
| `limit` | int | `5` | 1–50 |
| `engine` | string | config (`ddg`) | `ddg` or `brave` |
| `scrape` | bool | `false` | Scrape each result; failures are skipped and leave out `markdown`/`metadata` |
| `onlyMain` / `only_main` | bool | `true` | With `scrape` |
| `respectRobots` / `respect_robots` | bool | `false` | With `scrape` |
| `escalate` / `escalationMode` / `escalation_mode` | string | config (`auto`) | With `scrape` |
| `maxEscalations` / `max_escalations` | int | config (`10`) | With `scrape`, shared across scraped results |

Each item in `data` is `{ position, title, url, snippet }` plus `markdown`,
`metadata` and `escalation` when scraping succeeded. Brave requires `SLUICE_BRAVE_API_KEY`;
DuckDuckGo rate limits surface as `502 search_error` suggesting Brave.

### `POST /v1/extract`

| Field | Type | Default | Notes |
| --- | --- | --- | --- |
| `url` | string | required | Page to extract from |
| `schema` | object | required | Non-empty extraction schema (see [extraction.md](extraction.md)) |
| `useLlm` / `use_llm` / `llm` | bool | `false` | Use an OpenAI-compatible LLM |
| `onlyMain` / `only_main` | bool | `true` | Rule mode: run on main content |
| `respectRobots` / `respect_robots` | bool | `false` | Honour `robots.txt` |
| `model` | string | config (`gpt-4o-mini`) | LLM model name |
| `escalate` / `escalationMode` / `escalation_mode` | string | config (`auto`) | Adaptive escalation mode for the source page |
| `maxEscalations` / `max_escalations` | int | config (`10`) | Renderer attempt budget (`≥ 0`) |

Response:

```json
{
  "success": true,
  "url": "https://example.com/article",
  "extraction": "rules",
  "data": { "title": "The Sluice Article", "links": ["https://example.com/docs/install"] },
  "metadata": { "title": "The Sluice Article", "…": "…" },
  "escalation": { "tier": "fast", "reason": "fast path (content looks complete)", "…": "…" }
}
```

LLM mode sets `"extraction": "llm"` and adds `"model"`. Invalid schemas return
`422 extraction_error` (or `400 invalid_request` if `schema` is missing/not an
object). Rule mode on a non-HTML page returns `415 unsupported_content`.

### `POST /v1/batch`

| Field | Type | Default | Notes |
| --- | --- | --- | --- |
| `urls` | string[] | required | Non-empty list of URL strings, at most 200 |
| `concurrency` | int | `4` | 1–16 workers |
| `onlyMain` / `only_main` | bool | `true` | |
| `respectRobots` / `respect_robots` | bool | `false` | |
| `includeHtml` / `include_html` | bool | `false` | Include raw HTML on successful documents |
| `cache` | bool | client default | Override HTTP cache |
| `index` | bool | `false` | Index successful documents into the KB |
| `escalate` / `escalationMode` / `escalation_mode` | string | config (`auto`) | Adaptive escalation mode |
| `maxEscalations` / `max_escalations` | int | config (`10`) | Renderer attempts shared across the batch |

Successful entries preserve input order. Response:

```json
{
  "success": true,
  "total": 2,
  "completed": 1,
  "failed": 1,
  "duration_ms": 132.5,
  "escalation": {
    "escalated": 0, "tiers": { "fast": 1 }, "memory_hits": 0,
    "signals": {}, "budget": { "limit": 10, "used": 0, "remaining": 10 }
  },
  "results": [
    { "success": true, "data": { "markdown": "…", "metadata": {}, "escalation": { "tier": "fast", "…": "…" } } },
    { "success": false, "error": { "code": "http_error", "message": "HTTP 404 …" } }
  ],
  "errors": [ { "url": "https://example.com/missing", "depth": 0, "code": "http_error", "message": "…", "status": 404 } ]
}
```

### Knowledge base

#### `POST /v1/kb/index`

| Field | Type | Default | Notes |
| --- | --- | --- | --- |
| `url` | string | required | Page to scrape and index |
| `onlyMain` / `only_main` | bool | `true` | |
| `respectRobots` / `respect_robots` | bool | `false` | |
| `maxChars` / `max_chars` (alias `maxChunkChars`) | int | `1800` | 100–20000 |
| `overlap` | int | `200` | 0–5000 |
| `escalate` / `escalationMode` / `escalation_mode` | string | config (`auto`) | Adaptive escalation mode for the source page |
| `maxEscalations` / `max_escalations` | int | config (`10`) | Renderer attempt budget (`≥ 0`) |

Returns `{ "success": true, "data": { "document_id", "url", "chunks", "chars" } }`.
Re-indexing a URL replaces its chunks.

#### `POST /v1/kb/search`

| Field | Type | Default | Notes |
| --- | --- | --- | --- |
| `query` | string | required | Plain-language query; terms are OR-ed, never FTS syntax |
| `limit` | int | `8` | 1–100 |
| `urlFilter` / `url_filter` | string | none | Prefix filter on the document URL |

Returns `{ "success": true, "data": [KBHit…] }`; see
[knowledge-base.md](knowledge-base.md#searching) for hit fields.

#### `GET /v1/kb/stats` → `{ "success": true, "stats": { "documents", "chunks", "chars" } }`

#### `GET /v1/kb/documents` → `{ "success": true, "documents": [...] }` (up to 100)

#### `GET /v1/kb/documents/{id}` → `{ "success": true, "document": { ... } }`

`{id}` is the 16-hex document id or the document URL (URL-encoded).
Unknown identifiers return `404 not_found`.

#### `DELETE /v1/kb/documents/{id}` → `{ "success": true, "deleted": 1 }` (or `404`)

### Jobs and cache

#### `GET /v1/jobs` → `{ "success": true, "jobs": [...] }` — the 50 most recent jobs

#### `GET /v1/jobs/{id}` → `{ "success": true, "job": { ... } }`

`{id}` may be a full job id or any unique prefix. The job object contains
`id`, `kind`, `status`, `params`, `total`, `completed`, `failed`, timestamps,
any `error`, and for finished crawls the stored `result`.

#### `DELETE /v1/jobs/{id}` → `{ "success": true, "deleted": true, "id": "…" }`

Deletes a job record (does not stop a running crawl); unknown ids return `404`.

---

## Examples

```bash
# Scrape (adaptive escalation runs automatically; override with escalate/maxEscalations)
curl -s http://127.0.0.1:8765/v1/scrape \
  -H "Content-Type: application/json" \
  -d '{"url": "https://example.com", "frontmatter": true}'
curl -s http://127.0.0.1:8765/v1/scrape \
  -H "Content-Type: application/json" \
  -d '{"url": "https://example.com/app", "escalate": "never", "maxEscalations": 0}'

# Start a crawl and poll it
curl -s http://127.0.0.1:8765/v1/crawl \
  -H "Content-Type: application/json" \
  -d '{"url": "https://docs.example.com", "maxPages": 25, "maxDepth": 2}'
curl -s http://127.0.0.1:8765/v1/crawl/<id>

# Search and index
curl -s http://127.0.0.1:8765/v1/kb/index \
  -H "Content-Type: application/json" \
  -d '{"url": "https://example.com/docs"}'
curl -s http://127.0.0.1:8765/v1/kb/search \
  -H "Content-Type: application/json" \
  -d '{"query": "install", "limit": 5}'

# Authenticated request
curl -s http://127.0.0.1:8765/v1/kb/stats -H "X-API-Key: $SLUICE_API_KEY"
```

A minimal Python client using only the standard library:

```python
import json
import urllib.request

def call(path: str, payload: dict | None = None, api_key: str | None = None) -> dict:
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    request = urllib.request.Request(
        f"http://127.0.0.1:8765{path}",
        data=data,
        headers=headers,
        method="POST" if payload is not None else "GET",
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read())

print(call("/v1/kb/stats")["stats"])
```

## Running programmatically

```python
import threading
from sluice import Sluice
from sluice.server import create_server

app = Sluice(home="./state")
server = create_server(app, "127.0.0.1", 8765, api_key="secret", verbose=False)
thread = threading.Thread(target=server.serve_forever, daemon=True)
thread.start()
try:
    ...
finally:
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)
    app.close()
```

Wait for background crawl jobs to finish before closing the `Sluice` instance;
closing the SQLite connection while a job thread is still writing causes a
`storage_error` on that job.

## Security notes

The REST server has no TLS and no built-in SSRF protection: it will fetch any
URL a client sends, including loopback and private addresses. Bind it to
loopback or a trusted network, set an API key if other machines can reach it,
and put it behind a reverse proxy for TLS. Adaptive escalation stays local on
the fast path; when cloud escalation is enabled and triggered, the target URL is
sent to the configured `cloud_endpoint` with the optional bearer key, and a
local browser tier runs a locally installed executable. Restrict `escalate` or
set `maxEscalations: 0` on shared servers if that egress is unwanted. See
[SECURITY.md](../SECURITY.md).
