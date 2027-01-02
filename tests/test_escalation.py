"""Tests for adaptive escalation: detection, renderers, memory and budgets.

Every test is fully offline. Browser rendering is exercised through a tiny fake
Chromium-compatible subprocess script and cloud rendering through the fixture
HTTP server's Firecrawl-compatible endpoint.
"""

from __future__ import annotations

import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest

from sluice.config import Config
from sluice.errors import ConfigError, EscalationError, EscalationUnavailableError
from sluice.escalation import (
    MODES,
    SIGNALS,
    BrowserRenderer,
    CloudRenderer,
    EscalationBudget,
    EscalationManager,
    detect_escalation_signals,
    memory_key,
    normalize_mode,
    summarize_escalations,
)
from sluice.search import SearchClient

_BROWSER_SCRIPT = """\
import sys
import time
from urllib.parse import urlsplit

url = sys.argv[1] if len(sys.argv) > 1 else ""
log_path = __LOG__
mode = __MODE__

with open(log_path, "a", encoding="utf-8") as handle:
    handle.write(url + "\\n")

if mode == "fail":
    sys.stderr.write("browser exploded\\n")
    sys.exit(2)
if mode == "empty":
    sys.exit(0)
if mode == "slow":
    time.sleep(5)
    sys.exit(0)
if mode == "incomplete":
    sys.stdout.write(
        '<!doctype html><html><head><title>Still loading</title></head>'
        '<body><div id="root"></div><script src="/app.js"></script></body></html>'
    )
    sys.exit(0)

parts = urlsplit(url)
path = parts.path or "/"
links = ""
if path.startswith("/app/docs"):
    origin = parts.scheme + "://" + parts.netloc
    links = (
        '<p><a href="' + origin + '/app/docs/page1">Page One</a> '
        '<a href="' + origin + '/app/docs/page2">Page Two</a></p>'
    )
html = (
    '<!doctype html><html lang="en"><head><meta charset="utf-8">'
    "<title>Rendered " + path + "</title></head>"
    "<body><main><h1>Rendered " + path + "</h1>"
    "<p>This page was rendered by the local headless browser after JavaScript "
    "execution completed successfully on the client side.</p>"
    "<p>It includes enough visible text, headings and structure for Sluice to "
    "extract clean Markdown from the rendered result.</p>"
    + links
    + "</main></body></html>"
)
sys.stdout.write(html)
"""


def _make_browser(tmp_path: Path, *, mode: str = "ok", name: str | None = None) -> tuple[str, Path]:
    """Write a fake browser subprocess script and return ``(command, log_path)``."""
    log_path = tmp_path / (name or f"browser-{mode}.log")
    script = tmp_path / f"fake_browser_{mode}_{name or 'default'}.py"
    script.write_text(
        _BROWSER_SCRIPT.replace("__LOG__", repr(str(log_path))).replace("__MODE__", repr(mode)),
        encoding="utf-8",
    )
    command = f'"{sys.executable}" "{script}" {{url}}'
    return command, log_path


def _browser_calls(log_path: Path) -> list[str]:
    if not log_path.exists():
        return []
    return [line for line in log_path.read_text(encoding="utf-8").splitlines() if line]


def _configure_cloud(app, clean_site, path: str = "/cloud/render", key: str | None = "test-cloud-key") -> None:
    app.config.cloud_endpoint = clean_site.url(path)
    app.config.cloud_api_key = key


# ---------------------------------------------------------------------------
# Signals and small helpers
# ---------------------------------------------------------------------------


def test_detect_escalation_signals_order_and_precision() -> None:
    assert detect_escalation_signals("") == []
    assert detect_escalation_signals("   ") == []
    assert detect_escalation_signals("<html><body><p>Hi</p></body></html>") == []
    assert detect_escalation_signals(
        "<html><body><article><h1>Normal article</h1>"
        "<p>This is a normal server-rendered article with plenty of words for readers.</p>"
        "</article></body></html>"
    ) == []

    combined = (
        "<html><body><h1>Just a moment</h1><div id=\"root\"></div>"
        "<noscript>Please enable JavaScript and cookies to continue.</noscript>"
        "<script src=\"/app.js\"></script></body></html>"
    )
    assert detect_escalation_signals(combined) == list(SIGNALS)
    assert SIGNALS == ("challenge", "empty_app_root", "noscript_wall", "low_text")

    assert "challenge" in detect_escalation_signals(
        "<html><body><h1>Checking your browser</h1><p>Verify you are human</p></body></html>"
    )
    assert "challenge" in detect_escalation_signals(
        "<html><body><div class='cf-chl-widget'></div></body></html>"
    )
    for root_id in ("root", "__next", "__nuxt", "app"):
        assert "empty_app_root" in detect_escalation_signals(
            f"<html><body><div id=\"{root_id}\"></div></body></html>"
        )
    # Text or media inside an app root means it is not an empty shell.
    for markup in (
        "<html><body><div id=\"root\">Ready</div></body></html>",
        "<html><body><div id=\"app\"><img src=\"/a.png\"></div></body></html>",
    ):
        assert "empty_app_root" not in detect_escalation_signals(markup)
    assert detect_escalation_signals(
        "<html><body><noscript>Please enable JavaScript and cookies in your browser to continue.</noscript></body></html>"
    ) == ["noscript_wall"]
    assert detect_escalation_signals(
        "<html><body><p>Short</p><div id=\"app\">Loading...</div><script src=\"/app.js\"></script></body></html>"
    ) == ["low_text"]
    # low_text requires script/SPA markers; a plain tiny page stays fast.
    assert detect_escalation_signals("<html><body><p>Hi</p></body></html>") == []


def test_normalize_mode_and_memory_key() -> None:
    assert MODES == ("auto", "never", "browser", "cloud")
    assert normalize_mode(" AUTO ") == "auto"
    assert normalize_mode("Never") == "never"
    assert normalize_mode(None) == "auto"
    assert normalize_mode(None, default="cloud") == "cloud"
    for bad in ("fast", "", "headless", 5, True):
        with pytest.raises(ConfigError):
            normalize_mode(bad)

    assert memory_key("https://Example.COM:8080/") == ("example.com", "/", "example.com|/")
    assert memory_key("https://example.com/a") == ("example.com", "/", "example.com|/")
    assert memory_key("https://example.com/app/") == ("example.com", "/app/", "example.com|/app/")
    assert memory_key("https://example.com/app/docs/page1?q=1") == (
        "example.com",
        "/app/",
        "example.com|/app/",
    )
    assert memory_key("https://example.com/docs/install") == (
        "example.com",
        "/docs/",
        "example.com|/docs/",
    )


def test_budget_limits_and_thread_safety() -> None:
    budget = EscalationBudget(2)
    assert budget.snapshot() == {"limit": 2, "used": 0, "remaining": 2}
    assert budget.try_consume() is True
    assert budget.try_consume() is True
    assert budget.try_consume() is False
    assert budget.used == 2 and budget.remaining == 0
    assert budget.snapshot() == {"limit": 2, "used": 2, "remaining": 0}

    for bad in (-1, 1.5, True, "2"):
        with pytest.raises(ConfigError):
            EscalationBudget(bad)  # type: ignore[arg-type]

    shared = EscalationBudget(5)
    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(lambda _: shared.try_consume(), range(50)))
    assert outcomes.count(True) == 5
    assert shared.used == 5 and shared.remaining == 0


def test_summarize_escalations() -> None:
    class Doc:
        def __init__(self, tier: str, escalated: bool, memory: str, signals: list[str]) -> None:
            self.escalation = SimpleNamespace(
                tier=tier, escalated=escalated, memory=memory, signals=signals
            )

    docs = [
        Doc("browser", True, "stored", ["empty_app_root", "low_text"]),
        Doc("browser", True, "hit", []),
        Doc("fast", False, "miss", []),
    ]
    summary = summarize_escalations(docs, EscalationBudget(3))  # type: ignore[arg-type]
    assert summary == {
        "escalated": 2,
        "tiers": {"browser": 2, "fast": 1},
        "memory_hits": 1,
        "signals": {"empty_app_root": 1, "low_text": 1},
        "budget": {"limit": 3, "used": 0, "remaining": 3},
    }


# ---------------------------------------------------------------------------
# Fast path, modes and rendering tiers
# ---------------------------------------------------------------------------


def test_fast_path_default_has_zero_browser_overhead(clean_site, app, tmp_path: Path) -> None:
    command, log = _make_browser(tmp_path)
    app.config.browser_command = command

    doc = app.scrape(clean_site.url("/article"))
    assert doc.escalation.tier == "fast"
    assert doc.escalation.escalated is False
    assert doc.escalation.mode == "auto"
    assert doc.escalation.reason == "fast path (content looks complete)"
    assert doc.escalation.signals == [] and doc.escalation.tried == []
    assert doc.escalation.memory == "miss"
    assert doc.escalation.budget == {"limit": 10, "used": 0, "remaining": 10}
    assert "# The Sluice Article" in doc.markdown
    assert _browser_calls(log) == []

    tiny = app.scrape(clean_site.url("/tiny"))
    assert tiny.escalation.tier == "fast" and tiny.escalation.escalated is False
    assert tiny.escalation.signals == []
    assert _browser_calls(log) == []
    assert clean_site.state.cloud_requests == []

    payload = doc.to_dict(include_html=True, include_chunks=True)
    assert set(payload["escalation"]) >= {
        "mode",
        "tier",
        "escalated",
        "reason",
        "signals",
        "tried",
        "memory",
        "budget",
        "errors",
        "elapsed_ms",
    }
    assert doc.to_dict()["escalation"]["tier"] == "fast"


def test_mode_never_skips_detection_and_browser(clean_site, app, tmp_path: Path) -> None:
    command, log = _make_browser(tmp_path)
    app.config.browser_command = command

    doc = app.scrape(clean_site.url("/js-shell"), escalate="never")
    assert doc.escalation.mode == "never"
    assert doc.escalation.tier == "fast"
    assert doc.escalation.escalated is False
    assert doc.escalation.reason == "escalation disabled (mode=never)"
    assert doc.escalation.tried == [] and doc.escalation.signals == []
    assert doc.escalation.budget["used"] == 0
    assert _browser_calls(log) == []
    assert app.escalation_memory() == []


@pytest.mark.parametrize(
    ("path", "expected_signal"),
    [
        ("/js-shell", "empty_app_root"),
        ("/js-loading", "low_text"),
        ("/noscript", "noscript_wall"),
        ("/challenge", "challenge"),
    ],
)
def test_auto_detects_signals_and_renders_locally(
    clean_site, app, tmp_path: Path, path: str, expected_signal: str
) -> None:
    command, log = _make_browser(tmp_path)
    app.config.browser_command = command
    url = clean_site.url(path)

    doc = app.scrape(url)
    info = doc.escalation
    assert info.tier == "browser"
    assert info.escalated is True
    assert expected_signal in info.signals
    assert info.tried == ["browser"]
    assert info.memory == "stored"
    assert info.errors == []
    assert "signals detected" in info.reason and "browser rendered content" in info.reason
    assert info.budget == {"limit": 10, "used": 1, "remaining": 9}
    assert f"Rendered {path}" in doc.markdown
    assert "local headless browser" in doc.markdown
    assert doc.metadata.source == "html"
    assert _browser_calls(log) == [url]
    assert clean_site.state.cloud_requests == []

    rows = app.escalation_memory()
    assert len(rows) == 1
    assert rows[0]["host"] == "127.0.0.1"
    assert rows[0]["tier"] == "browser"
    assert expected_signal in rows[0]["reason"]
    assert rows[0]["hits"] == 0
    assert app.clear_escalation_memory() == 1
    assert app.escalation_memory() == []


def test_auto_browser_failure_falls_back_to_fast_with_errors(
    clean_site, app, tmp_path: Path
) -> None:
    command, log = _make_browser(tmp_path, mode="fail")
    app.config.browser_command = command
    url = clean_site.url("/js-shell")

    doc = app.scrape(url)
    info = doc.escalation
    assert info.tier == "fast" and info.escalated is False
    assert info.tried == ["browser", "cloud"]
    assert len(info.errors) == 2
    assert "browser render failed" in info.errors[0]
    assert "cloud renderer is not configured" in info.errors[1]
    assert "escalation did not improve the page" in info.reason
    assert "empty_app_root" in info.signals
    assert info.budget == {"limit": 10, "used": 2, "remaining": 8}
    assert doc.metadata.title == "JS Shell"
    assert _browser_calls(log) == [url]
    assert app.escalation_memory() == []


def test_auto_browser_incomplete_rendering_tries_cloud(
    clean_site, app, tmp_path: Path
) -> None:
    command, log = _make_browser(tmp_path, mode="incomplete")
    app.config.browser_command = command
    _configure_cloud(app, clean_site)
    url = clean_site.url("/js-shell")

    doc = app.scrape(url)
    info = doc.escalation
    assert info.tier == "cloud" and info.escalated is True
    assert info.tried == ["browser", "cloud"]
    assert any("still appears incomplete" in error for error in info.errors)
    assert "cloud rendered content" in info.reason
    assert "cloud renderer" in doc.markdown
    assert info.memory == "stored"
    assert info.budget["used"] == 2
    assert _browser_calls(log) == [url]
    assert len(clean_site.state.cloud_requests) == 1
    assert app.escalation_memory()[0]["tier"] == "cloud"


def test_auto_incomplete_rendering_without_cloud_falls_back_fast(
    clean_site, app, tmp_path: Path
) -> None:
    command, log = _make_browser(tmp_path, mode="incomplete")
    app.config.browser_command = command

    doc = app.scrape(clean_site.url("/js-shell"))
    info = doc.escalation
    assert info.tier == "fast" and info.escalated is False
    assert info.tried == ["browser", "cloud"]
    assert any("still appears incomplete" in error for error in info.errors)
    assert any("cloud renderer is not configured" in error for error in info.errors)
    assert "escalation did not improve the page" in info.reason
    assert doc.metadata.title == "JS Shell"
    assert _browser_calls(log) == [clean_site.url("/js-shell")]


def test_browser_timeout_falls_back_to_fast(clean_site, app, tmp_path: Path) -> None:
    command, _ = _make_browser(tmp_path, mode="slow")
    app.config.browser_command = command
    app.config.browser_timeout = 0.5

    started = time.monotonic()
    doc = app.scrape(clean_site.url("/js-shell"))
    assert time.monotonic() - started < 4.0
    info = doc.escalation
    assert info.tier == "fast" and info.escalated is False
    assert "timed out" in info.errors[0]
    assert info.tried == ["browser", "cloud"]


def test_browser_disabled_falls_back_to_cloud_and_remembers_cloud(
    clean_site, app
) -> None:
    app.config.browser_command = ""
    _configure_cloud(app, clean_site)
    url = clean_site.url("/js-shell")

    doc = app.scrape(url)
    info = doc.escalation
    assert info.tier == "cloud" and info.escalated is True
    assert info.tried == ["browser", "cloud"]
    assert any("local browser disabled" in error for error in info.errors)
    assert "cloud rendered content" in info.reason
    assert "cloud renderer" in doc.markdown
    assert info.memory == "stored"
    assert info.budget["used"] == 2
    assert clean_site.state.cloud_requests == [
        {
            "url": url,
            "formats": ["markdown", "html"],
            "authorization": "Bearer test-cloud-key",
        }
    ]
    assert app.escalation_memory()[0]["tier"] == "cloud"

    # Fresh cloud memory: call the cloud renderer directly and skip the fast path.
    get_count = sum(1 for method, _ in clean_site.state.requests if method == "GET")
    cloud_before = len(clean_site.state.cloud_requests)
    second = app.scrape(url)
    assert second.escalation.tier == "cloud"
    assert second.escalation.memory == "hit"
    assert second.escalation.tried == ["cloud"]
    assert second.escalation.reason.startswith("site memory hit (cloud")
    assert second.escalation.budget["used"] == 1
    assert sum(1 for method, _ in clean_site.state.requests if method == "GET") == get_count
    assert len(clean_site.state.cloud_requests) == cloud_before + 1


def test_forced_modes_and_renderer_errors(clean_site, app, tmp_path: Path) -> None:
    command, log = _make_browser(tmp_path)
    app.config.browser_command = command

    # Forced browser rendering works even on a complete page, but does not use memory.
    doc = app.scrape(clean_site.url("/article"), escalate="browser")
    assert doc.escalation.tier == "browser"
    assert doc.escalation.escalated is True
    assert doc.escalation.reason == "forced browser rendering"
    assert doc.escalation.tried == ["browser"]
    assert doc.escalation.memory == "miss"
    assert "Rendered /article" in doc.markdown
    assert _browser_calls(log) == [clean_site.url("/article")]
    assert app.escalation_memory() == []

    # Forced browser failures surface instead of silently falling back.
    failing_command, _ = _make_browser(tmp_path, mode="fail")
    app.config.browser_command = failing_command
    with pytest.raises(EscalationError) as failed:
        app.scrape(clean_site.url("/js-shell"), escalate="browser")
    assert "browser render failed" in failed.value.message

    empty_command, _ = _make_browser(tmp_path, mode="empty")
    app.config.browser_command = empty_command
    with pytest.raises(EscalationError) as empty:
        app.scrape(clean_site.url("/js-shell"), escalate="browser")
    assert "no HTML output" in empty.value.message

    app.config.browser_command = ""
    with pytest.raises(EscalationUnavailableError):
        app.scrape(clean_site.url("/js-shell"), escalate="browser")

    with pytest.raises(EscalationUnavailableError):
        app.scrape(clean_site.url("/js-shell"), escalate="cloud")


def test_cloud_markdown_only_and_cloud_http_errors(clean_site, app) -> None:
    _configure_cloud(app, clean_site)
    url = clean_site.url("/cloud-md")

    doc = app.scrape(url, escalate="cloud", include_html=True)
    info = doc.escalation
    assert info.tier == "cloud" and info.escalated is True
    assert info.reason == "forced cloud rendering"
    assert info.tried == ["cloud"] and info.budget["used"] == 1
    assert doc.metadata.source == "text"
    assert doc.raw_html is None
    assert "html" not in doc.to_dict(include_html=True)
    assert doc.markdown.startswith("# Rendered Markdown")
    assert doc.text == doc.markdown
    assert doc.links == []
    assert doc.metadata.content_type == "text/markdown"
    assert clean_site.state.cloud_requests == [
        {
            "url": url,
            "formats": ["markdown", "html"],
            "authorization": "Bearer test-cloud-key",
        }
    ]

    # Browser disabled + cloud returns HTTP 500 -> auto falls back to the fast path.
    app.config.browser_command = ""
    _configure_cloud(app, clean_site, path="/cloud/fail")
    fallback = app.scrape(clean_site.url("/js-shell"))
    assert fallback.escalation.tier == "fast"
    assert fallback.escalation.tried == ["browser", "cloud"]
    assert any("HTTP 500" in error for error in fallback.escalation.errors)
    assert "escalation did not improve the page" in fallback.escalation.reason
    assert fallback.metadata.title == "JS Shell"

    # Wrong API key surfaces the 401 detail.
    _configure_cloud(app, clean_site, key="wrong-key")
    with pytest.raises(EscalationError) as unauthorized:
        app.scrape(clean_site.url("/js-shell"), escalate="cloud")
    assert "HTTP 401" in unauthorized.value.message


def test_browser_renderer_command_construction(monkeypatch, tmp_path: Path) -> None:
    renderer = BrowserRenderer(
        SimpleNamespace(browser_command="mybrowser --flag {url}", browser_wait_ms=123)
    )
    command, profile = renderer._command("http://example.test/a")
    assert command == ["mybrowser", "--flag", "http://example.test/a"]
    assert profile is None

    renderer = BrowserRenderer(SimpleNamespace(browser_command="mybrowser", browser_wait_ms=1500))
    command, profile = renderer._command("http://example.test/a")
    assert profile is not None
    try:
        assert command[0] == "mybrowser"
        assert "--headless=new" in command and "--dump-dom" in command
        assert "--virtual-time-budget=1500" in command
        assert any(token.startswith("--user-data-dir=") for token in command)
        assert command[-1] == "http://example.test/a"
        assert Path(profile).is_dir()
    finally:
        shutil.rmtree(profile, ignore_errors=True)

    with pytest.raises(EscalationUnavailableError):
        BrowserRenderer(SimpleNamespace(browser_command=""))._command("http://example.test/")

    import sluice.escalation as escalation_module

    monkeypatch.setattr(escalation_module, "_auto_detect_browser", lambda: None)
    with pytest.raises(EscalationUnavailableError):
        BrowserRenderer(SimpleNamespace(browser_command=None))._command("http://example.test/")

    monkeypatch.setattr(escalation_module, "_auto_detect_browser", lambda: "/fake/chrome")
    command, profile = BrowserRenderer(SimpleNamespace(browser_command=None, browser_wait_ms=0))._command(
        "http://example.test/"
    )
    assert command[0] == "/fake/chrome" and "--dump-dom" in command
    if profile:
        shutil.rmtree(profile, ignore_errors=True)

    with pytest.raises(EscalationUnavailableError):
        BrowserRenderer(SimpleNamespace(browser_command='unterminated "quote'))._command(
            "http://example.test/"
        )


def test_cloud_renderer_missing_endpoint_and_http_errors(clean_site) -> None:
    with pytest.raises(EscalationUnavailableError):
        CloudRenderer(SimpleNamespace(cloud_endpoint=None)).render("http://example.test/")
    with pytest.raises(EscalationError) as failed:
        CloudRenderer(
            SimpleNamespace(
                cloud_endpoint=clean_site.url("/cloud/fail"),
                cloud_timeout=5.0,
                cloud_api_key=None,
                user_agent="SluiceTest",
            )
        ).render("http://example.test/")
    assert "HTTP 500" in failed.value.message


# ---------------------------------------------------------------------------
# Site memory
# ---------------------------------------------------------------------------


def test_site_memory_fresh_hit_skips_fast_path(clean_site, app, tmp_path: Path) -> None:
    command, log = _make_browser(tmp_path)
    app.config.browser_command = command
    clean_site.state.spa_ssr = False
    url = clean_site.url("/app/docs/page1")

    first = app.scrape(url)
    assert first.escalation.tier == "browser"
    assert first.escalation.memory == "stored"
    assert first.escalation.budget["used"] == 1
    assert len(clean_site.state.requests) == 1

    second = app.scrape(url)
    info = second.escalation
    assert info.tier == "browser" and info.escalated is True
    assert info.memory == "hit"
    assert info.tried == ["browser"]
    assert info.signals == []
    assert info.reason.startswith("site memory hit (browser for 127.0.0.1|/app/)")
    assert "browser rendered content" in info.reason
    assert info.budget["used"] == 1
    # No second fast-path HTTP request: memory hit rendered directly.
    assert len(clean_site.state.requests) == 1
    assert _browser_calls(log) == [url, url]
    rows = app.escalation_memory()
    assert rows[0]["hits"] == 1 and rows[0]["section"] == "/app/"


def test_site_memory_is_shared_by_section(clean_site, app, tmp_path: Path) -> None:
    command, log = _make_browser(tmp_path)
    app.config.browser_command = command
    clean_site.state.spa_ssr = False
    page1 = clean_site.url("/app/docs/page1")
    page2 = clean_site.url("/app/docs/page2")

    first = app.scrape(page1)
    assert first.escalation.memory == "stored"
    second = app.scrape(page2)
    assert second.escalation.memory == "hit"
    assert second.escalation.tier == "browser"
    assert "site memory hit" in second.escalation.reason
    assert _browser_calls(log) == [page1, page2]
    # page2 skipped the fast path entirely because it shares the /app/ section.
    assert len(clean_site.state.requests) == 1
    assert len(app.escalation_memory()) == 1
    assert app.escalation_memory()[0]["key"] == "127.0.0.1|/app/"


def test_stale_memory_rechecks_fast_path_and_clears_on_ssr(
    clean_site, app, tmp_path: Path
) -> None:
    command, log = _make_browser(tmp_path)
    app.config.browser_command = command
    app.config.escalation_memory_ttl = 1.0
    clean_site.state.spa_ssr = False
    url = clean_site.url("/app/docs/page1")

    app.scrape(url)
    row = app.escalation_memory()[0]
    app.storage.memory_put(
        row["key"],
        host=row["host"],
        section=row["section"],
        tier=row["tier"],
        reason=row["reason"],
        updated_at=time.time() - 30,
    )
    clean_site.state.spa_ssr = True
    requests_before = len(clean_site.state.requests)

    doc = app.scrape(url)
    info = doc.escalation
    assert info.tier == "fast" and info.escalated is False
    assert info.memory == "cleared"
    assert info.signals == [] and info.tried == []
    assert info.reason == "fast path (content looks complete)"
    assert "server-rendered documentation page" in doc.markdown
    assert len(clean_site.state.requests) == requests_before + 1
    assert _browser_calls(log) == [url]
    assert app.escalation_memory() == []


def test_stale_memory_still_js_recheck_refreshes(clean_site, app, tmp_path: Path) -> None:
    command, log = _make_browser(tmp_path)
    app.config.browser_command = command
    app.config.escalation_memory_ttl = 1.0
    clean_site.state.spa_ssr = False
    url = clean_site.url("/app/docs/page1")

    app.scrape(url)
    row = app.escalation_memory()[0]
    app.storage.memory_put(
        row["key"],
        host=row["host"],
        section=row["section"],
        tier=row["tier"],
        reason=row["reason"],
        updated_at=time.time() - 30,
    )
    requests_before = len(clean_site.state.requests)

    doc = app.scrape(url)
    info = doc.escalation
    assert info.tier == "browser" and info.escalated is True
    assert info.memory == "refreshed"
    assert "empty_app_root" in info.signals
    assert info.reason.startswith("signals detected")
    assert info.budget["used"] == 1
    assert len(clean_site.state.requests) == requests_before + 1
    assert _browser_calls(log) == [url, url]
    rows = app.escalation_memory()
    assert len(rows) == 1 and time.time() - rows[0]["updated_at"] < 5


def test_memory_disabled_never_stores_or_skips_fast_path(clean_site, app, tmp_path: Path) -> None:
    command, log = _make_browser(tmp_path)
    app.config.browser_command = command
    app.config.escalation_memory = False
    url = clean_site.url("/js-shell")

    first = app.scrape(url)
    second = app.scrape(url)
    for doc in (first, second):
        assert doc.escalation.tier == "browser"
        assert doc.escalation.memory == "disabled"
        assert doc.escalation.escalated is True
        assert "signals detected" in doc.escalation.reason
    assert app.escalation_memory() == []
    assert len(clean_site.state.requests) == 2
    assert _browser_calls(log) == [url, url]


def test_fresh_memory_hit_respects_zero_budget(clean_site, app, tmp_path: Path) -> None:
    command, log = _make_browser(tmp_path)
    app.config.browser_command = command
    url = clean_site.url("/js-shell")
    app.scrape(url)
    assert _browser_calls(log) == [url]

    doc = app.scrape(url, max_escalations=0)
    info = doc.escalation
    assert info.tier == "fast" and info.escalated is False
    assert info.memory == "fresh"
    assert info.tried == []
    assert "escalation budget exhausted (0 per run)" in info.reason
    assert info.errors == ["browser: escalation budget exhausted (0 per run)"]
    assert doc.metadata.title == "JS Shell"
    assert _browser_calls(log) == [url]


def test_fresh_memory_hit_falls_through_to_cloud_when_browser_fails(
    clean_site, app, tmp_path: Path
) -> None:
    ok_command, log = _make_browser(tmp_path, name="ok")
    app.config.browser_command = ok_command
    url = clean_site.url("/js-shell")
    app.scrape(url)

    fail_command, _ = _make_browser(tmp_path, mode="fail")
    app.config.browser_command = fail_command
    _configure_cloud(app, clean_site)

    doc = app.scrape(url)
    info = doc.escalation
    assert info.tier == "cloud" and info.escalated is True
    assert info.memory == "hit"
    assert info.tried == ["browser", "cloud"]
    assert any("browser render failed" in error for error in info.errors)
    assert info.reason.startswith("site memory hit")
    assert "cloud renderer" in doc.markdown
    assert clean_site.state.cloud_requests
    assert _browser_calls(log) == [url]


def test_auto_zero_budget_skips_renderers(clean_site, app, tmp_path: Path) -> None:
    command, log = _make_browser(tmp_path)
    app.config.browser_command = command

    doc = app.scrape(clean_site.url("/js-shell"), max_escalations=0)
    info = doc.escalation
    assert info.tier == "fast" and info.escalated is False
    assert info.tried == []
    assert "empty_app_root" in info.signals
    assert "escalation budget exhausted (0 per run)" in info.reason
    assert info.budget == {"limit": 0, "used": 0, "remaining": 0}
    assert _browser_calls(log) == []


def test_budget_shared_across_browser_and_cloud_attempts(
    clean_site, app, tmp_path: Path
) -> None:
    command, log = _make_browser(tmp_path, mode="fail")
    app.config.browser_command = command
    _configure_cloud(app, clean_site)

    doc = app.scrape(clean_site.url("/js-shell"), max_escalations=1)
    info = doc.escalation
    assert info.tier == "fast" and info.escalated is False
    assert info.tried == ["browser"]
    assert any("browser render failed" in error for error in info.errors)
    assert any("cloud: escalation budget exhausted (1 per run)" in error for error in info.errors)
    assert info.budget == {"limit": 1, "used": 1, "remaining": 0}
    assert clean_site.state.cloud_requests == []
    assert _browser_calls(log) == [clean_site.url("/js-shell")]


# ---------------------------------------------------------------------------
# Client integrations: batch, crawl, search, extract and KB
# ---------------------------------------------------------------------------


def test_batch_shares_budget_and_reports_summary(clean_site, app, tmp_path: Path) -> None:
    command, log = _make_browser(tmp_path)
    app.config.browser_command = command
    app.config.escalation_memory = False
    urls = [clean_site.url("/js-shell"), clean_site.url("/js-loading"), clean_site.url("/challenge")]

    result = app.batch(urls, concurrency=1, max_escalations=1)
    assert result.completed == 3 and result.failed == 0
    assert result.escalation is not None
    assert result.escalation["escalated"] == 1
    assert result.escalation["tiers"] == {"browser": 1, "fast": 2}
    assert result.escalation["memory_hits"] == 0
    assert result.escalation["budget"] == {"limit": 1, "used": 1, "remaining": 0}
    assert result.escalation["signals"] == {
        "challenge": 1,
        "empty_app_root": 1,
        "low_text": 2,
    }

    assert result.results[0].escalation.tier == "browser"
    assert result.results[0].escalation.escalated is True
    for doc in result.results[1:]:
        assert doc.escalation.tier == "fast" and doc.escalation.escalated is False
        assert "escalation budget exhausted (1 per run)" in doc.escalation.reason
    assert _browser_calls(log) == [urls[0]]

    payload = result.to_dict()
    assert payload["escalation"] == result.escalation
    assert all("escalation" in item["data"] for item in payload["results"])

    never = app.batch([urls[0]], concurrency=1, escalate="never")
    assert never.escalation["escalated"] == 0
    assert never.escalation["budget"] == {"limit": 10, "used": 0, "remaining": 10}
    assert never.results[0].escalation.reason == "escalation disabled (mode=never)"


def test_crawl_auto_escalation_uses_memory_and_summary(
    clean_site, app, tmp_path: Path
) -> None:
    command, log = _make_browser(tmp_path)
    app.config.browser_command = command
    clean_site.state.spa_ssr = False

    result = app.crawl(
        clean_site.url("/app/docs/"),
        max_pages=3,
        max_depth=1,
        concurrency=1,
        respect_robots=False,
        cache=False,
        escalate="auto",
        max_escalations=5,
    )
    assert result.completed == 3 and result.failed == 0
    urls = [page.url for page in result.pages]
    assert urls == [
        clean_site.url("/app/docs/"),
        clean_site.url("/app/docs/page1"),
        clean_site.url("/app/docs/page2"),
    ]
    assert result.escalation is not None
    assert result.escalation["escalated"] == 3
    assert result.escalation["tiers"] == {"browser": 3}
    assert result.escalation["memory_hits"] == 2
    assert result.escalation["budget"] == {"limit": 5, "used": 3, "remaining": 2}
    assert result.pages[0].document.escalation.memory == "stored"
    assert result.pages[1].document.escalation.memory == "hit"
    assert result.pages[2].document.escalation.memory == "hit"
    assert all(page.document.escalation.tier == "browser" for page in result.pages)
    assert "Rendered /app/docs/" in result.pages[0].document.markdown
    # Only the first page hit the fast path; the two child pages used memory.
    assert len(clean_site.state.requests) == 1
    assert _browser_calls(log) == urls
    payload = result.to_dict()
    assert payload["escalation"]["memory_hits"] == 2
    assert all("escalation" in page for page in payload["data"])


def test_crawl_shared_budget_caps_forced_renders(clean_site, app, tmp_path: Path) -> None:
    command, log = _make_browser(tmp_path)
    app.config.browser_command = command

    result = app.crawl(
        clean_site.url("/app/docs/"),
        max_pages=3,
        max_depth=1,
        concurrency=1,
        respect_robots=False,
        cache=False,
        escalate="browser",
        max_escalations=1,
    )
    assert result.completed == 3
    assert result.escalation["escalated"] == 1
    assert result.escalation["tiers"] == {"browser": 1, "fast": 2}
    assert result.escalation["budget"] == {"limit": 1, "used": 1, "remaining": 0}
    assert result.pages[0].document.escalation.tier == "browser"
    for page in result.pages[1:]:
        assert page.document.escalation.tier == "fast"
        assert "escalation budget exhausted (1 per run)" in page.document.escalation.reason
    assert _browser_calls(log) == [clean_site.url("/app/docs/")]


def test_search_scrape_shares_escalation_budget(clean_site, app, tmp_path: Path, monkeypatch) -> None:
    command, log = _make_browser(tmp_path)
    app.config.browser_command = command
    app.config.escalation_memory = False
    js_url = clean_site.url("/js-shell")
    loading_url = clean_site.url("/js-loading")

    def fake_ddg(self, query: str, limit: int) -> list[dict[str, str]]:
        return [
            {"title": "Shell", "url": js_url, "snippet": "One"},
            {"title": "Loading", "url": loading_url, "snippet": "Two"},
        ][:limit]

    monkeypatch.setattr(SearchClient, "_search_ddg", fake_ddg)
    results = app.search("sluice", limit=2, scrape=True, max_escalations=1)
    assert len(results) == 2
    assert results[0].escalation is not None and results[0].escalation["tier"] == "browser"
    assert results[0].escalation["escalated"] is True
    assert results[1].escalation is not None and results[1].escalation["tier"] == "fast"
    assert "escalation budget exhausted (1 per run)" in results[1].escalation["reason"]
    assert results[0].to_dict()["escalation"]["tier"] == "browser"
    assert results[0].to_dict()["markdown"].startswith("# Rendered /js-shell")
    assert _browser_calls(log) == [js_url]

    unscraped = app.search("sluice", limit=1)
    assert "escalation" not in unscraped[0].to_dict()


def test_extract_and_index_url_use_escalated_content(clean_site, app, tmp_path: Path) -> None:
    command, _ = _make_browser(tmp_path)
    app.config.browser_command = command
    url = clean_site.url("/js-shell")

    extracted = app.extract(url, {"title": "h1"}, escalate="browser")
    assert extracted["extraction"] == "rules"
    assert extracted["data"]["title"] == "Rendered /js-shell"
    assert extracted["escalation"]["tier"] == "browser"
    assert extracted["escalation"]["escalated"] is True

    app.config.llm_api_key = "test-llm-key"
    app.config.llm_base_url = clean_site.url("/llm")
    app.config.llm_model = "test-model"
    llm = app.extract(
        url,
        {"summary": "summary", "tags": "tags"},
        use_llm=True,
        escalate="browser",
    )
    assert llm["extraction"] == "llm"
    assert llm["escalation"]["tier"] == "browser"
    assert llm["data"]["summary"] == "A crisp summary"

    indexed = app.index_url(url, escalate="browser", max_escalations=1)
    assert indexed.chunks >= 1
    hits = app.kb_search("rendered headless browser")
    assert hits and hits[0].url == url


# ---------------------------------------------------------------------------
# Manager helpers
# ---------------------------------------------------------------------------


def test_escalation_manager_memory_modes(tmp_path: Path) -> None:
    cfg = Config(home=str(tmp_path / "home"), _env={})
    manager = EscalationManager(cfg, storage=None)
    assert manager.memory_state() == "off"
    assert manager.lookup_memory("https://example.com/a")[1] == "off"
    assert manager.remember("https://example.com/a", "browser", "test") == "off"
    assert manager.forget("https://example.com/a") == "off"

    from sluice.store import Storage

    storage = Storage(tmp_path / "store.db")
    try:
        manager = EscalationManager(cfg, storage)
        assert manager.resolve_mode() == "auto"
        assert manager.resolve_mode("never") == "never"
        assert manager.make_budget(None).limit == 10
        assert manager.make_budget(3).limit == 3
        assert manager.lookup_memory("https://example.com/a/b")[1] == "miss"
        assert manager.remember("https://example.com/a/b", "browser", "sig") == "stored"
        key, status, row = manager.lookup_memory("https://example.com/a/c")
        assert status == "fresh" and key == "example.com|/a/" and row is not None
        manager.touch_memory("https://example.com/a/c")
        assert storage.memory_get("example.com|/a/")["hits"] == 1
        assert manager.remember("https://example.com/a/c", "cloud", "again") == "refreshed"
        assert storage.memory_get("example.com|/a/")["tier"] == "cloud"

        cfg.escalation_memory = False
        assert manager.memory_state() == "disabled"
        assert manager.lookup_memory("https://example.com/a/c")[1] == "disabled"
        assert manager.remember("https://example.com/a/c", "browser", "x") == "disabled"
        assert manager.forget("https://example.com/a/c") == "disabled"

        cfg.escalation_memory = True
        cfg.escalation_memory_ttl = 0
        storage.memory_put(
            "example.com|/a/",
            host="example.com",
            section="/a/",
            tier="browser",
            reason="old",
            updated_at=time.time() - 10,
        )
        assert manager.lookup_memory("https://example.com/a/c")[1] == "stale"
        assert manager.forget("https://example.com/a/c") == "cleared"
        assert manager.forget("https://example.com/a/c") == "miss"
    finally:
        storage.close()


def test_storage_memory_list_delete_clear(tmp_path: Path) -> None:
    from sluice.store import Storage

    storage = Storage(tmp_path / "store.db")
    try:
        assert storage.memory_list() == []
        assert storage.memory_get("a|/") is None
        storage.memory_put("a|/", host="a", section="/", tier="browser", reason="sig")
        storage.memory_put("b|/docs/", host="b", section="/docs/", tier="cloud", reason="sig2")
        rows = storage.memory_list()
        assert len(rows) == 2
        assert {row["key"] for row in rows} == {"a|/", "b|/docs/"}
        assert storage.memory_record_hit("a|/") is None
        assert storage.memory_get("a|/")["hits"] == 1
        assert storage.memory_delete("a|/") is True
        assert storage.memory_delete("a|/") is False
        assert storage.memory_clear() == 1
        assert storage.memory_list() == []
    finally:
        storage.close()
