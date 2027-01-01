<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="../assets/brand/sluice-fullmark-reverse.svg">
    <img src="../assets/brand/sluice-fullmark.svg" alt="Sluice" width="190">
  </picture>
</p>

# Benchmarks

Sluice ships a reproducible, offline micro-benchmark so you can measure the
engine on your own hardware. The script generates a synthetic documentation site,
serves it from a loopback `ThreadingHTTPServer` on an ephemeral port, and times
the four stages that matter in practice: scrape, crawl, map, and knowledge-base
index + query.

```bash
python examples/benchmark.py
python examples/benchmark.py --pages 200 --queries 100 --concurrency 8 --json
```

| Flag | Default | Meaning |
| --- | --- | --- |
| `--pages N` | 60 | Synthetic pages to generate (≥ 3) |
| `--queries N` | 50 | Knowledge-base queries to time (≥ 1) |
| `--concurrency N` | 8 | Crawl worker threads (≥ 1) |
| `--seed N` | 7 | Corpus RNG seed |
| `--json` | off | Print the raw JSON result instead of the table |

The script needs no network and no dependencies beyond the standard library. It
imports `sluice` from `src/` when run from a checkout, or from the installed
package.

## Method

- **Corpus** — 60 synthetic HTML field-note articles generated from a fixed seed
  (0.8 MB raw HTML). Each page has ~4 sections with 2 paragraphs each, a code
  block, a 5-row table, a checklist, related links, plus navigation header,
  sidebar and footer noise that the readability pass should remove.
- **Scrape** — sequential `app.scrape()` calls over the 60 article pages after
  three warm-up scrapes. One scrape includes loopback HTTP request, HTML
  parsing, readability, Markdown rendering, metadata extraction and chunk-free
  document construction. HTTP overhead and server response generation are
  included in every page's latency.
- **Crawl** — `app.crawl()` from the index page with
  `max_pages = pages + 1` (index + 60 articles), `max_depth = 1`,
  `concurrency = 8`, `respect_robots = True`. The fixture serves a permissive
  `robots.txt`. Result: 61 pages (the 60 articles plus the index).
- **Map** — `app.map(..., use_sitemap=False)` over the index page's links.
- **KB index** — index the 60 scraped documents already in memory with
  `max_chars=1200, overlap=150`, measuring total time and chunks per second
  (including chunking, FTS5 inserts and SQLite commits).
- **KB query** — 50 generated natural-language queries (`verb topic noun`)
  timed individually against the populated knowledge base with `limit=5`.
  Reported: queries per second, average hits, mean/median/p95 latency.
- **Environment** — no HTTP cache, `retries=0`, a fresh temporary state directory
  per stage.

## Results

Measured on **Windows 11** (Windows-11-10.0.26300-SP0), **Python 3.14.7**,
**12 logical CPUs**, with Sluice **0.1.0**:

| Stage | Result | Latency |
| --- | --- | --- |
| Scrape (sequential) | 59.9 pages/s; 703.6 KB Markdown/s | mean 16.693 ms; p50 14.173 ms; p95 29.143 ms per page |
| Crawl (8 workers, robots on) | 61 pages in 905.6 ms; 67.4 pages/s | 14.85 ms/page wall |
| Map (links only) | 61 URLs | 27.84 ms |
| KB index | 933 chunks from 60 docs; 4999.5 chunks/s | 186.6 ms total |
| KB BM25 query | 260.4 queries/s; avg 5.0 hits | mean 3.841 ms; p50 3.674 ms; p95 5.258 ms |

Raw JSON from the same run also records max per-page latency (scrape) and the
corpus metadata:

```json
{
  "meta": {
    "sluice": "0.1.0",
    "python": "3.14.7",
    "platform": "Windows-11-10.0.26300-SP0",
    "cpu_count": 12,
    "pages": 60,
    "queries": 50,
    "concurrency": 8,
    "seed": 7,
    "corpus_mb": 0.8
  }
}
```

### Interpretations

- Scrape throughput is dominated by the pure-Python HTML parser, readability
  scoring and Markdown rendering; the loopback server adds only a fraction of a
  millisecond. On this machine a typical ~13 KB page costs roughly 15 ms end to
  end in a single thread.
- The crawler with 8 workers reaches about 67 pages/s wall-clock. With a 61-page
  corpus, start-up, robots fetch and scheduling are a noticeable part of the
  ~0.9 s total; larger `--pages` runs amortise that and show more of the
  concurrency benefit.
- Knowledge-base queries take ~3.8 ms at the 95th percentile for a
  933-chunk corpus, including SQLite FTS5 candidate selection, BM25 ranking and
  snippet generation.
- These are **local, synthetic** numbers. They show the engine is fast enough to
  be interactive on a laptop; they are not a claim about scraping real-world
  sites over the internet, where DNS, TLS, server latency and rate limits
  dominate.

## Reproducibility and variance

Run-to-run variation on the same machine is typically 10–25% because the timings
include loopback sockets, thread scheduling, Python GC and SQLite I/O. Across a
handful of runs of `python examples/benchmark.py` on the machine above we
observed:

| Metric | Observed range |
| --- | --- |
| Scrape throughput | 59.9 – 71.0 pages/s |
| Scrape latency (p50 / p95) | 11.4 – 14.2 ms / 27.2 – 31.3 ms |
| Crawl throughput (8 workers) | 65.7 – 73.1 pages/s |
| Map (links only) | 15.0 – 64.8 ms |
| KB index | 4021 – 5000 chunks/s |
| KB query mean (p50 / p95) | 3.67 – 3.84 ms (3.53 – 3.67 ms / 4.56 – 5.26 ms) |

The table in [Results](#results) and the JSON sample are from the same single
run so the numbers are internally consistent. Run the script yourself for a
complete dataset on your hardware.

To make comparisons meaningful:

- use the same `--pages`, `--seed` and `--concurrency`;
- close other applications, especially anything using the CPU or running a
  SQLite-heavy workload;
- run the script a few times and compare medians rather than single runs;
- report the Python version, OS and CPU count from the header line alongside
  your numbers.

## Comparing against other tools

We deliberately do not publish head-to-head tables against hosted scraping APIs
or other open-source engines here. Different tools target different trade-offs
(hosted browser rendering, proxy networks, language runtimes), and a synthetic
loopback benchmark would misrepresent those. If you need a comparison for your
use case, measure both tools against **your** target sites and include
robots-politeness, retries, cache state and rendering requirements in the
method.

What the benchmark does demonstrate is that Sluice's core pipeline is
dependency-free and fast enough for interactive use: tens of pages per second
per process and millisecond-scale local retrieval.
