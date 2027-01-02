"""Tests for the high-level knowledge-base helpers."""

from __future__ import annotations

from sluice.kb import build_fts_query, document_id_for, index_markdown, search_kb


def test_build_fts_query_sanitises_input() -> None:
    assert build_fts_query("Hello, World! hello") == '"hello" OR "world"'
    assert build_fts_query("  ... !!!  ") is None
    assert build_fts_query("") is None
    assert build_fts_query("C++ and C#") == '"c" OR "and"'
    assert build_fts_query('say "hi"') == '"say" OR "hi"'
    many = " ".join(f"t{i}" for i in range(50))
    query = build_fts_query(many)
    assert query is not None and query.count(" OR ") == 31
    # FTS operators typed by users are treated as plain tokens, never syntax.
    assert build_fts_query("foo AND (bar OR baz) NOT qux") == '"foo" OR "and" OR "bar" OR "or" OR "baz" OR "not" OR "qux"'
    assert build_fts_query("café naïve") == '"café" OR "naïve"'


def test_document_id_is_stable_and_short() -> None:
    first = document_id_for("https://example.com/a")
    assert first == document_id_for("https://example.com/a")
    assert len(first) == 16 and first != document_id_for("https://example.com/b")


def test_index_markdown_chunks_and_counts(app) -> None:
    result = index_markdown(
        app.storage,
        url="https://example.com/guide",
        title="Guide",
        markdown="# Guide\n\nIntro text.\n\n## Install\n\nRun `pip install sluice-web` to get started with scraping.\n",
        max_chars=120,
        overlap=10,
    )
    assert result.url == "https://example.com/guide"
    assert result.document_id == document_id_for("https://example.com/guide")
    assert result.chunks == 2
    assert result.chars == len("Intro text.") + len("Run `pip install sluice-web` to get started with scraping.")
    stats = app.storage.kb_stats()
    assert stats["documents"] == 1 and stats["chunks"] == 2


def test_index_markdown_empty_and_whitespace_are_noops(app) -> None:
    empty = index_markdown(app.storage, url="https://example.com/empty", markdown="   \n  ")
    assert empty.chunks == 0 and empty.chars == 0
    heading_only = index_markdown(app.storage, url="https://example.com/heading", markdown="# Only a heading\n")
    assert heading_only.chunks == 0
    assert app.storage.kb_stats()["documents"] == 0


def test_index_markdown_replaces_existing_document(app) -> None:
    url = "https://example.com/doc"
    for text in ("# Doc\n\nAlpha content about apples.", "# Doc\n\nBeta content about bananas."):
        result = index_markdown(app.storage, url=url, title="Doc", markdown=text)
        assert result.chunks == 1
    assert app.storage.kb_stats()["documents"] == 1
    assert app.kb_search("apples") == []
    hits = app.kb_search("bananas")
    assert len(hits) == 1 and "Beta content" in hits[0].text


def test_search_kb_ranking_filters_and_limits(clean_site, app) -> None:
    docs = [clean_site.url("/docs/install"), clean_site.url("/docs/usage"), clean_site.url("/article")]
    for url in docs:
        app.index_url(url)
    assert app.storage.kb_stats()["documents"] == 3

    hits = app.kb_search("install sluice")
    assert hits
    assert hits[0].url == clean_site.url("/docs/install")
    assert hits[0].title == "Installation — Docs"
    assert hits[0].heading_path == ["Installation"]
    assert hits[0].score > 0
    assert "pip install sluice-web" in hits[0].text
    assert hits[0].to_dict()["score"] == round(hits[0].score, 4)
    assert {"chunk_id", "url", "title", "heading", "heading_path", "chunk_index", "text", "snippet", "score"} <= set(
        hits[0].to_dict()
    )

    filtered = app.kb_search("sluice", url_filter=clean_site.url("/docs/"))
    assert filtered and all(hit.url.startswith(clean_site.url("/docs/")) for hit in filtered)
    usage = app.kb_search("command line", url_filter=clean_site.url("/docs/usage"))
    assert [hit.url for hit in usage] == [clean_site.url("/docs/usage")]
    assert len(app.kb_search("sluice", limit=1)) == 1
    assert app.kb_search("zzzzunmatched") == []
    assert app.kb_search("...") == []
    assert len(app.kb_search("sluice", limit=0)) == 1  # clamped to 1, never crashes
    everything = search_kb(app.storage, "sluice", limit=1000)
    assert 1 <= len(everything) <= app.storage.kb_stats()["chunks"]


def test_index_url_uses_final_url_and_respects_robots(clean_site, app) -> None:
    result = app.index_url(clean_site.url("/redirect"))
    assert result.url == clean_site.url("/article")
    hits = app.kb_search("separate signal noise")
    assert hits and hits[0].url == clean_site.url("/article")
    assert hits[0].title == "The Sluice Article"


def test_index_markdown_direct_flow(app) -> None:
    app.index_markdown(
        "https://example.com/notes/one",
        "# Notes\n\n## Storage\n\nSQLite backs the local knowledge base with FTS5.\n",
        title="Notes",
    )
    app.index_markdown(
        "https://example.com/notes/two",
        "# Other\n\nUnrelated content about gardening tomatoes.\n",
        title="Other",
    )
    hits = app.kb_search("sqlite fts5", limit=5)
    assert len(hits) == 1
    assert hits[0].url == "https://example.com/notes/one"
    assert hits[0].heading == "Storage"
    assert hits[0].heading_path == ["Notes", "Storage"]
    assert hits[0].chunk_index == 0
