"""High-level knowledge-base helpers: indexing documents and searching chunks."""

from __future__ import annotations

import hashlib
import re

from .chunker import chunk_markdown
from .models import Document, IndexResult, KBHit
from .quality import estimate_tokens
from .store import Storage

_NOISE_PUNCT_RE = re.compile(r"[^\w\s]", re.UNICODE)


def document_id_for(url: str) -> str:
    return hashlib.sha1(url.encode("utf-8")).hexdigest()[:16]


def index_markdown(
    storage: Storage,
    *,
    url: str,
    title: str = "",
    markdown: str,
    max_chars: int = 1800,
    overlap: int = 200,
) -> IndexResult:
    """Chunk Markdown, embed it into the FTS index and return indexing stats."""
    document_id = document_id_for(url)
    cleaned = markdown.strip()
    if not cleaned:
        return IndexResult(document_id=document_id, url=url, chunks=0, chars=0)
    chunks = chunk_markdown(
        cleaned, url=url, title=title, max_chars=max_chars, overlap=overlap
    )
    if not chunks:
        return IndexResult(document_id=document_id, url=url, chunks=0, chars=0)
    content_hash = hashlib.sha1(cleaned.encode("utf-8")).hexdigest()
    storage.kb_replace_document(
        document_id=document_id,
        url=url,
        title=title or None,
        markdown=cleaned,
        content_hash=content_hash,
        chunks=chunks,
    )
    return IndexResult(
        document_id=document_id,
        url=url,
        chunks=len(chunks),
        chars=sum(chunk.chars for chunk in chunks),
    )


def index_document(
    storage: Storage,
    document: Document,
    *,
    max_chars: int = 1800,
    overlap: int = 200,
) -> IndexResult:
    return index_markdown(
        storage,
        url=document.final_url or document.url,
        title=document.metadata.title or "",
        markdown=document.markdown,
        max_chars=max_chars,
        overlap=overlap,
    )


def build_fts_query(query: str) -> str | None:
    """Turn a natural-language query into a safe FTS5 OR query."""
    tokens = [tok for tok in re.findall(r"\w+", query.lower(), flags=re.UNICODE) if tok]
    if not tokens:
        return None
    unique: list[str] = []
    for token in tokens:
        if token not in unique:
            unique.append(token)
    parts = ['"' + token.replace('"', '""') + '"' for token in unique[:32]]
    return " OR ".join(parts)


def search_kb(
    storage: Storage,
    query: str,
    *,
    limit: int = 8,
    url_filter: str | None = None,
) -> list[KBHit]:
    """Search indexed chunks with BM25 ranking and return ranked hits."""
    match_query = build_fts_query(query)
    if not match_query:
        return []
    rows = storage.kb_search(match_query, limit=max(1, min(int(limit), 100)), url_filter=url_filter)
    return [
        KBHit(
            chunk_id=row["chunk_id"],
            url=row["url"],
            title=row["title"],
            heading=row["heading"],
            heading_path=row["heading_path"],
            chunk_index=row["chunk_index"],
            text=row["text"],
            snippet=row["snippet"],
            score=max(0.0, row["score"]),
            tokens=int(row.get("tokens") or estimate_tokens(row["text"])),
        )
        for row in rows
    ]
