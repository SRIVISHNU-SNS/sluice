<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="../assets/brand/sluice-fullmark-reverse.svg">
    <img src="../assets/brand/sluice-fullmark.svg" alt="Sluice" width="220">
  </picture>
</p>

# Sluice documentation

Sluice is a local-first, zero-dependency web knowledge engine for AI agents:
scrape, crawl, map, extract, search and a local BM25 knowledge base, exposed
through a CLI, REST API, MCP server and typed Python SDK.

New here? Start with the [Quickstart](quickstart.md), or go straight to the
[README](../README.md) for the overview.

## Guides and references

| Document | What you'll find |
| --- | --- |
| [Quickstart](quickstart.md) | Install, first five commands, Python/MCP/REST, where data lives |
| [CLI reference](cli.md) | Every command, flag, output shape, exit code and error code |
| [Python API](python-api.md) | `Sluice` client, data models, exceptions, building blocks, recipes |
| [REST API](rest-api.md) | `sluice serve`: endpoints, fields, limits, auth, async jobs, OpenAPI, Firecrawl-compatible `/v2`, quality receipts and token budgets |
| [MCP server](mcp.md) | Host configuration, protocol methods, all seven tool schemas, resources |
| [Extraction](extraction.md) | Rule-based schema language and LLM mode |
| [Knowledge base](knowledge-base.md) | Indexing, heading-aware chunking, BM25 ranking, filters, RAG |
| [Configuration](configuration.md) | `sluice.toml`, environment variables, precedence, state directory |
| [Architecture](architecture.md) | Layers, module map, request flows, storage schema, design decisions |
| [Benchmarks](benchmarks.md) | Reproducible offline benchmark: method, results, caveats |
| [FAQ](faq.md) | Common questions and troubleshooting |
| [Roadmap](roadmap.md) | Shipped, planned and non-goals |

## Project documents

- [README](../README.md) — overview, quickstart, comparison, repo map
- [Examples](../examples/README.md) — runnable scripts and sample schemas
- [Contributing](../CONTRIBUTING.md) — development setup, tests, style, releases
- [Security policy](../SECURITY.md) — reporting and deployment hardening
- [Code of Conduct](../CODE_OF_CONDUCT.md)
- [Changelog](../CHANGELOG.md)
- [Citation](../CITATION.cff)
- [llms.txt](../llms.txt) — a compact machine-readable summary for LLM tooling

## Conventions used throughout

- `sluice <command>` and `python -m sluice <command>` are equivalent.
- Global options (`--home`, `--json`, `--timeout`, …) go before the subcommand.
- The default state directory is `~/.sluice`, holding a single SQLite database
  (`sluice.db`) for the HTTP cache, crawl jobs and the knowledge base.
- Errors share stable machine-readable codes across CLI, REST, MCP and Python.
- Everything works without API keys except LLM extraction (`--llm`), Brave
  Search (`--engine brave`) and REST auth when configured.
