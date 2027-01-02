"""Sluice — a local-first web knowledge engine for AI agents.

Sluice turns the web into clean, structured, searchable knowledge with zero
runtime dependencies beyond the Python standard library.

Quick start::

    from sluice import Sluice

    with Sluice() as app:
        doc = app.scrape("https://example.com")
        print(doc.markdown)
"""

from .client import Sluice
from .config import Config, load_config
from .errors import (
    ConfigError,
    EscalationError,
    EscalationUnavailableError,
    ExtractionError,
    FetchError,
    HTTPStatusError,
    InvalidURLError,
    LLMError,
    NotFoundError,
    RobotDisallowedError,
    SearchError,
    SluiceError,
    StorageError,
    UnsupportedContentError,
)
from .fetch import Fetcher, FetchOptions, FetchResponse
from .models import (
    BatchResult,
    Chunk,
    CrawlError,
    CrawlPage,
    CrawlResult,
    Document,
    EscalationInfo,
    IndexResult,
    KBHit,
    Link,
    MapEntry,
    Metadata,
    QualityReceipt,
    SearchResult,
)
from .quality import TOKEN_ESTIMATOR, estimate_tokens, truncate_to_tokens
from .version import __version__

__all__ = [
    "Sluice",
    "Config",
    "load_config",
    "FetchOptions",
    "FetchResponse",
    "Fetcher",
    "Document",
    "EscalationInfo",
    "QualityReceipt",
    "TOKEN_ESTIMATOR",
    "estimate_tokens",
    "truncate_to_tokens",
    "Metadata",
    "Link",
    "Chunk",
    "CrawlResult",
    "CrawlPage",
    "CrawlError",
    "MapEntry",
    "SearchResult",
    "KBHit",
    "IndexResult",
    "BatchResult",
    "SluiceError",
    "ConfigError",
    "InvalidURLError",
    "FetchError",
    "HTTPStatusError",
    "RobotDisallowedError",
    "ExtractionError",
    "UnsupportedContentError",
    "SearchError",
    "NotFoundError",
    "LLMError",
    "EscalationError",
    "EscalationUnavailableError",
    "StorageError",
    "__version__",
]
