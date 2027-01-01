"""Tests for the tolerant HTML parser, DOM helpers and charset detection."""

from __future__ import annotations

from sluice.dom import (
    Text,
    decode_html,
    direct_text,
    element_children,
    find,
    find_all,
    has_ancestor,
    inner_html,
    outer_html,
    parse_html,
    remove,
    serialize_node,
    text_content,
    unwrap,
    walk,
    walk_nodes,
)


def test_parse_basic_structure_and_attributes() -> None:
    root = parse_html('<div id="main" class="a b" data-x="1">Hello <b>world</b></div>')
    div = find(root, "div")
    assert div is not None
    assert div.element_id == "main"
    assert div.classes == ["a", "b"]
    assert div.get("data-x") == "1"
    assert div.get("missing", "fallback") == "fallback"
    assert text_content(div) == "Hello world"
    assert direct_text(div) == "Hello "


def test_implied_end_tags_for_paragraphs_list_items_and_table_cells() -> None:
    root = parse_html("<p>One<p>Two<div>Three</div><ul><li>A<li>B</ul>")
    paragraphs = find_all(root, "p")
    assert [text_content(p) for p in paragraphs] == ["One", "Two"]
    items = find_all(root, "li")
    assert [text_content(li) for li in items] == ["A", "B"]
    table = parse_html("<table><tr><td>1<td>2<tr><td>3<td>4</table>")
    rows = find_all(table, "tr")
    assert len(rows) == 2
    assert [text_content(td) for td in find_all(table, "td")] == ["1", "2", "3", "4"]


def test_head_is_implicitly_closed_by_body_content() -> None:
    root = parse_html("<html><head><title>T</title><meta charset='utf-8'><body><p>Body</p></body></html>")
    head = find(root, "head")
    title = find(root, "title")
    assert head is not None
    assert title is not None and title.parent is head
    body = find(root, "body")
    assert body is not None and find(body, "p") is not None
    # Without an explicit <body>, body content must still not land inside <head>.
    root2 = parse_html("<html><head><title>T</title><p>Loose</p></html>")
    title2 = find(root2, "title")
    assert title2 is not None and title2.parent is not None and title2.parent.tag == "head"
    assert "Loose" not in text_content(title2.parent)


def test_duplicate_html_body_and_void_tags() -> None:
    root = parse_html("<html><body><br><img src='x.png'><p>A</p></body><body><p>B</p></body></html>")
    assert len(find_all(root, "body")) == 1
    assert len(find_all(root, "p")) == 2
    assert len(find_all(root, "br")) == 1
    img = find(root, "img")
    assert img is not None and img.attrs["src"] == "x.png"


def test_duplicate_attributes_keep_first() -> None:
    root = parse_html('<a href="/first" href="/second">x</a>')
    anchor = find(root, "a")
    assert anchor is not None and anchor.get("href") == "/first"


def test_self_closing_and_unknown_tags() -> None:
    root = parse_html("<custom-tag data-a='1' /><p>After</p>")
    custom = find(root, "custom-tag")
    assert custom is not None and custom.get("data-a") == "1"
    assert find(root, "p") is not None


def test_walk_walk_nodes_and_find_helpers() -> None:
    root = parse_html('<div class="box"><p class="lead">A</p><span data-k="v">B</span><p>Nested <em>C</em></p></div>')
    tags = [el.tag for el in walk(root)]
    assert tags == ["div", "p", "span", "p", "em"]
    nodes = list(walk_nodes(root))
    assert any(isinstance(node, Text) and node.data == "A" for node in nodes)
    spans = find_all(root, "span", attrs={"data-k": "v"})
    assert len(spans) == 1
    assert find(root, "p", cls="lead") is not None
    assert find(root, "p", predicate=lambda el: "Nested" in text_content(el)) is not None
    assert find(root, "table") is None
    div = find(root, "div")
    assert div is not None
    assert [el.tag for el in element_children(div)] == ["p", "span", "p"]


def test_text_content_with_separator_and_has_ancestor() -> None:
    root = parse_html("<div><span>A</span><span>B</span></div>")
    div = find(root, "div")
    assert div is not None
    assert text_content(div, separator="|") == "A|B"
    span = find(root, "span")
    assert span is not None and has_ancestor(span, ("div", "body"))
    assert not has_ancestor(span, ("table",))


def test_remove_and_unwrap() -> None:
    root = parse_html("<div><p>A</p><p>B</p></div>")
    first = find(root, "p")
    assert first is not None
    remove(first)
    assert [text_content(p) for p in find_all(root, "p")] == ["B"]
    second = find(root, "p")
    assert second is not None
    unwrap(second)
    div = find(root, "div")
    assert div is not None
    assert [child.data for child in div.children if isinstance(child, Text)] == ["B"]
    assert find_all(root, "p") == []


def test_serialization_roundtrip() -> None:
    root = parse_html('<div class="x"><p>Hi &amp; <b>bye</b></p><br><img src="a.png"></div>')
    outer = outer_html(root)
    assert '<div class="x"><p>Hi &amp; <b>bye</b></p><br><img src="a.png"></div>' in outer
    div = find(root, "div")
    assert div is not None
    assert inner_html(div) == "<p>Hi &amp; <b>bye</b></p><br><img src=\"a.png\">"
    assert serialize_node(Text("a<b")) == "a&lt;b"


def test_decode_html_bom_header_meta_and_fallback() -> None:
    assert decode_html(b"\xef\xbb\xbfhello") == ("hello", "utf-8")
    text, charset = decode_html("café".encode(), "text/html; charset=utf-8")
    assert text == "café" and charset == "utf-8"
    latin = "<meta charset='iso-8859-1'><p>caf\xe9</p>".encode("latin-1")
    text, charset = decode_html(latin, "text/html")
    assert "café" in text and charset in ("iso8859-1", "latin-1", "cp1252")
    cp1252 = "café “quoted”".encode("cp1252")
    text, charset = decode_html(cp1252, "text/html")
    assert "café" in text
    assert decode_html(b"") == ("", "utf-8")
    utf16 = "<p>Hello</p>".encode("utf-16")
    text, charset = decode_html(utf16)
    assert "Hello" in text and charset == "utf-16"
    header_wins = decode_html("<p>é</p>".encode("latin-1"), "text/html; charset=windows-1252")
    assert "é" in header_wins[0] and header_wins[1] == "cp1252"
    # Unknown declared charset falls back to utf-8.
    fallback = decode_html("héllo".encode(), "text/html; charset=not-a-charset")
    assert fallback == ("héllo", "utf-8")
