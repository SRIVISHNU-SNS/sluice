"""Shared pytest fixtures: a local multi-route HTTP site used by every test.

No test in this suite touches the public internet. The fixture server below
serves HTML articles, docs pages, robots.txt, a sitemap, redirects, gzip,
flaky endpoints, JSON/text/binary payloads, DuckDuckGo-style HTML search
results, a Brave-style JSON search API and an OpenAI-compatible LLM endpoint.
"""

from __future__ import annotations

import gzip
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlsplit

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from sluice import Sluice  # noqa: E402

INDEX_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Example Site — Home</title>
<meta name="description" content="A small site for testing.">
<meta property="og:title" content="Example Site">
<meta property="og:site_name" content="Example">
<link rel="canonical" href="/">
<link rel="icon" href="/favicon.ico">
<script type="application/ld+json">{"@context": "https://schema.org", "@type": "WebSite", "name": "Example", "author": {"name": "Ada Lovelace"}}</script>
</head>
<body>
<header class="site-header"><nav><a href="/">Home</a><a href="/article">Article</a><a href="/docs/">Docs</a><a href="/about">About</a><a href="/pricing">Pricing</a></nav></header>
<main>
<h1>Welcome to Example</h1>
<p>This is the home page with plenty of interesting words about knowledge, sluices and web scraping.</p>
<p>Read the <a href="/article">featured article</a> or browse the <a href="/docs/">documentation</a>.</p>
</main>
<footer><p>Copyright Example</p></footer>
</body>
</html>
"""

ARTICLE_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>The Sluice Article</title>
<meta name="author" content="Grace Hopper">
<meta property="article:published_time" content="2024-01-02T03:04:05Z">
<meta property="og:image" content="/images/cover.png">
<meta name="keywords" content="water, web, testing">
<meta name="twitter:card" content="summary_large_image">
<script type="application/ld+json">
{"@context": "https://schema.org", "@type": "Article", "headline": "The Sluice Article", "author": {"@type": "Person", "name": "Grace Hopper"}}
</script>
</head>
<body>
<nav class="site-nav"><a href="/">Home</a> <a href="/about">About</a></nav>
<article class="post-content">
<h1>The Sluice Article</h1>
<p class="byline">By <strong>Grace Hopper</strong></p>
<h2>Introduction</h2>
<p>Great sluices separate signal from <em>noise</em> using <a href="/docs/install">installation guides</a> and <code>clean_markdown()</code>.</p>
<h2>Features</h2>
<ul>
<li>Fast</li>
<li>Clean
<ul><li>Readable</li><li>Deterministic</li></ul>
</li>
</ul>
<pre><code class="language-python">def hello():
    print("world")
</code></pre>
<table>
<thead><tr><th>Name</th><th align="right">Score</th></tr></thead>
<tbody><tr><td>Alpha</td><td>10</td></tr><tr><td>Beta | Gamma</td><td>20</td></tr></tbody>
</table>
<blockquote><p>Simplicity is prerequisite for reliability.</p></blockquote>
<img src="/images/cover.png" alt="Cover image">
</article>
<aside class="sidebar"><p>Sidebar noise that should never appear.</p></aside>
<section id="comments"><p>Great post! First!</p></section>
<footer><p>Footer noise</p></footer>
</body>
</html>
"""

DOCS_INDEX_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Documentation</title></head>
<body>
<nav><a href="/">Home</a></nav>
<main>
<h1>Documentation</h1>
<p>Everything you need to know about using Sluice in production web pipelines.</p>
<ul><li><a href="/docs/install">Installation</a></li><li><a href="/docs/usage">Usage</a></li></ul>
</main>
<footer>Footer</footer>
</body></html>
"""

DOCS_INSTALL_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Installation — Docs</title></head>
<body>
<nav><a href="/">Home</a> <a href="/docs/">Docs</a></nav>
<main>
<h1>Installation</h1>
<p>Install Sluice with zero dependencies: <code>pip install sluice-web</code> and start scraping pages today.</p>
<h2>Requirements</h2>
<p>You need Python 3.11 or newer. Then read the <a href="/docs/usage">usage guide</a>.</p>
</main>
<footer>Footer</footer>
</body></html>
"""

DOCS_USAGE_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Usage — Docs</title></head>
<body>
<main>
<h1>Usage</h1>
<p>Call the scraper from Python or the command line and receive clean Markdown for every page.</p>
<pre><code>sluice scrape https://example.com</code></pre>
<p>See also the <a href="/docs/install">installation page</a> and the <a href="/about">about page</a>.</p>
</main>
</body></html>
"""

ABOUT_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>About Example</title></head>
<body>
<main><h1>About Example</h1>
<p>Example is a small website used to exercise every feature of the Sluice web knowledge engine.</p>
<p>Learn more by reading the <a href="/article">article</a> or the <a href="/docs/">docs</a>.</p></main>
</body></html>
"""

PRICING_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Pricing</title></head>
<body>
<main><h1>Pricing</h1>
<p>Every plan includes unlimited local scraping, crawling and search with no hidden fees.</p>
<p>Compare with the <a href="/about">about page</a> and the <a href="/article">article</a>.</p></main>
</body></html>
"""

SECRET_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Secret</title></head>
<body><main><h1>Secret</h1><p>This private page should not be crawled by polite robots.</p></main></body></html>
"""

NOT_FOUND_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Not Found</title></head>
<body><main><h1>Not Found</h1><p>The page you requested does not exist.</p></main></body></html>
"""

FLAKY_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Flaky</title></head>
<body><main><h1>Flaky</h1><p>This page succeeded after a transient failure on the server.</p></main></body></html>
"""

GZIP_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Compressed Page</title></head>
<body><main><h1>Compressed Page</h1><p>This page was compressed with gzip during transfer and decoded transparently.</p></main></body></html>
"""

TINY_HTML = """<!doctype html>
<html><head><title>Tiny</title></head><body><p>Hi</p></body></html>
"""

JS_SHELL_HTML = """<!doctype html>
<html><head><meta charset="utf-8"><title>JS Shell</title></head>
<body><div id="root"></div><script src="/app.js"></script></body></html>
"""

JS_LOADING_HTML = """<!doctype html>
<html><head><meta charset="utf-8"><title>JS Loading</title></head>
<body><div id="app">Loading...</div><script src="/app.js"></script></body></html>
"""

NOSCRIPT_WALL_HTML = """<!doctype html>
<html><head><meta charset="utf-8"><title>Enable JavaScript</title></head>
<body>
<noscript><p>Please enable JavaScript and cookies in your browser to view this page. This application requires JavaScript to run.</p></noscript>
<div id="root"></div>
</body></html>
"""

CHALLENGE_HTML = """<!doctype html>
<html><head><meta charset="utf-8"><title>Just a moment...</title></head>
<body><h1>Checking your browser before accessing the site</h1><p>Just a moment...</p></body></html>
"""


def _ssr_docs_index(base: str) -> str:
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>App Docs</title></head>
<body>
<main>
<h1>App Docs</h1>
<p>This documentation section is rendered on the server and links to every guide page.</p>
<ul><li><a href="{base}/app/docs/page1">Page One</a></li><li><a href="{base}/app/docs/page2">Page Two</a></li></ul>
</main>
</body></html>
"""


def _ssr_docs_page(base: str, name: str) -> str:
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>App Docs — {name}</title></head>
<body>
<main>
<h1>{name}</h1>
<p>This server-rendered documentation page has plenty of useful words so the fast path can return it immediately without any browser rendering.</p>
<p>Continue to the <a href="{base}/app/docs/page2">next page</a> or return to the <a href="{base}/app/docs/">docs index</a>.</p>
</main>
</body></html>
"""


def _cloud_rendered_html(url: str) -> str:
    path = urlsplit(url).path or "/"
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Rendered {path}</title></head>
<body>
<main>
<h1>Rendered page for {path}</h1>
<p>This content was produced by the cloud renderer after JavaScript execution completed on the page.</p>
<p>It contains plenty of words, headings and links so Sluice can extract clean Markdown and metadata from it.</p>
<p><a href="/article">Related article</a> and <a href="/docs/">documentation</a>.</p>
</main>
</body></html>
"""

DDG_HTML_TEMPLATE = """<!doctype html>
<html><head><title>DuckDuckGo</title></head><body>
<div class="results">
  <div class="result">
    <a class="result__a" href="//duckduckgo.com/l/?uddg={article}&amp;rut=abc">Featured Sluice Article</a>
    <a class="result__snippet" href="#">A great <b>article</b> about sluices and clean Markdown.</a>
  </div>
  <div class="result">
    <a class="result__a" href="{base}/docs/install">Install Guide</a>
    <div class="result__snippet">How to install Sluice with zero dependencies.</div>
  </div>
  <div class="result">
    <a class="result__a" href="https://example.invalid/external">External Result</a>
    <span class="result__snippet">An external result that is never fetched.</span>
  </div>
</div>
</body></html>
"""


class SiteState:
    def __init__(self) -> None:
        self.base = ""
        self.flaky_hits = 0
        self.requests: list[tuple[str, str]] = []
        self.llm_requests: list[dict[str, Any]] = []
        self.cloud_requests: list[dict[str, Any]] = []
        self.spa_ssr = True
        self.last_headers: dict[str, str] = {}


class SiteServer:
    def __init__(self, state: SiteState, base: str) -> None:
        self.state = state
        self.base = base

    def url(self, path: str = "/") -> str:
        if path.startswith("http://") or path.startswith("https://"):
            return path
        return self.base + path

    def reset(self) -> None:
        self.state.flaky_hits = 0
        self.state.requests.clear()
        self.state.llm_requests.clear()
        self.state.cloud_requests.clear()
        self.state.spa_ssr = True
        self.state.last_headers.clear()


def _make_handler(state: SiteState) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
            return

        # -- response helpers ---------------------------------------------
        def _send(
            self,
            status: int,
            body: bytes,
            content_type: str = "text/html; charset=utf-8",
            headers: dict[str, str] | None = None,
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _html(self, html: str, status: int = 200, headers: dict[str, str] | None = None) -> None:
            self._send(status, html.encode("utf-8"), "text/html; charset=utf-8", headers)

        # -- GET routes ----------------------------------------------------
        def do_GET(self) -> None:  # noqa: N802
            state.requests.append((self.command, self.path))
            state.last_headers = {k.lower(): v for k, v in self.headers.items()}
            parts = urlsplit(self.path)
            path = parts.path
            base = state.base

            if path == "/":
                self._html(INDEX_HTML)
            elif path == "/article":
                self._html(ARTICLE_HTML)
            elif path == "/docs/":
                self._html(DOCS_INDEX_HTML)
            elif path == "/docs":
                self._send(301, b"", "text/html", {"Location": base + "/docs/"})
            elif path == "/docs/install":
                self._html(DOCS_INSTALL_HTML)
            elif path == "/docs/usage":
                self._html(DOCS_USAGE_HTML)
            elif path == "/about":
                self._html(ABOUT_HTML)
            elif path == "/pricing":
                self._html(PRICING_HTML)
            elif path == "/private/secret":
                self._html(SECRET_HTML)
            elif path == "/status/404":
                self._html(NOT_FOUND_HTML, status=404)
            elif path == "/status/500":
                self._html("<html><body><h1>Server Error</h1></body></html>", status=500)
            elif path == "/status/403":
                self._html("<html><body><h1>Forbidden</h1></body></html>", status=403)
            elif path == "/flaky":
                state.flaky_hits += 1
                if state.flaky_hits <= 2:
                    self._html("<html><body><h1>Try again</h1></body></html>", status=503, headers={"Retry-After": "0"})
                else:
                    self._html(FLAKY_HTML)
            elif path == "/redirect":
                self._send(302, b"", "text/html", {"Location": base + "/article"})
            elif path == "/gzip":
                raw = gzip.compress(GZIP_HTML.encode("utf-8"))
                self._send(200, raw, "text/html; charset=utf-8", {"Content-Encoding": "gzip"})
            elif path == "/api.json":
                self._send(
                    200,
                    json.dumps({"name": "sluice", "items": [1, 2, 3], "nested": {"ok": True}}).encode("utf-8"),
                    "application/json",
                )
            elif path == "/plain.txt":
                self._send(200, b"Hello plain text.\nSecond line.", "text/plain; charset=utf-8")
            elif path == "/file.bin":
                self._send(200, b"%PDF-1.4 fake binary content", "application/pdf")
            elif path == "/tiny":
                self._html(TINY_HTML)
            elif path == "/js-shell":
                self._html(JS_SHELL_HTML)
            elif path == "/js-loading":
                self._html(JS_LOADING_HTML)
            elif path == "/noscript":
                self._html(NOSCRIPT_WALL_HTML)
            elif path == "/challenge":
                self._html(CHALLENGE_HTML)
            elif path == "/cloud-md":
                self._html(JS_SHELL_HTML)
            elif path == "/app/docs/":
                if state.spa_ssr:
                    self._html(_ssr_docs_index(base))
                else:
                    self._html(JS_SHELL_HTML)
            elif path == "/app/docs/page1":
                if state.spa_ssr:
                    self._html(_ssr_docs_page(base, "Page One"))
                else:
                    self._html(JS_SHELL_HTML)
            elif path == "/app/docs/page2":
                if state.spa_ssr:
                    self._html(_ssr_docs_page(base, "Page Two"))
                else:
                    self._html(JS_SHELL_HTML)
            elif path == "/robots.txt":
                robots = (
                    "User-agent: *\n"
                    "Disallow: /private/\n"
                    "Allow: /\n"
                    f"Sitemap: {base}/sitemap.xml\n"
                )
                self._send(200, robots.encode("utf-8"), "text/plain; charset=utf-8")
            elif path == "/sitemap.xml":
                sitemap = f"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url><loc>{base}/article</loc></url>
  <url><loc>{base}/docs/</loc></url>
  <url><loc>{base}/docs/install</loc></url>
  <url><loc>{base}/about</loc></url>
  <url><loc>{base}/private/secret</loc></url>
  <url><loc>{base}/file.bin</loc></url>
</urlset>
"""
                self._send(200, sitemap.encode("utf-8"), "application/xml; charset=utf-8")
            elif path == "/sitemap-index.xml":
                sitemap = f"""<?xml version="1.0" encoding="UTF-8"?>
<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <sitemap><loc>{base}/nested-sitemap.xml</loc></sitemap>
</sitemapindex>
"""
                self._send(200, sitemap.encode("utf-8"), "application/xml; charset=utf-8")
            elif path == "/nested-sitemap.xml":
                sitemap = f"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url><loc>{base}/article</loc></url>
  <url><loc>{base}/about</loc></url>
</urlset>
"""
                self._send(200, sitemap.encode("utf-8"), "application/xml; charset=utf-8")
            elif path == "/ddg":
                query = (parse_qs(parts.query).get("q") or [""])[0]
                if "rate-limit" in query:
                    self._html("<html><body>blocked</body></html>", status=429)
                    return
                article = quote(base + "/article", safe="")
                html = DDG_HTML_TEMPLATE.format(article=article, base=base)
                self._html(html)
            elif path == "/brave":
                token = self.headers.get("X-Subscription-Token", "")
                if token != "test-brave-key":
                    self._send(401, b'{"error":"unauthorized"}', "application/json")
                    return
                payload = {
                    "web": {
                        "results": [
                            {"title": "Brave Result One", "url": base + "/article", "description": "From Brave."},
                            {"title": "Brave Result Two", "url": base + "/docs/install", "description": "Install from Brave."},
                        ]
                    }
                }
                self._send(200, json.dumps(payload).encode("utf-8"), "application/json")
            else:
                self._html(NOT_FOUND_HTML, status=404)

        # -- POST routes ---------------------------------------------------
        def do_POST(self) -> None:  # noqa: N802
            state.requests.append((self.command, self.path))
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b""
            if self.path == "/llm/chat/completions":
                if self.headers.get("Authorization") != "Bearer test-llm-key":
                    self._send(401, b'{"error":"bad key"}', "application/json")
                    return
                try:
                    payload = json.loads(raw.decode("utf-8"))
                except ValueError:
                    self._send(400, b'{"error":"bad json"}', "application/json")
                    return
                state.llm_requests.append(payload)
                content = '```json\n{"summary": "A crisp summary", "tags": ["knowledge", "markdown"], "count": 3}\n```'
                body = {
                    "id": "chatcmpl-test",
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": content}}],
                }
                self._send(200, json.dumps(body).encode("utf-8"), "application/json")
            elif self.path == "/llm/bad":
                if self.headers.get("Authorization") != "Bearer test-llm-key":
                    self._send(401, b'{"error":"bad key"}', "application/json")
                    return
                body = {"choices": [{"message": {"content": "not json at all"}}]}
                self._send(200, json.dumps(body).encode("utf-8"), "application/json")
            elif self.path == "/cloud/fail":
                self._send(500, b'{"error":"renderer exploded"}', "application/json")
            elif self.path == "/cloud/render":
                if self.headers.get("Authorization") != "Bearer test-cloud-key":
                    self._send(401, b'{"error":"unauthorized"}', "application/json")
                    return
                try:
                    payload = json.loads(raw.decode("utf-8"))
                except ValueError:
                    self._send(400, b'{"error":"bad json"}', "application/json")
                    return
                state.cloud_requests.append(
                    {
                        "url": payload.get("url"),
                        "formats": payload.get("formats"),
                        "authorization": self.headers.get("Authorization"),
                    }
                )
                target = str(payload.get("url") or "")
                if "/cloud-md" in target:
                    body = {
                        "success": True,
                        "data": {
                            "markdown": "# Rendered Markdown\n\nThis cloud renderer returned Markdown only, with enough words to be clearly complete content.",
                            "metadata": {"url": target},
                        },
                    }
                else:
                    body = {
                        "success": True,
                        "data": {
                            "html": _cloud_rendered_html(target),
                            "markdown": f"# Rendered page for {urlsplit(target).path or '/'}",
                            "metadata": {"url": target},
                        },
                    }
                self._send(200, json.dumps(body).encode("utf-8"), "application/json")
            else:
                self._send(404, b'{"error":"not found"}', "application/json")

    return Handler


class _HTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


@pytest.fixture(scope="session")
def site() -> Any:
    state = SiteState()
    server = _HTTPServer(("127.0.0.1", 0), _make_handler(state))
    host, port = server.server_address[:2]
    state.base = f"http://127.0.0.1:{port}"
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
    thread.start()
    wrapper = SiteServer(state, state.base)
    try:
        yield wrapper
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture()
def clean_site(site: SiteServer) -> SiteServer:
    site.reset()
    return site


@pytest.fixture()
def home(tmp_path: Path) -> Path:
    path = tmp_path / "sluice-home"
    path.mkdir()
    return path


@pytest.fixture()
def app(tmp_path: Path, home: Path) -> Any:
    application = Sluice(home=home, env={}, cache=False)
    try:
        yield application
    finally:
        application.close()


@pytest.fixture()
def cached_app(tmp_path: Path, home: Path) -> Any:
    application = Sluice(home=home, env={}, cache=True, cache_ttl=3600)
    try:
        yield application
    finally:
        application.close()
