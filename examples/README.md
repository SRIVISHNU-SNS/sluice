<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="../assets/brand/sluice-fullmark-reverse.svg">
    <img src="../assets/brand/sluice-fullmark.svg" alt="Sluice" width="180">
  </picture>
</p>

# Examples

Runnable, dependency-free examples that show Sluice end to end. Every script
works with the Python standard library alone; run them with `python examples/<name>.py --help`
for full options.

| Example | What it shows | Needs internet? |
| --- | --- | --- |
| [`benchmark.py`](benchmark.py) | Reproducible micro-benchmark: scrape, crawl, map, KB index and BM25 queries against a generated local site | No |
| [`extract_demo.py`](extract_demo.py) | The rule-based extraction schema language (CSS, attributes, metadata, JSON-LD, regex, transforms, nested objects) | No |
| [`mcp_stdio_client.py`](mcp_stdio_client.py) | A minimal MCP client driving `sluice mcp` over stdio: initialize, list tools, scrape, index, search | No (unless `--url` is passed) |
| [`rag_context.py`](rag_context.py) | Scrape URLs → local BM25 index → print a citation-ready context block for an LLM | Yes (the URLs you pass) |
| [`crawl_to_corpus.py`](crawl_to_corpus.py) | Crawl a docs site into Markdown files plus a persistent local knowledge base, then query it | Yes (the site you pass) |
| [`schemas/`](schemas/) | Ready-to-adapt extraction schemas for articles and product pages | — |
| [`urls.txt`](urls.txt) | Sample input for `sluice batch --file examples/urls.txt` | — |

## Offline first

Three examples never touch the network, so you can run them immediately after
cloning:

```bash
python examples/benchmark.py
python examples/extract_demo.py
python examples/mcp_stdio_client.py
```

## Typical session

```bash
# 1. Turn a page into clean Markdown
python -m sluice scrape https://example.com -o page.md --frontmatter

# 2. Crawl docs into a local searchable corpus
python examples/crawl_to_corpus.py https://docs.python.org/3/tutorial/ \
    --home ./sluice-corpus --max-pages 25 --query "virtual environments"

# 3. Use the same corpus from an LLM context pipeline
python examples/rag_context.py https://docs.python.org/3/library/sqlite3.html \
    --query "how do I open a connection" --query "transactions"

# 4. Extract structured data with a schema file
python -m sluice extract https://example.com --schema examples/schemas/article.json --data-only
```

## Using these examples as building blocks

- `Sluice` is safe to use as a context manager (`with Sluice(...) as app:`) and
  reuses one SQLite database for the HTTP cache, crawl jobs and knowledge base.
- For isolated runs, point `home=` (or `SLUICE_HOME`) at a temporary directory;
  `rag_context.py` does exactly that.
- Errors are typed: catch `SluiceError` and inspect `exc.code` (for example
  `robots_disallowed`, `http_error`, `llm_error`) to branch on failure type.
