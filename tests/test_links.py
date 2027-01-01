"""Tests for link extraction and base URL resolution."""

from __future__ import annotations

from sluice.dom import parse_html
from sluice.links import base_href, collapse_ws, extract_links


def test_extract_links_resolves_filters_and_dedupes() -> None:
    html = """
    <div>
      <a href="/a">First</a>
      <a href="/a#frag">Duplicate</a>
      <a href="b">Relative</a>
      <a href="https://other.com/x">External</a>
      <a href="mailto:x@example.com">Mail</a>
      <a href="javascript:void(0)">JS</a>
      <a href="#top">Anchor</a>
      <a href="  ">Empty</a>
      <a href="/img" title="Title text"></a>
      <a href="/img2" aria-label="Aria label"></a>
      <a href="/img3"><img src="i.png" alt="Alt text"></a>
      <a href="http://[::1">Bad</a>
    </div>
    """
    links = extract_links(parse_html(html), "https://example.com/dir/page")
    urls = [link.url for link in links]
    assert urls == [
        "https://example.com/a",
        "https://example.com/dir/b",
        "https://other.com/x",
        "https://example.com/img",
        "https://example.com/img2",
        "https://example.com/img3",
    ]
    assert [link.text for link in links[:3]] == ["First", "Relative", "External"]
    assert links[3].text == "Title text"
    assert links[4].text == "Aria label"
    assert links[5].text == "Alt text"


def test_extract_links_fragment_preserved_and_same_site() -> None:
    html = '<a href="/a#x" rel="nofollow noopener">A</a><a href="https://other.com/">B</a>'
    links = extract_links(parse_html(html), "https://example.com/", strip_fragment=False, same_site_only=True)
    assert [link.url for link in links] == ["https://example.com/a#x"]
    assert links[0].rel == "nofollow noopener"
    all_links = extract_links(parse_html(html), "https://example.com/", strip_fragment=False)
    assert len(all_links) == 2


def test_extract_links_same_site_subdomains() -> None:
    html = '<a href="https://docs.example.com/a">Docs</a><a href="https://example.com/b">Root</a>'
    links = extract_links(parse_html(html), "https://example.com/", same_site_only=True)
    assert [link.url for link in links] == ["https://example.com/b"]
    with_sub = extract_links(
        parse_html(html), "https://example.com/", same_site_only=True, allow_subdomains=True
    )
    assert len(with_sub) == 2


def test_base_href_resolution() -> None:
    root = parse_html('<head><base href="/sub/"></head><body><a href="x">X</a></body>')
    base = base_href(root, "https://example.com/dir/page")
    assert base == "https://example.com/sub/"
    links = extract_links(root, base)
    assert links[0].url == "https://example.com/sub/x"
    root2 = parse_html("<head><base href='https://cdn.example.com/base/'></head>")
    assert base_href(root2, "https://example.com/") == "https://cdn.example.com/base/"
    root3 = parse_html("<head><base></head>")
    assert base_href(root3, "https://example.com/x") == "https://example.com/x"


def test_collapse_ws() -> None:
    assert collapse_ws("  a \n\t b  ") == "a b"
    assert collapse_ws(None) == ""  # type: ignore[arg-type]
