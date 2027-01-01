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
```

Unknown keys are ignored. Invalid values — a non-boolean for
`respect_robots`, a non-numeric timeout, `timeout <= 0`, `retries < 0`, or a
port outside 1–65535 — raise `ConfigError` (exit code 1 in the CLI, with code
`config_error`). A malformed TOML file also raises `ConfigError` naming the
file and parse error.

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

Boolean env values accept `1/true/yes/on` and `0/false/no/off`
(case-insensitive); anything else is a `ConfigError`.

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
`--model` on `extract`, `--engine` on `search`) override the matching config
value for that invocation only.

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
└── sluice.db      SQLite database (WAL mode): HTTP cache, crawl jobs, KB
```

| Table | Purpose |
| --- | --- |
| `http_cache` | Cached 200 responses for cacheable content types, keyed by `sha256("GET " + url)`, with expiry |
| `jobs` | Crawl jobs: kind, status, parameters, progress counters, timestamps, error payload and final result |
| `documents` | Knowledge-base documents (URL, title, Markdown, content hash) |
| `chunks` | Chunk rows with heading paths |
| `chunks_fts` | FTS5 virtual table indexing `url`, `title`, `heading`, `text` |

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
SLUICE_API_KEY
```

## Precedence examples

- `SLUICE_TIMEOUT=10` with `[sluice] timeout = 30` → 10 seconds.
- `--timeout 5` with `SLUICE_TIMEOUT=10` → 5 seconds.
- `sluice.toml` sets `home = "state"` → `<config dir>/state/sluice.db`, unless
  `SLUICE_HOME` or `--home` is set.
- `SLUICE_LLM_API_KEY` unset, `[llm] api_key` unset, `OPENAI_API_KEY` set →
  `OPENAI_API_KEY` is used.
