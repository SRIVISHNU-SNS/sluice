"""SQLite persistence: HTTP cache, crawl jobs and the local knowledge base."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from .models import Chunk
from .quality import estimate_tokens

_SCHEMA = """
CREATE TABLE IF NOT EXISTS http_cache (
    key TEXT PRIMARY KEY,
    url TEXT NOT NULL,
    final_url TEXT NOT NULL,
    status INTEGER NOT NULL,
    headers TEXT NOT NULL,
    body BLOB NOT NULL,
    elapsed_ms REAL NOT NULL DEFAULT 0,
    fetched_at REAL NOT NULL,
    expires_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    params TEXT NOT NULL DEFAULT '{}',
    result TEXT,
    error TEXT,
    total INTEGER NOT NULL DEFAULT 0,
    completed INTEGER NOT NULL DEFAULT 0,
    failed INTEGER NOT NULL DEFAULT 0,
    cancel_requested INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_jobs_created ON jobs(created_at DESC);

CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    url TEXT NOT NULL UNIQUE,
    title TEXT,
    markdown TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    indexed_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS chunks (
    id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL,
    url TEXT NOT NULL,
    title TEXT,
    heading TEXT,
    heading_path TEXT NOT NULL DEFAULT '[]',
    chunk_index INTEGER NOT NULL,
    text TEXT NOT NULL,
    chars INTEGER NOT NULL,
    FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_chunks_document ON chunks(document_id);

CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    chunk_id UNINDEXED,
    url UNINDEXED,
    title,
    heading,
    text,
    tokenize = 'porter unicode61'
);

CREATE TABLE IF NOT EXISTS escalation_memory (
    key TEXT PRIMARY KEY,
    host TEXT NOT NULL,
    section TEXT NOT NULL,
    tier TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    hits INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL
);
"""


class Storage:
    """Thread-safe SQLite-backed store. Use ``":memory:"`` for ephemeral state."""

    def __init__(self, path: str | Path = ":memory:") -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).expanduser().parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, timeout=30.0, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            try:
                self._conn.execute("PRAGMA journal_mode=WAL")
            except sqlite3.DatabaseError:  # pragma: no cover - e.g. read-only media
                pass
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.execute("PRAGMA busy_timeout=5000")
            self._conn.executescript(_SCHEMA)
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> Storage:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    # ------------------------------------------------------------------
    # HTTP cache
    # ------------------------------------------------------------------
    def cache_get(self, key: str, *, now: float | None = None) -> dict[str, Any] | None:
        now = time.time() if now is None else now
        with self._lock:
            row = self._conn.execute("SELECT * FROM http_cache WHERE key = ?", (key,)).fetchone()
            if row is None:
                return None
            if row["expires_at"] <= now:
                self._conn.execute("DELETE FROM http_cache WHERE key = ?", (key,))
                self._conn.commit()
                return None
            try:
                headers = json.loads(row["headers"])
            except (ValueError, TypeError):
                headers = {}
            return {
                "url": row["url"],
                "final_url": row["final_url"],
                "status": row["status"],
                "headers": headers,
                "body": bytes(row["body"]),
                "elapsed_ms": row["elapsed_ms"],
                "fetched_at": row["fetched_at"],
                "expires_at": row["expires_at"],
            }

    def cache_put(
        self,
        key: str,
        *,
        url: str,
        final_url: str,
        status: int,
        headers: dict[str, str],
        body: bytes,
        elapsed_ms: float,
        ttl: float,
        fetched_at: float | None = None,
    ) -> None:
        fetched_at = time.time() if fetched_at is None else fetched_at
        expires_at = fetched_at + max(0.0, ttl)
        with self._lock:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO http_cache
                    (key, url, final_url, status, headers, body, elapsed_ms, fetched_at, expires_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    key,
                    url,
                    final_url,
                    status,
                    json.dumps(headers),
                    sqlite3.Binary(body),
                    elapsed_ms,
                    fetched_at,
                    expires_at,
                ),
            )
            self._conn.commit()

    def cache_stats(self, *, now: float | None = None) -> dict[str, int]:
        now = time.time() if now is None else now
        with self._lock:
            row = self._conn.execute(
                """
                SELECT COUNT(*) AS entries,
                       COALESCE(SUM(LENGTH(body)), 0) AS total_bytes,
                       COALESCE(SUM(CASE WHEN expires_at <= ? THEN 1 ELSE 0 END), 0) AS expired
                FROM http_cache
                """,
                (now,),
            ).fetchone()
            return {
                "entries": int(row["entries"]),
                "bytes": int(row["total_bytes"]),
                "expired": int(row["expired"]),
            }

    def cache_purge(self, *, expired_only: bool = False, now: float | None = None) -> int:
        now = time.time() if now is None else now
        with self._lock:
            if expired_only:
                cursor = self._conn.execute("DELETE FROM http_cache WHERE expires_at <= ?", (now,))
            else:
                cursor = self._conn.execute("DELETE FROM http_cache")
            self._conn.commit()
            return cursor.rowcount

    # ------------------------------------------------------------------
    # Escalation site memory
    # ------------------------------------------------------------------
    @staticmethod
    def _memory_row(row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        return {
            "key": row["key"],
            "host": row["host"],
            "section": row["section"],
            "tier": row["tier"],
            "reason": row["reason"],
            "hits": int(row["hits"]),
            "updated_at": row["updated_at"],
        }

    def memory_get(self, key: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM escalation_memory WHERE key = ?", (key,)
            ).fetchone()
            return self._memory_row(row)

    def memory_put(
        self,
        key: str,
        *,
        host: str = "",
        section: str = "/",
        tier: str = "browser",
        reason: str = "",
        updated_at: float | None = None,
    ) -> None:
        updated_at = time.time() if updated_at is None else updated_at
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO escalation_memory (key, host, section, tier, reason, hits, updated_at)
                VALUES (?, ?, ?, ?, ?, 0, ?)
                ON CONFLICT(key) DO UPDATE SET
                    host = excluded.host,
                    section = excluded.section,
                    tier = excluded.tier,
                    reason = excluded.reason,
                    updated_at = excluded.updated_at
                """,
                (key, host, section, tier, reason, updated_at),
            )
            self._conn.commit()

    def memory_record_hit(self, key: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE escalation_memory SET hits = hits + 1 WHERE key = ?", (key,)
            )
            self._conn.commit()

    def memory_delete(self, key: str) -> bool:
        with self._lock:
            cursor = self._conn.execute("DELETE FROM escalation_memory WHERE key = ?", (key,))
            self._conn.commit()
            return cursor.rowcount > 0

    def memory_list(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM escalation_memory ORDER BY updated_at DESC"
            ).fetchall()
            return [row for item in rows if (row := self._memory_row(item)) is not None]

    def memory_clear(self) -> int:
        with self._lock:
            cursor = self._conn.execute("DELETE FROM escalation_memory")
            self._conn.commit()
            return cursor.rowcount

    # ------------------------------------------------------------------
    # Jobs
    # ------------------------------------------------------------------
    def create_job(self, kind: str, params: dict[str, Any] | None = None, *, job_id: str | None = None,
                   status: str = "running") -> str:
        identifier = job_id or uuid.uuid4().hex
        now = time.time()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO jobs (id, kind, status, created_at, updated_at, params)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (identifier, kind, status, now, now, json.dumps(params or {}, default=str)),
            )
            self._conn.commit()
        return identifier

    def update_job(
        self,
        job_id: str,
        *,
        status: str | None = None,
        total: int | None = None,
        completed: int | None = None,
        failed: int | None = None,
        result: dict[str, Any] | None = None,
        error: dict[str, Any] | str | None = None,
    ) -> None:
        fields: list[str] = ["updated_at = ?"]
        values: list[Any] = [time.time()]
        if status is not None:
            fields.append("status = ?")
            values.append(status)
        if total is not None:
            fields.append("total = ?")
            values.append(int(total))
        if completed is not None:
            fields.append("completed = ?")
            values.append(int(completed))
        if failed is not None:
            fields.append("failed = ?")
            values.append(int(failed))
        if result is not None:
            fields.append("result = ?")
            values.append(json.dumps(result, default=str))
        if error is not None:
            fields.append("error = ?")
            values.append(json.dumps(error, default=str) if not isinstance(error, str) else error)
        values.append(job_id)
        with self._lock:
            self._conn.execute(f"UPDATE jobs SET {', '.join(fields)} WHERE id = ?", values)
            self._conn.commit()

    def _job_row(self, row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        params: Any
        result: Any
        try:
            params = json.loads(row["params"])
        except (ValueError, TypeError):
            params = {}
        try:
            result = json.loads(row["result"]) if row["result"] else None
        except (ValueError, TypeError):
            result = None
        error = None
        if row["error"]:
            try:
                error = json.loads(row["error"])
            except (ValueError, TypeError):
                error = row["error"]
        return {
            "id": row["id"],
            "kind": row["kind"],
            "status": row["status"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "params": params,
            "result": result,
            "error": error,
            "total": row["total"],
            "completed": row["completed"],
            "failed": row["failed"],
            "cancel_requested": bool(row["cancel_requested"]),
        }

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            return self._job_row(row)

    def find_job(self, identifier: str) -> dict[str, Any] | None:
        """Find a job by full id or unique id prefix."""
        job = self.get_job(identifier)
        if job is not None:
            return job
        if len(identifier) < 4:
            return None
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM jobs WHERE id LIKE ? ORDER BY created_at DESC LIMIT 2", (identifier + "%",)
            ).fetchall()
        if len(rows) == 1:
            return self._job_row(rows[0])
        return None

    def list_jobs(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (int(limit),)
            ).fetchall()
        return [job for row in rows if (job := self._job_row(row)) is not None]

    def delete_job(self, job_id: str) -> bool:
        with self._lock:
            cursor = self._conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
            self._conn.commit()
            return cursor.rowcount > 0

    def request_cancel(self, job_id: str) -> bool:
        with self._lock:
            cursor = self._conn.execute(
                "UPDATE jobs SET cancel_requested = 1, updated_at = ? WHERE id = ?", (time.time(), job_id)
            )
            self._conn.commit()
            return cursor.rowcount > 0

    def is_cancel_requested(self, job_id: str) -> bool:
        with self._lock:
            row = self._conn.execute("SELECT cancel_requested FROM jobs WHERE id = ?", (job_id,)).fetchone()
            return bool(row["cancel_requested"]) if row else False

    # ------------------------------------------------------------------
    # Knowledge base
    # ------------------------------------------------------------------
    def _delete_document_chunks(self, document_id: str) -> None:
        chunk_rows = self._conn.execute(
            "SELECT id FROM chunks WHERE document_id = ?", (document_id,)
        ).fetchall()
        if chunk_rows:
            ids = [row["id"] for row in chunk_rows]
            placeholders = ",".join("?" for _ in ids)
            self._conn.execute(f"DELETE FROM chunks_fts WHERE chunk_id IN ({placeholders})", ids)
        self._conn.execute("DELETE FROM chunks WHERE document_id = ?", (document_id,))

    def kb_replace_document(
        self,
        *,
        document_id: str,
        url: str,
        title: str | None,
        markdown: str,
        content_hash: str,
        chunks: list[Chunk],
        indexed_at: float | None = None,
    ) -> None:
        indexed_at = time.time() if indexed_at is None else indexed_at
        with self._lock:
            existing = self._conn.execute(
                "SELECT id FROM documents WHERE url = ? OR id = ?", (url, document_id)
            ).fetchall()
            for row in existing:
                self._delete_document_chunks(row["id"])
                self._conn.execute("DELETE FROM documents WHERE id = ?", (row["id"],))
            self._conn.execute(
                "INSERT INTO documents (id, url, title, markdown, content_hash, indexed_at) VALUES (?, ?, ?, ?, ?, ?)",
                (document_id, url, title, markdown, content_hash, indexed_at),
            )
            for chunk in chunks:
                self._conn.execute(
                    """
                    INSERT INTO chunks
                        (id, document_id, url, title, heading, heading_path, chunk_index, text, chars)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        chunk.id,
                        document_id,
                        url,
                        title,
                        chunk.heading,
                        json.dumps(chunk.heading_path),
                        chunk.index,
                        chunk.text,
                        chunk.chars,
                    ),
                )
                self._conn.execute(
                    "INSERT INTO chunks_fts (chunk_id, url, title, heading, text) VALUES (?, ?, ?, ?, ?)",
                    (chunk.id, url, title or "", chunk.heading or "", chunk.text),
                )
            self._conn.commit()

    def kb_search(self, match_query: str, *, limit: int = 8, url_filter: str | None = None) -> list[dict[str, Any]]:
        sql = [
            "SELECT c.id AS chunk_id, c.url, c.title, c.heading, c.heading_path, c.chunk_index, c.text,",
            "       snippet(chunks_fts, 4, '**', '**', '…', 24) AS snippet,",
            "       bm25(chunks_fts, 0.0, 0.0, 2.0, 1.5, 1.0) AS rank",
            "FROM chunks_fts JOIN chunks c ON c.id = chunks_fts.chunk_id",
            "WHERE chunks_fts MATCH ?",
        ]
        params: list[Any] = [match_query]
        if url_filter:
            sql.append("AND c.url LIKE ?")
            params.append(url_filter if "%" in url_filter else url_filter + "%")
        sql.append("ORDER BY rank LIMIT ?")
        params.append(int(limit))
        with self._lock:
            rows = self._conn.execute(" ".join(sql), params).fetchall()
        hits: list[dict[str, Any]] = []
        for row in rows:
            try:
                heading_path = json.loads(row["heading_path"])
            except (ValueError, TypeError):
                heading_path = []
            hits.append(
                {
                    "chunk_id": row["chunk_id"],
                    "url": row["url"],
                    "title": row["title"],
                    "heading": row["heading"],
                    "heading_path": heading_path,
                    "chunk_index": row["chunk_index"],
                    "text": row["text"],
                    "snippet": row["snippet"],
                    "score": -float(row["rank"]),
                    "tokens": estimate_tokens(row["text"]),
                }
            )
        return hits

    def kb_stats(self) -> dict[str, int]:
        with self._lock:
            documents = self._conn.execute("SELECT COUNT(*) AS n FROM documents").fetchone()["n"]
            row = self._conn.execute(
                """
                SELECT COUNT(*) AS chunks, COALESCE(SUM(chars), 0) AS chars,
                       COALESCE(SUM(LENGTH(text)), 0) AS text_chars
                FROM chunks
                """
            ).fetchone()
        return {
            "documents": int(documents),
            "chunks": int(row["chunks"]),
            "chars": int(row["text_chars"]),
            "chunk_chars": int(row["chars"]),
        }

    def kb_list(self, *, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT d.id, d.url, d.title, d.indexed_at, d.content_hash,
                       COUNT(c.id) AS chunks, COALESCE(SUM(c.chars), 0) AS chars
                FROM documents d LEFT JOIN chunks c ON c.document_id = d.id
                GROUP BY d.id
                ORDER BY d.indexed_at DESC
                LIMIT ? OFFSET ?
                """,
                (int(limit), int(offset)),
            ).fetchall()
        return [
            {
                "id": row["id"],
                "url": row["url"],
                "title": row["title"],
                "indexed_at": row["indexed_at"],
                "content_hash": row["content_hash"],
                "chunks": int(row["chunks"]),
                "chars": int(row["chars"]),
            }
            for row in rows
        ]

    def kb_get_document(self, identifier: str) -> dict[str, Any] | None:
        """Fetch a document by id or URL, including full Markdown and chunks."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM documents WHERE id = ? OR url = ?", (identifier, identifier)
            ).fetchone()
            if row is None:
                return None
            chunk_rows = self._conn.execute(
                "SELECT * FROM chunks WHERE document_id = ? ORDER BY chunk_index", (row["id"],)
            ).fetchall()
        chunks = []
        for chunk in chunk_rows:
            try:
                heading_path = json.loads(chunk["heading_path"])
            except (ValueError, TypeError):
                heading_path = []
            chunks.append(
                {
                    "id": chunk["id"],
                    "index": chunk["chunk_index"],
                    "heading": chunk["heading"],
                    "heading_path": heading_path,
                    "text": chunk["text"],
                    "chars": chunk["chars"],
                    "tokens": estimate_tokens(chunk["text"]),
                }
            )
        return {
            "id": row["id"],
            "url": row["url"],
            "title": row["title"],
            "markdown": row["markdown"],
            "content_hash": row["content_hash"],
            "indexed_at": row["indexed_at"],
            "chunks": chunks,
        }

    def kb_delete(self, identifier: str) -> int:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id FROM documents WHERE id = ? OR url = ?", (identifier, identifier)
            ).fetchall()
            count = 0
            for row in rows:
                self._delete_document_chunks(row["id"])
                self._conn.execute("DELETE FROM documents WHERE id = ?", (row["id"],))
                count += 1
            self._conn.commit()
            return count

    def kb_clear(self) -> int:
        with self._lock:
            count = self._conn.execute("SELECT COUNT(*) AS n FROM documents").fetchone()["n"]
            self._conn.execute("DELETE FROM chunks")
            self._conn.execute("DELETE FROM chunks_fts")
            self._conn.execute("DELETE FROM documents")
            self._conn.commit()
            return int(count)
