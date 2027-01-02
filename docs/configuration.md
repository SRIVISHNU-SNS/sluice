<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="../assets/brand/sluice-fullmark-reverse.svg">
    <img src="../assets/brand/sluice-fullmark.svg" alt="Sluice" width="190">
  </picture>
</p>

# Configuration

Sluice configuration flows in one direction:

```text
defaults  <  sluice.toml  <  environment variables  <  CLI flags / constructor arguments
```

There are only a handful of settings. Everything else is a per-request option on
the command, API method or endpoint.

## Where settings come from

1. **Defaults** — built into `sluice.config`.
2. **`sluice.toml`** — loaded from, in order:
   - the path given with `--config FILE` or `SLUICE_CONFIG`;
   - otherwise `./sluice.toml` in the current working directory, if it exists.

   An explicit path that does not exist is an error (`config_error`); a missing
   `./sluice.toml` is silently skipped.
3. **Environment variables** — override TOML values.
4. **Flags / arguments** — CLI global options and `Sluice(...)` constructor
   arguments override everything.

Relative `home` paths in `sluice.toml` are resolved relative to the directory
containing the config file. A `home` from `SLUICE_HOME` or the `--home` flag is
used exactly as given (after `~` expansion).

Inspect the effective configuration at any time:

```bash
sluice config show
```

It always prints JSON, including `config_path` (the TOML file that was loaded,
or `null`) and the state directory. Secret values are masked as `"***"` when set
and `null` when unset.

## Example `sluice.toml`

```toml
[sluice]
# State directory (contains sluice.db). Default: ~/.sluice
home = ".sluice"
timeout = 20.0          # HTTP timeout per request, seconds (must be > 0)
retries = 2             # Retries for transient HTTP failures (>= 0)
cache_ttl = 3600.0      # HTTP cache lifetime, seconds
respect_robots = true   # Default robots policy (crawl/map always default true)
# user_agent = "MyBot/1.0 (+https://example.com/bot)"

[llm]
# Any OpenAI-compatible chat completions endpoint
# api_key = "sk-..."    # prefer SLUICE_LLM_API_KEY in the environment
base_url = "https://api.openai.com/v1"
model = "gpt-4o-mini"

[search]
engine = "ddg"          # "ddg" or "brave"
# brave_api_key = "BSA..."   # prefer SLUICE_BRAVE_API_KEY

[server]
host = "127.0.0.1"
port = 8765
# api_key = "..."       # prefer SLUICE_API_KEY

[escalation]
mode = "auto"           # auto | never | browser | cloud
max_escalations = 10    # renderer calls allowed per run
memory = true           # remember domains/sections that needed JS
memory_ttl = 86400.0    # seconds before a remembered site is rechecked
# browser_command = "msedge"   # custom command; null auto-detects Chromium/Chrome/Edge
browser_timeout = 30.0
browser_wait_ms = 2000
# cloud_endpoint = "https://render.example/v1/scrape"  # Firecrawl-compatible
# cloud_api_key = "..."                                # prefer SLUICE_CLOUD_API_KEY
cloud_timeout = 60.0
```

Unknown keys are ignored. Invalid values — a non-boolean for
`respect_robots`, a non-numeric timeout, `timeout <= 0`, `retries < 0`, a port
outside 1–65535, an unknown escalation mode, `max_escalations < 0`,
`memory_ttl < 0`, non-positive browser/cloud timeouts, negative
`browser_wait_ms`, or a `cloud_endpoint` that is not `http://`/`https://` — raise
`ConfigError` (exit code 1 in the CLI, with code `config_error`). A malformed
TOML file also raises `ConfigError` naming the file and parse error.

## Settings reference

### `[sluice]`

| Key | Env var | Default | Used by |
| --- | --- | --- | --- |
| `home` | `SLUICE_HOME` | `~/.sluice` | State directory; SQLite DB is `<home>/sluice.db` |
| `timeout` | `SLUICE_TIMEOUT` | `20.0` | Every HTTP request (fetch, search) |
| `retries` | `SLUICE_RETRIES` | `2` | Transient network errors and HTTP 429/500/502/503/504 |
| `user_agent` | `SLUICE_USER_AGENT` | `Sluice/<version> (+https://github.com/SRIVISHNU-SNS/sluice)` | Every request |
| `cache_ttl` | `SLUICE_CACHE_TTL` | `3600.0` | TTL cache entries in SQLite |
| `respect_robots` | `SLUICE_RESPECT_ROBOTS` | `true` | Robots policy value shown by `sluice config show`. Crawl and map default to `true`; scrape, extract, search and batch default to `false` — pass `--respect-robots` / `respect_robots=True` per call to enforce it |

### `[llm]`

| Key | Env var | Default |
| --- | --- | --- |
| `api_key` | `SLUICE_LLM_API_KEY` (fallback `OPENAI_API_KEY`) | none |
| `base_url` | `SLUICE_LLM_BASE_URL` | `https://api.openai.com/v1` |
| `model` | `SLUICE_LLM_MODEL` | `gpt-4o-mini` |

Environment variables take precedence over TOML; in particular
`SLUICE_LLM_API_KEY` wins over `[llm] api_key`, which wins over
`OPENAI_API_KEY`. The endpoint called is `<base_url>/chat/completions`.

### `[search]`

| Key | Env var | Default |
| --- | --- | --- |
| `engine` | `SLUICE_SEARCH_ENGINE` | `ddg` (lowercased; `ddg` or `brave`) |
| `brave_api_key` | `SLUICE_BRAVE_API_KEY` | none |

### `[server]`

| Key | Env var | Default |
| --- | --- | --- |
| `host` | `SLUICE_SERVER_HOST` | `127.0.0.1` |
| `port` | `SLUICE_SERVER_PORT` | `8765` |
| `api_key` | `SLUICE_API_KEY` | none (no auth) |

### `[escalation]`

| Key | Env var | Default | Meaning |
| --- | --- | --- | --- |
| `mode` | `SLUICE_ESCALATION_MODE` | `auto` | `auto`, `never`, `browser` or `cloud` |
| `max_escalations` | `SLUICE_MAX_ESCALATIONS` | `10` | Maximum renderer attempts per scrape or shared run budget (crawl, batch, search); `0` disables attempts |
| `memory` | `SLUICE_ESCALATION_MEMORY` | `true` | Remember host/section pairs that needed rendering so repeat scrapes skip the fast path |
| `memory_ttl` | `SLUICE_ESCALATION_MEMORY_TTL` | `86400.0` | Seconds before a fresh memory entry becomes stale and is rechecked; `0` means entries are always stale |
| `browser_command` | `SLUICE_BROWSER_COMMAND` | none (auto-detect) | Custom local browser command. `null`/unset auto-detects `msedge`/`microsoft-edge`/`google-chrome`/`chrome`/`chromium` plus common install paths; empty string disables the local browser |
| `browser_timeout` | `SLUICE_BROWSER_TIMEOUT` | `30.0` | Seconds to wait for one local browser process |
| `browser_wait_ms` | `SLUICE_BROWSER_WAIT_MS` | `2000` | Virtual time budget passed to the headless browser (`--virtual-time-budget`) |
| `cloud_endpoint` | `SLUICE_CLOUD_ENDPOINT` | none | Firecrawl-compatible render endpoint; cloud tier is unavailable until set |
| `cloud_api_key` | `SLUICE_CLOUD_API_KEY` | none | Optional bearer token sent to `cloud_endpoint` (masked in `config show`) |
| `cloud_timeout` | `SLUICE_CLOUD_TIMEOUT` | `60.0` | Seconds to wait for one cloud renderer request |

Boolean env values accept `1/true/yes/on` and `0/false/no/off`
(case-insensitive); anything else is a `ConfigError`.

## Adaptive escalation

Sluice's default path is the pure-stdlib HTML pipeline. In `auto` mode it
returns the fast result immediately for complete pages; no browser or cloud
call happens. After parsing an HTML page, it checks for unfinished-page signals
in a stable order:

1. `challenge` — bot-challenge markers such as "Just a moment", "Checking your
   browser", Cloudflare challenge/widget markers or DDoS-Guard.
2. `empty_app_root` — an element with id `root`, `__next`, `__nuxt` or `app`
   that has no text and no media inside it.
3. `noscript_wall` — a `<noscript>` block containing a JavaScript/cookies/browser
   message (or long fallback text).
4. `low_text` — fewer than 10 words or fewer than 80 characters of visible text
   **and** a script/SPA marker (`<script>`, `__next`, `__nuxt`, `data-reactroot`,
   `ng-app`, or a `root`/`app` id). Tiny plain pages without script markers are
   considered complete and stay on the fast path.

When signals are present, Sluice tries tiers in order:

- **browser** — a locally installed headless Chromium-based browser. With no
  `browser_command`, Sluice auto-detects one; command-line flags
  (`--headless=new`, `--disable-gpu`, `--dump-dom`, a temporary profile and
  `--virtual-time-budget=<browser_wait_ms>`) are appended and the rendered DOM is
  read from stdout. A custom command containing `{url}` is used as a literal
  template instead.
- **cloud** — an optional Firecrawl-compatible endpoint. Sluice sends
  `POST <cloud_endpoint>` with JSON `{"url": "...", "formats": ["markdown",
  "html"]}` and an `Authorization: Bearer <cloud_api_key>` header when a key is
  set. It accepts `{success, data: {markdown, html, metadata}}` (or top-level
  markdown/html) and uses `data.metadata.url`/`sourceURL` when present.

Rendered HTML is checked again for the same signals; if it still looks
incomplete, Sluice records the error and falls through to the next tier. If no
tier improves the page, `auto` returns the original fast-path document and
reports why in `escalation`. Forced `browser`/`cloud` modes do not fall back: a
failure raises `escalation_error` or `escalation_unavailable`.

- **`auto`** (default) — detect signals, use site memory, escalate only when needed.
- **`never`** — skip detection and renderers entirely; always fast path.
- **`browser`** — force local browser rendering for every page; respects the budget.
- **`cloud`** — force cloud rendering for every page; respects the budget.

**Site memory.** Successful renders are remembered in the
`escalation_memory` table keyed by host and path section (the first path
segment, e.g. `example.com|/app/`, or `/` for root-level pages). Fresh entries
skip the fast path and call the remembered renderer directly. After
`memory_ttl` seconds the entry becomes stale: the next scrape rechecks the fast
path, and a clean fast result clears the memory row while a still-unfinished
page refreshes it. `memory = false` disables storage and lookups. Inspect and
clear memory from Python with `app.escalation_memory()` and
`app.clear_escalation_memory()`.

**Budgets and transparency.** `max_escalations` caps renderer calls. A single
scrape has its own budget; `crawl`, `batch` and `search --scrape` share one
thread-safe budget across all documents in the run. Each `Document` always
carries `escalation` (`mode`, `tier`, `escalated`, `reason`, `signals`, `tried`,
`memory`, `budget`, `errors`, `elapsed_ms`), and crawl/batch results add a
compact top-level summary (`escalated`, `tiers`, `memory_hits`, `signals`,
`budget`). Privacy: the fast path stays local; only when cloud escalation is
triggered does the target URL leave the machine.

## CLI flags

Global options go **before** the subcommand:

```bash
sluice --home ./state --no-cache --timeout 10 scrape https://example.com
sluice --json kb search "installation"
```

| Flag | Overrides |
| --- | --- |
| `--home DIR` | `home` |
| `--config FILE` | Config file path |
| `--timeout SECONDS` | `timeout` |
| `--retries N` | `retries` |
| `--user-agent UA` | `user_agent` |
| `--no-cache` | Disables the HTTP cache for this run |
| `--cache-ttl SECONDS` | `cache_ttl` |
| `-q`, `--quiet` | Suppress progress output |
| `-v`, `--verbose` | Verbose diagnostics (REST request logging for `serve`) |
| `--json` | Machine-readable output |

Command-specific flags (`--api-key` on `serve`, `--llm-key` / `--llm-base-url` /
`--model` on `extract`, `--engine` on `search`, and `--escalate` /
`--max-escalations` on `scrape`, `crawl`, `extract`, `search`, `batch` and
`kb index`) override the matching config value for that invocation only.

## Python constructor overrides

```python
Sluice(
    home="./state",          # overrides home
    config_path="my.toml",   # explicit TOML file
    env={},                  # ignore the process environment (useful in tests)
    timeout=10,
    retries=1,
    user_agent="MyAgent/1.0",
    cache_ttl=600,
    cache=False,             # disable the HTTP cache entirely for this client
    headers={"Accept-Language": "en"},
    cookies={"session": "abc"},
    proxy="http://localhost:8080",
)
```

`headers`, `cookies` and `proxy` have no TOML/env equivalents; they are
constructor-only. Passing `config=Config(...)` uses that object as the base;
the other constructor overrides still apply.

With `env={}` the client ignores `SLUICE_*` and `OPENAI_API_KEY` from the
process environment, which makes tests and embedded pipelines deterministic.

## State directory

```text
~/.sluice/
└── sluice.db      SQLite database (WAL mode): HTTP cache, crawl jobs, KB, escalation memory
```

| Table | Purpose |
| --- | --- |
| `http_cache` | Cached 200 responses for cacheable content types, keyed by `sha256("GET " + url)`, with expiry |
| `jobs` | Crawl jobs: kind, status, parameters, progress counters, timestamps, error payload and final result |
| `documents` | Knowledge-base documents (URL, title, Markdown, content hash) |
| `chunks` | Chunk rows with heading paths |
| `chunks_fts` | FTS5 virtual table indexing `url`, `title`, `heading`, `text` |
| `escalation_memory` | Per host/section renderer memory: key, host, section, tier, reason, hit count and `updated_at` |

The database uses `PRAGMA journal_mode=WAL`, `foreign_keys=ON` and
`busy_timeout=5000`. A `-wal` and `-shm` sibling file appear while a process is
connected; that is normal SQLite behaviour.

Manage state with:

```bash
sluice cache stats
sluice cache clear            # everything
sluice cache clear --expired  # only expired entries
sluice jobs list
sluice jobs show <id>
sluice kb stats
sluice kb clear --yes
```

Deleting the `home` directory resets everything.

## HTTP behaviour defaults

These aren't configurable from `sluice.toml`; override per call where the
interface allows, or construct a `Fetcher` with `FetchOptions` directly:

| Behaviour | Default |
| --- | --- |
| Max response body | 10 MiB (`FetchOptions.max_bytes`), truncated beyond that |
| Retry backoff | 0.5 s × 2^attempt, capped at 10 s, with jitter |
| `Retry-After` | Honoured on retryable statuses, capped at 10 s |
| Compression | `gzip` and `deflate` decoded transparently |
| Redirects | Followed by `urllib`; redirect chain recorded on `FetchResponse` |
| Accept-Encoding / Accept-Language | `gzip, deflate` / `en-US,en;q=0.8` |
| Per-host politeness | `HostLimiter`; crawl passes `max(--delay, Crawl-delay)` |
| Cacheable content types | Anything containing `text/`, `json`, `xml`, `javascript` or `html` |
| Cache writes | Only HTTP 200, non-truncated, cacheable responses |

Per-request cache control:

- CLI: `--no-cache`, `--cache-ttl`.
- Python: `Sluice(cache=False, cache_ttl=...)`, or per call `cache=` /
  `cache_ttl=` on `scrape`, `batch`, `extract`; `crawl` takes `cache` and
  `cache_ttl` options (default cache on).
- REST: `"cache"` and `"cacheTtl"` on `/v1/scrape`, `"cache"` on `/v1/batch`.
- MCP: `"cache"` on `sluice_scrape`.

## Environment variables at a glance

```text
SLUICE_HOME            SLUICE_CONFIG          SLUICE_TIMEOUT
SLUICE_RETRIES         SLUICE_USER_AGENT      SLUICE_CACHE_TTL
SLUICE_RESPECT_ROBOTS  SLUICE_SEARCH_ENGINE   SLUICE_BRAVE_API_KEY
SLUICE_LLM_API_KEY     SLUICE_LLM_BASE_URL    SLUICE_LLM_MODEL
OPENAI_API_KEY         SLUICE_SERVER_HOST     SLUICE_SERVER_PORT
SLUICE_API_KEY         SLUICE_ESCALATION_MODE SLUICE_MAX_ESCALATIONS
SLUICE_ESCALATION_MEMORY SLUICE_ESCALATION_MEMORY_TTL
SLUICE_BROWSER_COMMAND SLUICE_BROWSER_TIMEOUT SLUICE_BROWSER_WAIT_MS
SLUICE_CLOUD_ENDPOINT  SLUICE_CLOUD_API_KEY   SLUICE_CLOUD_TIMEOUT
```

## Precedence examples

- `SLUICE_TIMEOUT=10` with `[sluice] timeout = 30` → 10 seconds.
- `--timeout 5` with `SLUICE_TIMEOUT=10` → 5 seconds.
- `sluice.toml` sets `home = "state"` → `<config dir>/state/sluice.db`, unless
  `SLUICE_HOME` or `--home` is set.
- `SLUICE_LLM_API_KEY` unset, `[llm] api_key` unset, `OPENAI_API_KEY` set →
  `OPENAI_API_KEY` is used.
- `[escalation] mode = "never"` with `--escalate auto` → `auto` for that call.
- `SLUICE_BROWSER_COMMAND=""` overrides a configured browser command and forces
  the local browser tier to be unavailable for that process.
