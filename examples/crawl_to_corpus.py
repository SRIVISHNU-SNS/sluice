#!/usr/bin/env python3
"""Crawl a documentation site into a local searchable corpus (Markdown + BM25 KB).

Everything is stored under ``--home`` (default ``./sluice-corpus``) so the corpus
survives between runs::

    python examples/crawl_to_corpus.py https://docs.python.org/3/tutorial/ --max-pages 25
    python examples/crawl_to_corpus.py https://docs.python.org/3/tutorial/ \\
        --query "virtual environments" --query "exception handling"

Re-running against the same ``--home`` updates pages in place: document ids are
derived from URLs, so re-indexed pages replace their previous chunks.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from sluice import Sluice  # noqa: E402
from sluice.models import CrawlResult  # noqa: E402


def print_progress(result: CrawlResult, page, error) -> None:
    if error is not None:
        print(f"  ! {error.code}: {error.url}", file=sys.stderr)
    elif page is not None:
        title = page.document.metadata.title or page.url
        print(f"  [{result.completed:>3}] {title}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Crawl a site into Markdown files and a local BM25 knowledge base.")
    parser.add_argument("url", help="Start URL of the site to crawl")
    parser.add_argument("--home", default="sluice-corpus", help="State directory for the corpus (default ./sluice-corpus)")
    parser.add_argument("--output", help="Also write per-page Markdown and index.json into this directory")
    parser.add_argument("--max-pages", type=int, default=25, help="Maximum pages to crawl (default 25)")
    parser.add_argument("--max-depth", type=int, default=2, help="Maximum link depth (default 2)")
    parser.add_argument("--include", action="append", default=[], metavar="REGEX", help="Only crawl matching paths")
    parser.add_argument("--exclude", action="append", default=[], metavar="REGEX", help="Skip matching paths")
    parser.add_argument("--query", "-q", action="append", default=[], help="Search the corpus after crawling (repeatable)")
    parser.add_argument("--limit", type=int, default=5, help="Hits per query (default 5)")
    args = parser.parse_args(argv)

    home = Path(args.home).expanduser().resolve()
    home.mkdir(parents=True, exist_ok=True)
    with Sluice(home=home, env={}, cache=True) as app:
        print(f"crawling {args.url} (max {args.max_pages} pages, depth {args.max_depth}) ...", file=sys.stderr)
        result = app.crawl(
            args.url,
            max_pages=args.max_pages,
            max_depth=args.max_depth,
            include_paths=args.include,
            exclude_paths=args.exclude,
            on_progress=print_progress,
            index=True,
        )
        print(
            f"done: {result.completed} pages indexed, {result.failed} failed, "
            f"{result.duration_ms:.0f} ms -> {home / 'sluice.db'}",
            file=sys.stderr,
        )

        if args.output:
            out_dir = Path(args.output).expanduser()
            out_dir.mkdir(parents=True, exist_ok=True)
            for index, page in enumerate(result.pages, start=1):
                name = f"{index:04d}.md"
                (out_dir / name).write_text(page.document.markdown, encoding="utf-8")
            print(f"wrote {result.completed} Markdown files to {out_dir}", file=sys.stderr)

        stats = app.storage.kb_stats()
        print(f"knowledge base: {stats['documents']} documents, {stats['chunks']} chunks")
        for query in args.query:
            hits = app.kb_search(query, limit=args.limit)
            print(f"\n=== {query} ({len(hits)} hits) ===")
            for rank, hit in enumerate(hits, start=1):
                heading = " > ".join(hit.heading_path) or hit.title or "Untitled"
                print(f"{rank:>2}. [{hit.score:.4f}] {heading}")
                print(f"    {hit.url}")
                print(f"    {hit.snippet}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
