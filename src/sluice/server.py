"""HTTP REST API server built on the standard library's ThreadingHTTPServer."""

from __future__ import annotations

import json
import secrets
import sys
import threading
import time
import traceback
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import unquote, urlsplit

from .client import Sluice
from .errors import ConfigError, SluiceError
from .escalation import normalize_mode
from .firecrawl_compat import (
    CompatError,
    build_batch_status,
    build_crawl_status,
    build_errors_payload,
    build_map_payload,
    execute_batch_job,
    map_job_status,
    parse_batch_request,
    parse_crawl_request,
    parse_map_request,
    parse_scrape_request,
    parse_search_request,
    run_compat_search,
    sluice_doc_to_firecrawl,
)
from .markdown import with_frontmatter
from .version import __version__

MAX_BODY_BYTES = 2 * 1024 * 1024
CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, POST, DELETE, OPTIONS",
    "Access-Control-Allow-Headers": "Authorization, Content-Type, X-API-Key",
    "Access-Control-Max-Age": "86400",
}

_LANDING_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Sluice API</title>
<style>
  :root {
    --ink: #1B0709; --crimson: #7A1218; --paper: #F6EDE1; --bone: #FBF3E6;
    --sans: "Geist", ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
    --mono: "Geist Mono", ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  }
  * { box-sizing: border-box; }
  body { margin: 0; background: var(--paper); color: var(--ink); font: 16px/1.65 var(--sans);
         -webkit-font-smoothing: antialiased; }
  .wrap { max-width: 60rem; margin: 0 auto; padding: 0 1.5rem; }
  .hero { position: relative; overflow: hidden; background: var(--crimson); color: var(--bone); }
  .hero::before { content: ""; position: absolute; inset: 0;
    background-image: radial-gradient(circle, rgba(251,243,230,.22) 1.1px, transparent 1.4px);
    background-size: 14px 14px; opacity: .5;
    -webkit-mask-image: radial-gradient(ellipse 90% 130% at 88% 12%, #000 0%, transparent 72%);
    mask-image: radial-gradient(ellipse 90% 130% at 88% 12%, #000 0%, transparent 72%); }
  .hero::after { content: ""; position: absolute; inset: 0;
    background: radial-gradient(ellipse 80% 120% at 15% 100%, rgba(27,7,9,.55) 0%, transparent 68%); }
  .hero .wrap { position: relative; z-index: 1; padding-top: 3.25rem; padding-bottom: 3.1rem; }
  .brand { display: flex; align-items: center; gap: .65rem; margin: 0;
           font: 600 .72rem/1 var(--mono); letter-spacing: .2em; text-transform: uppercase;
           color: rgba(251,243,230,.78); }
  .brand svg { display: block; }
  h1 { margin: 1.5rem 0 0; font-size: clamp(2.2rem, 5vw, 3.1rem); line-height: 1.05;
       letter-spacing: -.03em; font-weight: 700; }
  .lead { margin: .85rem 0 0; max-width: 36rem; font-size: 1.08rem; line-height: 1.55;
          color: rgba(251,243,230,.84); }
  .meta { display: flex; flex-wrap: wrap; gap: .5rem; margin: 1.5rem 0 0; padding: 0; list-style: none;
          font: 500 .68rem/1 var(--mono); letter-spacing: .14em; text-transform: uppercase; }
  .meta li { padding: .48rem .7rem; border: 1px solid rgba(251,243,230,.28); border-radius: 999px;
             color: rgba(251,243,230,.86); }
  .meta li b { font-weight: 600; color: var(--bone); }
  main { padding: 2.6rem 1.5rem 3.5rem; }
  .cols { display: grid; grid-template-columns: minmax(0, 1.5fr) minmax(0, 1fr); gap: 2.5rem; align-items: start; }
  @media (max-width: 820px) { .cols { grid-template-columns: 1fr; gap: 2rem; } }
  h2 { margin: 0 0 .9rem; font: 600 .7rem/1 var(--mono); letter-spacing: .18em;
       text-transform: uppercase; color: var(--crimson); }
  table { border-collapse: collapse; width: 100%; }
  th { text-align: left; font: 500 .66rem/1 var(--mono); letter-spacing: .14em; text-transform: uppercase;
       color: rgba(27,7,9,.5); padding: 0 .55rem .55rem; border-bottom: 1px solid rgba(27,7,9,.18); }
  td { text-align: left; padding: .55rem .55rem; border-bottom: 1px solid rgba(27,7,9,.1);
       font-size: .91rem; vertical-align: top; }
  td.m, td.e { font-family: var(--mono); font-size: .8rem; white-space: nowrap; }
  td.m { font-weight: 600; color: var(--crimson); width: 4.6rem; }
  td.e { color: var(--ink); }
  td.p { color: rgba(27,7,9,.76); }
  pre { margin: 0; background: var(--ink); color: var(--bone); padding: 1.1rem 1.2rem;
        border-radius: 12px; overflow-x: auto; font: .8rem/1.7 var(--mono); }
  pre .c { color: rgba(251,243,230,.5); }
  .note { margin: .9rem 0 0; font-size: .86rem; color: rgba(27,7,9,.62); }
  .note code { font-family: var(--mono); font-size: .8rem; color: var(--crimson);
               background: rgba(122,18,24,.08); padding: .08rem .32rem; border-radius: 4px; }
  .aside { border: 1px solid rgba(27,7,9,.13); border-radius: 14px; padding: 1.25rem 1.3rem;
           background: var(--bone); }
  .aside p { margin: 0; font-size: .89rem; color: rgba(27,7,9,.72); }
  .aside p + p { margin-top: .8rem; }
  .aside strong { color: var(--ink); font-weight: 600; }
  .aside code { font-family: var(--mono); font-size: .78rem; color: var(--crimson); }
  .links { display: flex; flex-wrap: wrap; gap: .45rem; margin-top: 1rem; }
  .links a { display: inline-block; padding: .4rem .68rem; border-radius: 8px; text-decoration: none;
             font: 500 .74rem/1 var(--mono); color: var(--crimson); border: 1px solid rgba(122,18,24,.3);
             background: rgba(122,18,24,.05); }
  .links a:hover { background: var(--crimson); color: var(--bone); border-color: var(--crimson); }
  footer { border-top: 1px solid rgba(27,7,9,.12); }
  footer .wrap { display: flex; flex-wrap: wrap; justify-content: space-between; gap: .5rem 1.5rem;
                 padding-top: 1.1rem; padding-bottom: 1.6rem;
                 font: .7rem/1.6 var(--mono); letter-spacing: .08em; color: rgba(27,7,9,.55); }
  footer a { color: var(--crimson); text-decoration: none; }
</style>
</head>
<body>
<header class="hero">
  <div class="wrap">
    <p class="brand">
      <svg width="26" height="26" viewBox="0 0 64 64" aria-hidden="true">
        <g fill="#FBF3E6">
          <path d="M8 56 V31 A24 24 0 0 1 56 31 V56 H46 V31 A14 14 0 0 0 18 31 V56 Z"/>
          <rect x="27" y="35" width="10" height="21" rx="5"/>
          <circle cx="32" cy="23.4" r="4.4"/>
        </g>
      </svg>
      Sluice &mdash; local REST API
    </p>
    <h1>The web, sluiced.</h1>
    <p class="lead">Local-first web knowledge engine for AI agents. This server exposes the Sluice engine over HTTP.</p>
    <ul class="meta">
      <li><b>v__VERSION__</b></li>
      <li>REST + OpenAPI 3.0</li>
      <li>JSON in &middot; JSON out</li>
      <li>Zero dependencies</li>
    </ul>
  </div>
</header>

<main class="wrap">
  <div class="cols">
    <section>
      <h2>Endpoints</h2>
      <table>
        <thead><tr><th>Method</th><th>Endpoint</th><th>Purpose</th></tr></thead>
        <tbody>
          <tr><td class="m">POST</td><td class="e">/v1/scrape</td><td class="p">Turn one URL into clean Markdown + metadata (auto-escalates JS shells)</td></tr>
          <tr><td class="m">POST</td><td class="e">/v1/crawl</td><td class="p">Start an async site crawl (returns a job id)</td></tr>
          <tr><td class="m">GET</td><td class="e">/v1/crawl/{id}</td><td class="p">Poll crawl status and results</td></tr>
          <tr><td class="m">DELETE</td><td class="e">/v1/crawl/{id}</td><td class="p">Cancel a running crawl</td></tr>
          <tr><td class="m">POST</td><td class="e">/v1/map</td><td class="p">Discover URLs on a site</td></tr>
          <tr><td class="m">POST</td><td class="e">/v1/search</td><td class="p">Web search, optionally scraping results</td></tr>
          <tr><td class="m">POST</td><td class="e">/v1/extract</td><td class="p">Structured extraction with a schema</td></tr>
          <tr><td class="m">POST</td><td class="e">/v1/batch</td><td class="p">Scrape many URLs at once</td></tr>
          <tr><td class="m">POST</td><td class="e">/v1/kb/index</td><td class="p">Index a URL into the local knowledge base</td></tr>
          <tr><td class="m">POST</td><td class="e">/v1/kb/search</td><td class="p">BM25 search over indexed chunks</td></tr>
          <tr><td class="m">GET</td><td class="e">/v1/jobs</td><td class="p">List recent crawl jobs</td></tr>
          <tr><td class="m">POST</td><td class="e">/v2/scrape</td><td class="p">Firecrawl-compatible scrape with metadata and format aliases</td></tr>
          <tr><td class="m">POST</td><td class="e">/v2/crawl</td><td class="p">Firecrawl-compatible async crawl, status, errors and cancel</td></tr>
          <tr><td class="m">POST</td><td class="e">/v2/map</td><td class="p">Firecrawl-compatible URL discovery with sitemap options</td></tr>
          <tr><td class="m">POST</td><td class="e">/v2/search</td><td class="p">Firecrawl-compatible web search with optional scraping</td></tr>
          <tr><td class="m">POST</td><td class="e">/v2/batch/scrape</td><td class="p">Firecrawl-compatible async batch scrape jobs</td></tr>
          <tr><td class="m">GET</td><td class="e">/health</td><td class="p">Liveness probe</td></tr>
          <tr><td class="m">GET</td><td class="e">/v1/openapi.json</td><td class="p">OpenAPI description</td></tr>
        </tbody>
      </table>
    </section>

    <aside class="aside">
      <h2>Quick start</h2>
      <pre><span class="c"># scrape one page to Markdown</span>
curl -s http://HOST:PORT/v1/scrape \\
  -H "Content-Type: application/json" \\
  -d '{"url": "https://example.com"}'</pre>
      <p style="margin-top:1rem">Every <code>/v1</code> response wraps its payload as <code>{ "success": true, "data": ... }</code>. See <code>/v1/openapi.json</code> for the full schema.</p>
      <p><strong>Firecrawl-compatible <code>/v2</code>.</strong> Point the official Firecrawl SDK at this server with <code>Firecrawl(api_url="http://HOST:PORT")</code>. The <code>/v2/scrape</code>, <code>/v2/crawl</code>, <code>/v2/map</code>, <code>/v2/search</code> and <code>/v2/batch/scrape</code> routes accept Firecrawl request shapes and return Firecrawl-style documents, metadata and error envelopes.</p>
      <p><strong>Local by default.</strong> Binds to <code>127.0.0.1</code>, stores state in one SQLite file, and needs no API key unless you enable auth.</p>
      <p><strong>Adaptive escalation.</strong> A zero-overhead stdlib fast path runs first; JavaScript shells, challenge pages and empty app roots can escalate to a local headless browser or an optional Firecrawl-compatible cloud renderer. Pass <code>escalate</code> and <code>maxEscalations</code> to control it, and inspect <code>data.escalation</code> for the tier and reason.</p>
      <p><strong>Quality receipts and token budgets.</strong> Every scraped document carries a deterministic <code>receipt</code> (grade, checks, metrics, warnings) and approximate <code>tokens</code> using <code>sluice-token-v1</code>. Pass <code>maxTokens</code> to truncate Markdown/text to a token budget on both <code>/v1</code> and <code>/v2</code> routes.</p>
      <div class="links">
        <a href="/health">/health</a>
        <a href="/v1/openapi.json">OpenAPI</a>
        <a href="https://github.com/SRIVISHNU-SNS/sluice">GitHub</a>
      </div>
    </aside>
  </div>
  <p class="note">Sluice v__VERSION__ &middot; MIT &middot; docs in the repository under <code>docs/</code>, and the CLI/MCP interfaces run with <code>sluice --help</code> and <code>sluice mcp</code>.</p>
</main>

<footer>
  <div class="wrap">
    <span>Sluice &mdash; local-first web knowledge engine for AI agents</span>
    <span><a href="https://github.com/SRIVISHNU-SNS/sluice">github.com/SRIVISHNU-SNS/sluice</a></span>
  </div>
</footer>
</body>
</html>
"""


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details or {}


def _pick(body: dict[str, Any], *names: str, default: Any = None) -> Any:
    for name in names:
        if name in body:
            return body[name]
    return default


def _req_str(body: dict[str, Any], *names: str) -> str:
    value = _pick(body, *names)
    if not isinstance(value, str) or not value.strip():
        raise ApiError(400, "invalid_request", f"Missing or invalid required string field: {names[0]}")
    return value.strip()


def _opt_bool(body: dict[str, Any], *names: str, default: bool) -> bool:
    value = _pick(body, *names, default=default)
    if not isinstance(value, bool):
        raise ApiError(400, "invalid_request", f"Field {names[0]} must be a boolean")
    return value


def _opt_int(body: dict[str, Any], *names: str, default: int, minimum: int = 1, maximum: int | None = None) -> int:
    value = _pick(body, *names, default=default)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ApiError(400, "invalid_request", f"Field {names[0]} must be an integer")
    if value < minimum or (maximum is not None and value > maximum):
        bound = f"between {minimum} and {maximum}" if maximum is not None else f"at least {minimum}"
        raise ApiError(400, "invalid_request", f"Field {names[0]} must be {bound}")
    return value


def _opt_float(body: dict[str, Any], *names: str, default: float, minimum: float = 0.0) -> float:
    value = _pick(body, *names, default=default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ApiError(400, "invalid_request", f"Field {names[0]} must be a number")
    if float(value) < minimum:
        raise ApiError(400, "invalid_request", f"Field {names[0]} must be at least {minimum}")
    return float(value)


def _opt_str_list(body: dict[str, Any], *names: str, default: list[str] | None = None) -> list[str]:
    value = _pick(body, *names, default=default if default is not None else [])
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ApiError(400, "invalid_request", f"Field {names[0]} must be a list of strings")
    return list(value)


def _opt_optional_bool(body: dict[str, Any], *names: str) -> bool | None:
    value = _pick(body, *names, default=None)
    if value is None:
        return None
    if not isinstance(value, bool):
        raise ApiError(400, "invalid_request", f"Field {names[0]} must be a boolean")
    return value


def _opt_escalate(body: dict[str, Any]) -> str | None:
    value = _pick(body, "escalate", "escalationMode", "escalation_mode", default=None)
    if value is None:
        return None
    try:
        return normalize_mode(value)
    except ConfigError as exc:
        raise ApiError(400, "invalid_request", str(exc)) from exc


def _opt_max_escalations(body: dict[str, Any]) -> int | None:
    value = _pick(body, "maxEscalations", "max_escalations", default=None)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ApiError(400, "invalid_request", "Field maxEscalations must be an integer of at least 0")
    return value


def _opt_max_tokens(body: dict[str, Any]) -> int | None:
    value = _pick(body, "maxTokens", "max_tokens", default=None)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1 or value > 1_000_000:
        raise ApiError(
            400, "invalid_request", "Field maxTokens must be an integer between 1 and 1000000"
        )
    return value


class SluiceHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        address: tuple[str, int],
        app: Sluice,
        *,
        api_key: str | None = None,
        verbose: bool = False,
    ) -> None:
        self.app = app
        self.api_key = api_key
        self.started_at = time.time()
        self.verbose = verbose
        super().__init__(address, SluiceRequestHandler)


class SluiceRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: SluiceHTTPServer

    # -- plumbing ---------------------------------------------------------
    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
        if self.server.verbose:
            sys.stderr.write("[sluice] " + (fmt % args) + "\n")

    def _send(self, status: int, body: bytes, content_type: str, extra: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        for key, value in CORS_HEADERS.items():
            self.send_header(key, value)
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):  # pragma: no cover
                pass

    def _json(self, status: int, payload: dict[str, Any], extra: dict[str, str] | None = None) -> None:
        body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8", extra)

    def _error(self, status: int, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        error: dict[str, Any] = {"code": code, "message": message}
        if details:
            error["details"] = details
        self._json(status, {"success": False, "error": error})

    def _compat_error(
        self, status: int, code: str, message: str, details: dict[str, Any] | None = None
    ) -> None:
        payload: dict[str, Any] = {"success": False, "error": message, "code": code}
        if details:
            payload["details"] = details
        self._json(status, payload)

    def _compat_sluice_error(self, exc: SluiceError) -> None:
        details = dict(exc.details)
        if exc.url and "url" not in details:
            details["url"] = exc.url
        if exc.status is not None and "status" not in details:
            details["status"] = exc.status
        if exc.retryable and "retryable" not in details:
            details["retryable"] = True
        self._compat_error(exc.http_status, exc.code, exc.message, details or None)

    def _require_auth(self) -> None:
        expected = self.server.api_key
        if not expected:
            return
        header = self.headers.get("Authorization", "")
        provided = ""
        if header.lower().startswith("bearer "):
            provided = header[7:].strip()
        elif self.headers.get("X-API-Key"):
            provided = self.headers.get("X-API-Key", "").strip()
        if provided and secrets.compare_digest(provided, expected):
            return
        raise ApiError(401, "unauthorized", "Missing or invalid API key")

    def _base_url(self) -> str:
        host = (self.headers.get("Host") or "").strip()
        if not host:
            address = self.server.server_address
            host = f"{address[0]}:{address[1]}"
        proto = (self.headers.get("X-Forwarded-Proto") or "http").split(",")[0].strip().lower()
        if proto not in ("http", "https"):
            proto = "http"
        return f"{proto}://{host}"

    def _read_json(self) -> dict[str, Any]:
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            raise ApiError(411, "length_required", "Content-Length header is required")
        try:
            length = int(raw_length)
        except ValueError as exc:
            raise ApiError(400, "invalid_request", "Invalid Content-Length header") from exc
        if length < 0:
            raise ApiError(400, "invalid_request", "Invalid Content-Length header")
        if length > MAX_BODY_BYTES:
            raise ApiError(413, "payload_too_large", f"Request body exceeds {MAX_BODY_BYTES} bytes")
        raw = self.rfile.read(length) if length else b""
        if not raw:
            raise ApiError(400, "invalid_json", "Request body must be a JSON object")
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise ApiError(400, "invalid_json", f"Request body is not valid JSON: {exc}") from exc
        if not isinstance(payload, dict):
            raise ApiError(400, "invalid_json", "Request body must be a JSON object")
        return payload

    # -- HTTP verbs -------------------------------------------------------
    def do_OPTIONS(self) -> None:  # noqa: N802
        self._send(204, b"", "text/plain; charset=utf-8")

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()

    def do_GET(self) -> None:  # noqa: N802
        self._dispatch("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._dispatch("POST")

    def do_DELETE(self) -> None:  # noqa: N802
        self._dispatch("DELETE")

    def _dispatch(self, method: str) -> None:
        path = ""
        try:
            path = urlsplit(self.path).path
            if len(path) > 1 and path.endswith("/"):
                path = path.rstrip("/")
            if method == "GET":
                self._route_get(path)
            elif method == "POST":
                self._route_post(path)
            else:
                self._route_delete(path)
        except CompatError as exc:
            self._compat_error(exc.status, exc.code, exc.message, exc.details)
        except ApiError as exc:
            if path == "/v2" or path.startswith("/v2/"):
                self._compat_error(exc.status, exc.code, exc.message, exc.details)
            else:
                self._error(exc.status, exc.code, exc.message, exc.details)
        except SluiceError as exc:
            if path == "/v2" or path.startswith("/v2/"):
                self._compat_sluice_error(exc)
            else:
                details = exc.to_dict()
                self._error(exc.http_status, exc.code, exc.message, details)
        except (BrokenPipeError, ConnectionResetError):  # pragma: no cover
            pass
        except Exception as exc:  # noqa: BLE001
            if self.server.verbose:
                traceback.print_exc()
            if path == "/v2" or path.startswith("/v2/"):
                self._compat_error(500, "internal_error", f"Internal server error: {exc}")
            else:
                self._error(500, "internal_error", f"Internal server error: {exc}")

    # -- GET routes -------------------------------------------------------
    def _route_get(self, path: str) -> None:
        app = self.server.app
        if path == "/":
            html = _LANDING_HTML.replace("__VERSION__", __version__).encode("utf-8")
            self._send(200, html, "text/html; charset=utf-8")
            return
        if path == "/health":
            self._json(
                200,
                {
                    "status": "ok",
                    "service": "sluice",
                    "version": __version__,
                    "uptime_s": round(time.time() - self.server.started_at, 2),
                },
            )
            return
        if path == "/v1/openapi.json":
            self._json(200, openapi_spec(self.server.api_key is not None))
            return

        if path == "/v2" or path.startswith("/v2/"):
            self._require_auth()
            self._route_get_v2(path)
            return
        if not path.startswith("/v1/"):
            raise ApiError(404, "not_found", f"No route for GET {path}")
        self._require_auth()

        if path == "/v1/jobs":
            self._json(200, {"success": True, "jobs": app.storage.list_jobs(limit=50)})
            return
        if path == "/v1/kb/stats":
            self._json(200, {"success": True, "stats": app.storage.kb_stats()})
            return
        if path == "/v1/kb/documents":
            docs = app.storage.kb_list(limit=100)
            self._json(200, {"success": True, "documents": docs})
            return
        if path.startswith("/v1/jobs/"):
            job_id = unquote(path[len("/v1/jobs/") :])
            job = app.storage.find_job(job_id)
            if job is None:
                raise ApiError(404, "not_found", f"Job not found: {job_id}")
            self._json(200, {"success": True, "job": job})
            return
        if path.startswith("/v1/crawl/"):
            job_id = unquote(path[len("/v1/crawl/") :])
            job = app.storage.get_job(job_id)
            if job is None or job["kind"] != "crawl":
                raise ApiError(404, "not_found", f"Crawl job not found: {job_id}")
            payload: dict[str, Any] = {
                "success": True,
                "id": job["id"],
                "status": job["status"],
                "total": job["total"],
                "completed": job["completed"],
                "failed": job["failed"],
                "errors": [],
                "data": [],
            }
            result = job.get("result")
            if isinstance(result, dict):
                payload["data"] = result.get("data", [])
                payload["errors"] = result.get("errors", [])
                if "escalation" in result:
                    payload["escalation"] = result["escalation"]
            if job.get("error"):
                payload["error"] = job["error"]
            self._json(200, payload)
            return
        if path.startswith("/v1/kb/documents/"):
            identifier = unquote(path[len("/v1/kb/documents/") :])
            document = app.storage.kb_get_document(identifier)
            if document is None:
                raise ApiError(404, "not_found", f"Document not found: {identifier}")
            self._json(200, {"success": True, "document": document})
            return
        raise ApiError(404, "not_found", f"No route for GET {path}")

    def _route_get_v2(self, path: str) -> None:
        app = self.server.app
        if path == "/v2/crawl/active":
            crawls: list[dict[str, Any]] = []
            for job in app.storage.list_jobs(limit=100000):
                if job["kind"] != "crawl" or job["status"] not in ("running", "pending"):
                    continue
                params = job.get("params") if isinstance(job.get("params"), dict) else {}
                crawls.append(
                    {
                        "id": job["id"],
                        "teamId": "local",
                        "url": str(params.get("url") or ""),
                        "options": params,
                    }
                )
            self._json(200, {"success": True, "crawls": crawls})
            return
        if path.startswith("/v2/crawl/"):
            remainder = path[len("/v2/crawl/") :]
            if remainder.endswith("/errors"):
                job_id = unquote(remainder[: -len("/errors")])
                if not job_id or "/" in job_id:
                    raise ApiError(404, "not_found", f"No route for GET {path}")
                job = app.storage.get_job(job_id)
                if job is None or job["kind"] != "crawl":
                    raise ApiError(404, "not_found", f"Crawl job not found: {job_id}")
                self._json(200, build_errors_payload(job))
                return
            job_id = unquote(remainder)
            if not job_id or "/" in job_id:
                raise ApiError(404, "not_found", f"No route for GET {path}")
            job = app.storage.get_job(job_id)
            if job is None or job["kind"] != "crawl":
                raise ApiError(404, "not_found", f"Crawl job not found: {job_id}")
            self._json(200, build_crawl_status(job))
            return
        if path.startswith("/v2/batch/scrape/"):
            remainder = path[len("/v2/batch/scrape/") :]
            if remainder.endswith("/errors"):
                job_id = unquote(remainder[: -len("/errors")])
                if not job_id or "/" in job_id:
                    raise ApiError(404, "not_found", f"No route for GET {path}")
                job = app.storage.get_job(job_id)
                if job is None or job["kind"] != "batch_scrape":
                    raise ApiError(404, "not_found", f"Batch scrape job not found: {job_id}")
                self._json(200, build_errors_payload(job))
                return
            job_id = unquote(remainder)
            if not job_id or "/" in job_id:
                raise ApiError(404, "not_found", f"No route for GET {path}")
            job = app.storage.get_job(job_id)
            if job is None or job["kind"] != "batch_scrape":
                raise ApiError(404, "not_found", f"Batch scrape job not found: {job_id}")
            self._json(200, build_batch_status(job))
            return
        raise ApiError(404, "not_found", f"No route for GET {path}")

    # -- POST routes ------------------------------------------------------
    def _route_post(self, path: str) -> None:
        known = {
            "/v1/scrape",
            "/v1/map",
            "/v1/search",
            "/v1/extract",
            "/v1/batch",
            "/v1/crawl",
            "/v1/kb/index",
            "/v1/kb/search",
        }
        v2_known = {
            "/v2/scrape",
            "/v2/map",
            "/v2/search",
            "/v2/crawl",
            "/v2/batch/scrape",
        }
        if path not in known and path not in v2_known:
            raise ApiError(404, "not_found", f"No route for POST {path}")
        self._require_auth()
        body = self._read_json()
        app = self.server.app

        if path in v2_known:
            if path == "/v2/scrape":
                self._post_v2_scrape(body)
            elif path == "/v2/map":
                self._post_v2_map(body)
            elif path == "/v2/search":
                self._post_v2_search(body)
            elif path == "/v2/crawl":
                self._post_v2_crawl(body)
            elif path == "/v2/batch/scrape":
                self._post_v2_batch(body)
            return

        if path == "/v1/scrape":
            self._post_scrape(body)
        elif path == "/v1/map":
            self._post_map(body)
        elif path == "/v1/search":
            self._post_search(body)
        elif path == "/v1/extract":
            self._post_extract(body)
        elif path == "/v1/batch":
            self._post_batch(body)
        elif path == "/v1/crawl":
            self._post_crawl(body)
        elif path == "/v1/kb/index":
            result = app.index_url(
                _req_str(body, "url"),
                only_main=_opt_bool(body, "onlyMain", "only_main", default=True),
                respect_robots=_opt_bool(body, "respectRobots", "respect_robots", default=False),
                max_chars=_opt_int(body, "maxChars", "max_chars", "maxChunkChars", default=1800, minimum=100, maximum=20000),
                overlap=_opt_int(body, "overlap", default=200, minimum=0, maximum=5000),
                escalate=_opt_escalate(body),
                max_escalations=_opt_max_escalations(body),
            )
            self._json(200, {"success": True, "data": result.to_dict()})
        elif path == "/v1/kb/search":
            query = _req_str(body, "query")
            url_filter = _pick(body, "urlFilter", "url_filter")
            if url_filter is not None and not isinstance(url_filter, str):
                raise ApiError(400, "invalid_request", "Field urlFilter must be a string")
            hits = app.kb_search(
                query,
                limit=_opt_int(body, "limit", default=8, minimum=1, maximum=100),
                url_filter=url_filter,
            )
            self._json(200, {"success": True, "data": [hit.to_dict() for hit in hits]})

    def _post_scrape(self, body: dict[str, Any]) -> None:
        app = self.server.app
        url = _req_str(body, "url")
        formats = _opt_str_list(body, "formats", default=["markdown"])
        only_main = _opt_bool(body, "onlyMain", "only_main", default=True)
        include_html = _opt_bool(body, "includeHtml", "include_html", default=False)
        respect_robots = _opt_bool(body, "respectRobots", "respect_robots", default=False)
        frontmatter = _opt_bool(body, "frontmatter", default=False)
        index = _opt_bool(body, "index", default=False)
        chunk = _opt_bool(body, "chunk", "chunks", default=False)
        cache = _opt_optional_bool(body, "cache", "useCache", "use_cache")
        cache_ttl = _pick(body, "cacheTtl", "cache_ttl")
        if cache_ttl is not None and (isinstance(cache_ttl, bool) or not isinstance(cache_ttl, (int, float))):
            raise ApiError(400, "invalid_request", "Field cacheTtl must be a number")
        doc = app.scrape(
            url,
            formats=formats,
            only_main=only_main,
            include_html=include_html,
            respect_robots=respect_robots,
            cache=cache,
            cache_ttl=float(cache_ttl) if cache_ttl is not None else None,
            index=index,
            chunk=chunk,
            max_chars=_opt_int(body, "maxChars", "max_chars", default=1800, minimum=100, maximum=20000),
            overlap=_opt_int(body, "overlap", default=200, minimum=0, maximum=5000),
            escalate=_opt_escalate(body),
            max_escalations=_opt_max_escalations(body),
            max_tokens=_opt_max_tokens(body),
        )
        data = doc.to_dict(include_html=include_html or "html" in formats, include_chunks=True)
        if frontmatter:
            data["markdown"] = with_frontmatter(doc.markdown, doc.metadata.to_dict())
        self._json(200, {"success": True, "data": data})

    def _post_map(self, body: dict[str, Any]) -> None:
        use_sitemap = _opt_optional_bool(body, "useSitemap", "use_sitemap")
        search = _pick(body, "search")
        if search is not None and not isinstance(search, str):
            raise ApiError(400, "invalid_request", "Field search must be a string")
        max_fetch = _pick(body, "maxFetch", "max_fetch")
        if max_fetch is not None and (isinstance(max_fetch, bool) or not isinstance(max_fetch, int) or max_fetch < 1):
            raise ApiError(400, "invalid_request", "Field maxFetch must be a positive integer")
        entries = self.server.app.map(
            _req_str(body, "url"),
            limit=_opt_int(body, "limit", default=100, minimum=1, maximum=10000),
            use_sitemap=True if use_sitemap is None else use_sitemap,
            deep=_opt_bool(body, "deep", default=False),
            search=search,
            include_paths=_opt_str_list(body, "includePaths", "include_paths"),
            exclude_paths=_opt_str_list(body, "excludePaths", "exclude_paths"),
            respect_robots=_opt_bool(body, "respectRobots", "respect_robots", default=True),
            allow_subdomains=_opt_bool(body, "allowSubdomains", "allow_subdomains", default=False),
            max_fetch=max_fetch,
        )
        self._json(200, {"success": True, "count": len(entries), "links": [entry.to_dict() for entry in entries]})

    def _post_search(self, body: dict[str, Any]) -> None:
        engine = _pick(body, "engine")
        if engine is not None and not isinstance(engine, str):
            raise ApiError(400, "invalid_request", "Field engine must be a string")
        results = self.server.app.search(
            _req_str(body, "query"),
            limit=_opt_int(body, "limit", default=5, minimum=1, maximum=50),
            engine=engine,
            scrape=_opt_bool(body, "scrape", default=False),
            only_main=_opt_bool(body, "onlyMain", "only_main", default=True),
            respect_robots=_opt_bool(body, "respectRobots", "respect_robots", default=False),
            escalate=_opt_escalate(body),
            max_escalations=_opt_max_escalations(body),
            max_tokens=_opt_max_tokens(body),
        )
        self._json(200, {"success": True, "data": [result.to_dict() for result in results]})

    def _post_extract(self, body: dict[str, Any]) -> None:
        schema = _pick(body, "schema")
        if not isinstance(schema, dict) or not schema:
            raise ApiError(400, "invalid_request", "Field schema must be a non-empty JSON object")
        model = _pick(body, "model")
        if model is not None and not isinstance(model, str):
            raise ApiError(400, "invalid_request", "Field model must be a string")
        result = self.server.app.extract(
            _req_str(body, "url"),
            schema,
            use_llm=_opt_bool(body, "useLlm", "use_llm", "llm", default=False),
            only_main=_opt_bool(body, "onlyMain", "only_main", default=True),
            respect_robots=_opt_bool(body, "respectRobots", "respect_robots", default=False),
            model=model,
            escalate=_opt_escalate(body),
            max_escalations=_opt_max_escalations(body),
            max_tokens=_opt_max_tokens(body),
        )
        payload: dict[str, Any] = {
            "success": True,
            "url": result["url"],
            "extraction": result["extraction"],
            "data": result["data"],
            "metadata": result["metadata"],
        }
        if "escalation" in result:
            payload["escalation"] = result["escalation"]
        if "model" in result:
            payload["model"] = result["model"]
        if "tokens" in result:
            payload["tokens"] = result["tokens"]
        if isinstance(result.get("receipt"), dict):
            payload["receipt"] = result["receipt"]
        self._json(200, payload)

    def _post_batch(self, body: dict[str, Any]) -> None:
        urls = body.get("urls")
        if not isinstance(urls, list) or not urls or not all(isinstance(u, str) and u.strip() for u in urls):
            raise ApiError(400, "invalid_request", "Field urls must be a non-empty list of URL strings")
        if len(urls) > 200:
            raise ApiError(400, "invalid_request", "At most 200 URLs are allowed per batch request")
        include_html = _opt_bool(body, "includeHtml", "include_html", default=False)
        result = self.server.app.batch(
            urls,
            concurrency=_opt_int(body, "concurrency", default=4, minimum=1, maximum=16),
            only_main=_opt_bool(body, "onlyMain", "only_main", default=True),
            respect_robots=_opt_bool(body, "respectRobots", "respect_robots", default=False),
            include_html=include_html,
            cache=_opt_optional_bool(body, "cache"),
            index=_opt_bool(body, "index", default=False),
            escalate=_opt_escalate(body),
            max_escalations=_opt_max_escalations(body),
            max_tokens=_opt_max_tokens(body),
        )
        self._json(200, {"success": True, **result.to_dict(include_html=include_html)})

    def _post_crawl(self, body: dict[str, Any]) -> None:
        app = self.server.app
        url = _req_str(body, "url")
        kwargs: dict[str, Any] = {
            "max_pages": _opt_int(body, "maxPages", "max_pages", "limit", default=10, minimum=1, maximum=500),
            "max_depth": _opt_int(body, "maxDepth", "max_depth", "depth", default=2, minimum=0, maximum=10),
            "concurrency": _opt_int(body, "concurrency", default=4, minimum=1, maximum=16),
            "delay": _opt_float(body, "delay", default=0.0, minimum=0.0),
            "include_paths": _opt_str_list(body, "includePaths", "include_paths"),
            "exclude_paths": _opt_str_list(body, "excludePaths", "exclude_paths"),
            "allow_subdomains": _opt_bool(body, "allowSubdomains", "allow_subdomains", default=False),
            "respect_robots": _opt_bool(body, "respectRobots", "respect_robots", default=True),
            "use_sitemap": _opt_bool(body, "useSitemap", "use_sitemap", "sitemap", default=False),
            "only_main": _opt_bool(body, "onlyMain", "only_main", default=True),
            "include_html": _opt_bool(body, "includeHtml", "include_html", default=False),
            "index": _opt_bool(body, "index", default=False),
            "escalate": _opt_escalate(body),
            "max_escalations": _opt_max_escalations(body),
            "max_tokens": _opt_max_tokens(body),
        }
        # Reject invalid regexes up-front, before a job is created.
        from .urls import compile_patterns

        compile_patterns(kwargs["include_paths"])
        compile_patterns(kwargs["exclude_paths"])
        try:
            from .urls import coerce_url, normalize_url

            normalize_url(coerce_url(url), strip_fragment=True)
        except Exception as exc:
            raise ApiError(400, "invalid_url", str(exc)) from exc

        job_id = uuid.uuid4().hex
        params = dict(kwargs)
        params["url"] = url
        app.storage.create_job("crawl", params, job_id=job_id)

        def run_job() -> None:
            try:
                app.crawl(url, job_id=job_id, **kwargs)
            except Exception as exc:  # noqa: BLE001
                app.storage.update_job(job_id, status="failed", error=app._error_payload(exc))

        thread = threading.Thread(target=run_job, name=f"sluice-crawl-{job_id[:8]}", daemon=True)
        thread.start()
        self._json(202, {"success": True, "id": job_id, "status": "running", "url": f"/v1/crawl/{job_id}"})

    # -- Firecrawl-compatible v2 routes ----------------------------------
    def _post_v2_scrape(self, body: dict[str, Any]) -> None:
        app = self.server.app
        req = parse_scrape_request(body)
        opts = req.options
        doc = app.scrape(
            req.url,
            formats=["markdown"],
            only_main=opts.only_main,
            include_html=opts.include_html,
            respect_robots=opts.respect_robots,
            cache=opts.cache,
            cache_ttl=opts.cache_ttl,
            index=opts.index,
            chunk=opts.chunk,
            max_chars=opts.max_chars,
            overlap=opts.overlap,
            escalate=opts.escalate,
            max_escalations=opts.max_escalations,
            max_tokens=opts.max_tokens,
        )
        data = sluice_doc_to_firecrawl(
            doc,
            opts.plan,
            source_url=req.url,
            warnings=opts.warnings,
            frontmatter=opts.frontmatter,
            chunk=opts.chunk,
        )
        self._json(200, {"success": True, "data": data})

    def _post_v2_map(self, body: dict[str, Any]) -> None:
        app = self.server.app
        req = parse_map_request(body)
        kwargs = dict(req.map_kwargs)
        requested_limit = int(kwargs["limit"])
        if req.sitemap_only or req.ignore_query_parameters:
            expanded = max(requested_limit * 5, requested_limit + 50)
            kwargs["limit"] = min(10000, expanded)
        entries = app.map(req.url, **kwargs)
        self._json(200, build_map_payload(entries, req))

    def _post_v2_search(self, body: dict[str, Any]) -> None:
        req = parse_search_request(body)
        self._json(200, run_compat_search(self.server.app, req))

    def _post_v2_crawl(self, body: dict[str, Any]) -> None:
        app = self.server.app
        req = parse_crawl_request(body)
        job_id = uuid.uuid4().hex
        params = dict(req.crawl_kwargs)
        params.update(
            {
                "url": req.url,
                "formats": req.options.raw_formats,
                "compat_warnings": list(req.warnings),
                "frontmatter": req.options.frontmatter,
            }
        )
        app.storage.create_job("crawl", params, job_id=job_id)

        def run_job() -> None:
            try:
                app.crawl(req.url, job_id=job_id, **req.crawl_kwargs)
            except Exception as exc:  # noqa: BLE001
                app.storage.update_job(job_id, status="failed", error=app._error_payload(exc))

        thread = threading.Thread(target=run_job, name=f"sluice-crawl-{job_id[:8]}", daemon=True)
        thread.start()
        self._json(
            200,
            {
                "success": True,
                "id": job_id,
                "url": self._base_url() + f"/v2/crawl/{job_id}",
            },
        )

    def _post_v2_batch(self, body: dict[str, Any]) -> None:
        app = self.server.app
        req = parse_batch_request(body)
        job_id = uuid.uuid4().hex
        params = dict(req.batch_kwargs)
        params.update(
            {
                "urls": list(req.urls),
                "formats": req.options.raw_formats,
                "compat_warnings": list(req.warnings),
                "frontmatter": req.options.frontmatter,
            }
        )
        app.storage.create_job("batch_scrape", params, job_id=job_id)

        def run_batch() -> None:
            try:
                execute_batch_job(app, job_id, params)
            except Exception as exc:  # noqa: BLE001
                app.storage.update_job(job_id, status="failed", error=app._error_payload(exc))

        thread = threading.Thread(target=run_batch, name=f"sluice-batch-{job_id[:8]}", daemon=True)
        thread.start()
        payload: dict[str, Any] = {
            "success": True,
            "id": job_id,
            "url": self._base_url() + f"/v2/batch/scrape/{job_id}",
        }
        if req.invalid_urls:
            payload["invalidURLs"] = list(req.invalid_urls)
        self._json(200, payload)

    # -- DELETE routes ----------------------------------------------------
    def _route_delete(self, path: str) -> None:
        if path == "/v2" or path.startswith("/v2/"):
            self._require_auth()
            self._route_delete_v2(path)
            return
        if not path.startswith("/v1/"):
            raise ApiError(404, "not_found", f"No route for DELETE {path}")
        self._require_auth()
        app = self.server.app
        if path.startswith("/v1/crawl/"):
            job_id = unquote(path[len("/v1/crawl/") :])
            job = app.storage.get_job(job_id)
            if job is None or job["kind"] != "crawl":
                raise ApiError(404, "not_found", f"Crawl job not found: {job_id}")
            if job["status"] not in ("running", "pending"):
                raise ApiError(409, "conflict", f"Crawl job is already {job['status']}")
            app.storage.request_cancel(job_id)
            self._json(202, {"success": True, "id": job_id, "status": "cancelling"})
            return
        if path.startswith("/v1/jobs/"):
            job_id = unquote(path[len("/v1/jobs/") :])
            if not app.storage.delete_job(job_id):
                raise ApiError(404, "not_found", f"Job not found: {job_id}")
            self._json(200, {"success": True, "deleted": True, "id": job_id})
            return
        if path.startswith("/v1/kb/documents/"):
            identifier = unquote(path[len("/v1/kb/documents/") :])
            deleted = app.storage.kb_delete(identifier)
            if not deleted:
                raise ApiError(404, "not_found", f"Document not found: {identifier}")
            self._json(200, {"success": True, "deleted": deleted})
            return
        raise ApiError(404, "not_found", f"No route for DELETE {path}")

    def _route_delete_v2(self, path: str) -> None:
        app = self.server.app
        if path.startswith("/v2/crawl/"):
            remainder = path[len("/v2/crawl/") :]
            job_id = unquote(remainder)
            if not job_id or "/" in job_id:
                raise ApiError(404, "not_found", f"No route for DELETE {path}")
            job = app.storage.get_job(job_id)
            if job is None or job["kind"] != "crawl":
                raise ApiError(404, "not_found", f"Crawl job not found: {job_id}")
            if job["status"] not in ("running", "pending"):
                raise CompatError(409, "conflict", f"Crawl job is already {job['status']}")
            app.storage.request_cancel(job_id)
            self._json(200, {"status": "cancelled"})
            return
        if path.startswith("/v2/batch/scrape/"):
            remainder = path[len("/v2/batch/scrape/") :]
            job_id = unquote(remainder)
            if not job_id or "/" in job_id:
                raise ApiError(404, "not_found", f"No route for DELETE {path}")
            job = app.storage.get_job(job_id)
            if job is None or job["kind"] != "batch_scrape":
                raise ApiError(404, "not_found", f"Batch scrape job not found: {job_id}")
            if job["status"] in ("running", "pending"):
                app.storage.request_cancel(job_id)
                self._json(200, {"status": "cancelled"})
            else:
                self._json(200, {"status": map_job_status(str(job["status"]))})
            return
        raise ApiError(404, "not_found", f"No route for DELETE {path}")


def openapi_spec(auth_enabled: bool = False) -> dict[str, Any]:
    """A compact OpenAPI 3.0 description of the Sluice REST API."""
    json_body = {"application/json": {"schema": {"type": "object", "additionalProperties": True}}}
    ok = {"description": "Success"}
    paths: dict[str, Any] = {
        "/health": {"get": {"summary": "Health check", "responses": {"200": ok}}},
        "/v1/scrape": {"post": {"summary": "Scrape one URL", "requestBody": {"content": json_body}, "responses": {"200": ok}}},
        "/v1/crawl": {"post": {"summary": "Start a crawl job", "requestBody": {"content": json_body}, "responses": {"202": ok}}},
        "/v1/crawl/{id}": {
            "get": {"summary": "Get crawl job status", "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "string"}}], "responses": {"200": ok}},
            "delete": {"summary": "Cancel a crawl job", "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "string"}}], "responses": {"202": ok}},
        },
        "/v1/map": {"post": {"summary": "Map a site's URLs", "requestBody": {"content": json_body}, "responses": {"200": ok}}},
        "/v1/search": {"post": {"summary": "Web search", "requestBody": {"content": json_body}, "responses": {"200": ok}}},
        "/v1/extract": {"post": {"summary": "Extract structured data", "requestBody": {"content": json_body}, "responses": {"200": ok}}},
        "/v1/batch": {"post": {"summary": "Batch scrape URLs", "requestBody": {"content": json_body}, "responses": {"200": ok}}},
        "/v1/kb/index": {"post": {"summary": "Index a URL into the knowledge base", "requestBody": {"content": json_body}, "responses": {"200": ok}}},
        "/v1/kb/search": {"post": {"summary": "Search the knowledge base", "requestBody": {"content": json_body}, "responses": {"200": ok}}},
        "/v1/jobs": {"get": {"summary": "List crawl jobs", "responses": {"200": ok}}},
        "/v1/openapi.json": {"get": {"summary": "This document", "responses": {"200": ok}}},
        "/v2/scrape": {"post": {"summary": "Firecrawl-compatible scrape", "requestBody": {"content": json_body}, "responses": {"200": ok}}},
        "/v2/crawl": {"post": {"summary": "Start a Firecrawl-compatible crawl", "requestBody": {"content": json_body}, "responses": {"200": ok}}},
        "/v2/crawl/active": {"get": {"summary": "List active crawl jobs", "responses": {"200": ok}}},
        "/v2/crawl/{id}": {
            "get": {"summary": "Get Firecrawl-compatible crawl status", "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "string"}}], "responses": {"200": ok}},
            "delete": {"summary": "Cancel a Firecrawl-compatible crawl", "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "string"}}], "responses": {"200": ok}},
        },
        "/v2/crawl/{id}/errors": {"get": {"summary": "Get crawl errors", "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "string"}}], "responses": {"200": ok}}},
        "/v2/map": {"post": {"summary": "Firecrawl-compatible map", "requestBody": {"content": json_body}, "responses": {"200": ok}}},
        "/v2/search": {"post": {"summary": "Firecrawl-compatible search", "requestBody": {"content": json_body}, "responses": {"200": ok}}},
        "/v2/batch/scrape": {"post": {"summary": "Start a Firecrawl-compatible batch scrape", "requestBody": {"content": json_body}, "responses": {"200": ok}}},
        "/v2/batch/scrape/{id}": {
            "get": {"summary": "Get batch scrape status", "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "string"}}], "responses": {"200": ok}},
            "delete": {"summary": "Cancel a batch scrape", "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "string"}}], "responses": {"200": ok}},
        },
        "/v2/batch/scrape/{id}/errors": {"get": {"summary": "Get batch scrape errors", "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "string"}}], "responses": {"200": ok}}},
    }
    spec: dict[str, Any] = {
        "openapi": "3.0.3",
        "info": {
            "title": "Sluice API",
            "version": __version__,
            "description": (
                "Local-first web knowledge engine for AI agents: scrape, crawl, map, search, extract, "
                "and a local BM25 knowledge base. Scrape/crawl/batch/extract/search/kb-index accept "
                "optional escalation controls (escalate: auto|never|browser|cloud, maxEscalations). "
                "Scrape/crawl/batch/search accept maxTokens and every scraped document carries a "
                "quality receipt plus approximate sluice-token-v1 token counts. "
                "Firecrawl-compatible /v2 routes expose scrape, crawl, map, search and batch/scrape."
            ),
        },
        "servers": [{"url": "http://127.0.0.1:8765"}],
        "paths": paths,
        "components": {
            "securitySchemes": {
                "bearerAuth": {"type": "http", "scheme": "bearer"},
            },
            "schemas": {
                "EscalationOptions": {
                    "type": "object",
                    "description": (
                        "Adaptive escalation controls. Sluice uses the stdlib fast path first, then "
                        "optionally renders unfinished pages with a local browser and/or cloud renderer."
                    ),
                    "properties": {
                        "escalate": {
                            "type": "string",
                            "enum": ["auto", "never", "browser", "cloud"],
                            "default": "auto",
                        },
                        "maxEscalations": {"type": "integer", "minimum": 0},
                    },
                },
                "EscalationInfo": {
                    "type": "object",
                    "description": "Which rendering tier produced a page, why, signals, budget and errors.",
                    "properties": {
                        "mode": {"type": "string"},
                        "tier": {"type": "string", "enum": ["fast", "browser", "cloud"]},
                        "escalated": {"type": "boolean"},
                        "reason": {"type": "string"},
                        "signals": {"type": "array", "items": {"type": "string"}},
                        "tried": {"type": "array", "items": {"type": "string"}},
                        "memory": {"type": "string"},
                        "budget": {"type": "object"},
                        "errors": {"type": "array", "items": {"type": "string"}},
                        "elapsed_ms": {"type": "number"},
                    },
                },
                "QualityReceipt": {
                    "type": "object",
                    "description": (
                        "Deterministic extraction-quality report attached to every scraped document. "
                        "Token counts use the approximate sluice-token-v1 estimator."
                    ),
                    "properties": {
                        "grade": {"type": "string", "enum": ["A", "B", "C", "D", "F"]},
                        "confidence": {"type": "number"},
                        "checks": {"type": "array", "items": {"type": "object"}},
                        "metrics": {"type": "object"},
                        "warnings": {"type": "array", "items": {"type": "string"}},
                        "token_estimator": {"type": "string"},
                        "tokens": {"type": "integer"},
                        "original_tokens": {"type": "integer"},
                        "max_tokens": {"type": "integer", "nullable": True},
                        "truncated": {"type": "boolean"},
                    },
                },
                "TokenBudget": {
                    "type": "object",
                    "description": "Optional approximate output token limit for Markdown and text.",
                    "properties": {
                        "maxTokens": {
                            "type": "integer",
                            "minimum": 1,
                            "maximum": 1000000,
                        },
                    },
                },
            },
        },
    }
    if auth_enabled:
        spec["security"] = [{"bearerAuth": []}]
    return spec


def create_server(
    app: Sluice,
    host: str = "127.0.0.1",
    port: int = 8765,
    *,
    api_key: str | None = None,
    verbose: bool = False,
) -> SluiceHTTPServer:
    return SluiceHTTPServer((host, port), app, api_key=api_key, verbose=verbose)


def serve(
    app: Sluice,
    host: str = "127.0.0.1",
    port: int = 8765,
    *,
    api_key: str | None = None,
    verbose: bool = False,
) -> None:
    """Run the REST API until interrupted."""
    server = create_server(app, host, port, api_key=api_key, verbose=verbose)
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:  # pragma: no cover - interactive
        pass
    finally:
        server.shutdown()
        server.server_close()
