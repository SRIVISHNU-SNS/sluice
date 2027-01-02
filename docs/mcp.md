<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="../assets/brand/sluice-fullmark-reverse.svg">
    <img src="../assets/brand/sluice-fullmark.svg" alt="Sluice" width="190">
  </picture>
</p>

# MCP server

Sluice includes a [Model Context Protocol](https://modelcontextprotocol.io)
server so AI agents can use it as a tool provider. It speaks newline-delimited
JSON-RPC 2.0 over stdio, uses only the Python standard library, and ships as the
`sluice mcp` command.

```bash
sluice mcp
```

The process reads one JSON-RPC message per line on stdin and writes one
response per line on stdout. Notifications (messages without an `id`) never
produce output. JSON-RPC batch arrays are supported. All logs stay off stdout so
the protocol stream is never corrupted.

## Client configuration

Pick the entry that matches your MCP host. The important part is always the same:
run `sluice` with the single argument `mcp`.

### Claude Desktop / Claude Code

Add to `claude_desktop_config.json` (or `.mcp.json` for Claude Code):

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

### Cursor

`.cursor/mcp.json`:

```json
{
  "mcpServers": {
    "sluice": {
      "command": "sluice",
      "args": ["mcp"],
      "env": { "SLUICE_HOME": "/absolute/path/to/sluice-state" }
    }
  }
}
```

### Codex CLI

`~/.codex/config.toml`:

```toml
[mcp_servers.sluice]
command = "sluice"
args = ["mcp"]
```

### Other hosts / running from a checkout

If `sluice` is not on the host's `PATH`, point at the interpreter and module:

```json
{
  "mcpServers": {
    "sluice": {
      "command": "python",
      "args": ["-m", "sluice", "mcp"],
      "env": { "PYTHONPATH": "/absolute/path/to/sluice/src" }
    }
  }
}
```

Or use the console script installed by pip/pipx. The MCP host inherits the
environment you give it, so `SLUICE_HOME`, `SLUICE_LLM_API_KEY`,
`SLUICE_BRAVE_API_KEY` and the other [configuration](configuration.md) variables
work exactly as they do in the CLI.

## Protocol support

| Method | Behaviour |
| --- | --- |
| `initialize` | Returns protocol version (`2025-03-26` by default, echoing the client's requested version), capabilities, `serverInfo` (`sluice`, current version) and `instructions` |
| `notifications/*` | Accepted silently (for example `notifications/initialized`) |
| `ping` | Returns `{}` |
| `tools/list` | Returns the seven tool schemas |
| `tools/call` | Executes a tool and returns a text content block |
| `resources/list` | Lists indexed knowledge-base documents as `sluice://kb/<doc_id>` |
| `resources/read` | Returns the stored Markdown for a `sluice://kb/<doc_id>` URI |
| `prompts/list` | Returns `{ "prompts": [] }` |

Errors follow JSON-RPC 2.0: `-32700` parse error, `-32600` invalid request,
`-32601` method not found, `-32602` invalid params, `-32603` internal error,
`-32002` resource not found. Tool execution failures are **not** protocol
errors: `tools/call` returns a normal result with `"isError": true` and a text
payload `{"error": "...", "code": "..."}` so the model can read and recover from
them.

The server negotiates `protocolVersion` by echoing whatever the client sends in
`initialize` (falling back to `2025-03-26`). Tool results longer than
`400,000` characters are truncated with a marker so a runaway crawl cannot blow
up an agent's context window.

## Tools

| Tool | Purpose |
| --- | --- |
| `sluice_scrape` | Fetch one URL and return clean Markdown (with frontmatter) or a JSON envelope |
| `sluice_crawl` | Crawl a site breadth-first and return Markdown for each page |
| `sluice_map` | Discover URLs on a site from its sitemap and link graph |
| `sluice_extract` | Extract structured JSON with a schema (rules by default, optional LLM) |
| `sluice_search` | Web search with DuckDuckGo HTML or Brave, optionally scraping results |
| `sluice_kb_index` | Scrape a URL and index it into the local knowledge base |
| `sluice_kb_search` | BM25 search over the local knowledge base |

All tools accept a JSON object as `arguments`. Most integer arguments outside
their documented bounds are clamped, not rejected; wrong types produce an error
result. `max_escalations` (`≥ 0`) and `max_tokens` (`1`–`1,000,000`) are
validated strictly and return an error result when invalid or out of range.
All page-scraping tools (`sluice_scrape`, `sluice_crawl`, `sluice_extract`,
`sluice_search`, `sluice_kb_index`) accept the adaptive escalation controls
`escalate` (`"auto"` | `"never"` | `"browser"` | `"cloud"`) and
`max_escalations` (integer `≥ 0`). In `auto` mode the fast stdlib path runs
first; unfinished pages can escalate to a local headless browser and then an
optional cloud renderer, with site memory and a shared budget per call.

`sluice_scrape`, `sluice_crawl`, `sluice_extract` and `sluice_search` also
accept `max_tokens` (integer `1`–`1,000,000`) to cap Markdown and text output
using the deterministic `sluice-token-v1` estimator. Truncation applies to the
body Markdown/text (raw HTML is untouched) and is recorded in the quality
`receipt` (`original_tokens`, `tokens`, `max_tokens`, `truncated: true` and a
`token_budget` warning). Invalid values return `isError: true` with
`{"error": "Argument max_tokens must be an integer between 1 and 1000000", "code": "error"}`.
`sluice_kb_index` has no token-budget argument.

### `sluice_scrape`

| Argument | Type | Default | Notes |
| --- | --- | --- | --- |
| `url` *(required)* | string | — | URL to scrape |
| `format` | `"markdown"` \| `"json"` | `"markdown"` | Markdown with frontmatter, or `{ "success": true, "data": ... }` |
| `only_main` | bool | `true` | Extract main content |
| `respect_robots` | bool | `false` | Refuse disallowed URLs |
| `frontmatter` | bool | `true` | Prepend YAML frontmatter in markdown format |
| `cache` | bool | client default | Override the HTTP cache for this call |
| `escalate` | string | config (`auto`) | `auto`, `never`, `browser` or `cloud` |
| `max_escalations` | int | config (`10`) | Renderer attempt budget (`≥ 0`) |
| `max_tokens` | int | none | Token budget for Markdown/text (`1`–`1,000,000`) |

With `format: "json"` the returned `data` includes the full `escalation`,
`tokens` and `receipt` fields (see [rest-api.md](rest-api.md#quality-receipts-and-token-budgets)).
Markdown format returns the rendered Markdown/frontmatter; escalation and
receipt details are not added to the prose, so use `format: "json"` to inspect
the quality receipt.

### `sluice_crawl`

| Argument | Type | Default | Bounds |
| --- | --- | --- | --- |
| `url` *(required)* | string | — | |
| `max_pages` | int | `10` | 1–100 |
| `max_depth` | int | `2` | 0–5 |
| `concurrency` | int | `4` | 1–8 |
| `respect_robots` | bool | `true` | |
| `only_main` | bool | `true` | |
| `use_sitemap` | bool | `false` | |
| `include_paths` | string[] | `[]` | Regexes |
| `exclude_paths` | string[] | `[]` | Regexes |
| `include_markdown` | bool | `true` | Set `false` to omit page bodies |
| `index` | bool | `false` | Index crawled pages into the KB |
| `escalate` | string | config (`auto`) | Adaptive escalation mode for all pages |
| `max_escalations` | int | config (`10`) | Renderer attempts shared across the crawl |
| `max_tokens` | int | none | Token budget for each page's Markdown/text (`1`–`1,000,000`) |

Result text is JSON: `{ id, status, start_url, completed, failed, pages: [{ url, depth, title, escalation, tokens, receipt?, markdown? }], errors: [...], escalation? }`.
Each page carries its own `escalation`, approximate `tokens` and quality
`receipt`; the optional top-level `escalation` is the run summary (`escalated`,
`tiers`, `memory_hits`, `signals`, `budget`). When a crawl also sets
`index: true`, the budgeted Markdown is what gets indexed.

### `sluice_map`

| Argument | Type | Default | Bounds |
| --- | --- | --- | --- |
| `url` *(required)* | string | — | |
| `limit` | int | `50` | 1–1000 |
| `search` | string | — | Every term must match URL or title |
| `deep` | bool | `false` | Fetch pages to discover more links |
| `use_sitemap` | bool | `true` | |
| `respect_robots` | bool | `true` | |
| `include_paths` | string[] | `[]` | |
| `exclude_paths` | string[] | `[]` | |

Result text: `{ "count": n, "links": [{ "url", "source", "title?" }] }`.

### `sluice_extract`

| Argument | Type | Default | Notes |
| --- | --- | --- | --- |
| `url` *(required)* | string | — | |
| `schema` *(required)* | object | — | Non-empty schema object; see [extraction.md](extraction.md) |
| `llm` | bool | `false` | Use an OpenAI-compatible model |
| `only_main` | bool | `true` | Rule mode |
| `respect_robots` | bool | `false` | |
| `model` | string | config | LLM model name |
| `escalate` | string | config (`auto`) | Adaptive escalation mode for the source page |
| `max_escalations` | int | config (`10`) | Renderer attempt budget (`≥ 0`) |
| `max_tokens` | int | none | Token budget for the source Markdown/text (`1`–`1,000,000`) |

Result text:
`{ url, extraction: "rules" | "llm", data, escalation, tokens, receipt, model? }`.
With `max_tokens`, LLM mode sees the truncated Markdown while rule mode still
parses the untouched raw HTML; `tokens` and `receipt` describe the budgeted
document.

### `sluice_search`

| Argument | Type | Default | Bounds |
| --- | --- | --- | --- |
| `query` *(required)* | string | — | |
| `limit` | int | `5` | 1–20 |
| `engine` | `"ddg"` \| `"brave"` | config | |
| `scrape` | bool | `false` | Scrape each result |
| `escalate` | string | config (`auto`) | With `scrape`, adaptive escalation mode |
| `max_escalations` | int | config (`10`) | With `scrape`, renderer attempts shared across results |
| `max_tokens` | int | none | With `scrape`, token budget per scraped result (`1`–`1,000,000`) |

Result text: `{ "results": [{ position, title, url, snippet, markdown?, metadata?, escalation?, tokens?, receipt? }] }`.
Scraped results include `escalation`, `tokens` and `receipt`; unscraped results
contain only `position`, `title`, `url` and `snippet`.

### `sluice_kb_index`

| Argument | Type | Default |
| --- | --- | --- |
| `url` *(required)* | string | — |
| `only_main` | bool | `true` |
| `respect_robots` | bool | `false` |
| `escalate` | string | config (`auto`) |
| `max_escalations` | int | config (`10`) |

Result text: `{ "document_id", "url", "chunks", "chars" }`. Escalation settings
control how the URL is scraped before indexing. There is no token-budget
argument for `sluice_kb_index`; stored chunks carry their own approximate
`tokens` counts.

### `sluice_kb_search`

| Argument | Type | Default | Bounds |
| --- | --- | --- | --- |
| `query` *(required)* | string | — | |
| `limit` | int | `8` | 1–50 |
| `url_filter` | string | — | URL prefix filter |

Result text: `{ "results": [KBHit…] }`. Each hit includes `tokens`, the
approximate token count of its chunk text.

## Resources

Indexed knowledge-base documents are exposed as resources so hosts can attach
them directly to a conversation:

- `resources/list` returns up to 100 entries:
  ```json
  {
    "resources": [
      {
        "uri": "sluice://kb/4ac24f7698628da6",
        "name": "Installation — Docs",
        "description": "https://example.com/docs/install",
        "mimeType": "text/markdown"
      }
    ]
  }
  ```
- `resources/read` with `{"uri": "sluice://kb/<doc_id>"}` returns the stored
  Markdown:
  ```json
  {
    "contents": [
      { "uri": "sluice://kb/4ac24f7698628da6", "mimeType": "text/markdown", "text": "# Installation\n…" }
    ]
  }
  ```
- Unknown URIs return JSON-RPC error `-32002`.

Resources reflect the same SQLite knowledge base as `sluice kb`.

## Try it from the terminal

Pipe newline-delimited JSON into the server:

```bash
printf '%s\n' \
  '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"demo","version":"1"}}}' \
  '{"jsonrpc":"2.0","method":"notifications/initialized"}' \
  '{"jsonrpc":"2.0","id":2,"method":"tools/list"}' \
  '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"sluice_scrape","arguments":{"url":"https://example.com"}}}' \
  | sluice mcp
```

The repository includes a complete standard-library client that performs the
handshake, scrapes, indexes and searches offline:

```bash
python examples/mcp_stdio_client.py
```

## Security and state

- The MCP server shares the configured Sluice home directory (`~/.sluice` by
  default). Indexed documents, cache and adaptive escalation site memory persist
  between agent sessions.
- Set `SLUICE_HOME` in the host configuration to give each agent its own state.
- `sluice mcp` honours `robots.txt` for crawl and map by default; `scrape`,
  `extract` and `kb index` accept `respect_robots: true` when you want it.
- `sluice_extract` with `llm: true` sends page text to the configured LLM
  provider. Treat web content as untrusted input.
- Adaptive escalation runs locally by default. If a cloud renderer is configured
  and triggered (`escalate: "auto"` on an unfinished page, or `"cloud"`), the
  target URL is sent to `cloud_endpoint` with the optional bearer key. Local
  browser escalation invokes a locally installed Chromium-based browser.
- There is no authentication on stdio; the host process already has whatever
  access you give it. Do not expose the stdio transport over a network without a
  proxy that adds authentication.
