"""Data models shared across Sluice's engine, CLI, REST API and MCP server."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, is_dataclass
from typing import Any

from .quality import TOKEN_ESTIMATOR, estimate_tokens


def _clean(value: Any) -> Any:
    """Recursively convert dataclasses/lists into JSON-serialisable values."""
    if is_dataclass(value) and not isinstance(value, type):
        return {k: _clean(v) for k, v in asdict(value).items()}
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    return value


@dataclass
class Link:
    url: str
    text: str = ""
    rel: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"url": self.url, "text": self.text, "rel": self.rel}


@dataclass
class Metadata:
    url: str
    final_url: str = ""
    status_code: int = 200
    content_type: str = ""
    title: str | None = None
    description: str | None = None
    author: str | None = None
    published_time: str | None = None
    modified_time: str | None = None
    site_name: str | None = None
    canonical: str | None = None
    lang: str | None = None
    favicon: str | None = None
    image: str | None = None
    keywords: list[str] = field(default_factory=list)
    open_graph: dict[str, str] = field(default_factory=dict)
    twitter: dict[str, str] = field(default_factory=dict)
    json_ld: list[Any] = field(default_factory=list)
    headings: list[dict[str, Any]] = field(default_factory=list)
    links_count: int = 0
    images_count: int = 0
    word_count: int = 0
    fetched_at: str = ""
    elapsed_ms: float = 0.0
    from_cache: bool = False
    charset: str = "utf-8"
    source: str = "html"

    def to_dict(self) -> dict[str, Any]:
        return _clean(self)


@dataclass
class Chunk:
    id: str
    index: int
    url: str
    title: str
    heading: str
    heading_path: list[str]
    text: str
    chars: int
    tokens: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "index": self.index,
            "url": self.url,
            "title": self.title,
            "heading": self.heading,
            "heading_path": self.heading_path,
            "text": self.text,
            "chars": self.chars,
            "tokens": self.tokens if self.tokens else estimate_tokens(self.text),
        }


@dataclass
class EscalationInfo:
    """How a document was produced: fast path or an escalated renderer."""

    mode: str = "auto"
    tier: str = "fast"
    escalated: bool = False
    reason: str = ""
    signals: list[str] = field(default_factory=list)
    tried: list[str] = field(default_factory=list)
    memory: str = "off"
    budget: dict[str, Any] = field(default_factory=lambda: {"limit": 0, "used": 0, "remaining": 0})
    errors: list[str] = field(default_factory=list)
    elapsed_ms: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        payload = _clean(self)
        payload["elapsed_ms"] = round(float(self.elapsed_ms), 2)
        return payload


@dataclass
class QualityReceipt:
    """Deterministic extraction-quality report attached to every document."""

    grade: str = "A"
    confidence: float = 0.99
    checks: list[dict[str, Any]] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    token_estimator: str = TOKEN_ESTIMATOR
    tokens: int = 0
    original_tokens: int = 0
    max_tokens: int | None = None
    truncated: bool = False

    def to_dict(self) -> dict[str, Any]:
        return _clean(self)


@dataclass
class Document:
    url: str
    final_url: str
    markdown: str
    metadata: Metadata
    text: str = ""
    links: list[Link] = field(default_factory=list)
    raw_html: str | None = None
    chunks: list[Chunk] | None = None
    escalation: EscalationInfo = field(default_factory=EscalationInfo)
    receipt: QualityReceipt | None = None

    @property
    def tokens(self) -> int:
        """Approximate Markdown token count using ``sluice-token-v1``."""
        return estimate_tokens(self.markdown)

    def to_dict(self, *, include_html: bool = False, include_chunks: bool = False) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "markdown": self.markdown,
            "text": self.text,
            "links": [link.to_dict() for link in self.links],
            "metadata": self.metadata.to_dict(),
            "escalation": self.escalation.to_dict(),
            "tokens": self.tokens,
        }
        if self.receipt is not None:
            payload["receipt"] = self.receipt.to_dict()
        if include_html and self.raw_html is not None:
            payload["html"] = self.raw_html
        if include_chunks and self.chunks is not None:
            payload["chunks"] = [chunk.to_dict() for chunk in self.chunks]
        return payload


@dataclass
class CrawlError:
    url: str
    depth: int
    code: str
    message: str
    status: int | None = None

    def to_dict(self) -> dict[str, Any]:
        payload = {"url": self.url, "depth": self.depth, "code": self.code, "message": self.message}
        if self.status is not None:
            payload["status"] = self.status
        return payload


@dataclass
class CrawlPage:
    url: str
    depth: int
    document: Document

    def to_dict(self, *, include_html: bool = False, include_chunks: bool = False) -> dict[str, Any]:
        payload = self.document.to_dict(include_html=include_html, include_chunks=include_chunks)
        payload["depth"] = self.depth
        payload["url"] = self.url
        return payload


@dataclass
class CrawlResult:
    id: str
    status: str
    start_url: str
    pages: list[CrawlPage] = field(default_factory=list)
    errors: list[CrawlError] = field(default_factory=list)
    duration_ms: float = 0.0
    config: dict[str, Any] = field(default_factory=dict)
    created_at: str = ""
    escalation: dict[str, Any] | None = None

    @property
    def total(self) -> int:
        return len(self.pages) + len(self.errors)

    @property
    def completed(self) -> int:
        return len(self.pages)

    @property
    def failed(self) -> int:
        return len(self.errors)

    def to_dict(
        self, *, include_pages: bool = True, include_html: bool = False, include_chunks: bool = False
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": self.id,
            "status": self.status,
            "start_url": self.start_url,
            "total": self.total,
            "completed": self.completed,
            "failed": self.failed,
            "duration_ms": round(self.duration_ms, 2),
            "created_at": self.created_at,
            "config": self.config,
            "errors": [err.to_dict() for err in self.errors],
        }
        if include_pages:
            payload["data"] = [
                page.to_dict(include_html=include_html, include_chunks=include_chunks) for page in self.pages
            ]
        if self.escalation is not None:
            payload["escalation"] = self.escalation
        return payload


@dataclass
class MapEntry:
    url: str
    source: str = "link"
    title: str | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"url": self.url, "source": self.source}
        if self.title:
            payload["title"] = self.title
        return payload


@dataclass
class SearchResult:
    position: int
    title: str
    url: str
    snippet: str = ""
    markdown: str | None = None
    metadata: Metadata | None = None
    escalation: dict[str, Any] | None = None
    tokens: int | None = None
    receipt: QualityReceipt | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "position": self.position,
            "title": self.title,
            "url": self.url,
            "snippet": self.snippet,
        }
        if self.markdown is not None:
            payload["markdown"] = self.markdown
        if self.metadata is not None:
            payload["metadata"] = self.metadata.to_dict()
        if self.escalation is not None:
            payload["escalation"] = self.escalation
        if self.tokens is not None:
            payload["tokens"] = self.tokens
        if self.receipt is not None:
            payload["receipt"] = self.receipt.to_dict()
        return payload


@dataclass
class KBHit:
    chunk_id: str
    url: str
    title: str | None
    heading: str | None
    heading_path: list[str]
    chunk_index: int
    text: str
    snippet: str
    score: float
    tokens: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "chunk_id": self.chunk_id,
            "url": self.url,
            "title": self.title,
            "heading": self.heading,
            "heading_path": self.heading_path,
            "chunk_index": self.chunk_index,
            "text": self.text,
            "snippet": self.snippet,
            "score": round(self.score, 4),
            "tokens": self.tokens if self.tokens else estimate_tokens(self.text),
        }


@dataclass
class IndexResult:
    document_id: str
    url: str
    chunks: int
    chars: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "document_id": self.document_id,
            "url": self.url,
            "chunks": self.chunks,
            "chars": self.chars,
        }


@dataclass
class BatchResult:
    results: list[Document | None] = field(default_factory=list)
    errors: list[CrawlError] = field(default_factory=list)
    duration_ms: float = 0.0
    escalation: dict[str, Any] | None = None

    @property
    def total(self) -> int:
        return len(self.results) + len(self.errors)

    @property
    def completed(self) -> int:
        return len(self.results)

    @property
    def failed(self) -> int:
        return len(self.errors)

    def to_dict(self, *, include_html: bool = False) -> dict[str, Any]:
        items: list[dict[str, Any]] = []
        for doc in self.results:
            if doc is not None:
                items.append({"success": True, "data": doc.to_dict(include_html=include_html)})
        for err in self.errors:
            items.append({"success": False, "error": err.to_dict()})
        payload: dict[str, Any] = {
            "total": self.total,
            "completed": self.completed,
            "failed": self.failed,
            "duration_ms": round(self.duration_ms, 2),
            "results": items,
        }
        if self.escalation is not None:
            payload["escalation"] = self.escalation
        return payload
