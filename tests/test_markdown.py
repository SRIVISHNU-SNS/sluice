"""Tests for HTML -> GitHub-flavoured Markdown conversion."""

from __future__ import annotations

from sluice.dom import parse_html
from sluice.markdown import (
    MarkdownRenderer,
    format_frontmatter,
    html_to_markdown,
    plain_text,
    with_frontmatter,
)


def render(fragment: str, base: str = "https://example.com/", only_main: bool = False) -> str:
    root = parse_html(fragment)
    if only_main:
        return html_to_markdown(fragment, base_url=base, only_main=True)
    return MarkdownRenderer(base).render(root)


def test_headings_paragraphs_and_inline_formatting() -> None:
    md = render(
        "<h1>Title</h1><h2>Sub <em>heading</em></h2>"
        "<p>Hello <strong>bold</strong>, <em>italic</em>, <del>gone</del>, <code>x < y</code> and H<sub>2</sub>O.</p>"
    )
    assert md == (
        "# Title\n\n"
        "## Sub *heading*\n\n"
        "Hello **bold**, *italic*, ~~gone~~, `x < y` and H2O."
    )


def test_links_and_images_are_resolved() -> None:
    md = render(
        '<p>See <a href="/docs" title="Docs">the docs</a> and <a href="mailto:a@b.com">mail</a> '
        'or <a href="#frag">local</a>.</p>'
        '<p><img src="img/pic.png" alt="A [pic]" title="Say &quot;hi&quot;"></p>'
        '<p><a href="javascript:void(0)">bad</a> <a href="/x"><img src="/i.png" alt="Logo"></a></p>'
    )
    assert "[the docs](https://example.com/docs \"Docs\")" in md
    assert "mail" in md and "mailto:" not in md
    assert "[local](#frag)" in md
    assert '![A \\[pic\\]](https://example.com/img/pic.png "Say \\"hi\\"")' in md
    assert "![Logo](https://example.com/i.png)" in md
    assert "javascript:" not in md


def test_code_spans_with_backticks_and_pre_blocks() -> None:
    md = render("<p>Use <code>a ` b</code> and <code>``</code></p>")
    assert md == "Use ``a ` b`` and ``` `` ```"
    pre = render('<pre><code class="language-python">print("hi")\n\nif True:\n    pass</code></pre>')
    assert pre == '```python\nprint("hi")\n\nif True:\n    pass\n```'
    nested = render("<pre><code>```\ninner fence\n```</code></pre>")
    assert nested.startswith("````\n") and nested.endswith("\n````")
    assert render("<pre><code>   </code></pre>") == ""
    assert "```js" in render('<pre data-language="js">let x = 1;</pre>')


def test_lists_ordered_unordered_and_nested() -> None:
    md = render("<ul><li>One</li><li>Two<ul><li>Nested A</li><li>Nested B</li></ul></li></ul>")
    assert md == "- One\n- Two\n  - Nested A\n  - Nested B"
    ordered = render('<ol start="3"><li>Third</li><li><p>Fourth</p><p>More</p></li></ol>')
    assert ordered.startswith("3. Third\n4. Fourth")
    assert "More" in ordered
    empty = render("<ul><li>  </li><li>X</li></ul>")
    assert empty == "- X"


def test_blockquote_and_horizontal_rule() -> None:
    md = render("<blockquote><p>Line one</p><p>Line two</p></blockquote><hr><p>After</p>")
    assert "> Line one" in md and "> Line two" in md
    assert "\n\n---\n\nAfter" in md


def test_tables_with_alignment_and_pipes() -> None:
    md = render(
        "<table><thead><tr><th>Name</th><th align='right'>Score</th><th style='text-align:center'>C</th></tr></thead>"
        "<tbody><tr><td>Alpha</td><td>10</td><td>x</td></tr>"
        "<tr><td>A | B</td><td colspan='2'>20</td></tr></tbody></table>"
    )
    lines = md.split("\n")
    assert lines[0] == "| Name | Score | C |"
    assert lines[1] == "| --- | ---: | :---: |"
    assert lines[2] == "| Alpha | 10 | x |"
    assert lines[3] == "| A \\| B | 20 |  |"
    assert render("<table></table>") == ""


def test_dl_figcaption_and_details_blocks() -> None:
    md = render(
        "<dl><dt>Term</dt><dd>Definition</dd></dl>"
        "<figure><img src='/a.png' alt='A'><figcaption>Caption</figcaption></figure>"
        "<details><summary>More</summary><p>Hidden body</p></details>"
    )
    assert "**Term**\n\nDefinition" in md
    assert "*Caption*" in md
    assert "**More**\n\nHidden body" in md


def test_skips_noise_scripts_styles_and_forms() -> None:
    md = render(
        "<head><title>No</title><style>.x{}</style></head><body>"
        "<script>alert(1)</script><nav>Nav</nav><form><input value='x'><button>Go</button></form>"
        "<p>Keep</p><footer>Foot</footer></body>"
    )
    assert md == "Keep"


def test_br_hard_break_and_whitespace_collapse() -> None:
    md = render("<p>Line one<br>Line two   with   spaces</p>")
    assert md == "Line one\\\nLine two with spaces"


def test_plain_text() -> None:
    root = parse_html(
        "<body><h1>Title</h1><p>One <b>two</b></p><script>bad()</script><pre>code\n  line</pre>"
        "<ul><li>A</li><li>B</li></ul><p>X<br>Y</p></body>"
    )
    text = plain_text(root)
    assert "Title" in text and "One two" in text
    assert "bad()" not in text
    assert "code\n  line" in text
    assert "X\nY" in text
    lines = text.split("\n")
    assert "A" in lines and "B" in lines


def test_only_main_extraction_removes_chrome() -> None:
    html = """
    <html><body>
    <header><nav><a href="/">Home</a> <a href="/about">About</a></nav></header>
    <main><article><h1>Real Title</h1>
    <p>This is a real article paragraph with enough words to be selected as the main content by the scorer.</p>
    <p>And here is a second paragraph, with a comma, that makes the article even more clearly the main content.</p>
    </article></main>
    <footer>Copyright</footer></body></html>
    """
    md = html_to_markdown(html, base_url="https://example.com/")
    assert "# Real Title" in md
    assert "main content" in md
    assert "Home" not in md and "Copyright" not in md


def test_frontmatter() -> None:
    meta = {
        "title": "Hello",
        "url": "https://example.com",
        "word_count": 12,
        "description": None,
        "keywords": [],
        "author": "",
    }
    block = format_frontmatter(meta)
    assert block.startswith("---\n")
    assert 'title: "Hello"' in block
    assert 'url: "https://example.com"' in block
    assert "word_count: 12" in block
    assert "description" not in block
    assert format_frontmatter({"description": None}) == ""
    combined = with_frontmatter("# Body\n", meta)
    assert combined.startswith("---\n") and combined.endswith("---\n\n# Body\n")
    assert with_frontmatter("# Only", {}) == "# Only"
