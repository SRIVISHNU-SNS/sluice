"""Extraction quality receipts and approximate token accounting.

The token estimator is intentionally simple, deterministic and dependency-free.
It is *not* a model tokenizer: it exists so callers can budget outputs without
installing tiktoken or calling a hosted tokenizer. CJK characters count as one
token each; all other characters are estimated at four characters per token.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .models import Document

TOKEN_ESTIMATOR = "sluice-token-v1"
MAX_TOKENS_LIMIT = 1_000_000

_CJK_RE = re.compile(
    r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3040-\u30ff\uac00-\ud7af]"
)
_WORD_RE = re.compile(r"\w+", re.UNICODE)


def validate_max_tokens(value: Any) -> int | None:
    """Validate an optional token budget (integer from 1 to 1,000,000)."""
    if value is None:
        return None
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or value < 1
        or value > MAX_TOKENS_LIMIT
    ):
        raise ValueError(
            f"max_tokens must be an integer between 1 and {MAX_TOKENS_LIMIT}"
        )
    return value


def estimate_tokens(text: str | None) -> int:
    """Estimate token count using the documented ``sluice-token-v1`` heuristic."""
    if not text or not text.strip():
        return 0
    cjk = len(_CJK_RE.findall(text))
    other = len(text) - cjk
    return cjk + (other + 3) // 4


def truncate_to_tokens(text: str, max_tokens: int | None) -> tuple[str, bool]:
    """Truncate ``text`` so its estimated token count is at most ``max_tokens``.

    Returns ``(text, truncated)``. Cuts prefer whitespace boundaries near the
    limit when one is available, without ever exceeding the budget.
    """
    budget = validate_max_tokens(max_tokens)
    if budget is None:
        return text, False
    if estimate_tokens(text) <= budget:
        return text, False
    cjk = 0
    other = 0
    best = 0
    for index, char in enumerate(text):
        if _CJK_RE.match(char):
            cjk += 1
        else:
            other += 1
        if cjk + (other + 3) // 4 <= budget:
            best = index + 1
        else:
            break
    if best <= 0:
        return "", True
    cut = best
    if cut < len(text) and not text[cut].isspace() and not text[cut - 1].isspace():
        window = max(16, min(200, cut // 5))
        lower = max(1, cut - window)
        boundary = max(
            text.rfind(" ", lower, cut),
            text.rfind("\n", lower, cut),
            text.rfind("\t", lower, cut),
        )
        if boundary > 0:
            cut = boundary
    result = text[:cut].rstrip()
    if not result:
        result = text[:best]
    return result, True


@dataclass
class QualityContext:
    """Transient facts captured while converting a page, before truncation."""

    source: str = "html"
    only_main: bool = False
    used_fallback: bool = False
    content_fallback: bool = False
    full_text_chars: int = 0
    main_text_chars: int = 0
    title: str | None = None
    headings: int = 0
    json_valid: bool | None = None


def _check(name: str, status: str, detail: str) -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _add_warning(warnings: list[str], check: dict[str, str]) -> None:
    warnings.append(f"{check['name']}: {check['detail']}")


def build_receipt(
    document: Document,
    *,
    context: QualityContext,
    original_tokens: int,
    max_tokens: int | None,
    truncated: bool,
) -> dict[str, Any]:
    """Build a deterministic quality receipt dictionary for a document."""
    from .models import QualityReceipt

    source = context.source or document.metadata.source or "html"
    words = len(_WORD_RE.findall(document.text))
    checks: list[dict[str, str]] = []
    warnings: list[str] = []

    if words == 0:
        check = _check("content", "fail", "No readable text content extracted")
    elif words < 20:
        check = _check(
            "content", "warn", f"Low text content ({words} word(s); expected at least 20)"
        )
    else:
        check = _check("content", "pass", f"{words} word(s) of readable text")
    checks.append(check)
    if check["status"] != "pass":
        _add_warning(warnings, check)

    removed_ratio: float | None = None
    if source == "html":
        if context.full_text_chars > 0:
            removed_ratio = max(
                0.0, 1.0 - (context.main_text_chars / context.full_text_chars)
            )
            removed_ratio = round(min(1.0, removed_ratio), 4)
        if context.only_main:
            if context.used_fallback or context.content_fallback:
                detail = "Main-content extraction fell back to the full document"
                if context.content_fallback:
                    detail = "Rendered main content was empty; fell back to the full document"
                check = _check("main_content", "warn", detail)
                checks.append(check)
                _add_warning(warnings, check)
            else:
                check = _check(
                    "main_content",
                    "pass",
                    "Main-content container selected with readability scoring",
                )
                checks.append(check)
            ratio = removed_ratio if removed_ratio is not None else 0.0
            checks.append(
                _check(
                    "boilerplate",
                    "pass",
                    f"Removed {ratio:.0%} of full-page text during main-content extraction",
                )
            )
        else:
            check = _check(
                "boilerplate",
                "warn",
                "Full-page conversion requested; page chrome and boilerplate were not stripped",
            )
            checks.append(check)
            _add_warning(warnings, check)
        if context.title or context.headings > 0:
            checks.append(
                _check(
                    "structure",
                    "pass",
                    f"Title={'yes' if context.title else 'no'}; headings={context.headings}",
                )
            )
        else:
            check = _check("structure", "warn", "No title or headings found")
            checks.append(check)
            _add_warning(warnings, check)

    replacements = document.markdown.count("\ufffd") + document.text.count(
        "\ufffd"
    )
    if replacements > 0:
        check = _check(
            "encoding",
            "warn",
            f"Found {replacements} Unicode replacement character(s) in extracted text",
        )
    else:
        check = _check("encoding", "pass", "No Unicode replacement characters detected")
    checks.append(check)
    if check["status"] != "pass":
        _add_warning(warnings, check)

    if source == "json":
        if context.json_valid is False:
            check = _check("json_valid", "warn", "Response body is not valid JSON")
        else:
            check = _check("json_valid", "pass", "Response body parsed as valid JSON")
        checks.append(check)
        if check["status"] != "pass":
            _add_warning(warnings, check)

    if truncated:
        check = _check(
            "token_budget",
            "warn",
            f"Output truncated to approximately {max_tokens} token(s)",
        )
    else:
        check = _check(
            "token_budget",
            "pass",
            "Output fits within the requested token budget"
            if max_tokens is not None
            else "No token limit applied",
        )
    checks.append(check)
    if check["status"] != "pass":
        _add_warning(warnings, check)

    fails = sum(1 for item in checks if item["status"] == "fail")
    warns = sum(1 for item in checks if item["status"] == "warn")
    if fails:
        grade = "F"
    elif warns == 0:
        grade = "A"
    elif warns == 1:
        grade = "B"
    elif warns == 2:
        grade = "C"
    else:
        grade = "D"
    confidence = round(max(0.05, min(0.99, 0.99 - fails * 0.45 - warns * 0.13)), 2)
    tokens = estimate_tokens(document.markdown)
    metrics: dict[str, Any] = {
        "words": words,
        "markdown_chars": len(document.markdown),
        "text_chars": len(document.text),
        "tokens": tokens,
        "original_tokens": original_tokens,
        "max_tokens": max_tokens,
        "truncated": truncated,
        "source": source,
        "only_main": context.only_main,
        "boilerplate_removed_ratio": removed_ratio,
        "title": bool(context.title),
        "headings": context.headings,
    }
    return QualityReceipt(
        grade=grade,
        confidence=confidence,
        checks=checks,
        metrics=metrics,
        warnings=warnings,
        token_estimator=TOKEN_ESTIMATOR,
        tokens=tokens,
        original_tokens=original_tokens,
        max_tokens=max_tokens,
        truncated=truncated,
    ).to_dict()


def finalize_document(document: Document, *, max_tokens: int | None = None) -> Document:
    """Apply the token budget and attach a quality receipt to ``document``."""
    budget = validate_max_tokens(max_tokens)
    context = getattr(document, "_quality_context", None)
    if not isinstance(context, QualityContext):
        context = QualityContext(
            source=document.metadata.source or "html",
            only_main=False,
            full_text_chars=len(document.text),
            main_text_chars=len(document.text),
            title=document.metadata.title,
            headings=len(document.metadata.headings),
        )
    original_tokens = estimate_tokens(document.markdown)
    truncated = False
    if budget is not None:
        markdown, markdown_truncated = truncate_to_tokens(document.markdown, budget)
        text, text_truncated = truncate_to_tokens(document.text, budget)
        if markdown_truncated:
            document.markdown = markdown
            truncated = True
        if text_truncated:
            document.text = text
            truncated = True
        if truncated:
            document.metadata.word_count = len(_WORD_RE.findall(document.text))
    receipt = build_receipt(
        document,
        context=context,
        original_tokens=original_tokens,
        max_tokens=budget,
        truncated=truncated,
    )
    from .models import QualityReceipt

    document.receipt = QualityReceipt(**receipt)
    return document
