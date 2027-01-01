#!/usr/bin/env python3
"""Offline demo of Sluice's keyless, rule-based extraction engine.

The example bundles a small product/article page, then applies a declarative
schema that combines CSS selectors, attributes, metadata, JSON-LD, regex,
transforms and nested objects. It runs completely offline.

Usage::

    python examples/extract_demo.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from sluice.dom import parse_html  # noqa: E402
from sluice.extract import extract_structured  # noqa: E402
from sluice.links import base_href  # noqa: E402
from sluice.metadata import extract_metadata  # noqa: E402

BASE_URL = "https://shop.example.com/products/aurora-kettle"

SAMPLE_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Aurora Kettle 1.7L — Example Shop</title>
  <meta name="description" content="A quiet, fast-boiling electric kettle.">
  <meta name="author" content="Example Shop">
  <script type="application/ld+json">
  {"@context": "https://schema.org", "@type": "Product",
   "name": "Aurora Kettle 1.7L",
   "brand": {"@type": "Brand", "name": "Aurora"},
   "offers": {"@type": "Offer", "price": "79.00", "priceCurrency": "USD"}}
  </script>
</head>
<body>
  <nav class="crumbs"><a href="/">Home</a> / <a href="/kitchen">Kitchen</a></nav>
  <main>
    <article data-sku="AUR-KET-17">
      <h1>Aurora Kettle 1.7L</h1>
      <p class="byline">Reviewed by Priya Raman · 4.8 / 5 (214 reviews)</p>
      <p class="price">$79.00</p>
      <p class="summary">A quiet, fast-boiling electric kettle with a stainless steel body.</p>
      <ul class="specs">
        <li><strong>Capacity:</strong> 1.7 litres</li>
        <li><strong>Power:</strong> 3000 W</li>
        <li><strong>Warranty:</strong> 24 months</li>
      </ul>
      <div class="badges"><span class="badge">Free shipping</span><span class="badge">In stock</span></div>
      <p><a href="/manuals/aurora-kettle">Download manual</a> · <a href="/compare/kettles">Compare kettles</a></p>
    </article>
  </main>
  <footer><p>Footer noise that is never part of the page.</p></footer>
</body>
</html>
"""

SCHEMA = {
    "title": "h1",
    "sku": {"selector": "article", "type": "attr", "attr": "data-sku"},
    "brand": {"type": "jsonld", "path": "brand.name"},
    "currency": {"type": "jsonld", "path": "offers.priceCurrency"},
    "price": {
        "selector": ".price",
        "regex": r"\$([\d.,]+)",
        "transform": ["strip", "float"],
    },
    "rating": {
        "selector": ".byline",
        "regex": r"([\d.]+) / 5",
        "transform": "float",
    },
    "review_count": {
        "selector": ".byline",
        "regex": r"\((\d+) reviews\)",
        "transform": "int",
    },
    "summary": ".summary",
    "badges": {"selector": ".badge", "type": "list"},
    "spec_count": {"selector": ".specs li", "type": "count"},
    "has_warranty": {"selector": ".specs li:nth-child(3)", "type": "exists"},
    "links": {"selector": "main a", "type": "list", "attr": "href"},
    "meta": {
        "type": "object",
        "properties": {
            "title": {"type": "title"},
            "description": {"type": "meta", "name": "description"},
            "author": {"type": "meta", "name": "author"},
        },
    },
    "structured": {"selector": "article", "type": "object", "properties": {"heading": "h1", "price_text": ".price"}},
}


def main() -> int:
    root = parse_html(SAMPLE_HTML)
    base = base_href(root, BASE_URL)
    metadata = extract_metadata(root, base)
    data = extract_structured(root, SCHEMA, base_url=base, metadata=metadata)
    print(json.dumps(data, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
