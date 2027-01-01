"""Tests for the CSS selector engine."""

from __future__ import annotations

import pytest

from sluice.dom import parse_html
from sluice.errors import ConfigError
from sluice.selectors import matches, parse_selector, query, query_all

HTML = """
<html lang="en-US"><body>
  <div id="main" class="container wide" data-role="main-role">
    <h1 class="title">Headline</h1>
    <p class="lead">First paragraph</p>
    <p>Second paragraph</p>
    <ul class="list">
      <li><a href="/one" class="link primary">One</a></li>
      <li><a href="https://example.com/two" class="link">Two</a></li>
      <li><a href="/three" data-flag>Three</a></li>
    </ul>
    <input type="text" name="q" disabled>
    <span class="a b c">Classes</span>
  </div>
  <div id="side"><p>Sidebar</p></div>
</body></html>
"""


@pytest.fixture()
def root():
    return parse_html(HTML)


def test_basic_tag_id_class_and_universal(root) -> None:
    assert len(query_all(root, "p")) == 3
    assert query(root, "#main").attrs["id"] == "main"
    assert len(query_all(root, ".link")) == 2
    assert len(query_all(root, ".container.wide")) == 1
    assert len(query_all(root, "*")) > 10
    assert query(root, "p.lead").attrs["class"] == "lead"
    assert query(root, "h1#missing") is None


def test_attribute_operators(root) -> None:
    assert len(query_all(root, "[data-role]")) == 1
    assert query(root, "[data-role=main-role]").attrs["id"] == "main"
    assert query(root, "a[href='/one']").get("href") == "/one"
    assert len(query_all(root, 'a[href^="https://"]')) == 1
    assert len(query_all(root, 'a[href$="three"]')) == 1
    assert len(query_all(root, 'a[href*="example"]')) == 1
    assert query(root, "a[class~='primary']") is not None
    assert len(query_all(root, "a[class~='link']")) == 2
    assert query(root, "input[disabled]") is not None
    assert query(root, "html[lang|='en']") is not None
    assert query(root, "html[lang|='en-US']") is not None
    assert query(root, "html[lang|='e']") is None
    assert len(query_all(root, "[href]")) == 3


def test_descendant_child_and_selector_lists(root) -> None:
    assert len(query_all(root, "div a")) == 3
    assert len(query_all(root, "body > div")) == 2
    assert len(query_all(root, "#main > ul > li")) == 3
    assert len(query_all(root, "h1, #side p, input")) == 3
    assert query(root, "#main > a") is None
    assert len(query_all(root, "ul a.link.primary")) == 1


def test_structural_pseudo_classes(root) -> None:
    items = query_all(root, "ul.list li")
    assert len(items) == 3
    assert matches(items[0], "li:first-child")
    assert matches(items[2], "li:last-child")
    assert matches(items[1], "li:nth-child(2)")
    assert len(query_all(root, "li:first-child")) == 1
    assert len(query_all(root, "a:last-child")) == 3
    assert matches(items[0], "ul.list > li:nth-child(1):first-child")
    assert not matches(items[0], "li:nth-child(3)")
    from sluice.dom import Element

    assert not matches(Element("p"), "p:first-child")


def test_combinator_edge_cases(root) -> None:
    assert len(query_all(root, "div>p")) == 3
    assert len(query_all(root, "div   p")) == 3
    assert len(query_all(root, "body>div>ul>li>a")) == 3
    for bad in ("div >", "> p", "div > > p", "div>>p", "div, > p", "a[b=1", "a[b='x'"):
        with pytest.raises(ConfigError):
            query_all(root, bad)


def test_matches_and_parse_selector_errors(root) -> None:
    assert matches(query(root, "h1"), "h1.title")
    assert not matches(query(root, "h1"), "div h2")
    with pytest.raises(ConfigError):
        query_all(root, "")
    with pytest.raises(ConfigError):
        query_all(root, "a::before")
    with pytest.raises(ConfigError):
        query_all(root, "a:hover")
    with pytest.raises(ConfigError):
        parse_selector("a[href")
    with pytest.raises(ConfigError):
        query_all(root, ".")
    with pytest.raises(ConfigError):
        query_all(root, "[=x]")
    assert len(parse_selector("h1, h2")) == 2
