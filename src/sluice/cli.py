"""Command-line interface for Sluice.

Run ``sluice --help`` for the full command reference, or ``sluice <command>
--help`` for command-specific flags and examples.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .client import Sluice
from .config import Config, load_config
from .errors import ConfigError, NotFoundError, SluiceError
from .markdown import with_frontmatter
from .server import serve
from .version import __version__

PROG = "sluice"
DESCRIPTION = "Local-first web knowledge engine for AI agents: scrape, crawl, map, extract, search and a local BM25 knowledge base."
EPILOG = """\
examples:
  sluice scrape https://example.com
  sluice scrape https://example.com --json --include-html
  sluice scrape https://example.com --index
  sluice crawl https://docs.example.com --max-pages 25 --output ./site
  sluice map https://example.com
  sluice search "python 3.13 release notes" --limit 5 --json
  sluice extract https://example.com --schema ./schema.json
  sluice kb index https://example.com/docs
  sluice kb search "how do i install" --limit 5
  sluice serve --port 8765
  sluice mcp

environment:
  SLUICE_HOME, SLUICE_CONFIG, SLUICE_TIMEOUT, SLUICE_RETRIES, SLUICE_USER_AGENT,
  SLUICE_CACHE_TTL, SLUICE_RESPECT_ROBOTS, SLUICE_SEARCH_ENGINE, SLUICE_LLM_API_KEY,
  SLUICE_LLM_BASE_URL, SLUICE_LLM_MODEL, SLUICE_BRAVE_API_KEY, SLUICE_API_KEY,
  SLUICE_SERVER_HOST, SLUICE_SERVER_PORT, SLUICE_ESCALATION_MODE, SLUICE_MAX_ESCALATIONS,
  SLUICE_ESCALATION_MEMORY, SLUICE_ESCALATION_MEMORY_TTL, SLUICE_BROWSER_COMMAND,
  SLUICE_BROWSER_TIMEOUT, SLUICE_BROWSER_WAIT_MS, SLUICE_CLOUD_ENDPOINT,
  SLUICE_CLOUD_API_KEY, SLUICE_CLOUD_TIMEOUT
"""


class UsageError(Exception):
    """Invalid command-line usage detected after argparse."""


# ---------------------------------------------------------------------------
# Shared argument helpers
# ---------------------------------------------------------------------------


def _common_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="Emit machine-readable JSON")
    common.add_argument("--home", metavar="DIR", default=argparse.SUPPRESS, help="Sluice state directory (default ~/.sluice)")
    common.add_argument("--config", metavar="FILE", default=argparse.SUPPRESS, help="Path to sluice.toml")
    common.add_argument("--timeout", type=float, metavar="SECONDS", default=argparse.SUPPRESS, help="HTTP timeout per request")
    common.add_argument("--retries", type=int, metavar="N", default=argparse.SUPPRESS, help="HTTP retries for transient failures")
    common.add_argument("--user-agent", metavar="UA", default=argparse.SUPPRESS, help="User-Agent header to send")
    common.add_argument("--no-cache", action="store_true", default=argparse.SUPPRESS, help="Bypass and do not populate the HTTP cache")
    common.add_argument("--cache-ttl", type=float, metavar="SECONDS", default=argparse.SUPPRESS, help="Override HTTP cache TTL")
    common.add_argument("-q", "--quiet", action="store_true", default=argparse.SUPPRESS, help="Suppress progress output on stderr")
    common.add_argument("-v", "--verbose", action="store_true", default=argparse.SUPPRESS, help="Verbose diagnostics (request logging for serve)")
    return common


def _add_escalation_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--escalate",
        choices=("auto", "never", "browser", "cloud"),
        default=None,
        help="Adaptive escalation mode: auto (default), never, browser or cloud",
    )
    parser.add_argument(
        "--max-escalations",
        type=int,
        default=None,
        metavar="N",
        help="Maximum escalation renderer calls per run (default from config)",
    )


def _add_max_tokens_flag(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--max-tokens",
        type=int,
        default=None,
        metavar="N",
        help="Truncate Markdown and text to approximately N tokens (sluice-token-v1)",
    )


def _flag(args: argparse.Namespace, name: str, default: Any = None) -> Any:
    return getattr(args, name, default)


def _is_set(args: argparse.Namespace, name: str) -> bool:
    return name in vars(args)


def _add_kb_parser(subparsers: Any, common: argparse.ArgumentParser) -> None:
    kb = subparsers.add_parser(
        "kb",
        parents=[common],
        help="Local BM25 knowledge base",
        description="Index web pages or Markdown files locally and search them with BM25 ranking (SQLite FTS5, no server or API key needed).",
        epilog="""\
examples:
  sluice kb index https://example.com/docs
  sluice kb index notes.md README.md
  sluice kb search "installation instructions" --limit 5
  sluice kb list
  sluice kb show https://example.com/docs
  sluice kb delete https://example.com/docs
  sluice kb clear --yes
""",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    kb.set_defaults(_needs_app=True)
    kb_sub = kb.add_subparsers(dest="kb_command", metavar="COMMAND")
    kb_sub.required = True

    index = kb_sub.add_parser("index", parents=[common], help="Index URLs and/or local Markdown files")
    index.add_argument("urls", nargs="*", metavar="URL", help="URLs to scrape and index")
    index.add_argument("--file", action="append", default=[], metavar="PATH", help="Local Markdown/text file to index (repeatable)")
    index.add_argument("--full", action="store_true", help="Index the whole page instead of the main content")
    index.add_argument("--respect-robots", action="store_true", help="Honor robots.txt when scraping")
    index.add_argument("--max-chars", type=int, default=1800, metavar="N", help="Maximum characters per chunk (default 1800)")
    index.add_argument("--overlap", type=int, default=200, metavar="N", help="Chunk overlap in characters (default 200)")
    _add_escalation_flags(index)
    index.set_defaults(_handler="kb_index")

    search = kb_sub.add_parser("search", parents=[common], help="Search the local knowledge base")
    search.add_argument("query", nargs="+", metavar="QUERY", help="Search query")
    search.add_argument("--limit", "-n", type=int, default=8, metavar="N", help="Maximum hits (default 8)")
    search.add_argument("--url-filter", metavar="PREFIX", help="Only return chunks whose URL starts with this prefix")
    search.set_defaults(_handler="kb_search")

    listing = kb_sub.add_parser("list", parents=[common], help="List indexed documents")
    listing.add_argument("--limit", type=int, default=100, metavar="N")
    listing.add_argument("--offset", type=int, default=0, metavar="N")
    listing.set_defaults(_handler="kb_list")

    stats = kb_sub.add_parser("stats", parents=[common], help="Show knowledge-base statistics")
    stats.set_defaults(_handler="kb_stats")

    show = kb_sub.add_parser("show", parents=[common], help="Show one indexed document as Markdown")
    show.add_argument("identifier", metavar="ID_OR_URL")
    show.set_defaults(_handler="kb_show")

    delete = kb_sub.add_parser("delete", parents=[common], help="Delete an indexed document")
    delete.add_argument("identifier", metavar="ID_OR_URL")
    delete.set_defaults(_handler="kb_delete")

    clear = kb_sub.add_parser("clear", parents=[common], help="Remove every indexed document")
    clear.add_argument("--yes", action="store_true", help="Confirm deletion of all indexed documents")
    clear.set_defaults(_handler="kb_clear")


def _build_parser() -> argparse.ArgumentParser:
    common = _common_parser()
    parser = argparse.ArgumentParser(
        prog=PROG,
        description=DESCRIPTION,
        epilog=EPILOG,
        parents=[common],
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"{PROG} {__version__}")
    subparsers = parser.add_subparsers(dest="command", metavar="COMMAND", title="commands")

    # -- scrape ------------------------------------------------------------
    scrape = subparsers.add_parser(
        "scrape",
        parents=[common],
        help="Turn one URL into clean Markdown, text, links and metadata",
        description="Fetch a single URL and convert it into clean, LLM-friendly Markdown with rich metadata.",
        epilog="""\
examples:
  sluice scrape https://example.com
  sluice scrape example.com --json --include-html
  sluice scrape https://example.com --frontmatter --chunk --json
  sluice scrape https://example.com --index
  sluice scrape https://example.com --format links
""",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    scrape.add_argument("url", help="URL to scrape")
    scrape.add_argument("--format", choices=("markdown", "text", "links", "metadata", "json"), default="markdown", help="Output format (default markdown)")
    scrape.add_argument("--full", action="store_true", help="Convert the whole page instead of extracting main content")
    scrape.add_argument("--respect-robots", action="store_true", help="Refuse to fetch when robots.txt disallows the URL")
    scrape.add_argument("--include-html", action="store_true", help="Include the raw HTML in JSON output")
    scrape.add_argument("--frontmatter", action="store_true", help="Prepend YAML frontmatter to Markdown output")
    scrape.add_argument("--index", action="store_true", help="Also index the result into the local knowledge base")
    scrape.add_argument("--chunk", action="store_true", help="Attach heading-aware chunks (included in JSON output)")
    scrape.add_argument("--max-chars", type=int, default=1800, metavar="N", help="Maximum characters per chunk (default 1800)")
    scrape.add_argument("--overlap", type=int, default=200, metavar="N", help="Chunk overlap in characters (default 200)")
    scrape.add_argument("-o", "--output", metavar="FILE", help="Write output to a file instead of stdout")
    _add_max_tokens_flag(scrape)
    _add_escalation_flags(scrape)
    scrape.set_defaults(_handler="scrape", _needs_app=True)

    # -- crawl -------------------------------------------------------------
    crawl = subparsers.add_parser(
        "crawl",
        parents=[common],
        help="Crawl a site breadth-first and return clean Markdown for every page",
        description="Crawl a site breadth-first while respecting robots.txt. Prints a JSON result to stdout; use --output to also write Markdown files.",
        epilog="""\
examples:
  sluice crawl https://docs.example.com --max-pages 25
  sluice crawl https://docs.example.com --max-depth 1 --exclude "/blog/" --output ./site
  sluice crawl https://docs.example.com --sitemap --include "/docs/" --index
""",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    crawl.add_argument("url", help="Start URL")
    crawl.add_argument("--max-pages", type=int, default=None, metavar="N", help="Maximum pages to crawl (default 20)")
    crawl.add_argument("--max-depth", type=int, default=None, metavar="N", help="Maximum link depth (default 2)")
    crawl.add_argument("--concurrency", type=int, default=None, metavar="N", help="Concurrent requests (default 4)")
    crawl.add_argument("--delay", type=float, default=0.0, metavar="SECONDS", help="Minimum delay between requests to the same host")
    crawl.add_argument("--include", action="append", default=[], metavar="REGEX", help="Only crawl URLs matching this regex (repeatable)")
    crawl.add_argument("--exclude", action="append", default=[], metavar="REGEX", help="Skip URLs matching this regex (repeatable)")
    crawl.add_argument("--allow-subdomains", action="store_true", help="Follow links to subdomains of the start host")
    crawl.add_argument("--no-robots", action="store_true", help="Do not honor robots.txt (use responsibly)")
    crawl.add_argument("--sitemap", action="store_true", help="Seed the crawl from sitemap.xml")
    crawl.add_argument("--full", action="store_true", help="Convert whole pages instead of extracting main content")
    crawl.add_argument("--include-html", action="store_true", help="Include raw HTML for each page in JSON output")
    crawl.add_argument("--index", action="store_true", help="Index every crawled page into the local knowledge base")
    crawl.add_argument("--chunk", action="store_true", help="Attach heading-aware chunks to each page")
    crawl.add_argument("--max-chars", type=int, default=1800, metavar="N", help="Maximum characters per chunk (default 1800)")
    crawl.add_argument("--overlap", type=int, default=200, metavar="N", help="Chunk overlap in characters (default 200)")
    crawl.add_argument("--output", metavar="DIR", help="Write per-page Markdown files and index.json into DIR")
    _add_max_tokens_flag(crawl)
    _add_escalation_flags(crawl)
    crawl.set_defaults(_handler="crawl", _needs_app=True)

    # -- map ---------------------------------------------------------------
    site_map = subparsers.add_parser(
        "map",
        parents=[common],
        help="Discover URLs on a site from sitemaps and links",
        description="List URLs on a site quickly, without scraping page content. Prints one URL per line; use --json for entries with source and title.",
        epilog="""\
examples:
  sluice map https://example.com
  sluice map https://example.com --limit 500 --json
  sluice map https://example.com --search pricing --include "/products/"
  sluice map https://example.com --deep --no-sitemap
""",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    site_map.add_argument("url", help="Site URL")
    site_map.add_argument("--limit", type=int, default=100, metavar="N", help="Maximum URLs to return (default 100)")
    site_map.add_argument("--no-sitemap", action="store_true", help="Skip sitemap discovery and use links only")
    site_map.add_argument("--deep", action="store_true", help="Fetch pages to discover more links")
    site_map.add_argument("--search", metavar="QUERY", help="Only return URLs whose path/title match every term")
    site_map.add_argument("--include", action="append", default=[], metavar="REGEX", help="Only include URLs matching this regex (repeatable)")
    site_map.add_argument("--exclude", action="append", default=[], metavar="REGEX", help="Exclude URLs matching this regex (repeatable)")
    site_map.add_argument("--allow-subdomains", action="store_true", help="Include subdomains of the start host")
    site_map.add_argument("--no-robots", action="store_true", help="Do not honor robots.txt")
    site_map.add_argument("--max-fetch", type=int, default=None, metavar="N", help="Page fetch budget for --deep (default derived from --limit)")
    site_map.set_defaults(_handler="map", _needs_app=True)

    # -- extract -----------------------------------------------------------
    extract = subparsers.add_parser(
        "extract",
        parents=[common],
        help="Extract structured JSON from a page using a schema",
        description="Extract structured data using declarative CSS/JSON-LD rules (default, keyless) or an OpenAI-compatible LLM (--llm).",
        epilog="""\
examples:
  sluice extract https://example.com --schema ./schema.json
  sluice extract https://example.com --schema '{"title": "h1", "links": {"selector": "a", "type": "list", "attr": "href"}}'
  sluice extract https://example.com --schema ./schema.json --llm --model gpt-4o-mini --data-only
""",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    extract.add_argument("url", help="URL to extract from")
    extract.add_argument("--schema", required=True, metavar="JSON_OR_FILE", help="Schema as inline JSON or a path to a JSON file")
    extract.add_argument("--llm", action="store_true", help="Use an OpenAI-compatible LLM instead of CSS/JSON-LD rules")
    extract.add_argument("--model", metavar="MODEL", help="LLM model name (default from config)")
    extract.add_argument("--llm-key", metavar="KEY", help="LLM API key (default SLUICE_LLM_API_KEY)")
    extract.add_argument("--llm-base-url", metavar="URL", help="OpenAI-compatible base URL")
    extract.add_argument("--full", action="store_true", help="Extract from the whole page instead of main content (rule mode)")
    extract.add_argument("--respect-robots", action="store_true", help="Honor robots.txt")
    extract.add_argument("--data-only", action="store_true", help="Print only the extracted data object")
    _add_max_tokens_flag(extract)
    _add_escalation_flags(extract)
    extract.set_defaults(_handler="extract", _needs_app=True)

    # -- search ------------------------------------------------------------
    search = subparsers.add_parser(
        "search",
        parents=[common],
        help="Search the web (DuckDuckGo HTML by default, or Brave)",
        description="Search the web and optionally scrape every result into Markdown.",
        epilog="""\
examples:
  sluice search "python asyncio tutorial"
  sluice search "python asyncio tutorial" --limit 3 --json
  sluice search "firecrawl alternative" --scrape --json
  sluice search "site:docs.python.org typing" --engine brave
""",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    search.add_argument("query", help="Search query")
    search.add_argument("--limit", "-n", type=int, default=5, metavar="N", help="Number of results (default 5)")
    search.add_argument("--engine", choices=("ddg", "brave"), default=None, help="Search engine (default from config: ddg)")
    search.add_argument("--scrape", action="store_true", help="Scrape each result and include Markdown")
    search.add_argument("--full", action="store_true", help="With --scrape, convert whole pages instead of main content")
    search.add_argument("--respect-robots", action="store_true", help="With --scrape, honor robots.txt")
    _add_max_tokens_flag(search)
    _add_escalation_flags(search)
    search.set_defaults(_handler="search", _needs_app=True)

    # -- batch -------------------------------------------------------------
    batch = subparsers.add_parser(
        "batch",
        parents=[common],
        help="Scrape many URLs concurrently",
        description="Scrape many URLs concurrently and print a JSON result. Each item is either {success: true, data: ...} or {success: false, error: ...}.",
        epilog="""\
examples:
  sluice batch https://example.com https://example.org
  sluice batch --file urls.txt --concurrency 8 --json
  cat urls.txt | sluice batch --file - --output ./pages
""",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    batch.add_argument("urls", nargs="*", metavar="URL", help="URLs to scrape")
    batch.add_argument("--file", metavar="PATH", help="Read URLs from a file, one per line ('-' for stdin)")
    batch.add_argument("--concurrency", type=int, default=4, metavar="N", help="Concurrent requests (default 4)")
    batch.add_argument("--full", action="store_true", help="Convert whole pages instead of main content")
    batch.add_argument("--respect-robots", action="store_true", help="Honor robots.txt")
    batch.add_argument("--include-html", action="store_true", help="Include raw HTML in JSON output")
    batch.add_argument("--index", action="store_true", help="Index successful results into the knowledge base")
    batch.add_argument("--output", metavar="DIR", help="Write per-page Markdown files into DIR")
    _add_max_tokens_flag(batch)
    _add_escalation_flags(batch)
    batch.set_defaults(_handler="batch", _needs_app=True)

    # -- serve -------------------------------------------------------------
    serve_cmd = subparsers.add_parser(
        "serve",
        parents=[common],
        help="Run the REST API server",
        description="Start a threaded HTTP server exposing scrape, crawl, map, search, extract, batch and knowledge-base endpoints.",
    )
    serve_cmd.add_argument("--host", default=None, metavar="HOST", help="Bind address (default 127.0.0.1)")
    serve_cmd.add_argument("--port", type=int, default=None, metavar="PORT", help="Port (default 8765)")
    serve_cmd.add_argument("--api-key", default=None, metavar="KEY", help="Require this bearer token on /v1/* endpoints")
    serve_cmd.set_defaults(_handler="serve", _needs_app=True)

    # -- mcp ---------------------------------------------------------------
    mcp = subparsers.add_parser(
        "mcp",
        parents=[common],
        help="Run the Model Context Protocol server over stdio",
        description="Start the MCP stdio server so agents (Claude Desktop, Cursor, Codex, ...) can call Sluice tools and read indexed knowledge-base documents.",
    )
    mcp.set_defaults(_handler="mcp", _needs_app=True)

    # -- kb / jobs / cache / config / version --------------------------------
    _add_kb_parser(subparsers, common)

    jobs = subparsers.add_parser("jobs", parents=[common], help="Inspect crawl jobs")
    jobs.set_defaults(_needs_app=True)
    jobs_sub = jobs.add_subparsers(dest="jobs_command", metavar="COMMAND")
    jobs_sub.required = True
    jobs_list = jobs_sub.add_parser("list", parents=[common], help="List recent crawl jobs")
    jobs_list.add_argument("--limit", type=int, default=20, metavar="N")
    jobs_list.set_defaults(_handler="jobs_list")
    jobs_show = jobs_sub.add_parser("show", parents=[common], help="Show one crawl job as JSON")
    jobs_show.add_argument("job_id", metavar="ID")
    jobs_show.set_defaults(_handler="jobs_show")

    cache = subparsers.add_parser("cache", parents=[common], help="Inspect or clear the HTTP cache")
    cache.set_defaults(_needs_app=True)
    cache_sub = cache.add_subparsers(dest="cache_command", metavar="COMMAND")
    cache_sub.required = True
    cache_stats = cache_sub.add_parser("stats", parents=[common], help="Show HTTP cache statistics")
    cache_stats.set_defaults(_handler="cache_stats")
    cache_clear = cache_sub.add_parser("clear", parents=[common], help="Delete cached HTTP responses")
    cache_clear.add_argument("--expired", action="store_true", help="Only delete expired entries")
    cache_clear.set_defaults(_handler="cache_clear")

    config_cmd = subparsers.add_parser("config", parents=[common], help="Show effective configuration")
    config_cmd.set_defaults(_needs_app=False)
    config_sub = config_cmd.add_subparsers(dest="config_command", metavar="COMMAND")
    config_sub.required = True
    config_show = config_sub.add_parser("show", parents=[common], help="Print effective configuration as JSON (secrets masked)")
    config_show.set_defaults(_handler="config_show")

    version = subparsers.add_parser("version", parents=[common], help="Print the Sluice version")
    version.set_defaults(_handler="version", _needs_app=False)

    return parser


# ---------------------------------------------------------------------------
# Output helpers
# ---------------------------------------------------------------------------


def _write(text: str) -> None:
    sys.stdout.write(text)
    if not text.endswith("\n"):
        sys.stdout.write("\n")
    sys.stdout.flush()


def _emit_json(value: Any) -> None:
    _write(json.dumps(value, ensure_ascii=False, indent=2, default=str))


def _info(args: argparse.Namespace, text: str) -> None:
    if not _flag(args, "quiet", False):
        sys.stderr.write(text + "\n")
        sys.stderr.flush()


def _slugify(url: str) -> str:
    parts = urlsplit(url)
    raw = (parts.path or "/").strip("/") or "index"
    if parts.query:
        raw += "-" + parts.query
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", raw).strip("-")
    if len(slug) > 80:
        slug = slug[:80].rstrip("-")
    return slug or "index"


def _build_config(args: argparse.Namespace) -> Config:
    cfg = load_config(_flag(args, "config"))
    if _is_set(args, "home"):
        cfg.home = str(Path(args.home).expanduser())
    if _is_set(args, "timeout"):
        cfg.timeout = float(args.timeout)
    if _is_set(args, "retries"):
        cfg.retries = int(args.retries)
    if _is_set(args, "user_agent"):
        cfg.user_agent = str(args.user_agent)
    if _is_set(args, "cache_ttl"):
        cfg.cache_ttl = float(args.cache_ttl)
    if cfg.timeout <= 0:
        raise ConfigError("--timeout must be greater than zero")
    if cfg.retries < 0:
        raise ConfigError("--retries must be zero or greater")
    if cfg.cache_ttl < 0:
        raise ConfigError("--cache-ttl must be zero or greater")
    return cfg


@contextmanager
def _open_app(args: argparse.Namespace) -> Iterator[Sluice]:
    cfg = _build_config(args)
    app = Sluice(config=cfg, cache=not _flag(args, "no_cache", False))
    try:
        yield app
    finally:
        app.close()


# ---------------------------------------------------------------------------
# Command handlers
# ---------------------------------------------------------------------------


def _cmd_version(args: argparse.Namespace) -> int:
    _write(f"{PROG} {__version__}")
    return 0


def _cmd_config_show(args: argparse.Namespace) -> int:
    _emit_json(_build_config(args).to_public_dict())
    return 0


def _cmd_scrape(args: argparse.Namespace, app: Sluice) -> int:
    chunk = bool(args.chunk)
    doc = app.scrape(
        args.url,
        only_main=not args.full,
        respect_robots=args.respect_robots,
        include_html=args.include_html,
        cache=not _flag(args, "no_cache", False),
        cache_ttl=_flag(args, "cache_ttl"),
        index=args.index,
        chunk=chunk,
        max_chars=args.max_chars,
        overlap=args.overlap,
        escalate=args.escalate,
        max_escalations=args.max_escalations,
        max_tokens=args.max_tokens,
    )
    if not _flag(args, "quiet", False) and (doc.escalation.escalated or doc.escalation.tried):
        _info(
            args,
            f"escalation: tier={doc.escalation.tier} reason={doc.escalation.reason}",
        )
    fmt = "json" if _flag(args, "json", False) else args.format
    if fmt == "json":
        output = json.dumps(
            {
                "success": True,
                "data": doc.to_dict(include_html=args.include_html, include_chunks=True),
            },
            ensure_ascii=False,
            indent=2,
            default=str,
        )
    elif fmt == "text":
        output = doc.text
    elif fmt == "links":
        lines = []
        for link in doc.links:
            if link.text:
                lines.append(f"- [{link.text}]({link.url})")
            else:
                lines.append(f"- <{link.url}>")
        output = "\n".join(lines)
    elif fmt == "metadata":
        output = json.dumps(doc.metadata.to_dict(), ensure_ascii=False, indent=2, default=str)
    else:
        output = with_frontmatter(doc.markdown, doc.metadata.to_dict()) if args.frontmatter else doc.markdown
    if args.output:
        path = Path(args.output).expanduser()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(output + ("\n" if output and not output.endswith("\n") else ""), encoding="utf-8")
        _info(args, f"wrote {path}")
    else:
        _write(output)
    return 0


def _cmd_crawl(args: argparse.Namespace, app: Sluice) -> int:
    progress_quiet = bool(_flag(args, "quiet", False))

    def on_progress(result: Any, page: Any, error: Any) -> None:
        if progress_quiet:
            return
        seen = result.completed + result.failed
        if page is not None:
            sys.stderr.write(f"[{seen}] ok   {page.url}\n")
        elif error is not None:
            sys.stderr.write(f"[{seen}] FAIL {error.url}: {error.message}\n")
        else:  # pragma: no cover - defensive
            sys.stderr.write(f"[{seen}] ...\n")
        sys.stderr.flush()

    kwargs: dict[str, Any] = {
        "delay": args.delay,
        "include_paths": args.include,
        "exclude_paths": args.exclude,
        "allow_subdomains": args.allow_subdomains,
        "respect_robots": not args.no_robots,
        "use_sitemap": args.sitemap,
        "only_main": not args.full,
        "include_html": args.include_html,
        "cache": not _flag(args, "no_cache", False),
        "index": args.index,
        "chunk": args.chunk,
        "max_chars": args.max_chars,
        "overlap": args.overlap,
        "on_progress": on_progress,
        "escalate": args.escalate,
        "max_escalations": args.max_escalations,
        "max_tokens": args.max_tokens,
    }
    if args.max_pages is not None:
        kwargs["max_pages"] = args.max_pages
    if args.max_depth is not None:
        kwargs["max_depth"] = args.max_depth
    if args.concurrency is not None:
        kwargs["concurrency"] = args.concurrency
    if _is_set(args, "cache_ttl"):
        kwargs["cache_ttl"] = args.cache_ttl

    result = app.crawl(args.url, **kwargs)
    payload = result.to_dict(include_html=args.include_html, include_chunks=args.chunk)
    payload["success"] = True

    if args.output:
        out_dir = Path(args.output).expanduser()
        out_dir.mkdir(parents=True, exist_ok=True)
        files: list[dict[str, Any]] = []
        for position, page in enumerate(result.pages, start=1):
            filename = f"{position:04d}-{_slugify(page.url)}.md"
            meta = page.document.metadata.to_dict()
            meta["url"] = page.url
            meta["crawl_depth"] = page.depth
            body = with_frontmatter(page.document.markdown, meta)
            (out_dir / filename).write_text(body.rstrip() + "\n", encoding="utf-8")
            files.append({"url": page.url, "depth": page.depth, "file": filename})
        payload["files"] = files
        index_payload = dict(payload)
        (out_dir / "index.json").write_text(
            json.dumps(index_payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
        )
        _info(args, f"wrote {len(files)} page(s) and index.json to {out_dir}")

    if _flag(args, "json", False) or not args.output:
        _emit_json(payload)
    else:
        _write(f"crawled {result.completed} page(s), {result.failed} failed in {result.duration_ms:.0f} ms")
    return 0


def _cmd_map(args: argparse.Namespace, app: Sluice) -> int:
    entries = app.map(
        args.url,
        limit=args.limit,
        use_sitemap=not args.no_sitemap,
        deep=args.deep,
        search=args.search,
        include_paths=args.include,
        exclude_paths=args.exclude,
        respect_robots=not args.no_robots,
        allow_subdomains=args.allow_subdomains,
        max_fetch=args.max_fetch,
    )
    if _flag(args, "json", False):
        _emit_json({"success": True, "count": len(entries), "links": [entry.to_dict() for entry in entries]})
    else:
        for entry in entries:
            _write(entry.url)
    return 0


def _load_schema(raw: str) -> dict[str, Any]:
    text = raw.strip()
    if text.startswith("{"):
        try:
            parsed = json.loads(text)
        except ValueError as exc:
            raise UsageError(f"--schema is not valid JSON: {exc}") from exc
    else:
        path = Path(raw).expanduser()
        if not path.is_file():
            raise UsageError(f"--schema must be inline JSON or a path to an existing JSON file: {raw}")
        try:
            parsed = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise UsageError(f"Could not read schema file {path}: {exc}") from exc
    if not isinstance(parsed, dict) or not parsed:
        raise UsageError("--schema must describe a non-empty JSON object")
    return parsed


def _cmd_extract(args: argparse.Namespace, app: Sluice) -> int:
    schema = _load_schema(args.schema)
    result = app.extract(
        args.url,
        schema,
        use_llm=args.llm,
        only_main=not args.full,
        respect_robots=args.respect_robots,
        cache=not _flag(args, "no_cache", False),
        model=args.model,
        api_key=args.llm_key,
        llm_base_url=args.llm_base_url,
        escalate=args.escalate,
        max_escalations=args.max_escalations,
        max_tokens=args.max_tokens,
    )
    if args.data_only:
        _emit_json(result["data"])
    else:
        _emit_json({"success": True, **result})
    return 0


def _cmd_search(args: argparse.Namespace, app: Sluice) -> int:
    results = app.search(
        args.query,
        limit=args.limit,
        engine=args.engine,
        scrape=args.scrape,
        only_main=not args.full,
        respect_robots=args.respect_robots,
        escalate=args.escalate,
        max_escalations=args.max_escalations,
        max_tokens=args.max_tokens,
    )
    if _flag(args, "json", False) or args.scrape:
        _emit_json({"success": True, "query": args.query, "data": [result.to_dict() for result in results]})
        return 0
    for result in results:
        _write(f"{result.position}. {result.title}\n   {result.url}")
        if result.snippet:
            _write(f"   {result.snippet}")
        _write("")
    return 0


def _cmd_batch(args: argparse.Namespace, app: Sluice) -> int:
    urls: list[str] = list(args.urls)
    if args.file:
        if args.file == "-":
            raw_lines = sys.stdin.read().splitlines()
        else:
            path = Path(args.file).expanduser()
            if not path.is_file():
                raise UsageError(f"Batch file not found: {args.file}")
            raw_lines = path.read_text(encoding="utf-8").splitlines()
        urls.extend(line.strip() for line in raw_lines if line.strip() and not line.lstrip().startswith("#"))
    if not urls:
        raise UsageError("Provide at least one URL or --file PATH")
    result = app.batch(
        urls,
        concurrency=args.concurrency,
        only_main=not args.full,
        respect_robots=args.respect_robots,
        include_html=args.include_html,
        cache=not _flag(args, "no_cache", False),
        index=args.index,
        escalate=args.escalate,
        max_escalations=args.max_escalations,
        max_tokens=args.max_tokens,
    )
    payload = {"success": True, **result.to_dict(include_html=args.include_html)}
    if args.output:
        out_dir = Path(args.output).expanduser()
        out_dir.mkdir(parents=True, exist_ok=True)
        files: list[str] = []
        for position, document in enumerate(result.results, start=1):
            filename = f"{position:04d}-{_slugify(document.final_url or document.url)}.md"
            body = with_frontmatter(document.markdown, document.metadata.to_dict())
            (out_dir / filename).write_text(body.rstrip() + "\n", encoding="utf-8")
            files.append(filename)
        payload["files"] = files
        _info(args, f"wrote {len(files)} page(s) to {out_dir}")
    _emit_json(payload)
    return 0


def _cmd_serve(args: argparse.Namespace, app: Sluice) -> int:
    host = args.host or app.config.server_host
    port = args.port if args.port is not None else app.config.server_port
    api_key = args.api_key if args.api_key is not None else app.config.server_api_key
    _info(args, f"Sluice API listening on http://{host}:{port}  (docs: http://{host}:{port}/)")
    serve(app, host, port, api_key=api_key, verbose=_flag(args, "verbose", False))
    return 0


def _cmd_mcp(args: argparse.Namespace, app: Sluice) -> int:
    from .mcp import run_mcp_server

    run_mcp_server(app)
    return 0


def _cmd_kb_index(args: argparse.Namespace, app: Sluice) -> int:
    if not args.urls and not args.file:
        raise UsageError("Provide at least one URL or --file PATH")
    indexed: list[dict[str, Any]] = []
    for url in args.urls:
        result = app.index_url(
            url,
            only_main=not args.full,
            respect_robots=args.respect_robots,
            cache=not _flag(args, "no_cache", False),
            max_chars=args.max_chars,
            overlap=args.overlap,
            escalate=args.escalate,
            max_escalations=args.max_escalations,
        )
        indexed.append(result.to_dict())
    for raw_path in args.file:
        path = Path(raw_path).expanduser()
        if not path.is_file():
            raise UsageError(f"File not found: {raw_path}")
        markdown = path.read_text(encoding="utf-8", errors="replace")
        title = ""
        for line in markdown.splitlines():
            stripped = line.strip()
            if stripped.startswith("# "):
                title = stripped[2:].strip()
                break
        if not title:
            title = path.stem.replace("-", " ").replace("_", " ").strip()
        result = app.index_markdown(
            path.resolve().as_uri(),
            markdown,
            title=title,
            max_chars=args.max_chars,
            overlap=args.overlap,
        )
        indexed.append(result.to_dict())
    if _flag(args, "json", False):
        _emit_json({"success": True, "indexed": indexed})
    else:
        for item in indexed:
            _write(f"indexed {item['url']} -> {item['document_id']} ({item['chunks']} chunks, {item['chars']} chars)")
    return 0


def _cmd_kb_search(args: argparse.Namespace, app: Sluice) -> int:
    query = " ".join(args.query)
    hits = app.kb_search(query, limit=args.limit, url_filter=args.url_filter)
    if _flag(args, "json", False):
        _emit_json({"success": True, "query": query, "data": [hit.to_dict() for hit in hits]})
        return 0
    if not hits:
        _write("No matches.")
        return 0
    for position, hit in enumerate(hits, start=1):
        heading = " > ".join(hit.heading_path) if hit.heading_path else (hit.heading or "")
        _write(f"{position}. [{hit.score:.3f}] {hit.title or hit.url}")
        _write(f"   {hit.url}")
        if heading:
            _write(f"   § {heading}")
        if hit.snippet:
            _write(f"   {hit.snippet}")
        _write("")
    return 0


def _cmd_kb_list(args: argparse.Namespace, app: Sluice) -> int:
    documents = app.storage.kb_list(limit=args.limit, offset=args.offset)
    if _flag(args, "json", False):
        _emit_json({"success": True, "documents": documents})
        return 0
    if not documents:
        _write("Knowledge base is empty.")
        return 0
    for doc in documents:
        title = doc["title"] or ""
        _write(f"{doc['id']}  {doc['chunks']:>4} chunks  {doc['url']}  {title}".rstrip())
    return 0


def _cmd_kb_stats(args: argparse.Namespace, app: Sluice) -> int:
    stats = app.storage.kb_stats()
    if _flag(args, "json", False):
        _emit_json({"success": True, "stats": stats})
    else:
        for key in ("documents", "chunks", "chars"):
            _write(f"{key}: {stats[key]}")
    return 0


def _cmd_kb_show(args: argparse.Namespace, app: Sluice) -> int:
    document = app.storage.kb_get_document(args.identifier)
    if document is None:
        raise NotFoundError(f"Document not found: {args.identifier}")
    if _flag(args, "json", False):
        _emit_json({"success": True, "document": document})
    else:
        _write(document["markdown"])
    return 0


def _cmd_kb_delete(args: argparse.Namespace, app: Sluice) -> int:
    deleted = app.storage.kb_delete(args.identifier)
    if not deleted:
        raise NotFoundError(f"Document not found: {args.identifier}")
    if _flag(args, "json", False):
        _emit_json({"success": True, "deleted": deleted})
    else:
        _write(f"deleted {deleted} document(s)")
    return 0


def _cmd_kb_clear(args: argparse.Namespace, app: Sluice) -> int:
    if not args.yes:
        raise UsageError("Refusing to clear the knowledge base without --yes")
    count = app.storage.kb_clear()
    if _flag(args, "json", False):
        _emit_json({"success": True, "cleared": count})
    else:
        _write(f"cleared {count} document(s)")
    return 0


def _cmd_jobs_list(args: argparse.Namespace, app: Sluice) -> int:
    jobs = app.storage.list_jobs(limit=args.limit)
    if _flag(args, "json", False):
        _emit_json({"success": True, "jobs": jobs})
        return 0
    if not jobs:
        _write("No jobs recorded.")
        return 0
    for job in jobs:
        _write(f"{job['id']}  {job['kind']:<6} {job['status']:<10} {job['completed']}/{job['total']}  {job['params'].get('url', '')}")
    return 0


def _cmd_jobs_show(args: argparse.Namespace, app: Sluice) -> int:
    job = app.storage.find_job(args.job_id)
    if job is None:
        raise NotFoundError(f"Job not found: {args.job_id}")
    _emit_json(job)
    return 0


def _cmd_cache_stats(args: argparse.Namespace, app: Sluice) -> int:
    stats = app.storage.cache_stats()
    if _flag(args, "json", False):
        _emit_json({"success": True, "stats": stats})
    else:
        for key in ("entries", "bytes", "expired"):
            _write(f"{key}: {stats[key]}")
    return 0


def _cmd_cache_clear(args: argparse.Namespace, app: Sluice) -> int:
    purged = app.storage.cache_purge(expired_only=args.expired)
    if _flag(args, "json", False):
        _emit_json({"success": True, "purged": purged})
    else:
        _write(f"purged {purged} cached response(s)")
    return 0


_HANDLERS = {
    "version": _cmd_version,
    "config_show": _cmd_config_show,
    "scrape": _cmd_scrape,
    "crawl": _cmd_crawl,
    "map": _cmd_map,
    "extract": _cmd_extract,
    "search": _cmd_search,
    "batch": _cmd_batch,
    "serve": _cmd_serve,
    "mcp": _cmd_mcp,
    "kb_index": _cmd_kb_index,
    "kb_search": _cmd_kb_search,
    "kb_list": _cmd_kb_list,
    "kb_stats": _cmd_kb_stats,
    "kb_show": _cmd_kb_show,
    "kb_delete": _cmd_kb_delete,
    "kb_clear": _cmd_kb_clear,
    "jobs_list": _cmd_jobs_list,
    "jobs_show": _cmd_jobs_show,
    "cache_stats": _cmd_cache_stats,
    "cache_clear": _cmd_cache_clear,
}


def _reconfigure_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # pragma: no cover - exotic streams
            pass


def main(argv: list[str] | None = None) -> int:
    """Entry point for the ``sluice`` console script. Returns a process exit code."""
    _reconfigure_streams()
    parser = _build_parser()
    args = parser.parse_args(argv)
    handler_name = getattr(args, "_handler", None)
    if handler_name is None:
        parser.print_help()
        return 2
    handler = _HANDLERS[handler_name]
    try:
        if hasattr(args, "max_chars") and args.max_chars < 100:
            raise UsageError("--max-chars must be at least 100")
        if hasattr(args, "overlap") and args.overlap < 0:
            raise UsageError("--overlap must be zero or greater")
        if getattr(args, "max_escalations", None) is not None and args.max_escalations < 0:
            raise UsageError("--max-escalations must be zero or greater")
        if getattr(args, "max_tokens", None) is not None and (
            args.max_tokens < 1 or args.max_tokens > 1_000_000
        ):
            raise UsageError("--max-tokens must be between 1 and 1000000")
        if getattr(args, "_needs_app", False):
            with _open_app(args) as app:
                return int(handler(args, app))
        return int(handler(args))
    except UsageError as exc:
        sys.stderr.write(f"{PROG}: error: {exc}\n")
        return 2
    except SluiceError as exc:
        if _flag(args, "json", False):
            _emit_json({"success": False, "error": exc.to_dict()})
        sys.stderr.write(f"{PROG}: error [{exc.code}]: {exc.message}\n")
        return 1
    except BrokenPipeError:  # e.g. `sluice map ... | head`
        try:
            sys.stdout.close()
        except Exception:  # pragma: no cover
            pass
        return 0
    except KeyboardInterrupt:
        sys.stderr.write("\nInterrupted.\n")
        return 130


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
