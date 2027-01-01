#!/usr/bin/env python3
"""Reproducible, offline micro-benchmark for Sluice's core pipeline.

The script generates a synthetic documentation site, serves it from a local
``ThreadingHTTPServer`` on an ephemeral port, and measures:

1. scrape throughput (fetch + parse + main-content extraction + Markdown),
2. crawl throughput (concurrent breadth-first crawl of the fixture site),
3. knowledge-base indexing time and BM25 query latency,
4. site-map latency.

No network access is required, so numbers are comparable across machines.

Usage::

    python examples/benchmark.py
    python examples/benchmark.py --pages 100 --json
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import random
import statistics
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from sluice import Sluice, __version__  # noqa: E402

TOPICS = [
    "storage engines",
    "distributed queues",
    "HTTP caching",
    "incremental indexing",
    "rank fusion",
    "crawler politeness",
    "text normalisation",
    "chunking strategies",
    "structured extraction",
    "search relevance",
    "web accessibility",
    "content sanitisation",
    "retry budgets",
    "rate limiting",
    "vector databases",
    "binary formats",
    "streaming parsers",
    "unicode handling",
    "schema validation",
    "observability",
]

VERBS = [
    "design", "measure", "simplify", "instrument", "benchmark", "audit",
    "refactor", "document", "profile", "harden", "trace", "validate",
]

NOUNS = [
    "pipeline", "index", "checkpoint", "parser", "scheduler", "manifest",
    "cache", "ledger", "journal", "snapshot", "tokenizer", "selector",
]

ADJECTIVES = [
    "incremental", "deterministic", "resilient", "bounded", "streaming",
    "idempotent", "local-first", "zero-copy", "back-pressure-aware", "typed",
]


def _sentence(rng: random.Random) -> str:
    parts = [
        f"{rng.choice(ADJECTIVES).capitalize()} {rng.choice(NOUNS)}s",
        f"{rng.choice(VERBS)} the {rng.choice(TOPICS)}",
        f"before the {rng.choice(NOUNS)} {rng.choice(VERBS)}s each {rng.choice(NOUNS)}",
        f"while {rng.choice(ADJECTIVES)} {rng.choice(TOPICS)} stay {rng.choice(ADJECTIVES)}",
    ]
    rng.shuffle(parts)
    return " ".join(parts) + "."


def make_article(index: int, page_count: int, rng: random.Random) -> str:
    """Return a realistic ~4-6 KB HTML article with navigation and footer noise."""
    topic = TOPICS[index % len(TOPICS)]
    title = f"{topic.title()} — Field Notes {index + 1}"
    paragraphs = []
    for section in range(4):
        heading = f"{topic.title()} in practice {section + 1}"
        body = " ".join(_sentence(rng) for _ in range(rng.randint(9, 14)))
        paragraphs.append(
            f"<h2>{heading}</h2>\n<p>{body}</p>\n"
            f"<p>{' '.join(_sentence(rng) for _ in range(rng.randint(5, 8)))}</p>"
        )
    code = (
        "<pre><code class=\"language-python\">def process(batch):\n"
        "    for item in batch:\n"
        "        yield normalise(item)\n</code></pre>"
    )
    rows = "".join(
        f"<tr><td>{rng.choice(ADJECTIVES)}</td><td>{rng.randint(1, 999)}</td>"
        f"<td>{rng.choice(TOPICS)}</td></tr>"
        for _ in range(5)
    )
    table = (
        "<table><thead><tr><th>Strategy</th><th>Score</th><th>Notes</th></tr></thead>"
        f"<tbody>{rows}</tbody></table>"
    )
    items = "".join(f"<li>{_sentence(rng)}</li>\n" for _ in range(6))
    related = "".join(
        f'<li><a href="/page/{(index + step) % page_count}">Related {step}</a></li>' for step in range(1, 4)
    )
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{title}</title>
<meta name="description" content="Field notes about {topic}.">
<meta name="author" content="Sluice Bench">
<meta property="og:title" content="{title}">
<meta property="og:site_name" content="Sluice Bench">
<link rel="canonical" href="/page/{index}">
<script type="application/ld+json">{{"@context":"https://schema.org","@type":"Article","headline":"{title}","author":{{"@type":"Person","name":"Sluice Bench"}}}}</script>
</head>
<body>
<header class="site-header"><nav><a href="/">Home</a> <a href="/page/0">First</a> <a href="/about">About</a></nav></header>
<main>
<article>
<h1>{title}</h1>
<p class="byline">By Sluice Bench</p>
{''.join(paragraphs)}
{code}
{table}
<h2>Checklist</h2>
<ul>
{items}</ul>
<h2>Related reading</h2>
<ul>{related}</ul>
</article>
</main>
<aside class="sidebar"><p>Sidebar noise that should never reach the output.</p></aside>
<footer><p>Copyright Sluice Bench — footer noise.</p></footer>
</body>
</html>
"""


def make_index(page_count: int) -> str:
    links = "".join(f'<li><a href="/page/{i}">Field Notes {i + 1}</a></li>' for i in range(page_count))
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Sluice Bench — Index</title></head>
<body><nav><a href="/">Home</a></nav>
<main><h1>Sluice Bench</h1><p>A synthetic documentation site for reproducible benchmarks.</p>
<ul>{links}</ul></main>
<footer><p>Footer</p></footer></body></html>
"""


class _BenchmarkHandler(BaseHTTPRequestHandler):
    pages: dict[str, bytes] = {}
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path == "/robots.txt":
            body = b"User-agent: *\nAllow: /\n"
            content_type = "text/plain; charset=utf-8"
        elif path in self.pages:
            body = self.pages[path]
            content_type = "text/html; charset=utf-8"
        else:
            body = b"not found"
            self.send_response(404)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)


class _BenchmarkServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    position = (len(ordered) - 1) * pct / 100.0
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    weight = position - lower
    return ordered[lower] * (1 - weight) + ordered[upper] * weight


def _summary(values: list[float]) -> dict[str, float]:
    return {
        "mean_ms": round(statistics.fmean(values), 3) if values else 0.0,
        "p50_ms": round(_percentile(values, 50), 3),
        "p95_ms": round(_percentile(values, 95), 3),
        "max_ms": round(max(values), 3) if values else 0.0,
    }


def run_benchmark(page_count: int, query_count: int, concurrency: int, seed: int) -> dict[str, Any]:
    rng = random.Random(seed)
    _BenchmarkHandler.pages = {
        "/": make_index(page_count).encode("utf-8"),
        **{
            f"/page/{i}": make_article(i, page_count, rng).encode("utf-8")
            for i in range(page_count)
        },
    }
    server = _BenchmarkServer(("127.0.0.1", 0), _BenchmarkHandler)
    base = f"http://127.0.0.1:{server.server_address[1]}"
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
    thread.start()
    results: dict[str, Any] = {
        "meta": {
            "sluice": __version__,
            "python": platform.python_version(),
            "platform": platform.platform(),
            "cpu_count": os.cpu_count(),
            "pages": page_count,
            "queries": query_count,
            "concurrency": concurrency,
            "seed": seed,
            "corpus_mb": round(sum(len(body) for body in _BenchmarkHandler.pages.values()) / 1e6, 2),
        }
    }
    try:
        with tempfile.TemporaryDirectory(prefix="sluice-bench-") as tmp:
            home = Path(tmp)
            with Sluice(home=home / "scrape", env={}, cache=False, retries=0) as app:
                # Warm-up: import/JIT-free code paths, TLS-free sockets, SQLite pages.
                for i in range(min(3, page_count)):
                    app.scrape(f"{base}/page/{i}")
                timings: list[float] = []
                chars = 0
                documents = []
                for i in range(page_count):
                    started = time.perf_counter()
                    document = app.scrape(f"{base}/page/{i}")
                    timings.append((time.perf_counter() - started) * 1000.0)
                    chars += len(document.markdown)
                    documents.append(document)
                total_s = sum(timings) / 1000.0
                results["scrape"] = {
                    **_summary(timings),
                    "pages_per_second": round(page_count / total_s, 1) if total_s else 0.0,
                    "markdown_kb": round(chars / 1024, 1),
                    "kb_per_second": round(chars / 1024 / total_s, 1) if total_s else 0.0,
                }

            with Sluice(home=home / "map", env={}, cache=False, retries=0) as app:
                started = time.perf_counter()
                entries = app.map(f"{base}/", use_sitemap=False)
                elapsed = (time.perf_counter() - started) * 1000.0
                results["map"] = {
                    "urls": len(entries),
                    "elapsed_ms": round(elapsed, 2),
                }

            with Sluice(home=home / "crawl", env={}, cache=False, retries=0) as app:
                started = time.perf_counter()
                crawl = app.crawl(
                    f"{base}/",
                    max_pages=page_count + 1,
                    max_depth=1,
                    concurrency=concurrency,
                    respect_robots=True,
                )
                elapsed = (time.perf_counter() - started) * 1000.0
                results["crawl"] = {
                    "pages": crawl.completed,
                    "failed": crawl.failed,
                    "concurrency": concurrency,
                    "elapsed_ms": round(elapsed, 1),
                    "pages_per_second": round(crawl.completed / (elapsed / 1000.0), 1) if elapsed else 0.0,
                }

            with Sluice(home=home / "kb", env={}, cache=False, retries=0) as app:
                started = time.perf_counter()
                chunks = 0
                for document in documents:
                    indexed = app.index_document(document, max_chars=1200, overlap=150)
                    chunks += indexed.chunks
                index_ms = (time.perf_counter() - started) * 1000.0

                queries = []
                for i in range(query_count):
                    topic = TOPICS[(i * 7) % len(TOPICS)]
                    noun = NOUNS[(i * 5) % len(NOUNS)]
                    verb = VERBS[(i * 3) % len(VERBS)]
                    queries.append(f"{verb} {topic} {noun}")
                query_timings: list[float] = []
                hit_counts: list[int] = []
                for query in queries:
                    started = time.perf_counter()
                    hits = app.kb_search(query, limit=5)
                    query_timings.append((time.perf_counter() - started) * 1000.0)
                    hit_counts.append(len(hits))
                results["kb"] = {
                    "documents": page_count,
                    "chunks": chunks,
                    "index_ms": round(index_ms, 1),
                    "index_chunks_per_second": round(chunks / (index_ms / 1000.0), 1) if index_ms else 0.0,
                    "query": _summary(query_timings),
                    "queries_per_second": round(query_count / (sum(query_timings) / 1000.0), 1)
                    if query_timings
                    else 0.0,
                    "avg_hits": round(statistics.fmean(hit_counts), 2) if hit_counts else 0.0,
                }
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
    return results


def _format_markdown(results: dict[str, Any]) -> str:
    meta = results["meta"]
    scrape = results["scrape"]
    crawl = results["crawl"]
    kb = results["kb"]
    mapping = results["map"]
    lines = [
        f"Sluice {meta['sluice']} | Python {meta['python']} | {meta['platform']}",
        f"Corpus: {meta['pages']} synthetic HTML pages ({meta['corpus_mb']} MB raw)",
        "",
        "| Stage | Result | Latency |",
        "| --- | --- | --- |",
        (
            f"| Scrape (sequential) | {scrape['pages_per_second']} pages/s; "
            f"{scrape['kb_per_second']} KB Markdown/s | mean {scrape['mean_ms']} ms; "
            f"p50 {scrape['p50_ms']} ms; p95 {scrape['p95_ms']} ms per page |"
        ),
        (
            f"| Crawl ({crawl['concurrency']} workers, robots on) | {crawl['pages']} pages in "
            f"{crawl['elapsed_ms']} ms; {crawl['pages_per_second']} pages/s | "
            f"{round(crawl['elapsed_ms'] / max(crawl['pages'], 1), 2)} ms/page wall |"
        ),
        (
            f"| Map (links only) | {mapping['urls']} URLs | {mapping['elapsed_ms']} ms |"
        ),
        (
            f"| KB index | {kb['chunks']} chunks from {kb['documents']} docs; "
            f"{kb['index_chunks_per_second']} chunks/s | {kb['index_ms']} ms total |"
        ),
        (
            f"| KB BM25 query | {kb['queries_per_second']} queries/s; avg {kb['avg_hits']} hits | "
            f"mean {kb['query']['mean_ms']} ms; p50 {kb['query']['p50_ms']} ms; "
            f"p95 {kb['query']['p95_ms']} ms |"
        ),
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else "")
    parser.add_argument("--pages", type=int, default=60, help="Number of synthetic pages (default 60)")
    parser.add_argument("--queries", type=int, default=50, help="Number of KB queries (default 50)")
    parser.add_argument("--concurrency", type=int, default=8, help="Crawl workers (default 8)")
    parser.add_argument("--seed", type=int, default=7, help="Corpus RNG seed (default 7)")
    parser.add_argument("--json", action="store_true", help="Print raw JSON instead of a table")
    args = parser.parse_args(argv)
    if args.pages < 3:
        parser.error("--pages must be at least 3")
    if args.queries < 1:
        parser.error("--queries must be at least 1")
    if args.concurrency < 1:
        parser.error("--concurrency must be at least 1")
    results = run_benchmark(args.pages, args.queries, args.concurrency, args.seed)
    print(json.dumps(results, indent=2) if args.json else _format_markdown(results))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
