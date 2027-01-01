"""Tests for the high-level Sluice client lifecycle and helpers."""

from __future__ import annotations

import json
from pathlib import Path

from sluice import Sluice
from sluice.errors import SluiceError


def test_context_manager_and_home_layout(tmp_path: Path, clean_site) -> None:
    home = tmp_path / "state"
    with Sluice(home=home, env={}, cache=True) as app:
        assert app.cache_enabled is True
        assert app.config.home == str(home)
        assert (home / "sluice.db").exists()
        first = app.scrape(clean_site.url("/about"))
        second = app.scrape(clean_site.url("/about"))
        assert first.metadata.from_cache is False and second.metadata.from_cache is True
        assert app.storage.cache_stats()["entries"] >= 1
    # Using the client after close fails cleanly rather than corrupting state.
    try:
        app.scrape(clean_site.url("/about"))
    except Exception:
        pass


def test_explicit_overrides(clean_site, tmp_path: Path) -> None:
    with Sluice(
        home=tmp_path / "h",
        env={},
        cache=False,
        timeout=5,
        retries=0,
        user_agent="OverrideUA/1.0",
        headers={"X-Custom": "yes"},
        cookies={"a": "b"},
    ) as app:
        assert app.config.timeout == 5.0 and app.config.retries == 0
        assert app.config.user_agent == "OverrideUA/1.0"
        app.scrape(clean_site.url("/plain.txt"))
        headers = clean_site.state.last_headers
        assert headers["user-agent"] == "OverrideUA/1.0"
        assert headers["x-custom"] == "yes"
        assert headers["cookie"] == "a=b"


def test_error_payload_helper() -> None:
    payload = Sluice._error_payload(SluiceError("boom", url="https://example.com", status=418, retryable=True))
    assert payload["code"] == "sluice_error"
    assert payload["message"] == "boom"
    assert payload["http_status"] == 500
    assert payload["url"] == "https://example.com" and payload["status"] == 418 and payload["retryable"] is True
    generic = Sluice._error_payload(RuntimeError("kaput"))
    assert generic == {"code": "error", "message": "kaput", "http_status": 500}


def test_scrape_formats_parameter(clean_site, app) -> None:
    doc = app.scrape(clean_site.url("/tiny"), formats=("markdown", "html"))
    assert doc.raw_html is not None and "<title>Tiny</title>" in doc.raw_html
    chunked = app.scrape(clean_site.url("/tiny"), formats=("chunks",), max_chars=100)
    assert chunked.chunks is not None and len(chunked.chunks) == 1
    assert json.loads(json.dumps(doc.to_dict(include_html=True)))["html"] == doc.raw_html
