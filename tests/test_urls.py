"""Tests for URL coercion, validation, normalisation and crawl filters."""

from __future__ import annotations

import pytest

from sluice.errors import ConfigError, InvalidURLError
from sluice.urls import (
    coerce_url,
    compile_patterns,
    depth_of,
    host_of,
    is_binary_url,
    normalize_url,
    same_site,
    site_key,
    url_allowed,
    validate_url,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("example.com", "https://example.com"),
        ("  example.com/path  ", "https://example.com/path"),
        ("http://example.com", "http://example.com"),
        ("HTTPS://Example.com/A", "HTTPS://Example.com/A"),
        ("//cdn.example.com/a.js", "https://cdn.example.com/a.js"),
        ("ftp://example.com", "ftp://example.com"),
    ],
)
def test_coerce_url(raw: str, expected: str) -> None:
    assert coerce_url(raw) == expected


def test_coerce_url_rejects_non_strings_and_empty() -> None:
    with pytest.raises(InvalidURLError):
        coerce_url("   ")
    with pytest.raises(InvalidURLError):
        coerce_url(None)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "url",
    [
        "ftp://example.com/file",
        "javascript:alert(1)",
        "https://",
        "http:///path",
        "http://example.com:99999/",
        "mailto:a@example.com",
    ],
)
def test_validate_url_rejects_bad_urls(url: str) -> None:
    with pytest.raises(InvalidURLError):
        validate_url(url)


def test_validate_url_accepts_http_urls() -> None:
    assert validate_url("https://example.com/a?b=1") == "https://example.com/a?b=1"


def test_normalize_url_lowercases_and_removes_default_ports() -> None:
    assert normalize_url("HTTPS://Example.COM:443/Path") == "https://example.com/Path"
    assert normalize_url("http://Example.com:80") == "http://example.com/"
    assert normalize_url("http://example.com:8080/a") == "http://example.com:8080/a"


def test_normalize_url_dot_segments() -> None:
    assert normalize_url("https://example.com/a/b/../c/./d") == "https://example.com/a/c/d"
    assert normalize_url("https://example.com/a/b/..") == "https://example.com/a/"
    assert normalize_url("https://example.com") == "https://example.com/"


def test_normalize_url_fragment_and_query_options() -> None:
    url = "https://example.com/p?b=2&utm_source=x&a=1&gclid=z#section"
    assert normalize_url(url) == "https://example.com/p?b=2&utm_source=x&a=1&gclid=z"
    assert normalize_url(url, strip_fragment=False).endswith("#section")
    stripped = normalize_url(url, strip_tracking=True)
    assert "utm_source" not in stripped and "gclid" not in stripped
    sorted_url = normalize_url(url, strip_tracking=True, sort_query=True)
    assert sorted_url == "https://example.com/p?a=1&b=2"


def test_normalize_url_relative_to_base() -> None:
    base = "https://example.com/docs/guide/"
    assert normalize_url("../install", base=base) == "https://example.com/docs/install"
    assert normalize_url("/about", base=base) == "https://example.com/about"
    assert normalize_url("//cdn.example.com/x.js", base=base) == "https://cdn.example.com/x.js"


def test_normalize_url_coerce_and_idna() -> None:
    assert normalize_url("example.com/a", coerce=True) == "https://example.com/a"
    assert normalize_url("https://bücher.example/pfad") == "https://xn--bcher-kva.example/pfad"
    assert normalize_url("https://example.com./x") == "https://example.com/x"


def test_normalize_url_invalid() -> None:
    with pytest.raises(InvalidURLError):
        normalize_url("ftp://example.com/file")
    with pytest.raises(InvalidURLError):
        normalize_url("https://example.com:bad/")


def test_same_site_and_site_key() -> None:
    assert site_key("WWW.Example.com.") == "example.com"
    assert host_of("https://Docs.Example.com/a") == "docs.example.com"
    assert same_site("https://www.example.com/a", "https://example.com/b")
    assert not same_site("https://example.com/a", "https://other.com/b")
    assert same_site("https://docs.example.com/a", "https://example.com/b", allow_subdomains=True)
    assert not same_site("https://notexample.com/a", "https://example.com/b", allow_subdomains=True)
    assert not same_site("not a url", "https://example.com")


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://example.com/image.PNG?x=1", True),
        ("https://example.com/file.pdf", True),
        ("https://example.com/page", False),
        ("https://example.com/page.html", False),
        ("https://example.com/v1.2/notes", False),
        ("https://example.com/archive.tar.gz", True),
    ],
)
def test_is_binary_url(url: str, expected: bool) -> None:
    assert is_binary_url(url) is expected


def test_depth_of() -> None:
    assert depth_of("https://example.com/") == 0
    assert depth_of("https://example.com/a") == 1
    assert depth_of("https://example.com/a/b/c/") == 3


def test_compile_patterns_and_url_allowed() -> None:
    patterns = compile_patterns([r"/docs/"])
    assert len(patterns) == 1
    with pytest.raises(ConfigError):
        compile_patterns(["(unclosed"])
    assert url_allowed("https://example.com/docs/a", include=[r"/docs/"], exclude=["/private/"])
    assert not url_allowed("https://example.com/blog/a", include=[r"/docs/"])
    assert not url_allowed("https://example.com/docs/private/a", include=[r"/docs/"], exclude=["/private/"])
    assert not url_allowed("https://example.com/image.png")
    assert url_allowed("https://example.com/image.png", skip_binary=False)
