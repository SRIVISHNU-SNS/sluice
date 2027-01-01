"""Tests for rule-based and LLM-backed structured extraction."""

from __future__ import annotations

import pytest

from sluice.dom import parse_html
from sluice.errors import ConfigError, ExtractionError, LLMError
from sluice.extract import (
    Extractor,
    _parse_llm_json,
    extract_structured,
    llm_extract,
)


def test_rule_based_schema_on_local_article(clean_site, app) -> None:
    schema = {
        "title": {"selector": "h1", "type": "text"},
        "byline": {"selector": ".byline", "regex": "By (.+)"},
        "links": {"selector": "article a", "type": "list", "attr": "href"},
        "link_count": {"selector": "article a", "type": "count"},
        "has_table": {"selector": "table", "type": "exists"},
        "has_video": {"selector": "video", "type": "exists"},
        "quote_html": {"selector": "blockquote", "type": "html"},
        "description": {"type": "meta", "name": "description", "default": "none"},
        "og_image": {"type": "meta", "property": "og:image"},
        "doc_title": {"type": "title"},
        "json_author": {"type": "jsonld", "path": "author.name"},
        "json_all": {"type": "jsonld"},
        "constant": {"type": "constant", "value": "fixed"},
        "upper": {"selector": "h1", "type": "text", "transform": ["strip", "upper"]},
        "nested": {
            "type": "object",
            "selector": "article",
            "properties": {
                "heading": {"selector": "h1"},
                "scores": {"selector": "td:nth-child(2)", "type": "list", "transform": "int"},
            },
        },
        "missing_object": {"type": "object", "selector": ".nope", "properties": {"x": "h1"}},
    }
    result = app.extract(clean_site.url("/article"), schema)
    assert result["extraction"] == "rules"
    assert result["url"] == clean_site.url("/article")
    assert result["metadata"]["title"] == "The Sluice Article"
    data = result["data"]
    assert data["title"] == "The Sluice Article"
    assert data["byline"] == "Grace Hopper"
    assert data["links"] == [clean_site.url("/docs/install")]
    assert data["link_count"] == 1
    assert data["has_table"] is True and data["has_video"] is False
    assert "<p>Simplicity is prerequisite for reliability.</p>" in data["quote_html"]
    assert data["description"] == "none"
    assert data["og_image"] == "/images/cover.png"
    assert data["doc_title"] == "The Sluice Article"
    assert data["json_author"] == "Grace Hopper"
    assert data["json_all"][0]["@type"] == "Article"
    assert data["constant"] == "fixed"
    assert data["upper"] == "THE SLUICE ARTICLE"
    assert data["nested"] == {"heading": "The Sluice Article", "scores": [10, 20]}
    assert data["missing_object"] is None


def test_string_shorthand_and_attr_absolute_control() -> None:
    html = """
    <html><head><meta name="description" content="Desc"></head>
    <body><a href="/rel" data-x="v">Link</a><img src="/img.png"><span class="price">$1,299</span></body></html>
    """
    root = parse_html(html)
    data = extract_structured(
        root,
        {
            "shorthand": "a",
            "relative": {"selector": "a", "type": "attr", "attr": "href", "absolute": False},
            "absolute": {"selector": "a", "type": "attr", "attr": "href"},
            "missing_attr": {"selector": "a", "type": "attr", "attr": "title", "default": "n/a"},
            "src": {"selector": "img", "type": "attr", "attr": "src"},
            "price": {"selector": ".price", "type": "text", "transform": ["strip", "int"], "default": 0},
            "title": {"type": "title"},
        },
        base_url="https://example.com/dir/",
        metadata={"title": "Meta Title"},
    )
    assert data["shorthand"] == "Link"
    assert data["relative"] == "/rel"
    assert data["absolute"] == "https://example.com/rel"
    assert data["missing_attr"] == "n/a"
    assert data["src"] == "https://example.com/img.png"
    assert data["price"] == 0  # int("$1,299") fails -> default
    assert data["title"] == "Meta Title"
    # Unknown transforms and invalid regexes are schema errors, not silent nulls.
    with pytest.raises(ExtractionError):
        extract_structured(parse_html("<p>x</p>"), {"bad": {"selector": "p", "transform": "nope"}})
    with pytest.raises(ExtractionError):
        extract_structured(parse_html("<p>x</p>"), {"bad": {"selector": "p", "regex": "("}})
    with pytest.raises(ExtractionError):
        extract_structured(parse_html("<p>x</p>"), {"bad": {"type": "unknown"}})


def test_extractor_validation_errors() -> None:
    root = parse_html("<body><p>Text</p></body>")
    with pytest.raises(ExtractionError):
        Extractor(root).extract("not a dict")  # type: ignore[arg-type]
    with pytest.raises(ExtractionError):
        Extractor(root).extract({"field": 42})  # type: ignore[dict-item]
    with pytest.raises(ExtractionError):
        Extractor(root).extract({"field": {"selector": "p", "type": "unknown"}})
    with pytest.raises(ExtractionError):
        Extractor(root).extract({"field": {"type": "attr", "selector": "p"}})
    with pytest.raises(ExtractionError):
        Extractor(root).extract({"field": {"type": "object", "properties": "nope"}})
    with pytest.raises(ExtractionError):
        Extractor(root).extract({"field": {"selector": ".missing", "required": True}})
    with pytest.raises(ExtractionError):
        Extractor(root).extract({"field": {"type": "meta"}})
    with pytest.raises(ConfigError):
        Extractor(root).extract({"field": {"selector": "p::before"}})
    assert Extractor(root).extract({"ok": {"selector": "p", "required": True}}) == {"ok": "Text"}
    assert Extractor(root).extract({"count": {"selector": "p", "type": "count"}}) == {"count": 1}


def test_regex_on_scalar_and_list_and_defaults() -> None:
    root = parse_html('<body><p class="n">item-12</p><p class="n">item-34</p><p class="n">bad</p></body>')
    data = extract_structured(
        root,
        {
            "nums": {"selector": ".n", "type": "list", "regex": r"item-(\d+)"},
            "first": {"selector": ".n", "regex": r"\d+"},
            "no_match": {"selector": ".n", "regex": r"zzz", "default": "none"},
            "empty_list": {"selector": ".missing", "type": "list"},
            "empty_explicit_default": {"selector": ".missing", "type": "list", "default": ["d"]},
            "float_transform": {"selector": ".n", "transform": ["strip", "lower"]},
        },
    )
    assert data["nums"] == ["12", "34"]
    assert data["first"] == "12"
    assert data["no_match"] == "none"
    assert data["empty_list"] == []
    assert data["empty_explicit_default"] == ["d"]
    assert data["float_transform"] == "item-12"


def test_app_extract_rejects_missing_schema_and_non_html(clean_site, app) -> None:
    with pytest.raises(ExtractionError):
        app.extract(clean_site.url("/article"), {})
    with pytest.raises(ExtractionError):
        app.extract(clean_site.url("/article"), "nope")  # type: ignore[arg-type]
    with pytest.raises(ExtractionError):
        app.extract(clean_site.url("/api.json"), {"x": "p"})
    # Rule-based extraction also works when the main content excludes the target.
    full = app.extract(clean_site.url("/article"), {"side": {"selector": ".sidebar", "type": "exists"}})
    assert full["data"]["side"] is True


def test_parse_llm_json_variants() -> None:
    assert _parse_llm_json('{"a": 1}') == {"a": 1}
    assert _parse_llm_json('```json\n{"a": 2}\n```') == {"a": 2}
    assert _parse_llm_json('Here you go:\n```\n{"a": 3}\n```\nThanks') == {"a": 3}
    assert _parse_llm_json('prefix {"a": {"b": 4}} suffix') == {"a": {"b": 4}}
    with pytest.raises(LLMError):
        _parse_llm_json("no json here")
    with pytest.raises(LLMError):
        _parse_llm_json("[1, 2, 3]")
    with pytest.raises(LLMError):
        _parse_llm_json('{"broken": ')


def test_llm_extract_requires_api_key() -> None:
    with pytest.raises(LLMError) as excinfo:
        llm_extract("# Doc", {"summary": "string"}, api_key=None)
    assert "SLUICE_LLM_API_KEY" in excinfo.value.message
    with pytest.raises(ExtractionError):
        llm_extract("# Doc", "schema", api_key="key")  # type: ignore[arg-type]


def test_llm_extract_against_fake_endpoint(clean_site) -> None:
    clean_site.reset()
    result = llm_extract(
        "# Title\n\nSome long document body.",
        {"summary": "string", "tags": ["string"], "count": "number"},
        api_key="test-llm-key",
        base_url=clean_site.url("/llm"),
        model="test-model",
        max_chars=12,
    )
    assert result == {"summary": "A crisp summary", "tags": ["knowledge", "markdown"], "count": 3}
    assert len(clean_site.state.llm_requests) == 1
    payload = clean_site.state.llm_requests[0]
    assert payload["model"] == "test-model"
    assert payload["temperature"] == 0
    assert payload["messages"][0]["role"] == "system"
    assert "# Title\n\nSo" in payload["messages"][1]["content"]
    assert "Some long document" not in payload["messages"][1]["content"]


def test_llm_extract_http_errors(clean_site) -> None:
    with pytest.raises(LLMError) as excinfo:
        llm_extract("# Doc", {"a": "string"}, api_key="wrong-key", base_url=clean_site.url("/llm"), timeout=5)
    assert "HTTP 401" in excinfo.value.message
    with pytest.raises(LLMError):
        llm_extract(
            "# Doc", {"a": "string"}, api_key="test-llm-key", base_url=clean_site.url("/llm") + "/does-not-exist", timeout=5
        )


def test_app_extract_with_llm(clean_site, app) -> None:
    result = app.extract(
        clean_site.url("/article"),
        {"summary": "string"},
        use_llm=True,
        api_key="test-llm-key",
        llm_base_url=clean_site.url("/llm"),
        model="extract-model",
    )
    assert result["extraction"] == "llm"
    assert result["model"] == "extract-model"
    assert result["data"]["summary"] == "A crisp summary"
    assert result["metadata"]["title"] == "The Sluice Article"
    with pytest.raises(LLMError):
        app.extract(clean_site.url("/article"), {"summary": "string"}, use_llm=True)

    # Rule-based vs LLM output envelope differ in predictable ways.
    rules = app.extract(clean_site.url("/article"), {"title": "h1"})
    assert rules["extraction"] == "rules" and "model" not in rules
