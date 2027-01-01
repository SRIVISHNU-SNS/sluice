"""Tests for main-content extraction (readability)."""

from __future__ import annotations

from sluice.dom import find, find_all, parse_html, text_content
from sluice.readability import extract_main, extract_title, prune


def _article_page(body_extra: str = "", wrapper: str = "article") -> str:
    return f"""
    <html><body>
      <header class="site-header"><h1>Site Name</h1><nav><a href="/">Home</a></nav></header>
      <div role="navigation"><a href="/x">Nav</a></div>
      <{wrapper} class="entry-content">
        <h1>Article Heading</h1>
        <p>This is the first paragraph of the article. It contains useful information, several commas, and enough words to score well.</p>
        <p>This is the second paragraph of the article, which also has plenty of words and commas, so the container wins clearly.</p>
        {body_extra}
      </{wrapper}>
      <aside><p>Related links and noise</p></aside>
      <div class="comments"><p>A comment that should be dropped</p></div>
      <div id="cookie-banner"><p>We use cookies</p></div>
      <footer><p>Site footer</p></footer>
    </body></html>
    """


def test_extract_main_prefers_dense_article_and_prunes_noise() -> None:
    root = parse_html(_article_page())
    main = extract_main(root)
    assert not main.used_fallback
    text = text_content(main.node)
    assert "first paragraph" in text and "second paragraph" in text
    assert "Site Name" not in text
    assert "Related links" not in text
    assert "comment" not in text
    assert "cookies" not in text
    assert "Site footer" not in text


def test_prune_removes_hidden_roles_and_negative_classes() -> None:
    root = parse_html(
        """
        <body>
        <div hidden>hidden attr</div>
        <div style="display: none">display none</div>
        <div aria-hidden="true">aria hidden</div>
        <div role="complementary">complementary</div>
        <div class="sidebar-widget">widget</div>
        <div class="article-body">keep me</div>
        </body>
        """
    )
    prune(root)
    text = text_content(root)
    assert "keep me" in text
    for noise in ("hidden attr", "display none", "aria hidden", "complementary", "widget"):
        assert noise not in text


def test_prune_can_be_run_on_whole_document_with_head() -> None:
    root = parse_html("<html><head><title>T</title><style>p{}</style></head><body><main><p>Content here</p></main></body></html>")
    prune(root)
    assert find(root, "title") is None
    assert find(root, "style") is None
    assert find(root, "main") is not None


def test_header_inside_article_is_kept_when_it_has_a_heading() -> None:
    html = """
    <body>
    <article>
      <header><h1>Article Title</h1><p>By Author</p></header>
      <p>This paragraph has enough content, commas, and words to become the winning candidate for the article body.</p>
      <p>A second paragraph reinforces the choice of the article container as the main content of the page.</p>
    </article>
    <header class="site-header"><h1>Site Name</h1></header>
    </body>
    """
    main = extract_main(parse_html(html))
    text = text_content(main.node)
    assert "Article Title" in text
    assert "Site Name" not in text


def test_negative_classes_are_removed() -> None:
    root = parse_html(
        '<body><article><p>Real content paragraph with enough words, commas, and meaning to be chosen.</p></article>'
        '<div class="newsletter-signup"><p>Subscribe now</p></div></body>'
    )
    main = extract_main(root)
    assert "Real content" in text_content(main.node)
    assert "Subscribe" not in text_content(root)


def test_fallback_for_tiny_or_empty_documents() -> None:
    root = parse_html("<html><body><p>Hi</p></body></html>")
    main = extract_main(root)
    assert main.used_fallback
    assert "Hi" in text_content(main.node)
    empty = extract_main(parse_html("<html><body></body></html>"))
    assert empty.node.tag == "#document"


def test_climb_to_positive_parent() -> None:
    html = """
    <body>
    <div class="article-body">
      <div class="text-block">
        <p>Only the inner block has a direct paragraph. It still has commas, words, and enough characters to score as a candidate.</p>
      </div>
      <p>A second paragraph lives in the parent so climbing to the article-body wrapper is safe and sensible for extraction.</p>
    </div>
    <div><p>Unrelated text elsewhere on the page should not be selected as main content at all.</p></div>
    </body>
    """
    main = extract_main(parse_html(html))
    assert "article-body" in main.node.classes
    assert "Inner" not in text_content(main.node) or "Only the inner block" in text_content(main.node)


def test_extract_title_helper() -> None:
    root = parse_html("<html><head><title>Doc Title</title></head><body><h1>H1</h1></body></html>")
    assert extract_title(root) == "Doc Title"
    assert extract_title(root, fallback="Fallback") == "Doc Title"
    no_title = parse_html("<body><p>No headings here</p></body>")
    assert extract_title(no_title, fallback="Fallback") == "Fallback"


def test_links_in_pruned_content_are_still_available_from_clean_tree() -> None:
    root = parse_html(_article_page(body_extra='<p><a href="/next">Next</a></p>'))
    prune(root)
    anchors = find_all(root, "a")
    assert any(a.get("href") == "/next" for a in anchors)
