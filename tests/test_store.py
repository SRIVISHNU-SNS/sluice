"""Tests for the SQLite storage layer: HTTP cache, jobs and knowledge base."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from sluice.models import Chunk
from sluice.store import Storage


@pytest.fixture()
def storage() -> Storage:
    store = Storage(":memory:")
    yield store
    store.close()


def _chunk(chunk_id: str, index: int, text: str, *, url: str = "https://example.com/a", heading: str = "") -> Chunk:
    return Chunk(
        id=chunk_id,
        index=index,
        url=url,
        title="Doc",
        heading=heading,
        heading_path=[heading] if heading else [],
        text=text,
        chars=len(text),
    )


def test_http_cache_roundtrip_and_expiry(storage: Storage) -> None:
    storage.cache_put(
        "k1",
        url="https://example.com/",
        final_url="https://example.com/",
        status=200,
        headers={"Content-Type": "text/html"},
        body=b"hello",
        elapsed_ms=12.5,
        ttl=100,
        fetched_at=1000.0,
    )
    cached = storage.cache_get("k1", now=1050.0)
    assert cached is not None
    assert cached["body"] == b"hello"
    assert cached["headers"] == {"Content-Type": "text/html"}
    assert cached["status"] == 200 and cached["elapsed_ms"] == 12.5
    assert storage.cache_get("k1", now=1099.9) is not None
    assert storage.cache_get("k1", now=1100.0) is None  # expired, and purged on read
    assert storage.cache_get("k1", now=1050.0) is None
    assert storage.cache_get("missing") is None


def test_http_cache_stats_and_purge(storage: Storage) -> None:
    for key, ttl in (("a", 10.0), ("b", 1000.0)):
        storage.cache_put(
            key, url=key, final_url=key, status=200, headers={}, body=b"x" * 10, elapsed_ms=1.0, ttl=ttl, fetched_at=100.0
        )
    stats = storage.cache_stats(now=200.0)
    assert stats == {"entries": 2, "bytes": 20, "expired": 1}
    assert storage.cache_purge(expired_only=True, now=200.0) == 1
    assert storage.cache_stats(now=200.0)["entries"] == 1
    assert storage.cache_purge(now=200.0) == 1
    assert storage.cache_stats(now=200.0) == {"entries": 0, "bytes": 0, "expired": 0}


def test_jobs_lifecycle(storage: Storage) -> None:
    job_id = storage.create_job("crawl", {"url": "https://example.com", "max_pages": 3})
    assert len(job_id) == 32
    job = storage.get_job(job_id)
    assert job is not None
    assert job["kind"] == "crawl" and job["status"] == "running"
    assert job["params"]["max_pages"] == 3
    assert job["result"] is None and job["error"] is None
    assert job["total"] == 0 and job["cancel_requested"] is False

    storage.update_job(job_id, total=5, completed=2, failed=1)
    job = storage.get_job(job_id)
    assert (job["total"], job["completed"], job["failed"]) == (5, 2, 1)

    storage.update_job(
        job_id,
        status="completed",
        result={"status": "completed", "data": []},
        error={"code": "x", "message": "boom"},
    )
    job = storage.get_job(job_id)
    assert job["status"] == "completed"
    assert job["result"] == {"status": "completed", "data": []}
    assert job["error"] == {"code": "x", "message": "boom"}

    # Prefix lookups and listing.
    assert storage.find_job(job_id)["id"] == job_id
    assert storage.find_job(job_id[:8])["id"] == job_id
    assert storage.find_job(job_id[:2]) is None
    assert storage.find_job("ffffffff") is None
    other = storage.create_job("crawl", {})
    assert len(storage.list_jobs()) == 2
    assert storage.list_jobs(limit=1)[0]["id"] == other

    # Cancellation flag.
    assert storage.request_cancel(job_id) is True
    assert storage.is_cancel_requested(job_id) is True
    assert storage.is_cancel_requested("missing") is False
    assert storage.request_cancel("missing") is False

    # Errors can also be stored as plain strings (legacy rows).
    storage.update_job(job_id, error="plain failure")
    assert storage.get_job(job_id)["error"] == "plain failure"

    # Deletion.
    assert storage.delete_job(job_id) is True
    assert storage.delete_job(job_id) is False
    assert storage.get_job(job_id) is None


def test_kb_replace_search_list_get_delete_clear(storage: Storage) -> None:
    chunks_a = [
        _chunk("a1", 0, "Sluice extracts clean markdown from web pages.", heading="Intro"),
        _chunk("a2", 1, "BM25 ranking makes local search relevant.", heading="Search"),
    ]
    chunks_b = [
        _chunk("b1", 0, "Crawling a website discovers every linked documentation page.", url="https://example.com/b", heading="Crawl"),
    ]
    storage.kb_replace_document(
        document_id="doc-a", url="https://example.com/a", title="Doc A", markdown="# Doc A",
        content_hash="hash-a", chunks=chunks_a, indexed_at=10.0,
    )
    storage.kb_replace_document(
        document_id="doc-b", url="https://example.com/b", title="Doc B", markdown="# Doc B",
        content_hash="hash-b", chunks=chunks_b, indexed_at=20.0,
    )
    stats = storage.kb_stats()
    assert stats["documents"] == 2 and stats["chunks"] == 3
    assert stats["chunk_chars"] == sum(c.chars for c in chunks_a + chunks_b)
    assert stats["chars"] >= stats["chunk_chars"]

    hits = storage.kb_search('"markdown"', limit=5)
    assert len(hits) == 1
    assert hits[0]["chunk_id"] == "a1"
    assert hits[0]["heading_path"] == ["Intro"]
    assert hits[0]["score"] > 0
    assert hits[0]["snippet"]

    multi = storage.kb_search('"markdown" OR "website"', limit=5)
    assert {hit["chunk_id"] for hit in multi} == {"a1", "b1"}
    assert len(storage.kb_search('"markdown" OR "website"', limit=1)) == 1

    filtered = storage.kb_search('"markdown" OR "website"', limit=5, url_filter="https://example.com/b")
    assert [hit["chunk_id"] for hit in filtered] == ["b1"]
    filtered2 = storage.kb_search('"markdown" OR "website"', limit=5, url_filter="https://example.com/%")
    assert len(filtered2) == 2

    listing = storage.kb_list()
    assert [doc["id"] for doc in listing] == ["doc-b", "doc-a"]  # newest first
    assert listing[0]["chunks"] == 1 and listing[1]["chunks"] == 2
    assert len(storage.kb_list(limit=1, offset=1)) == 1

    doc = storage.kb_get_document("doc-a")
    assert doc is not None and doc["markdown"] == "# Doc A"
    assert [c["id"] for c in doc["chunks"]] == ["a1", "a2"]
    assert storage.kb_get_document("https://example.com/a")["id"] == "doc-a"
    assert storage.kb_get_document("nope") is None

    # Replacing by URL removes the old chunks from both tables.
    replacement = [_chunk("a3", 0, "Fresh content about parsing HTML documents.", heading="New")]
    storage.kb_replace_document(
        document_id="doc-a2", url="https://example.com/a", title="Doc A v2", markdown="# Doc A v2",
        content_hash="hash-a2", chunks=replacement, indexed_at=30.0,
    )
    assert storage.kb_stats()["documents"] == 2
    assert storage.kb_search('"markdown"', limit=5) == []
    assert [hit["chunk_id"] for hit in storage.kb_search('"parsing"', limit=5)] == ["a3"]
    assert storage.kb_get_document("doc-a") is None
    assert storage.kb_get_document("doc-a2")["title"] == "Doc A v2"

    assert storage.kb_delete("nope") == 0
    assert storage.kb_delete("doc-b") == 1
    assert storage.kb_search('"website"', limit=5) == []
    assert storage.kb_clear() == 1
    assert storage.kb_delete("doc-a2") == 0
    assert storage.kb_stats() == {"documents": 0, "chunks": 0, "chars": 0, "chunk_chars": 0}


def test_storage_file_persistence_and_reopen(tmp_path: Path) -> None:
    db = tmp_path / "nested" / "sluice.db"
    with Storage(db) as first:
        first.create_job("crawl", {"url": "https://example.com"})
        first.kb_replace_document(
            document_id="d1", url="https://example.com/", title="T", markdown="# T", content_hash="h",
            chunks=[_chunk("c1", 0, "persistent knowledge")],
        )
    assert db.exists()
    with Storage(db) as second:
        assert len(second.list_jobs()) == 1
        assert second.kb_stats()["documents"] == 1
        assert [hit["chunk_id"] for hit in second.kb_search('"persistent"')] == ["c1"]


def test_fts5_is_available() -> None:
    conn = sqlite3.connect(":memory:")
    try:
        conn.execute("CREATE VIRTUAL TABLE t USING fts5(x)")
    except sqlite3.OperationalError as exc:  # pragma: no cover - depends on interpreter build
        pytest.fail(f"SQLite build lacks FTS5: {exc}")
    finally:
        conn.close()
