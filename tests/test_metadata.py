"""Tests for metadata extraction."""

from __future__ import annotations

from sluice.dom import parse_html
from sluice.metadata import _human, _jsonld_lookup, extract_metadata, flatten_json_ld


def test_full_metadata_extraction() -> None:
    html = """
    <html lang="en-GB">
    <head>
      <title>  Page   Title </title>
      <meta name="description" content="A description.">
      <meta name="author" content="Ada Lovelace">
      <meta name="keywords" content="one, two,  three">
      <meta property="article:published_time" content="2024-05-06T07:08:09Z">
      <meta property="article:modified_time" content="2024-06-01T00:00:00Z">
      <meta property="og:title" content="OG Title">
      <meta property="og:site_name" content="Example">
      <meta property="og:image" content="/img/og.png">
      <meta property="og:locale" content="en_US">
      <meta name="twitter:card" content="summary">
      <meta name="twitter:image" content="https://cdn.example.com/twitter.png">
      <link rel="canonical" href="/canonical-page">
      <link rel="shortcut icon" href="/favicon.ico">
      <link rel="alternate" href="/feed.xml">
      <script type="application/ld+json">
        {"@context": "https://schema.org", "@type": "NewsArticle", "headline": "JSON-LD Headline"}
      </script>
    </head>
    <body>
      <h1>Heading One</h1>
      <h2>Heading Two</h2>
      <img src="/a.png" alt="A">
      <img src="/b.png" alt="B">
    </body>
    </html>
    """
    meta = extract_metadata(parse_html(html), "https://example.com/blog/post")
    assert meta["title"] == "Page Title"
    assert meta["description"] == "A description."
    assert meta["author"] == "Ada Lovelace"
    assert meta["keywords"] == ["one", "two", "three"]
    assert meta["published_time"] == "2024-05-06T07:08:09Z"
    assert meta["modified_time"] == "2024-06-01T00:00:00Z"
    assert meta["site_name"] == "Example"
    assert meta["image"] == "https://example.com/img/og.png"
    assert meta["canonical"] == "https://example.com/canonical-page"
    assert meta["favicon"] == "https://example.com/favicon.ico"
    assert meta["lang"] == "en-GB"
    assert meta["open_graph"]["title"] == "OG Title"
    assert meta["twitter"]["image"] == "https://cdn.example.com/twitter.png"
    assert meta["headings"] == [
        {"level": 1, "text": "Heading One"},
        {"level": 2, "text": "Heading Two"},
    ]
    assert meta["images_count"] == 2
    assert len(meta["json_ld"]) == 1


def test_title_fallbacks() -> None:
    root = parse_html('<head><meta property="og:title" content="OG"></head><body></body>')
    assert extract_metadata(root, "https://example.com/")["title"] == "OG"
    root = parse_html('<head><meta name="twitter:title" content="TW"></head><body></body>')
    assert extract_metadata(root, "https://example.com/")["title"] == "TW"
    root = parse_html("<body><h1>H1 Title</h1><h2>H2</h2></body>")
    assert extract_metadata(root, "https://example.com/")["title"] == "H1 Title"
    root = parse_html("<body><h2>Only H2</h2></body>")
    assert extract_metadata(root, "https://example.com/")["title"] == "Only H2"
    root = parse_html("<body><p>Nothing</p></body>")
    assert extract_metadata(root, "https://example.com/")["title"] is None


def test_jsonld_author_and_dates_and_time_element() -> None:
    html = """
    <html><head>
    <meta name="twitter:description" content="TW desc">
    <script type="application/ld+json">not valid json;</script>
    <script type="application/ld+json">
      {"@context": "https://schema.org", "@graph": [
        {"@type": "WebPage", "name": "Page"},
        {"@type": "Article", "author": {"@type": "Person", "name": "JSON Author"},
         "datePublished": "2023-01-01", "dateModified": "2023-02-02"}
      ]}
    </script>
    </head><body><p>x</p></body></html>
    """
    meta = extract_metadata(parse_html(html), "https://example.com/")
    assert meta["author"] == "JSON Author"
    assert meta["published_time"] == "2023-01-01"
    assert meta["modified_time"] == "2023-02-02"
    assert meta["description"] == "TW desc"
    assert meta["lang"] is None
    time_html = '<html><body><time datetime="2022-03-04">March 4</time><img></body></html>'
    meta2 = extract_metadata(parse_html(time_html), "https://example.com/")
    assert meta2["published_time"] == "2022-03-04"
    assert meta2["images_count"] == 1


def test_bad_jsonld_is_ignored_and_cdata_like_is_tolerated() -> None:
    html = """
    <html><head><script type="application/ld+json">[1, 2, 3]</script>
    <script type="application/ld+json">   </script>
    <script type="application/ld+json">{"@type": "Thing"};</script>
    </head><body></body></html>
    """
    meta = extract_metadata(parse_html(html), "https://example.com/")
    assert meta["json_ld"] == [[1, 2, 3], {"@type": "Thing"}]


def test_url_resolution_rejects_unsafe_schemes() -> None:
    html = """
    <html><head>
    <meta property="og:image" content="javascript:alert(1)">
    <meta name="twitter:image" content="data:image/png;base64,abc">
    <link rel="canonical" href="mailto:x@example.com">
    </head><body></body></html>
    """
    meta = extract_metadata(parse_html(html), "https://example.com/")
    assert meta["image"] is None
    assert meta["canonical"] is None


def test_flatten_json_ld_and_lookup_helpers() -> None:
    items = [{"@graph": [{"@type": "A"}, {"@type": "B"}]}, [{"@type": "C"}], "not a dict"]
    flat = flatten_json_ld(items)  # type: ignore[arg-type]
    assert [obj["@type"] for obj in flat] == ["A", "B", "C"]
    objs = [{"author": [{"name": "First"}], "publisher": {"name": "Pub"}}]
    assert _jsonld_lookup(objs, "author.name") == "First"
    assert _jsonld_lookup(objs, "publisher.name") == "Pub"
    assert _jsonld_lookup(objs, "author.missing") is None
    assert _jsonld_lookup(objs, "nope") is None
    assert _human("  Name  ") == "Name"
    assert _human({"name": "Obj"}) == "Obj"
    assert _human([{"name": "List"}]) == "List"
    assert _human(42) is None
