"""Tests for site mapping (sitemap + link discovery, optional deep crawl)."""

from __future__ import annotations

import pytest

from sluice.errors import RobotDisallowedError


def _urls(entries) -> list[str]:
    return [entry.url for entry in entries]


def test_map_default_sitemap_and_links(clean_site, app) -> None:
    entries = app.map(clean_site.url("/"))
    assert _urls(entries) == [
        clean_site.url("/"),
        clean_site.url("/article"),
        clean_site.url("/docs/"),
        clean_site.url("/docs/install"),
        clean_site.url("/about"),
        clean_site.url("/pricing"),
    ]
    sources = {entry.url: entry.source for entry in entries}
    assert sources[clean_site.url("/")] == "start"
    assert sources[clean_site.url("/article")] == "sitemap"
    assert sources[clean_site.url("/pricing")] == "link"
    assert entries[0].title == "Example Site — Home"
    assert entries[0].to_dict()["title"] == "Example Site — Home"
    # Robots-disallowed and binary entries from the sitemap are filtered out.
    assert clean_site.url("/private/secret") not in sources
    assert clean_site.url("/file.bin") not in sources
    assert "title" not in entries[1].to_dict()  # title unknown without fetching


def test_map_without_sitemap_uses_links_only(clean_site, app) -> None:
    entries = app.map(clean_site.url("/"), use_sitemap=False)
    assert _urls(entries) == [
        clean_site.url("/"),
        clean_site.url("/article"),
        clean_site.url("/docs/"),
        clean_site.url("/about"),
        clean_site.url("/pricing"),
    ]
    assert all(entry.source in ("start", "link") for entry in entries)
    assert not any(path == "/sitemap.xml" for _, path in clean_site.state.requests)


def test_map_deep_discovers_secondary_pages(clean_site, app) -> None:
    entries = app.map(clean_site.url("/"), use_sitemap=False, deep=True)
    urls = _urls(entries)
    assert clean_site.url("/docs/install") in urls
    assert clean_site.url("/docs/usage") in urls
    by_url = {entry.url: entry for entry in entries}
    assert by_url[clean_site.url("/docs/install")].source == "crawl"
    assert by_url[clean_site.url("/docs/usage")].source == "crawl"
    assert by_url[clean_site.url("/docs/")].title == "Documentation"
    assert by_url[clean_site.url("/docs/usage")].title == "Usage — Docs"


def test_map_deep_respects_fetch_budget(clean_site, app) -> None:
    entries = app.map(clean_site.url("/"), use_sitemap=False, deep=True, max_fetch=1)
    urls = _urls(entries)
    assert clean_site.url("/docs/usage") not in urls
    fetched = [path for _, path in clean_site.state.requests if path in ("/article", "/docs/", "/about", "/pricing")]
    assert len(fetched) == 1


def test_map_search_filter_and_limit(clean_site, app) -> None:
    pricing = app.map(clean_site.url("/"), search="pricing")
    assert _urls(pricing) == [clean_site.url("/pricing")]
    docs_pages = app.map(clean_site.url("/"), search="DOCS")
    assert _urls(docs_pages) == [clean_site.url("/docs/"), clean_site.url("/docs/install")]
    # Titles discovered during a deep crawl are searchable too.
    titled = app.map(clean_site.url("/"), deep=True, search="usage")
    assert _urls(titled) == [clean_site.url("/docs/usage")]
    assert app.map(clean_site.url("/"), search="no-such-term-anywhere") == []
    assert app.map(clean_site.url("/"), search="   ") != []
    limited = app.map(clean_site.url("/"), limit=2)
    assert _urls(limited) == [clean_site.url("/"), clean_site.url("/article")]
    with pytest.raises(ValueError):
        app.map(clean_site.url("/"), limit=0)


def test_map_include_exclude_and_robots(clean_site, app) -> None:
    only_docs = app.map(clean_site.url("/"), include_paths=[r"/docs/"])
    assert _urls(only_docs) == [clean_site.url("/docs/"), clean_site.url("/docs/install")]
    excluded = app.map(clean_site.url("/"), exclude_paths=[r"/article", r"/pricing", r"/about"])
    assert _urls(excluded) == [clean_site.url("/"), clean_site.url("/docs/"), clean_site.url("/docs/install")]
    permissive = app.map(clean_site.url("/"), respect_robots=False)
    assert clean_site.url("/private/secret") in _urls(permissive)
    with pytest.raises(RobotDisallowedError):
        app.map(clean_site.url("/private/secret"))
    no_robots = app.map(clean_site.url("/private/secret"), respect_robots=False, use_sitemap=False)
    assert _urls(no_robots) == [clean_site.url("/private/secret")]


def test_map_start_page_error_is_tolerated(clean_site, app) -> None:
    entries = app.map(clean_site.url("/status/404"), use_sitemap=False, respect_robots=False)
    assert _urls(entries) == [clean_site.url("/status/404")]
    assert entries[0].source == "start" and entries[0].title is None
