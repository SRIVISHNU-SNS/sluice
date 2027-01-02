<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="../assets/brand/sluice-fullmark-reverse.svg">
    <img src="../assets/brand/sluice-fullmark.svg" alt="Sluice" width="190">
  </picture>
</p>

# Quickstart

Get from zero to clean, searchable web knowledge in about two minutes. Sluice has
**no runtime dependencies** beyond Python 3.11 or newer, and none of the default
paths need an API key.

## Install

Sluice is published on PyPI as
[`sluice-web`](https://pypi.org/project/sluice-web/) (the `sluice` distribution
name belongs to an unrelated ZFS tool). The CLI and import name stay `sluice`.

```bash
# Option A: install from PyPI
pip install sluice-web

# Option B: isolated CLI install
pipx install sluice-web

# Option C: install from Git
pip install "git+https://github.com/SRIVISHNU-SNS/sluice.git"

# Option D: clone and editable install (for development)
git clone https://github.com/SRIVISHNU-SNS/sluice.git
cd sluice
pip install -e ".[dev]"
```

Verify the install:

```bash
sluice version
# sluice 0.1.0
```

If `sluice` is not on your `PATH`, every command also works as
`python -m sluice ...`.

## One page → clean Markdown

```bash
sluice scrape https://example.com
```

Sluice fetches the page, throws away navigation, scripts, ads and footers, and
prints readable Markdown to stdout. Progress notes go to stderr, so you can pipe
the output straight into a file:

```bash
sluice scrape https://example.com --frontmatter -o page.md
```

Need structured fields instead of prose?

```bash
sluice scrape https://example.com --json | jq '.data.metadata'
```

The JSON document includes `markdown`, `text`, `links`, `metadata` (title,
description, author, Open Graph, Twitter cards, JSON-LD, headings, word count,
cache and timing information), `escalation` (which rendering tier ran, why,
signals, site-memory state and budget), `tokens` and a deterministic quality
`receipt` (grade, checks, warnings, confidence).

Need to fit an LLM context window? Cap Markdown and text to an approximate
token budget — raw HTML stays intact and the receipt records the truncation:

```bash
sluice scrape https://example.com --max-tokens 500 --json | jq '.data.receipt'
```

### JavaScript-heavy pages (adaptive escalation)

The default path is pure-stdlib and browser-free. When a page looks unfinished —
a bot challenge, an empty `#root`/`#__next`/`#__nuxt`/`#app` shell, a
`<noscript>` wall or almost no text alongside script/SPA markers — Sluice can
automatically render it with a locally installed Chromium-based browser (Edge,
Chrome or Chromium), falling back to an optional Firecrawl-compatible cloud
endpoint when configured. Successful renders are remembered per site section
with a TTL so repeat scrapes skip the fast path.

```bash
sluice scrape https://example.com/app --escalate auto    # default
sluice scrape https://example.com/app --escalate never   # disable escalation
sluice scrape https://example.com/app --escalate browser # force local browser
sluice scrape https://example.com/app --max-escalations 2 --json
```

A one-line escalation summary goes to stderr; `data.escalation` in JSON is
always present. Configure a browser command or cloud endpoint in
`sluice.toml` or environment variables — see
[configuration.md](configuration.md#adaptive-escalation).

## Discover and crawl a site

```bash
# List URLs quickly (sitemap + links, no page scraping)
sluice map https://docs.example.com --limit 100

# Crawl politely (robots.txt on), stopping at 25 pages
sluice crawl https://docs.example.com --max-pages 25 --output ./site
```

`crawl --output ./site` writes one Markdown file per page (`0001-....md` with
frontmatter) plus an `index.json` manifest.

## Extract structured data

Rule-based extraction needs no API key. Describe the fields you want with CSS
selectors, attributes, metadata and JSON-LD:

```bash
sluice extract https://example.com/article \
  --schema '{"title": "h1", "links": {"selector": "article a", "type": "list", "attr": "href"}}' \
  --data-only
```

Or keep the schema in a file and point `--schema` at it:

```bash
sluice extract https://example.com/article --schema examples/schemas/article.json --data-only
```

The schema language is covered in [extraction.md](extraction.md). Pass `--llm`
to hand extraction to any OpenAI-compatible model instead.

## Build a local knowledge base

Sluice ships a BM25 full-text index on top of SQLite FTS5. Everything stays in
one local file (`~/.sluice/sluice.db`).

```bash
# Index a URL, a whole crawl, or local Markdown files
sluice kb index https://example.com/docs
sluice crawl https://example.com/docs --max-pages 20 --index
sluice kb index notes.md README.md

# Query it
sluice kb search "how do I install" --limit 5
```

Each hit includes the URL, title, heading path, a highlighted snippet and a
BM25 relevance score. Add `--json` for machine-readable output.

## Search the web

```bash
sluice search "python asyncio tutorial" --limit 5
sluice search "firecrawl alternative" --scrape --json
```

DuckDuckGo's HTML endpoint is the keyless default. For production search
volume, set `SLUICE_BRAVE_API_KEY` and pass `--engine brave`.

## Use it from Python

```python
from sluice import Sluice

with Sluice() as app:
    doc = app.scrape("https://example.com")
    print(doc.markdown)

    app.index_document(doc)
    for hit in app.kb_search("installation", limit=3):
        print(hit.score, hit.url, hit.snippet)
```

The full client, models and exception hierarchy are documented in
[python-api.md](python-api.md).

## Plug it into an AI agent

### MCP (Claude Desktop, Cursor, Codex, …)

Add Sluice as a stdio MCP server:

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

The agent gets seven tools: `sluice_scrape`, `sluice_crawl`, `sluice_map`,
`sluice_extract`, `sluice_search`, `sluice_kb_index` and `sluice_kb_search`.
Indexed documents are also exposed as `sluice://kb/<doc_id>` resources. Details
in [mcp.md](mcp.md).

### REST API

```bash
sluice serve --port 8765
```

```bash
curl -s http://127.0.0.1:8765/v1/scrape \
  -H "Content-Type: application/json" \
  -d '{"url": "https://example.com"}'
```

The server binds to `127.0.0.1` by default and exposes an OpenAPI description at
`/v1/openapi.json`. See [rest-api.md](rest-api.md).

## Where your data lives

Everything persistent is stored in a single SQLite database:

```text
~/.sluice/sluice.db      HTTP cache, crawl jobs, knowledge base, escalation site memory
```

Override the directory with `--home DIR`, `SLUICE_HOME` or a `sluice.toml`
file. Keep the database (slower TTL cache), purge it with `sluice cache clear`,
`sluice kb clear --yes` and manage crawl history with `sluice jobs`. Escalation
memory can be inspected/cleared from Python via `app.escalation_memory()` and
`app.clear_escalation_memory()`.

## Try the examples

The repository ships runnable, dependency-free examples:

```bash
python examples/benchmark.py        # offline micro-benchmark
python examples/extract_demo.py     # rule-based extraction, offline
python examples/mcp_stdio_client.py # minimal MCP client, offline
```

See [examples/README.md](../examples/README.md) for the internet-backed ones
(`rag_context.py` and `crawl_to_corpus.py`).

## Next steps

- [CLI reference](cli.md) — every command, flag and exit code
- [Python API](python-api.md) — `Sluice` client, models, building blocks
- [REST API](rest-api.md) — endpoints, validation, async crawl jobs
- [MCP server](mcp.md) — host configuration and tool schemas
- [Extraction](extraction.md) — schema language and LLM mode
- [Knowledge base](knowledge-base.md) — chunking, BM25 ranking, recipes
- [Configuration](configuration.md) — `sluice.toml`, environment variables
- [Architecture](architecture.md) — how the engine is put together
- [Benchmarks](benchmarks.md) — reproducible local numbers
- [FAQ](faq.md) and [Roadmap](roadmap.md)
