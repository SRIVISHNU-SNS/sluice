<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/brand/sluice-fullmark-reverse.svg">
    <img src="assets/brand/sluice-fullmark.svg" alt="Sluice" width="200">
  </picture>
</p>

# Contributing to Sluice

Thanks for wanting to make Sluice better. This guide covers everything you need
to go from a first checkout to a merged pull request.

## Ways to contribute

- **Report bugs** with a minimal reproduction (a URL or a small HTML snippet is
  perfect). Use the issue templates.
- **Suggest features** by describing the problem first, then the proposed API.
- **Improve the docs** — docs fixes are first-class contributions.
- **Send code** for bugs, performance, parser edge cases, and roadmap items.

## Ground rules

1. **Zero runtime dependencies, forever.** Sluice runs on the Python standard
   library alone (Python ≥ 3.11). Pull requests that add a runtime dependency
   will not be merged. Test and lint dependencies belong in the `dev` extra.
2. **No network in tests.** Every test runs against the local fixture HTTP
   server in `tests/conftest.py`. If you need a new behaviour, add a route to
   the fixture rather than calling a real website.
3. **Typed, readable Python.** Use `from __future__ import annotations`, full
   type hints on public functions, dataclasses for data, and small focused
   functions. Follow the surrounding style; `ruff` is the arbiter.
4. **Stable error contract.** New failures should use an existing
   `SluiceError` subclass or add one carefully with a machine-readable `code`
   and a sensible `http_status`, so the CLI, REST and MCP layers stay consistent.
5. **Tests are part of the feature.** Every behaviour change needs a test that
   would fail without your change — including error paths and edge cases.
6. **Be kind.** See [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).

## Development setup

Sluice has no runtime dependencies. For development you need Python 3.11 or
newer and the `dev` extra (pytest, ruff).

```bash
git clone https://github.com/SRIVISHNU-SNS/sluice.git
cd sluice
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"
```

If you prefer not to install the package, the test suite still works because
`pyproject.toml` puts `src` on `pythonpath`:

```bash
python -m pytest
python -m sluice version   # only after `pip install -e .`
```

### Everyday commands

```bash
python -m pytest                     # full suite (offline, ~seconds)
python -m pytest tests/test_scrape.py -k redirect -v
python -m ruff check src tests       # lint
python -m sluice --help              # exercise the CLI
```

## Project layout

```text
src/sluice/
  cli.py          argparse-based command line
  client.py       Sluice: the high-level Python client
  server.py       REST API (ThreadingHTTPServer) + OpenAPI + landing page
  mcp.py          MCP stdio server (JSON-RPC 2.0)
  scrape.py       page → Document orchestration
  crawl.py        concurrent breadth-first crawler + job persistence
  map.py          sitemap/link/URL discovery
  batch.py        bounded concurrent batch scraping
  extract.py      rule-based extraction + OpenAI-compatible LLM mode
  search.py       DuckDuckGo HTML and Brave Search clients
  fetch.py        HTTP fetcher: retries, backoff, gzip, redirects, cache
  robots.py       robots.txt and Crawl-delay handling
  sitemap.py      sitemap.xml and sitemap indexes
  dom.py          tolerant HTML parser and DOM helpers
  selectors.py    CSS selector engine
  readability.py  main-content scoring and boilerplate removal
  markdown.py     HTML → Markdown, frontmatter
  metadata.py     title/meta/Open Graph/JSON-LD extraction
  chunker.py      heading-aware overlapping chunking
  kb.py           indexing and BM25 search over FTS5
  store.py        SQLite storage: HTTP cache, jobs, knowledge base
  urls.py         URL coercion, normalisation, scope matching
  config.py       TOML + environment configuration
  models.py       dataclasses shared by all interfaces
  errors.py       exception hierarchy with stable codes
  version.py      version string
tests/            pytest suite with an in-process fixture website
docs/             user and contributor documentation
examples/         runnable, dependency-free examples
assets/brand/     logo kit, halftone plate, banner, brand sheet, terminal and architecture
site/             static landing page: four-colour brand, self-hosted fonts
```

## Testing

`tests/conftest.py` starts a single `ThreadingHTTPServer` on `127.0.0.1:0`
for the whole session. It serves HTML articles, docs pages, a robots.txt, a
sitemap, redirects, gzip responses, flaky endpoints, JSON/text/binary bodies,
DuckDuckGo- and Brave-style search routes, and an OpenAI-compatible LLM route.
Useful fixtures:

| Fixture | What it gives you |
| --- | --- |
| `site` | The shared session server (`SiteServer` wrapper) |
| `clean_site` | Same server, request log reset; use for request assertions |
| `app` | A fresh `Sluice` client with an isolated home and no cache |
| `cached_app` | A fresh `Sluice` client with the HTTP cache enabled |
| `home` | An empty state directory |

Guidelines for new tests:

- Prefer asserting on observable output (Markdown, JSON payloads, request logs,
  exit codes) over private helpers.
- Add an edge case and an error path for every new feature.
- REST crawl jobs run on background threads: poll `/v1/crawl/{id}` until it is
  no longer `running` before the test ends, so the shared `app` is not closed
  mid-job.
- Never contact a real host. If you need a new response shape, extend
  `_make_handler` in `tests/conftest.py`.

## Changing interfaces

When adding a capability, keep the layers aligned:

- **Library:** add the method to `Sluice` (`client.py`) with type hints and a
  docstring; expose new models from `sluice/__init__.py`.
- **REST:** add the route in `server.py`, validate every field strictly
  (accept both `camelCase` and `snake_case`), map errors through the existing
  envelope `{"success": false, "error": {...}}`, and update `openapi_spec()`.
- **CLI:** add the parser and handler in `cli.py`; human output for terminals,
  `--json` for machines, errors on stderr, exit codes `0` ok / `1` runtime
  error / `2` usage error.
- **MCP:** add a tool to `TOOLS` and a handler in `MCPServer`, returning
  `{"content": [{"type": "text", "text": ...}], "isError": bool}`.
- **Docs:** update `README.md` and the relevant page in `docs/` in the same PR.

## Code style

- `ruff check src tests` must pass (config in `pyproject.toml`: line length 120,
  rules `E, F, W, I, B, UP`).
- Keep imports sorted; stdlib first, then local.
- Prefer explicit names over abbreviations. Comments explain *why*, not *what*.
- No bare `except:`; catch specific exceptions. When a broad catch is
  deliberate (such as a job runner recording any failure), add a short comment.
- Do not print from library code; the CLI prints, the library returns values.

## Commit and pull request conventions

- Write commit subjects in the imperative mood, e.g.
  `Add sitemap index support to map`.
- Keep pull requests focused. One logical change per PR is easier to review and
  to revert.
- Fill in the pull request template: what changed, why, how it was tested.
- Update `CHANGELOG.md` under `Unreleased` for user-visible changes.
- CI must be green on all supported Python versions (3.11 – 3.14) and `ruff`.

## Releasing

Maintainers only:

1. Move `Unreleased` entries in `CHANGELOG.md` under the new version heading.
2. Bump `__version__` in `src/sluice/version.py` and `version` in `CITATION.cff`.
3. Run `python -m pytest` and `python -m ruff check src tests`.
4. Tag `vX.Y.Z` and push the tag. The release workflow builds the sdist and
   wheel and publishes the `sluice-web` distribution to PyPI via trusted
   publishing (the command and import name remain `sluice`).

## Questions

Open a discussion or an issue with the `question` label. We would rather answer
a question early than review a pull request built on a wrong assumption.
