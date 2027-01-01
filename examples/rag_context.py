#!/usr/bin/env python3
"""Turn live web pages into a ranked, citation-ready context block for an LLM.

This is the "RAG in one file" example: scrape the pages you care about, index
them into Sluice's local BM25 knowledge base, ask questions, and print the best
chunks together with their source URLs. Nothing leaves your machine.

Usage::

    python examples/rag_context.py https://docs.python.org/3/library/sqlite3.html \\
        --query "how do I open a connection" --query "transactions"

    python examples/rag_context.py https://example.com --query "overview" --json
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from sluice import Sluice  # noqa: E402
from sluice.errors import SluiceError  # noqa: E402


def build_context(queries: list[str], urls: list[str], *, limit: int, max_chars: int, json_output: bool) -> int:
    with tempfile.TemporaryDirectory(prefix="sluice-rag-") as tmp:
        with Sluice(home=Path(tmp) / "home", env={}, cache=False) as app:
            indexed = 0
            for url in urls:
                try:
                    result = app.index_url(url, max_chars=max_chars, overlap=200)
                except SluiceError as exc:
                    print(f"skip {url}: [{exc.code}] {exc.message}", file=sys.stderr)
                    continue
                indexed += 1
                print(f"indexed {result.url} -> {result.chunks} chunks ({result.chars} chars)", file=sys.stderr)
            if not indexed:
                print("Nothing could be indexed.", file=sys.stderr)
                return 1

            answers: list[dict[str, object]] = []
            for query in queries:
                hits = app.kb_search(query, limit=limit)
                answers.append(
                    {
                        "query": query,
                        "hits": [
                            {
                                "rank": rank,
                                "score": round(hit.score, 4),
                                "url": hit.url,
                                "title": hit.title,
                                "heading_path": hit.heading_path,
                                "snippet": hit.snippet,
                                "text": hit.text,
                            }
                            for rank, hit in enumerate(hits, start=1)
                        ],
                    }
                )

    if json_output:
        print(json.dumps({"queries": answers}, indent=2, ensure_ascii=False))
        return 0

    for answer in answers:
        print(f"\n=== Query: {answer['query']} ===")
        hits = answer["hits"]
        if not hits:
            print("(no matching chunks)")
            continue
        # A compact prompt block an LLM can cite directly.
        for hit in hits:
            heading = " > ".join(hit["heading_path"]) or hit["title"] or "Untitled"
            print(f"\n[{hit['rank']}] {heading} (score {hit['score']})")
            print(f"Source: {hit['url']}")
            print(hit["text"])
    print("\n--- Copy the blocks above into your model's context ---")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Scrape pages, index locally, and print LLM-ready context.")
    parser.add_argument("urls", nargs="+", help="One or more http(s) URLs to scrape and index")
    parser.add_argument(
        "--query",
        "-q",
        action="append",
        dest="queries",
        help="Question to answer from the indexed pages (repeatable; default: 'overview')",
    )
    parser.add_argument("--limit", type=int, default=4, help="Chunks per query (default 4)")
    parser.add_argument("--max-chars", type=int, default=1400, help="Maximum characters per chunk (default 1400)")
    parser.add_argument("--json", action="store_true", help="Emit JSON instead of a readable context block")
    args = parser.parse_args(argv)
    if args.limit < 1:
        parser.error("--limit must be at least 1")
    if args.max_chars < 100:
        parser.error("--max-chars must be at least 100")
    return build_context(
        args.queries or ["overview"],
        args.urls,
        limit=args.limit,
        max_chars=args.max_chars,
        json_output=args.json,
    )


if __name__ == "__main__":
    raise SystemExit(main())
