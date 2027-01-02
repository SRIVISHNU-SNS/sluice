<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="../assets/brand/sluice-fullmark-reverse.svg">
    <img src="../assets/brand/sluice-fullmark.svg" alt="Sluice" width="190">
  </picture>
</p>

# Local knowledge base

Sluice includes a local-first full-text knowledge base: index web pages or
Markdown files, then search them with BM25 ranking. It is built on SQLite FTS5,
stores everything in one file (`~/.sluice/sluice.db`), needs no server or API
key, and works offline once content is indexed.

```bash
sluice kb index https://example.com/docs
sluice kb search "how do I install"
```

## What gets stored

Each indexed **document** has:

- a stable 16-character id derived from the URL (`sha1(url)[:16]`),
- the URL, title, raw Markdown and a content hash,
- chunk count, character count and timestamps.

Each document is split into **chunks** that carry their heading path and an
approximate `tokens` count for their text (using the deterministic
`sluice-token-v1` estimator described in
[rest-api.md](rest-api.md#quality-receipts-and-token-budgets)). Every chunk is
indexed in an FTS5 table with BM25 column weights:

| FTS column | Weight | Why |
| --- | --- | --- |
| `title` | 2.0 | Page titles are strong relevance signals |
| `heading` | 1.5 | Section headings are stronger than body text |
| `text` | 1.0 | The chunk body |
| `url` | 0.0 | Stored for matching, not ranked |

The SQLite schema uses WAL mode, foreign keys with `ON DELETE CASCADE` and a
5-second busy timeout, so readers and background crawl indexers can coexist.
Re-indexing a URL replaces its chunks atomically.

## Chunking

Chunking is heading-aware and happens in two steps
([chunker.py](../src/sluice/chunker.py)):

1. **Split by headings.** The Markdown is split at ATX headings (`#`–`######`)
   into sections. Each section remembers its full heading path (for example
   `["Installation", "Requirements"]`). Lines inside fenced code blocks are
   never treated as headings, so `#` comments in code stay in the body.
2. **Window each section.** Sections longer than `max_chars` are split into
   overlapping windows, preferring paragraph breaks (`\n\n`), then line breaks,
   sentence boundaries (`. `, `? `, `! `, `; `, `, `) and finally spaces. Cuts
   are only made in the second half of a window so chunks stay substantial. The
   overlap start is snapped back to a word boundary.

| Option | Default | Bounds | Notes |
| --- | --- | --- | --- |
| `max_chars` | 1800 | ≥ 100 | CLI and REST clamp/validate; SDK raises below 100 in `split_text` |
| `overlap` | 200 | ≥ 0 | Clamped to `max_chars // 2` |

Chunk ids are `sha1(url + index + text)[:16]`. Requesting chunks from scraping
(`sluice scrape --chunk`, `app.scrape(..., chunk=True)`,
`POST /v1/scrape` with `"chunk": true`) returns the same `Chunk` objects without
touching the knowledge base:

```python
Chunk(
    id="...", index=0, url="...", title="...",
    heading="Requirements", heading_path=["Installation", "Requirements"],
    text="...", chars=512, tokens=128,
)
```

`Chunk.to_dict()` always includes `tokens`; chunks stored in SQLite are created
with their approximate token count precomputed.

## Indexing

### From the CLI

```bash
# URLs
sluice kb index https://example.com/docs https://example.com/guide

# Local Markdown/text files (repeatable --file)
sluice kb index notes.md README.md
sluice kb index --file notes.md --file more.md

# Whole crawled site
sluice crawl https://example.com/docs --max-pages 30 --index

# Or index inside a scrape/batch
sluice scrape https://example.com/docs --index
sluice batch --file urls.txt --index
```

`kb index` options:

| Option | Notes |
| --- | --- |
| `--full` | Index the entire page instead of main content |
| `--respect-robots` | Refuse disallowed URLs |
| `--max-chars N`, `--overlap N` | Chunk sizing |
| `--file PATH` | Add local file(s); repeatable. Accepts `.md`, `.markdown`, `.txt`, etc. |

Local files are stored under a `file://` URL built from their absolute path.
Their title is the first `# Heading` in the file, falling back to the file
name. They are indexed as Markdown directly (no network fetch).

`kb index` prints a short summary per source; with `--json` it emits:

```json
{
  "success": true,
  "indexed": [
    { "document_id": "4ac24f7698628da6", "url": "https://example.com/docs", "chunks": 3, "chars": 287 }
  ]
}
```

### From Python

```python
with Sluice(home="./kb") as app:
    # Scrape and index a URL
    result = app.index_url("https://example.com/docs", max_chars=1400, overlap=150)
    print(result.document_id, result.chunks, result.chars)

    # Index an already-scraped Document
    doc = app.scrape("https://example.com/guide")
    app.index_document(doc)

    # Index Markdown you already have (notes, exports, LLM output)
    app.index_markdown("notes://meeting", "# Meeting\n\nDecisions…", title="Meeting notes")

    # Scrape + index in one step
    app.scrape("https://example.com/api", index=True)

    # Crawl + index
    app.crawl("https://example.com/docs", max_pages=30, index=True)

    # Batch + index
    app.batch(urls, index=True)
```

All index methods return `IndexResult(document_id, url, chunks, chars)`.
Indexing empty Markdown returns zero chunks and does not create a document.

When a scrape, crawl, batch or CLI call combines a token budget (`max_tokens` /
`maxTokens` / `--max-tokens`) with indexing, the **truncated Markdown** is what
gets chunked and stored, and the stored chunks carry token counts for that
truncated text. `index_url`, `/v1/kb/index` and `sluice_kb_index` do not take a
token budget of their own.

> **Tip:** `index_url` fetches the page and indexes `doc.markdown`. If the page
> is mainly useful with navigation (for example a docs index), `only_main=False`
> keeps more content.

### Through the REST API and MCP

- REST: `POST /v1/kb/index` with `url`, optional `onlyMain`, `respectRobots`,
> `maxChars`, `overlap`. Returns `{ "success": true, "data": { … } }`.
- MCP: `sluice_kb_index` with `url`, optional `only_main`, `respect_robots`.
  Returns `{ "document_id", "url", "chunks", "chars" }`.

Both use the same SQLite database as the CLI and server they are running in.

## Searching

### Query semantics

Queries are plain language, not FTS5 syntax. Sluice:

1. lowercases the query and extracts word tokens (`\w+`),
2. de-duplicates them and keeps up to 32 terms,
3. builds a quoted OR query: `"install" OR "sluice" OR "requirements"`,
4. ranks matching chunks with SQLite FTS5 `bm25()` using the weights above and
   returns the best `limit` hits.

Because every token is quoted, FTS operators (`AND`, `OR`, `NEAR`, `*`, `-`,
quotes, parentheses) in user input are treated as literal words and cannot
cause FTS syntax errors. Stop words are not removed; common words simply have
low IDF weight. Queries with no word characters return an empty list.

BM25 scores from SQLite are negative in raw form; Sluice exposes
`max(0.0, -rank)` as a positive relevance score (higher is better; `0.0` can
occur). Results are ordered by relevance.

### Filtering

`url_filter` / `urlFilter` / `--url-filter` restricts hits to documents whose
URL starts with the given prefix:

```bash
sluice kb search "authentication" --url-filter https://docs.example.com/api/
```

```python
hits = app.kb_search("authentication", limit=10, url_filter="https://docs.example.com/")
```

### Hits

Each hit is a `KBHit` / JSON object:

| Field | Description |
| --- | --- |
| `chunk_id` | Chunk identifier |
| `url` | Document URL |
| `title` | Document title (may be empty) |
| `heading` | Nearest heading for the chunk |
| `heading_path` | Full heading path, outermost first |
| `chunk_index` | 0-based position in the document |
| `text` | The chunk text itself |
| `snippet` | FTS5 snippet around the first match, 24 tokens, with matched terms wrapped in `**bold**` (ellipsis `…` when trimmed) |
| `score` | Positive BM25-derived relevance, rounded to 4 decimals by `to_dict()` |
| `tokens` | Approximate token count of `text` using `sluice-token-v1`, carried from the stored chunk |

Example CLI output:

```text
1. Installation — Docs
   https://example.com/docs/install
   Installation > Requirements
   You need **Python** 3.11 or newer to **install** **Sluice**.
```

Add `--json` for `{ "success": true, "query": "…", "data": [ … ] }`.

### Limits

| Interface | Default | Bounds |
| --- | --- | --- |
| CLI `--limit` | 8 | ≥ 1 (clamped at 100) |
| Python `limit` | 8 | clamped 1–100 |
| REST `limit` | 8 | validated 1–100 |
| MCP `limit` | 8 | clamped 1–50 |

### RAG context recipe

For an LLM prompt, ask a question, take the top `k` hits and attach their
`text`, `heading_path` and `url` as citations; each hit's `tokens` helps budget
the prompt. The bundled example does exactly that with a temporary state
directory:

```bash
python examples/rag_context.py https://docs.python.org/3/library/sqlite3.html \
  --query "how do I open a connection" --query "transactions" --limit 4
```

```python
with Sluice(home="./kb") as app:
    for hit in app.kb_search("how do I open a connection", limit=4):
        context = f"[{hit.url}] ({' > '.join(hit.heading_path)})\n{hit.text}\n"
        prompt_parts.append(context)
```

Swap the retrieval step for an embedding search if you need semantic recall;
the `text` and heading path stored on chunks are already clean inputs for
embedding models.

## Managing the knowledge base

```bash
sluice kb list                 # id, chunks, url, title
sluice kb list --limit 20 --offset 20
sluice kb stats                # documents, chunks, chars
sluice kb show <id-or-url>     # full stored Markdown
sluice kb delete <id-or-url>   # remove a document and its chunks
sluice kb clear --yes          # remove everything (refuses without --yes)
```

`kb show` and `kb delete` accept either the 16-character document id or the
document's URL. `kb clear` requires `--yes`; without it the CLI exits with code 2
rather than silently deleting data.

Storage helpers on `app.storage`: `kb_list(limit=100, offset=0)`,
`kb_get_document(identifier)`, `kb_delete(identifier)` (returns the number of
documents removed), `kb_clear()` (returns removed count) and `kb_stats()`.
`kb_stats()` keeps its existing shape (`documents`, `chunks`, `chars`,
`chunk_chars`); token counts live on individual chunks and hits.

REST equivalents: `GET /v1/kb/documents`, `GET /v1/kb/documents/{id}`,
`DELETE /v1/kb/documents/{id}`, `GET /v1/kb/stats` (see
[rest-api.md](rest-api.md)).

## Practical notes

- **Updating pages.** Re-run `kb index` or crawl with `--index`; re-indexing a
  URL replaces its chunks. There is no incremental diffing beyond that.
- **Duplicate content at different URLs** is stored as separate documents.
- **Search is lexical.** BM25 matches words (with SQLite's Unicode tokenizer),
  not meanings. Include likely synonyms in your query or chunk text.
- **Chinese/Japanese/Thai** text is tokenised by SQLite's default tokenizer on
  whitespace/punctuation, which can produce long tokens. For those languages,
  prefer semantic retrieval or pre-segment text before indexing.
- **Size.** The database grows with indexed Markdown, crawl job results and the
  HTTP cache. `sluice cache clear` drops cached responses;
  `sluice kb clear --yes` resets the knowledge base; `sluice jobs` records can be
  deleted individually.
- **Concurrency.** SQLite WAL allows a crawl indexing in worker threads while
  you search; a single `Sluice` instance is thread-safe for separate requests
  via the REST server, but avoid closing it while background jobs run.
