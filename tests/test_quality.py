"""Tests for extraction quality receipts and token budgeting."""

from __future__ import annotations

import pytest

from sluice.chunker import chunk_markdown
from sluice.errors import ConfigError
from sluice.models import Chunk, Document, Metadata, QualityReceipt
from sluice.quality import (
    MAX_TOKENS_LIMIT,
    TOKEN_ESTIMATOR,
    QualityContext,
    estimate_tokens,
    finalize_document,
    truncate_to_tokens,
    validate_max_tokens,
)


def _finalized_document(
    markdown: str,
    text: str | None = None,
    *,
    source: str = "html",
    max_tokens: int | None = None,
    **context_kwargs,
) -> Document:
    metadata = Metadata(url="https://example.com/page", source=source)
    document = Document(
        url="https://example.com/page",
        final_url="https://example.com/page",
        markdown=markdown,
        text=markdown if text is None else text,
        metadata=metadata,
    )
    document._quality_context = QualityContext(source=source, **context_kwargs)
    return finalize_document(document, max_tokens=max_tokens)


def test_token_estimator_truncation_and_validation() -> None:
    assert estimate_tokens(None) == 0
    assert estimate_tokens("") == 0
    assert estimate_tokens("   \n\t") == 0
    assert estimate_tokens("abcd") == 1
    assert estimate_tokens("abcde") == 2
    assert estimate_tokens("你好") == 2
    assert estimate_tokens("你好abcd") == 3
    assert validate_max_tokens(None) is None
    assert validate_max_tokens(1) == 1
    assert validate_max_tokens(MAX_TOKENS_LIMIT) == MAX_TOKENS_LIMIT
    for bad in (0, -1, MAX_TOKENS_LIMIT + 1, True, False, "10", 2.5):
        with pytest.raises(ValueError, match="max_tokens"):
            validate_max_tokens(bad)

    text = "alpha beta gamma delta epsilon zeta eta theta"
    assert truncate_to_tokens(text, None) == (text, False)
    assert truncate_to_tokens("", 5) == ("", False)
    assert truncate_to_tokens(text, 1000) == (text, False)
    truncated, was_truncated = truncate_to_tokens(text, 5)
    assert was_truncated is True
    assert estimate_tokens(truncated) <= 5
    assert len(truncated) < len(text)
    assert not truncated.endswith(" ")
    cjk, cjk_truncated = truncate_to_tokens("你好世界", 2)
    assert cjk_truncated is True and cjk == "你好"
    with pytest.raises(ValueError, match="max_tokens"):
        truncate_to_tokens(text, 0)


def test_article_receipt_is_grade_a_and_emits_fields(clean_site, app) -> None:
    doc = app.scrape(clean_site.url("/article"))
    assert isinstance(doc.receipt, QualityReceipt)
    receipt = doc.receipt.to_dict()
    assert receipt["grade"] == "A" and receipt["confidence"] == 0.99
    assert receipt["token_estimator"] == TOKEN_ESTIMATOR
    assert receipt["warnings"] == []
    statuses = {check["name"]: check["status"] for check in receipt["checks"]}
    assert statuses == {
        "content": "pass",
        "main_content": "pass",
        "boilerplate": "pass",
        "structure": "pass",
        "encoding": "pass",
        "token_budget": "pass",
    }
    metrics = receipt["metrics"]
    assert metrics["source"] == "html" and metrics["only_main"] is True
    assert metrics["boilerplate_removed_ratio"] > 0
    assert metrics["truncated"] is False and metrics["max_tokens"] is None
    assert metrics["words"] == doc.metadata.word_count
    assert receipt["tokens"] == doc.tokens == estimate_tokens(doc.markdown) > 0
    assert receipt["original_tokens"] == receipt["tokens"]
    payload = doc.to_dict()
    assert payload["tokens"] == doc.tokens
    assert payload["receipt"] == receipt
    assert "html" not in payload and "chunks" not in payload


def test_tiny_page_and_full_page_receipts_warnings(clean_site, app) -> None:
    tiny = app.scrape(clean_site.url("/tiny"))
    receipt = tiny.receipt.to_dict()
    checks = {check["name"]: check["status"] for check in receipt["checks"]}
    assert checks["content"] == "warn" and checks["main_content"] == "warn"
    assert checks["structure"] == "pass" and checks["boilerplate"] == "pass"
    assert receipt["grade"] == "C" and receipt["confidence"] == 0.73
    assert len(receipt["warnings"]) == 2
    assert any(warning.startswith("content:") for warning in receipt["warnings"])
    assert any(warning.startswith("main_content:") for warning in receipt["warnings"])

    full = app.scrape(clean_site.url("/article"), only_main=False)
    full_receipt = full.receipt.to_dict()
    full_checks = {check["name"]: check["status"] for check in full_receipt["checks"]}
    assert "main_content" not in full_checks
    assert full_checks["boilerplate"] == "warn"
    assert full_checks["structure"] == "pass"
    assert full_receipt["grade"] == "B"
    assert full_receipt["metrics"]["only_main"] is False
    assert full_receipt["warnings"] and full_receipt["warnings"][0].startswith("boilerplate:")


def test_plain_text_and_json_receipt_checks(clean_site, app) -> None:
    plain = app.scrape(clean_site.url("/plain.txt"))
    plain_receipt = plain.receipt.to_dict()
    assert [check["name"] for check in plain_receipt["checks"]] == [
        "content",
        "encoding",
        "token_budget",
    ]
    assert plain_receipt["grade"] == "B"
    assert plain_receipt["warnings"][0].startswith("content:")
    assert plain_receipt["metrics"]["source"] == "text"
    assert plain_receipt["metrics"]["boilerplate_removed_ratio"] is None

    api = app.scrape(clean_site.url("/api.json"))
    api_receipt = api.receipt.to_dict()
    api_checks = {check["name"]: check["status"] for check in api_receipt["checks"]}
    assert [check["name"] for check in api_receipt["checks"]] == [
        "content",
        "encoding",
        "json_valid",
        "token_budget",
    ]
    assert api_checks["json_valid"] == "pass"
    assert api_receipt["metrics"]["source"] == "json"
    assert not any(warning.startswith("json_valid:") for warning in api_receipt["warnings"])


def test_receipt_handles_invalid_json_encoding_fallbacks_and_empty_content() -> None:
    body = "The response body is not actually valid JSON " * 4
    invalid_json = _finalized_document(
        f"```json\n{body}\n```", body, source="json", json_valid=False
    )
    json_receipt = invalid_json.receipt.to_dict()
    json_checks = {check["name"]: check["status"] for check in json_receipt["checks"]}
    assert json_checks["json_valid"] == "warn"
    assert json_checks["content"] == "pass"
    assert json_receipt["grade"] == "B"
    assert any("not valid JSON" in warning for warning in json_receipt["warnings"])

    encoding = _finalized_document(
        "Broken \ufffd text", "Broken \ufffd text", source="text"
    )
    encoding_receipt = encoding.receipt.to_dict()
    encoding_checks = {check["name"]: check["status"] for check in encoding_receipt["checks"]}
    assert encoding_checks["encoding"] == "warn"
    assert any("Unicode replacement" in warning for warning in encoding_receipt["warnings"])

    empty = _finalized_document(
        "", "", source="html", only_main=True, full_text_chars=0, main_text_chars=0
    )
    empty_receipt = empty.receipt.to_dict()
    empty_checks = {check["name"]: check["status"] for check in empty_receipt["checks"]}
    assert empty_checks["content"] == "fail"
    assert empty_receipt["grade"] == "F"
    assert empty_receipt["confidence"] == 0.41
    assert any(warning.startswith("content:") for warning in empty_receipt["warnings"])

    fallback = _finalized_document(
        "word " * 30,
        source="html",
        only_main=True,
        used_fallback=True,
        full_text_chars=200,
        main_text_chars=150,
        title="Fallback",
    )
    fallback_receipt = fallback.receipt.to_dict()
    fallback_checks = {check["name"]: check for check in fallback_receipt["checks"]}
    assert fallback_checks["main_content"]["status"] == "warn"
    assert "fell back to the full document" in fallback_checks["main_content"]["detail"]
    assert fallback_receipt["grade"] == "B"

    rendered_fallback = _finalized_document(
        "word " * 30,
        source="html",
        only_main=True,
        content_fallback=True,
        full_text_chars=200,
        main_text_chars=150,
        title="Fallback",
    )
    rendered_checks = {
        check["name"]: check for check in rendered_fallback.receipt.to_dict()["checks"]
    }
    assert "Rendered main content was empty" in rendered_checks["main_content"]["detail"]


def test_scrape_max_tokens_truncates_markdown_text_receipt_and_chunks(clean_site, app) -> None:
    url = clean_site.url("/article")
    full = app.scrape(url)
    doc = app.scrape(url, max_tokens=30, include_html=True, chunk=True)
    assert doc.markdown != full.markdown
    assert len(doc.markdown) < len(full.markdown)
    assert doc.tokens <= 30 and estimate_tokens(doc.text) <= 30
    assert doc.receipt is not None
    receipt = doc.receipt.to_dict()
    assert receipt["truncated"] is True and receipt["max_tokens"] == 30
    assert receipt["original_tokens"] == full.tokens > 30
    assert receipt["tokens"] == doc.tokens <= 30
    assert receipt["metrics"]["truncated"] is True
    assert receipt["metrics"]["original_tokens"] == full.tokens
    checks = {check["name"]: check for check in receipt["checks"]}
    assert checks["token_budget"]["status"] == "warn"
    assert "30" in checks["token_budget"]["detail"]
    assert any(warning.startswith("token_budget:") for warning in receipt["warnings"])
    assert doc.metadata.word_count < full.metadata.word_count
    assert doc.raw_html is not None and "</html>" in doc.raw_html
    assert "Footer noise" in doc.raw_html
    assert doc.chunks and len(doc.chunks) >= 1
    assert all(chunk.tokens > 0 and chunk.to_dict()["tokens"] == chunk.tokens for chunk in doc.chunks)
    combined_chunks = "\n".join(chunk.text for chunk in doc.chunks)
    assert "Simplicity is prerequisite for reliability." not in combined_chunks
    assert "Simplicity is prerequisite for reliability." not in doc.markdown
    assert "Simplicity is prerequisite for reliability." in full.markdown


def test_scrape_budget_without_truncation(clean_site, app) -> None:
    doc = app.scrape(clean_site.url("/article"), max_tokens=MAX_TOKENS_LIMIT)
    receipt = doc.receipt.to_dict()
    assert receipt["truncated"] is False and receipt["max_tokens"] == MAX_TOKENS_LIMIT
    assert receipt["original_tokens"] == receipt["tokens"] == doc.tokens
    assert receipt["grade"] == "A"
    token_check = next(check for check in receipt["checks"] if check["name"] == "token_budget")
    assert token_check["status"] == "pass"
    assert "requested token budget" in token_check["detail"]


def test_client_validates_max_tokens(app) -> None:
    for bad in (0, -1, MAX_TOKENS_LIMIT + 1, True, False, "10", 1.5):
        with pytest.raises(ConfigError):
            app.scrape("https://example.com", max_tokens=bad)
    with pytest.raises(ConfigError):
        app.batch(["https://example.com"], max_tokens=0)
    with pytest.raises(ConfigError):
        app.crawl("https://example.com", max_tokens=0)
    with pytest.raises(ConfigError):
        app.search("query", max_tokens=0)
    with pytest.raises(ConfigError):
        app.extract("https://example.com", {"title": "h1"}, max_tokens=0)


def test_max_tokens_propagation_to_extract_search_batch_and_crawl(clean_site, app) -> None:
    article = clean_site.url("/article")
    extracted = app.extract(article, {"title": "h1"}, max_tokens=20)
    assert extracted["tokens"] <= 20
    assert extracted["receipt"]["truncated"] is True
    assert extracted["receipt"]["max_tokens"] == 20
    assert extracted["data"]["title"] == "The Sluice Article"

    def fake_ddg(query: str, limit: int) -> list[dict[str, str]]:
        return [{"title": "Featured", "url": article, "snippet": "One"}][:limit]

    app.search_client._search_ddg = fake_ddg  # type: ignore[method-assign]
    results = app.search("sluice", limit=1, scrape=True, max_tokens=20)
    assert len(results) == 1 and results[0].tokens is not None and results[0].tokens <= 20
    payload = results[0].to_dict()
    assert payload["tokens"] <= 20
    assert payload["receipt"]["truncated"] is True and payload["receipt"]["max_tokens"] == 20
    assert payload["markdown"].startswith("# The Sluice Article")
    unscraped = app.search("sluice", limit=1)
    assert set(unscraped[0].to_dict()) == {"position", "title", "url", "snippet"}

    batch = app.batch(
        [article, clean_site.url("/docs/install")], concurrency=1, max_tokens=20
    )
    assert batch.completed == 2
    for document in batch.results:
        assert document.tokens <= 20
        assert document.receipt is not None and document.receipt.truncated is True
        assert document.receipt.max_tokens == 20

    crawl = app.crawl(
        clean_site.url("/"),
        max_pages=1,
        max_depth=0,
        concurrency=1,
        max_tokens=20,
        respect_robots=False,
        use_sitemap=False,
    )
    assert crawl.completed == 1
    page_document = crawl.pages[0].document
    assert page_document.tokens <= 20 and page_document.receipt.truncated is True
    page_payload = crawl.to_dict()["data"][0]
    assert page_payload["tokens"] <= 20
    assert page_payload["receipt"]["truncated"] is True


def test_chunk_and_kb_token_counts_without_changing_stats(clean_site, app) -> None:
    text = "Sluice extracts clean markdown for searchable local knowledge bases."
    chunks = chunk_markdown(
        "# Intro\n\n"
        + text
        + "\n\n## Search\n\nBM25 ranking makes local search relevant."
    )
    assert len(chunks) == 2
    for chunk in chunks:
        assert chunk.tokens == estimate_tokens(chunk.text) > 0
        assert chunk.to_dict()["tokens"] == chunk.tokens
        assert chunk.chars == len(chunk.text)
    default_chunk = Chunk(
        id="c",
        index=0,
        url="https://example.com",
        title="",
        heading="",
        heading_path=[],
        text=text,
        chars=len(text),
    )
    assert default_chunk.tokens == 0
    assert default_chunk.to_dict()["tokens"] == estimate_tokens(text)

    url = clean_site.url("/kb")
    result = app.index_markdown(url, "# KB\n\n" + text, title="KB")
    assert result.chunks >= 1
    stats = app.storage.kb_stats()
    assert set(stats) == {"documents", "chunks", "chars", "chunk_chars"}
    rows = app.storage.kb_search("sluice extracts clean markdown")
    assert rows and all(row["tokens"] == estimate_tokens(row["text"]) for row in rows)
    hits = app.kb_search("sluice extracts clean markdown")
    assert hits and all(hit.tokens == estimate_tokens(hit.text) for hit in hits)
    assert hits[0].to_dict()["tokens"] == hits[0].tokens
    document = app.storage.kb_get_document(url)
    assert document is not None and document["chunks"]
    assert all(
        chunk["tokens"] == estimate_tokens(chunk["text"]) for chunk in document["chunks"]
    )
