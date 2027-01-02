"""Exception hierarchy for Sluice.

Every error carries a stable machine-readable ``code`` and optional context so
that the CLI, the REST server and the MCP server can all render failures in a
consistent, structured way.
"""

from __future__ import annotations

from typing import Any


class SluiceError(Exception):
    """Base class for all Sluice errors."""

    code = "sluice_error"
    http_status = 500

    def __init__(
        self,
        message: str,
        *,
        url: str | None = None,
        status: int | None = None,
        retryable: bool = False,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.url = url
        self.status = status
        self.retryable = retryable
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.url:
            payload["url"] = self.url
        if self.status is not None:
            payload["status"] = self.status
        if self.retryable:
            payload["retryable"] = True
        if self.details:
            payload["details"] = self.details
        return payload

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.message


class InvalidURLError(SluiceError):
    code = "invalid_url"
    http_status = 400


class ConfigError(SluiceError):
    code = "config_error"
    http_status = 400


class FetchError(SluiceError):
    code = "fetch_error"
    http_status = 502
    retryable = True


class HTTPStatusError(FetchError):
    code = "http_error"

    def __init__(self, message: str, *, url: str | None = None, status: int | None = None) -> None:
        super().__init__(message, url=url, status=status, retryable=status in (429, 500, 502, 503, 504))
        if status is not None:
            # Mirror the upstream status code when it is a client/server error.
            self.http_status = status if 400 <= status < 600 else 502


class RobotDisallowedError(SluiceError):
    code = "robots_disallowed"
    http_status = 403


class ExtractionError(SluiceError):
    code = "extraction_error"
    http_status = 422


class UnsupportedContentError(ExtractionError):
    code = "unsupported_content"
    http_status = 415


class SearchError(SluiceError):
    code = "search_error"
    http_status = 502


class NotFoundError(SluiceError):
    code = "not_found"
    http_status = 404


class LLMError(ExtractionError):
    code = "llm_error"


class EscalationError(SluiceError):
    code = "escalation_error"
    http_status = 502


class EscalationUnavailableError(EscalationError):
    code = "escalation_unavailable"


class StorageError(SluiceError):
    code = "storage_error"
